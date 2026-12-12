"""GPU thermal admission over HTTP, using simulated sampler readings."""
import http.client
import json
from pathlib import Path
import unittest
from unittest import mock

from serve.thermal_admission import SampledThermalGate, thermal_settings
from serve.server import ByteTokenizer, ChatTemplate, MockEngine, Service, serve
from serve.telemetry import Telemetry


class ThermalSettings(unittest.TestCase):
    def test_overrides_and_invalid_settings(self):
        values = {"STRATA_GPU_THERMAL_HOT_C": "70", "STRATA_GPU_THERMAL_COOL_C": "60",
                  "STRATA_GPU_THERMAL_COOLDOWN_S": "10", "STRATA_GPU_THERMAL_MAX_AGE_S": "16",
                  "STRATA_GPU_THERMAL_RETRY_AFTER_S": "45"}
        with mock.patch.dict('os.environ', values, clear=True):
            gpu = SampledThermalGate(**thermal_settings("gpu"))
            self.assertEqual((gpu.hot_c, gpu.cool_c, gpu.cool_s, gpu.max_age_s, gpu.retry_after_s), (70, 60, 10, 16, 45))
        for name, value in (('HOT_C', 'warm'), ('COOL_C', '72'), ('COOLDOWN_S', '0'), ('MAX_AGE_S', '-1'), ('RETRY_AFTER_S', '4000')):
            with mock.patch.dict('os.environ', {f'STRATA_GPU_THERMAL_{name}': value}, clear=True), self.assertRaises(ValueError):
                thermal_settings("gpu")

    def test_missing_gpu_does_not_get_hidden_by_cooler_cards(self):
        tel = Telemetry.__new__(Telemetry)
        tel.gpu_expected = 2
        for cards, expected in (([], None), ([{'temp': 40}], None), ([{'temp': 40}, {'temp': None}], None),
                                ([{'temp': 40}, {'temp': 78}], 78)):
            self.assertEqual(tel._gpu_admission_temperature({'gpu_temp': 40, 'gpus': cards}), expected)


class GpuAdmission(unittest.TestCase):
    def test_hot_cooling_freshness_and_metrics_match_http(self):
        tok = ByteTokenizer()
        svc = Service(MockEngine(tok, 'hello world'), tok, ChatTemplate(Path(__file__).with_name('chat_template.jinja')))
        gate = svc.gpu_thermal_gate = SampledThermalGate(hot_c=71, cool_s=10, max_age_s=12, retry_after_s=45)
        cpu = svc.cpu_thermal_gate = SampledThermalGate(hot_c=75, cool_s=10, max_age_s=20, retry_after_s=30)
        # Only the injected observations can reach the policy in this test.
        svc.start_telemetry = lambda: None
        server = serve(svc, port=0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        self.addCleanup(client.close)

        def request(path='/v1/chat/completions', post=True):
            client.request('POST' if post else 'GET', path,
                           json.dumps({'messages': [{'role': 'user', 'content': 'hello'}], 'stream': False}) if post else None,
                           {'Content-Type': 'application/json'})
            r = client.getresponse()
            return r.status, r.getheader('Retry-After'), json.loads(r.read())

        def refused(code, retry_hint="45"):
            for path in ('/completion', '/v1/chat/completions', '/v1/messages', '/v1/v1/messages', '/v1/responses',
                         '/v1/images/generations', '/load', '/v1/load'):
                with self.subTest(path=path, code=code):
                    status, retry, body = request(path)
                    self.assertEqual((status, retry, body['error']['code']), (429, retry_hint, code))
            self.assertEqual(svc.admission_reserved, 0)

        with mock.patch('serve.thermal_admission.time') as clock:
            clock.monotonic.return_value = 100
            refused('cpu_temperature_unavailable', '30')
            cpu.observe(65)
            clock.monotonic.return_value = 110
            cpu.observe(65)
            refused('gpu_temperature_unavailable')
            gate.observe(71)
            refused('gpu_cooling')
            status, _, metrics = request('/metrics', False)
            self.assertEqual(status, 200)
            info = metrics['gpu_thermal_gate']
            self.assertEqual((info['state'], info['temp_c'], info['close_c'], info['retry_after_s']), ('hot', 71, 71, 45))
            gate.observe(65)
            clock.monotonic.return_value = 119
            gate.observe(65)
            refused('gpu_cooling')
            clock.monotonic.return_value = 120
            gate.observe(65)
            cpu.observe(65)
            self.assertEqual(request()[0], 200)
            clock.monotonic.return_value = 132
            self.assertEqual(request()[0], 200)
            clock.monotonic.return_value = 133
            refused('gpu_temperature_unavailable')
            gate.observe(float('nan'))
            self.assertEqual(gate.snapshot()['state'], 'unavailable')
            self.assertEqual(request('/health', False)[0], 200)
