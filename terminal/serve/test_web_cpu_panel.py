"""The CPU tile and compact meter prefer the admission sensor and fall back to a fresh local reading."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path


NODE = shutil.which("node")
WEB = Path(__file__).with_name("web")


@unittest.skipUnless(NODE, "node is needed to run the page's own code")
class CpuPanel(unittest.TestCase):
    def test_cpu_temperature_updates_both_meters_with_one_point_per_sample(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        keys = app.split("const METRICS = [", 1)[1].split("];", 1)[0].splitlines()
        self.assertTrue(keys[1].lstrip().startswith('{key: "model"'))
        self.assertTrue(keys[2].lstrip().startswith('{key: "speed"'))
        out = subprocess.run([NODE, "-"], input=r"""
const els = {};
const $ = (id) => (els[id] ||= {textContent: '', hidden: false, style: {}, closest: () => $('temp-card')});
const fmt = (n, d = 0) => n.toFixed(d);
const setMetric = (key, value, unit, sub) => { const tile = $(key); tile.value = value == null ? '–' : `${value} ${unit}`; tile.sub = sub; };
const spark = (id, values) => { $(id.slice(3)).history = values; };
""" + app[app.index("const LOCAL_CPU_MAX_AGE_S"):app.index("function renderMonitor(")] + r"""
const output = [];
const policy = {close_c: 75, reopen_c: 65, cooldown_s: 30, max_age_s: 60, retry_after_s: 30};
function show(gate, offline, run=1, hardware={}, time=150) {
  const metrics = {cpu_thermal_gate:gate, hardware, time, totals:{since:run}};
  $('cpu-temp').value = $('cpu-temp-text').textContent = "–";
  $('cpu-temp-bar').style.width = "0%";
  $('cpu-temp').history = [];
  $('cpu-temp').sub = "";
  recordCpuTemperature(metrics);
  renderTemperatures(metrics, offline);
  output.push([$('cpu-temp').value, $('cpu-temp-text').textContent, $('cpu-temp-bar').style.width,
    $('cpu-temp').sub, $('cpu-temp').history, $('cpu-gate-state').textContent, $('cpu-gate-panel').hidden, $('cpu-gate-policy').textContent]);
}
show(null, false);
const sample = {...policy, state:'open', package_c:52, sample_time:100, age_s:6.2, source:'prometheus'};
show(sample, false, 1, {cpu_temp: 33, cpu_sample_age_s: 2});
show({...sample, age_s:9}, false);
show({...sample, state:'hot', package_c:76, sample_time:110}, false);
show({...sample, package_c:77, state:'hot', sample_time:110}, false);
show({...sample, state:'cooling', package_c:64, sample_time:120, source:'graphite'}, false);
show({...sample, state:'unavailable', package_c:64, sample_time:120, age_s:61, source:'graphite'}, false);
show(sample, true);
show({...sample, package_c:48, sample_time:200}, false, 2);
const missing = {...sample, state:'unavailable', age_s:61};
show(missing, false, 2, {cpu_temp: 0, cpu_temp_sensor:'Tdie', cpu_sample_age_s: 1}, 202);
show(missing, false, 2, {cpu_temp: 45, cpu_temp_sensor:'Tdie', cpu_sample_age_s: 1}, 203);
show(missing, false, 2, {cpu_temp: 45, cpu_temp_sensor:'Tdie', cpu_sample_age_s: 2}, 204);
show(missing, false, 2, {cpu_temp: 45, cpu_sample_age_s: 21}, 224);
show({...missing, source:null}, false, 2, {cpu_temp: 42, cpu_sample_age_s: 1}, 225);
show({...sample, sample_time:225}, false, 2, {cpu_temp: 42, cpu_sample_age_s: 1}, 225);
renderTemperatures({hardware:{gpu_temp:41}, gpu_thermal_gate:{...policy, temp_c:72, state:'hot', close_c:72, age_s:1}}, false);
output.push([$('temp').value, $('temp-text').textContent, $('temp-bar').style.width, $('gpu-gate-state').textContent, $('gpu-gate-policy').textContent]);
renderTemperatures({hardware:{gpu_temp:41}, gpu_thermal_gate:{...policy, temp_c:72, state:'unavailable'}}, false);
output.push([$('temp').value, $('temp-text').textContent, $('temp-bar').style.width, $('gpu-gate-state').textContent]);
console.log(JSON.stringify(output));
""", text=True, capture_output=True, check=True, timeout=10)
        rows = json.loads(out.stdout)
        self.assertEqual(rows[0][:5], ["–", "–", "0%", "", []])
        self.assertTrue(rows[0][6])
        self.assertEqual(rows[1][:7], ["52 °C", "52 °C", "52%", "Remote CPU · Prometheus · 6 s old", [52], "Ready", False])
        self.assertEqual(rows[1][7], "Pauses at ≥75 °C · Resumes after 30 s at ≤65 °C · Stale after 60 s · HTTP 429 · retry after 30 s")
        self.assertEqual(rows[2][4], [52])
        self.assertEqual(rows[3][4:6], [[52, 76], "New requests paused · hot"])
        self.assertEqual(rows[4][4], [52, 77])
        self.assertEqual(rows[5][3:6], ["Remote CPU · Graphite · 6 s old", [52, 77, 64], "New requests paused · cooling"])
        self.assertEqual(rows[6][:6], ["–", "–", "0%", "Remote CPU · stale · Graphite · 61 s old", [], "New requests paused · sensor unavailable"])
        self.assertEqual(rows[7][:6], ["–", "–", "0%", "Metrics unavailable", [], "Metrics unavailable"])
        self.assertEqual(rows[8][4], [48])
        self.assertEqual(rows[9][:6], ["0 °C", "0 °C", "0%", "Local CPU · Tdie · 1 s old", [0], "New requests paused · sensor unavailable"])
        self.assertEqual(rows[10][4], [0, 45])
        self.assertEqual(rows[11][4], [0, 45])
        self.assertEqual(rows[12][0], "–")
        self.assertEqual(rows[13][:5], ["42 °C", "42 °C", "42%", "Local CPU · 1 s old", [42]])
        self.assertEqual(rows[14][4], [52])
        self.assertEqual(rows[15][:4], ["72 °C", "72 °C", "72%", "New requests paused · hot"])
        self.assertIn("Pauses at ≥72 °C", rows[15][4])
        self.assertEqual(rows[16], ["–", "–", "0%", "New requests paused · sensor unavailable"])
