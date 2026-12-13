"""Admission policy for a timestamped remote CPU temperature."""

import http.client
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_SERIES = re.compile(r'[a-zA-Z_:][a-zA-Z0-9_:]*(?:\{[^{}\r\n]+\})?')


def prometheus_package_sample(body: bytes, series: str):
    """Find one exact series, with a temperature in °C and an epoch timestamp in milliseconds."""
    row = re.compile(re.escape(series) + r"[ \t]+(\S+)[ \t]+([0-9]{1,15})")
    matches = [m for line in body.decode('utf-8').splitlines() if (m := row.fullmatch(line.strip()))]
    if len(matches) != 1:
        raise ValueError('expected one timestamped CPU temperature series')
    temp, stamp = float(matches[0][1]), int(matches[0][2]) / 1000
    if not 0 <= temp <= 125 or not math.isfinite(temp):
        raise ValueError('invalid CPU temperature')
    return temp, stamp


class CpuThermalGate:
    hot_c = 75
    cool_c = 65
    cool_s = 30
    max_age_s = 60
    max_gap_s = 20  # allow one missed 10-second bucket during cooldown
    poll_s = 5
    retry_after_s = 30

    def __init__(self, base: str | None, metric: str | None, *, prometheus_url: str | None = None, prometheus_series: str | None = None,
                 hot_c=75, cool_c=65, cool_s=30, max_age_s=60, retry_after_s=30):
        self.hot_c, self.cool_c, self.cool_s = hot_c, cool_c, cool_s
        self.max_age_s, self.retry_after_s = max_age_s, retry_after_s
        if bool(base) != bool(metric) or not (base or prometheus_url):
            raise ValueError('provide a Graphite URL and metric, a Prometheus URL and exact series, or both')
        self.metric = metric
        self.prometheus_url = prometheus_url
        if bool(prometheus_url) != bool(prometheus_series) or (prometheus_series and not _SERIES.fullmatch(prometheus_series)):
            raise ValueError('provide both a Prometheus URL and a valid exact series')
        for url in (base, prometheus_url):
            if url:
                parts = urllib.parse.urlsplit(url)
                if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.fragment:
                    raise ValueError('temperature feed must be an HTTP(S) URL without user info or fragment')
        self.prometheus_series = prometheus_series
        self.url = (base.rstrip('/') + '/render?' + urllib.parse.urlencode({
            'target': metric, 'from': '-2min', 'format': 'json',
        })) if base else None
        # Only connect to the configured endpoint. No inherited proxy or redirect.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._poll, name='strata-cpu-thermal', daemon=True)
        self.sample = None
        self.sample_deadline = 0.0
        self.cool_since = None
        self.open = False

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)

    def _expire(self, now, monotonic):
        if self.sample is None or not 0 <= now - self.sample[0] <= self.max_age_s or monotonic > self.sample_deadline:
            self.open, self.cool_since = False, None
            return True
        return False

    def _graphite_samples(self, payload):
        if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
            raise ValueError('expected one Graphite series')
        series = payload[0]
        if series.get('target') != self.metric or not isinstance(series.get('datapoints'), list):
            raise ValueError('wrong Graphite series')
        readings = []
        for point in series['datapoints']:
            if not isinstance(point, list) or len(point) != 2 or type(point[1]) is not int:
                raise ValueError('invalid Graphite sample')
            temp, stamp = point
            if temp is None:
                continue
            if type(temp) not in (int, float) or not 0 <= temp <= 125 or not math.isfinite(temp):
                raise ValueError('invalid CPU temperature')
            readings.append((temp, stamp))
        return readings

    def ingest(self, payload, now, monotonic):
        self._ingest(self._graphite_samples(payload), now, monotonic, 'graphite')

    def _ingest(self, samples, now, monotonic, source):
        readings = {}
        for temp, stamp in samples:
            if 0 <= now - stamp <= self.max_age_s:
                if stamp in readings and readings[stamp] != temp:
                    raise ValueError('conflicting CPU samples')
                readings[stamp] = temp
        with self.lock:
            self._expire(now, monotonic)
            for stamp, temp in sorted(readings.items()):
                if self.sample and stamp <= self.sample[0]:
                    # A correction to the newest bucket can close the gate, but never refreshes its age.
                    if stamp == self.sample[0]:
                        if temp > self.sample[1] or (temp == self.sample[1] and source == 'prometheus'):
                            self.sample, self.source = (stamp, temp), source
                        if temp >= self.hot_c:
                            self.open, self.cool_since = False, None
                        elif not self.open and temp > self.cool_c:
                            self.cool_since = None
                    continue
                if self.sample and stamp - self.sample[0] > self.max_gap_s:
                    self.open, self.cool_since = False, None
                self.sample = (stamp, temp)
                self.source = source
                self.sample_deadline = monotonic + self.max_age_s - (now - stamp)
                if temp >= self.hot_c:
                    self.open, self.cool_since = False, None
                elif not self.open:
                    if temp > self.cool_c:
                        self.cool_since = None
                    elif self.cool_since is None:
                        self.cool_since = stamp
                    elif stamp - self.cool_since >= self.cool_s:
                        self.open = True

    def snapshot(self):
        with self.lock:
            now = time.time()
            stale = self._expire(now, time.monotonic())
            stamp, temp = self.sample or (None, None)
            state = ('unavailable' if stale else 'open' if self.open else
                     'hot' if temp >= self.hot_c else 'cooling')
            return {'state': state, 'package_c': temp, 'sample_time': stamp,
                    'source': None if stamp is None else self.source,
                    'direct_enabled': self.prometheus_url is not None,
                    'age_s': None if stamp is None else round(now - stamp, 1),
                    'close_c': self.hot_c, 'reopen_c': self.cool_c, 'cooldown_s': self.cool_s,
                    'max_age_s': self.max_age_s, 'retry_after_s': self.retry_after_s}

    def _read(self, url):
        with self.opener.open(url, timeout=2) as r:
            data = r.read(16385)
        if len(data) > 16384:
            raise ValueError('oversized sensor response')
        return data

    def _poll(self):
        errors = (OSError, ValueError, http.client.HTTPException, RecursionError)
        while not self.stop.is_set():
            direct = None
            if self.prometheus_url:
                try:
                    direct = prometheus_package_sample(self._read(self.prometheus_url), self.prometheus_series)
                    # Reject a hot direct reading immediately, without waiting for Graphite.
                    if direct[0] >= self.hot_c:
                        self._ingest((direct,), time.time(), time.monotonic(), 'prometheus')
                except errors:
                    pass
            if self.url and not self.stop.is_set():
                try:
                    self.ingest(json.loads(self._read(self.url)), time.time(), time.monotonic())
                except errors:
                    pass
            if direct is not None:
                self._ingest((direct,), time.time(), time.monotonic(), 'prometheus')
            self.stop.wait(self.poll_s)
