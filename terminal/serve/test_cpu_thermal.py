import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

from serve.cpu_thermal import CpuThermalGate, prometheus_package_sample
from serve.frontend import ChatTemplate
from serve.server import ByteTokenizer, MockEngine, Service, serve

METRIC = 'example.cpu.package_c'
PROM = 'cpu_package_c{host="example"}'


def samples(*points):
    return [{'target': METRIC, 'datapoints': [list(p) for p in points]}]


class ThermalPolicy(unittest.TestCase):
    def setUp(self):
        self.gate = CpuThermalGate('http://127.0.0.1:1', METRIC)

    def feed(self, now, *points, mono=None):
        self.gate.ingest(samples(*points), now, now if mono is None else mono)

    def state(self, now, mono=None):
        with mock.patch('serve.cpu_thermal.time.time', return_value=now), \
             mock.patch('serve.cpu_thermal.time.monotonic', return_value=now if mono is None else mono):
            return self.gate.snapshot()['state']

    def test_direct_timestamp_is_required_and_labels_are_checked(self):
        self.assertEqual(prometheus_package_sample(f'# HELP test\n{PROM} 5.4e1 1797104330123\n'.encode(), PROM),
                         (54, 1797104330.123))
        for line in (f'{PROM} 54', f'{PROM} NaN 100000', f'{PROM} 200 100000',
                     f'{PROM.replace("example", "other")} 54 100000', f'{PROM} 54 100000\n{PROM} 55 100000'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                prometheus_package_sample(line.encode(), PROM)

    def test_direct_preferred_but_stale_direct_does_not_override_graphite(self):
        self.feed(100, (60, 70), (60, 80), (60, 90), (60, 100))
        self.gate._ingest((prometheus_package_sample(f'{PROM} 60 100000'.encode(), PROM),), 100, 100, 'prometheus')
        self.feed(150, (59, 110), (59, 120), (59, 130), (59, 140), (59, 150))
        self.gate._ingest(((55, 100),), 161, 161, 'prometheus')
        with mock.patch('serve.cpu_thermal.time.time', return_value=161), \
             mock.patch('serve.cpu_thermal.time.monotonic', return_value=161):
            snapshot = self.gate.snapshot()
        self.assertEqual((snapshot['state'], snapshot['source'], snapshot['sample_time']), ('open', 'graphite', 150))
        self.gate._ingest(((76, 150),), 161, 161, 'prometheus')
        self.feed(161, (59, 150))
        self.assertEqual(self.state(161), 'hot')
        self.assertEqual(self.state(211), 'unavailable')

    def test_hot_hysteresis_and_recovery(self):
        self.assertEqual(self.state(100), 'unavailable')
        self.feed(100, (62, 70), (63, 80), (64, 90), (65, 100))
        self.assertEqual(self.state(100), 'open')
        self.feed(110, (74, 110))
        self.assertEqual(self.state(110), 'open')
        self.feed(120, (75, 120), (None, 130))
        self.assertEqual(self.state(120), 'hot')
        self.feed(150, (63, 130), (69, 140), (65, 150))
        self.assertEqual(self.state(160), 'cooling')
        self.feed(180, (63, 160), (62, 170), (64, 180))
        self.assertEqual(self.state(180), 'open')

    def test_stale_repeat_future_and_rollback_clock(self):
        self.feed(100, (60, 70), (60, 80), (60, 90), (60, 100))
        self.feed(150, (60, 100), (25, 151), (None, 150))
        self.assertEqual(self.state(160), 'open')
        self.assertEqual(self.state(155, mono=161), 'unavailable')
        self.feed(161, (60, 100))
        self.assertEqual(self.state(161), 'unavailable')
        self.feed(200, (60, 170), (60, 180), (60, 190), (60, 200))
        self.assertEqual(self.state(200), 'open')

    def test_gap_correction_and_bad_samples(self):
        self.feed(120, (60, 70), (60, 80), (60, 110), (60, 120))
        self.assertEqual(self.state(120), 'cooling')
        self.feed(140, (62, 130), (62, 140))
        self.assertEqual(self.state(140), 'open')
        self.feed(141, (76, 140))
        self.assertEqual(self.state(141), 'hot')
        for invalid in ([{'target':'other','datapoints':[]}], samples((True, 145)),
                        samples((float('nan'), 145)), samples((46, '145')), samples((46, 145), (70, 145))):
            with self.assertRaises(ValueError):
                self.gate.ingest(invalid, 145, 145)
        self.assertEqual(self.state(145), 'hot')


class Admission(unittest.TestCase):
    def setUp(self):
        tok = ByteTokenizer()
        self.engine = MockEngine(tok, 'hello world')
        tpl = ChatTemplate(Path(__file__).with_name('chat_template.jinja'))
        self.svc = Service(self.engine, tok, tpl)
        self.gate = CpuThermalGate('http://127.0.0.1:1', METRIC)
        self.svc.cpu_thermal_gate = self.gate
        self.svc.cpu_thermal_remote = True
        self.http = serve(self.svc, port=0)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def post(self, path, stream=True):
        client = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        self.addCleanup(client.close)
        body = {'messages':[{'role':'user','content':'hello'}], 'stream':stream}
        client.request('POST', path, json.dumps(body), {'Content-Type':'application/json'})
        return client.getresponse()

    def open(self):
        now = int(time.time())
        self.gate.ingest(samples(*[(55, now-i) for i in (30,20,10,0)]), time.time(), time.monotonic())

    def assert_refused(self, state, code):
        for route in ('/completion', '/v1/chat/completions', '/v1/messages?beta=true', '/v1/v1/messages',
                      '/v1/responses', '/v1/images/generations', '/load', '/v1/load'):
            with self.subTest(state=state, route=route):
                r = self.post(route)
                self.assertEqual(r.status, 429)
                self.assertEqual(r.getheader('Retry-After'), '30')
                self.assertEqual(r.getheader('Content-Type'), 'application/json; charset=utf-8')
                error = json.loads(r.read())['error']
                self.assertEqual(error['code'], code)
                self.assertEqual(error['type'], 'rate_limit_error')
        self.assertEqual(self.svc.admission_reserved, 0)

    def test_429_before_sse_headers_and_health_stays_up(self):
        self.assert_refused('unavailable', 'cpu_temperature_unavailable')
        self.assertEqual(self.engine.last_prompt, [])
        client = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        self.addCleanup(client.close)
        client.request('GET', '/health')
        r = client.getresponse()
        self.assertEqual(r.status, 200)
        r.read()
        client.request('GET', '/metrics')
        self.assertEqual(json.loads(client.getresponse().read())['cpu_thermal_gate']['state'], 'unavailable')
        self.open()
        self.assertEqual(self.post('/v1/chat/completions', stream=False).status, 200)

    def test_http_threshold_boundaries(self):
        with mock.patch('serve.cpu_thermal.time') as clock:
            def advance(now, *points):
                clock.time.return_value = clock.monotonic.return_value = now
                if points:
                    self.gate.ingest(samples(*points), now, now)

            advance(100, (65, 70), (65, 80), (65, 90), (74, 100))
            self.assert_refused('initial cooldown', 'cpu_cooling')
            advance(110, (75, 110))
            self.assert_refused('at 75 °C', 'cpu_cooling')
            advance(130, (65, 120), (66, 130))
            self.assert_refused('above restart threshold', 'cpu_cooling')
            advance(169, (65, 140), (65, 150), (65, 160), (65, 169))
            self.assert_refused('at 65 °C for 29 s', 'cpu_cooling')
            advance(170, (65, 170))
            self.assertEqual(self.post('/v1/chat/completions', stream=False).status, 200)
            advance(230)  # 60 s old is still allowed.
            self.assertEqual(self.post('/v1/chat/completions', stream=False).status, 200)
            advance(231)
            self.assert_refused('older than 60 s', 'cpu_temperature_unavailable')

    def test_hot_refuses_new_work_without_cutting_existing_stream(self):
        self.open()
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        generate = self.engine.generate

        def hold(*args, **kwargs):
            reached.set()
            if not release.wait(5):
                raise RuntimeError('test did not release its stream')
            yield from generate(*args, **kwargs)

        self.engine.generate = hold
        r = self.post('/v1/chat/completions')
        self.assertEqual(r.status, 200)
        self.assertTrue(reached.wait(5))
        now = time.time()
        self.gate.ingest(samples((80,int(now))), now,time.monotonic())
        blocked = self.post('/v1/chat/completions', stream=False)
        self.assertEqual(blocked.status, 429)
        self.assertEqual(blocked.getheader('Retry-After'), '30')
        self.assertEqual(json.loads(blocked.read())['error']['code'], 'cpu_cooling')
        release.set()
        self.assertIn(b'data: [DONE]', r.read())


if __name__ == '__main__':
    unittest.main()
