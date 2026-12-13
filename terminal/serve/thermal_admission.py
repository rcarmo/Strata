"""Temperature admission using fresh readings from the local hardware sampler."""

import os
import threading
import time


def thermal_settings(device):
    """Read and validate the service's opt-in thermal settings at startup."""
    prefix = f"STRATA_{device.upper()}_THERMAL_"
    fields = {"hot_c": "HOT_C", "cool_c": "COOL_C", "cool_s": "COOLDOWN_S",
              "max_age_s": "MAX_AGE_S", "retry_after_s": "RETRY_AFTER_S"}
    defaults = {key: getattr(SampledThermalGate, key) for key in fields}
    if device == "cpu":
        defaults.update(hot_c=75, max_age_s=60)
    settings = {}
    for key, suffix in fields.items():
        name = prefix + suffix
        raw = os.environ.get(name)
        try:
            settings[key] = defaults[key] if raw is None else int(raw)
        except ValueError:
            raise ValueError(f"{name} must be a whole number") from None
    if os.environ.get(prefix + "COOL_C") is None:
        settings["cool_c"] = max(0, settings["hot_c"] - 7)
    if not 0 <= settings["cool_c"] < settings["hot_c"] <= 125:
        raise ValueError(f"{prefix}COOL_C must be at least 0 and below HOT_C (maximum 125)")
    if not 1 <= settings["cool_s"] <= 3600 or not 1 <= settings["max_age_s"] <= 3600:
        raise ValueError(f"{prefix}COOLDOWN_S and MAX_AGE_S must be between 1 and 3600")
    if not 1 <= settings["retry_after_s"] <= 3600:
        raise ValueError(f"{prefix}RETRY_AFTER_S must be between 1 and 3600")
    return settings


class SampledThermalGate:
    hot_c = 72
    cool_c = 65
    cool_s = 30
    max_age_s = 15  # the hardware sampler backs off to 10 seconds when idle
    retry_after_s = 30

    def __init__(self, *, hot_c=72, cool_c=65, cool_s=30, max_age_s=15, retry_after_s=30):
        self.hot_c, self.cool_c, self.cool_s = hot_c, cool_c, cool_s
        self.max_age_s, self.retry_after_s = max_age_s, retry_after_s
        self.lock = threading.Lock()
        self.sample = None
        self.cool_since = None
        self.open = False

    def _expire(self, now):
        if self.sample is None or now - self.sample[0] > self.max_age_s:
            self.open, self.cool_since = False, None
            return True
        return False

    def observe(self, temp):
        """Use a fresh temperature, or None when the required sensor is unavailable."""
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            if type(temp) not in (int, float) or not 0 <= temp <= 150:
                self.sample = None
                self.open, self.cool_since = False, None
                return
            self.sample = (now, temp)
            if temp >= self.hot_c:
                self.open, self.cool_since = False, None
            elif not self.open:
                if temp > self.cool_c:
                    self.cool_since = None
                elif self.cool_since is None:
                    self.cool_since = now
                elif now - self.cool_since >= self.cool_s:
                    self.open = True

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            stale = self._expire(now)
            stamp, temp = self.sample or (None, None)
            state = ('unavailable' if stale else 'open' if self.open else
                     'hot' if temp >= self.hot_c else 'cooling')
            return {'state': state, 'temp_c': temp, 'age_s': None if stamp is None else round(now - stamp, 1),
                    'close_c': self.hot_c, 'reopen_c': self.cool_c, 'cooldown_s': self.cool_s,
                    'max_age_s': self.max_age_s, 'retry_after_s': self.retry_after_s}
