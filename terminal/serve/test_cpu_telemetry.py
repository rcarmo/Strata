"""Local CPU temperature sensors, using isolated sysfs fixtures."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from serve import telemetry


@mock.patch.object(telemetry.sys, "platform", "linux")
class CpuSensors(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sensor = telemetry._CpuTemperature(self.root)

    def write(self, device, **files):
        directory = self.root / "class" / device
        directory.mkdir(parents=True, exist_ok=True)
        for file, value in files.items():
            (directory / file).write_text(value, encoding="ascii")
        return directory

    def test_cpu_package_wins_over_individual_cores_and_unrelated_sensors(self):
        self.write("hwmon/hwmon0", name="amdgpu", temp1_label="Package id 0", temp1_input="92000")
        self.write("thermal/thermal_zone0", type="acpitz", temp="99000")
        intel = self.write("hwmon/hwmon1", name="coretemp", temp1_label="Package id 0", temp1_input="49125",
                           temp2_label="Core 0", temp2_input="67000")
        self.write("hwmon/hwmon2", name="coretemp", temp1_label="Package id 1", temp1_input="46000")
        self.assertEqual(self.sensor.read(), (49.125, "Package id 0"))
        (intel / "temp1_input").write_text("490000")
        self.assertEqual(self.sensor.read(), (46, "Package id 1"))
        (self.root / "class/hwmon/hwmon2/temp1_input").unlink()
        self.assertEqual(self.sensor.read(), (67, "Core 0"))

    def test_amd_die_preferred_and_named_cpu_zone_is_fallback(self):
        self.write("thermal/thermal_zone0", type="cpu-thermal", temp="40250")
        amd = self.write("hwmon/hwmon0", name="k10temp", temp1_input="70000", temp1_label="Tctl",
                         temp2_input="63500", temp2_label="Tdie")
        self.assertEqual(self.sensor.read(), (63.5, "Tdie"))
        (amd / "temp2_input").unlink()
        self.assertEqual(self.sensor.read(), (70, "Tctl"))
        (amd / "temp1_input").write_text("not a reading")
        self.assertEqual(self.sensor.read(), (40.25, "cpu-thermal"))

    def test_unrelated_sensor_is_not_used_and_new_cpu_sensor_is_discovered(self):
        self.write("thermal/thermal_zone0", type="acpitz", temp="49000")
        with mock.patch.object(telemetry.time, "monotonic", side_effect=[100, 120, 131]):
            self.assertEqual(self.sensor.read(), (None, None))
            self.write("thermal/thermal_zone1", type="x86_pkg_temp", temp="53000")
            self.assertEqual(self.sensor.read(), (None, None))
            self.assertEqual(self.sensor.read(), (53, "x86_pkg_temp"))
