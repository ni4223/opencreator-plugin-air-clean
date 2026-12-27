import importlib.util
import json
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "oc_air_clean", ROOT / "klippy" / "oc_air_clean.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class Fan:
    def __init__(self):
        self.speed = 0.

    def set_speed(self, value, print_time=None):
        self.speed = value

    def get_status(self, eventtime):
        return {"speed": self.speed}


class GCmd:
    error = RuntimeError

    def __init__(self, **params):
        self.params, self.respond_info = params, mock.Mock()

    def get_float(self, name, default=None, **limits):
        value = self.params.get(name, default)
        return None if value is None else float(value)


class AirCleanTest(unittest.TestCase):
    def setUp(self):
        self.make()

    def make(self, saved=None, exhaust_minutes=10.):
        self.now, self.temp, self.target = 0., 60., 0.
        self.inner, self.exhaust = Fan(), Fan()
        self.gcode = mock.Mock()
        self.busy = self.gcode.get_mutex.return_value.test
        self.busy.return_value = False
        heater = mock.Mock()
        heater.get_temp.side_effect = lambda t: (self.temp, self.target)
        self.objects = {
            "gcode": self.gcode,
            "fan_generic chamber_loop_fan": mock.Mock(fan=self.inner),
            "fan_generic chamber_fan": mock.Mock(fan=self.exhaust),
            "heater_generic chamber_heater": heater,
            "save_variables": mock.Mock(allVariables=saved or {})}
        self.handlers = {}
        printer = mock.Mock(config_error=ValueError)
        printer.lookup_object.side_effect = (
            lambda n, d=None: self.objects.get(n, d))
        printer.register_event_handler.side_effect = self.handlers.__setitem__
        printer.is_shutdown.return_value = False
        printer.get_reactor.return_value.monotonic.side_effect = (
            lambda: self.now)
        config = mock.Mock()
        config.get_printer.return_value = printer
        for get in (config.get, config.getfloat, config.getboolean):
            get.side_effect = lambda key, default=None, **limits: (
                exhaust_minutes if key == 'exhaust_minutes'
                and exhaust_minutes is not None else default)
        self.plugin = mod.load_config(config)
        self.handlers["klippy:connect"]()
        self.handlers["klippy:ready"]()

    def event(self, *names):
        for name in names:
            self.handlers["print_stats:" + name]()

    def run_for(self, minutes):
        end = self.now + minutes * 60.
        while self.now < end:
            self.now += 2.
            self.plugin._check(self.now)

    def heated_print(self, end="complete_printing"):
        self.event("start_printing")
        self.target = 60.
        self.run_for(1)
        self.target = 0.
        self.event(end)

    def fans(self):
        return self.inner.speed, self.exhaust.speed

    def test_full_cycle(self):
        self.heated_print()
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))
        self.temp = 40.
        self.run_for(28)
        self.assertEqual(self.fans(), (.1, 0.))
        self.run_for(2)
        self.assertEqual(self.fans(), (0., .2))
        self.run_for(10)
        self.assertEqual(self.fans(), (0., 0.))
        self.assertEqual(self.plugin.phase, mod.IDLE)

    def test_exhaust_is_off_by_default(self):
        self.make(exhaust_minutes=None)
        self.heated_print()
        self.run_for(29)
        self.assertEqual(self.fans(), (.1, 0.))
        while self.now < 45 * 60.:
            self.run_for(.1)
            self.assertEqual(self.exhaust.speed, 0.)
        self.assertEqual(self.fans(), (0., 0.))
        self.assertEqual(self.plugin.phase, mod.IDLE)

    def test_hot_chamber_holds_the_exhaust_back(self):
        self.heated_print()
        self.run_for(90)
        self.assertEqual(self.fans(), (.1, 0.))
        self.temp = 44.
        self.run_for(1)
        self.assertEqual(self.fans(), (0., .2))

    def test_failed_sensor_holds_the_exhaust_back(self):
        self.heated_print()
        for self.temp in (0., -80.):
            self.run_for(40)
            self.assertEqual(self.fans(), (.1, 0.))

    def test_aux_cooling_print_does_nothing(self):
        # PLA and PETG: M106 P2 runs the inner fan, with no chamber heat
        self.event("start_printing")
        self.inner.speed = .4
        self.run_for(1)
        self.inner.speed = 0.
        self.event("complete_printing")
        self.run_for(60)
        self.assertEqual(self.fans(), (0., 0.))

    def test_keeps_a_higher_speed_of_a_heated_print(self):
        self.event("start_printing")
        self.target, self.inner.speed = 60., .4
        self.run_for(1)
        self.target = self.inner.speed = 0.
        self.event("complete_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (.4, 0.))

    def test_raises_a_lower_speed_of_a_heated_print(self):
        self.event("start_printing")
        self.target, self.inner.speed = 60., .05
        self.run_for(1)
        self.target = self.inner.speed = 0.
        self.event("complete_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))

    def test_print_speed_does_not_carry_over(self):
        self.event("start_printing")
        self.inner.speed = .8
        self.run_for(1)
        self.inner.speed = 0.
        self.event("complete_printing")
        self.heated_print()
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))

    def test_plain_print_does_nothing(self):
        self.event("start_printing")
        self.run_for(1)
        self.event("complete_printing")
        self.run_for(60)
        self.assertEqual(self.fans(), (0., 0.))

    def test_use_does_not_carry_over_to_the_next_print(self):
        self.heated_print()
        self.event("start_printing", "complete_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (0., 0.))

    def test_waits_for_the_cancel_macro(self):
        self.busy.return_value = True
        self.heated_print("cancelled_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (0., 0.))
        self.busy.return_value = False
        self.event("error_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))

    def test_waits_for_the_heater_to_go_off(self):
        self.heated_print()
        self.target = 60.
        self.run_for(1)
        self.assertEqual(self.fans(), (0., 0.))
        self.target = 0.
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))

    def test_pause_and_resume_keep_the_print(self):
        self.event("start_printing")
        self.target = 60.
        self.run_for(1)
        self.event("start_printing")
        self.target = 0.
        self.event("complete_printing")
        self.run_for(1)
        self.assertEqual(self.fans(), (.1, 0.))

    def test_new_print_stops_either_step_at_once(self):
        for minutes in (1, 32):
            self.make()
            self.heated_print()
            self.temp = 40.
            self.run_for(minutes)
            self.assertNotEqual(self.fans(), (0., 0.))
            self.event("start_printing")
            self.assertEqual(self.fans(), (0., 0.))

    def test_chamber_heat_stops_the_exhaust(self):
        self.heated_print()
        self.temp = 40.
        self.run_for(32)
        self.target = 60.
        self.run_for(.1)
        self.assertEqual(self.fans(), (0., 0.))

    def test_switch(self):
        self.heated_print()
        self.run_for(1)
        self.plugin.cmd_switch(GCmd(VALUE=0))
        self.assertEqual(self.fans(), (0., 0.))
        self.gcode.run_script_from_command.assert_called_once_with(
            "SAVE_VARIABLE VARIABLE=oc_auto_air_clean VALUE=0")
        self.heated_print()
        self.run_for(1)
        self.assertEqual(self.fans(), (0., 0.))
        self.make(saved={"oc_auto_air_clean": 0})
        self.assertFalse(self.plugin.enabled)

    def test_set_saves_and_applies_to_the_next_clean(self):
        self.plugin.cmd_set(GCmd(SPEED=.7))
        self.gcode.run_script_from_command.assert_called_once_with(
            "SAVE_VARIABLE VARIABLE=oc_air_clean_speed VALUE=0.7")
        self.assertEqual(self.plugin.exhaust_minutes, 10.)
        self.plugin.cmd_set(GCmd(EXHAUST=0))
        self.gcode.run_script_from_command.assert_called_with(
            "SAVE_VARIABLE VARIABLE=oc_air_clean_exhaust VALUE=0.0")
        self.heated_print()
        self.run_for(1)
        self.assertEqual(self.fans(), (.7, 0.))
        self.temp = 40.
        self.run_for(30)
        self.assertEqual(self.plugin.phase, mod.IDLE)

    def test_new_minutes_apply_to_a_running_clean(self):
        self.make(exhaust_minutes=None)
        self.heated_print()
        self.temp = 40.
        self.run_for(10)
        self.plugin.cmd_set(GCmd(CLEAN=15, EXHAUST=3))
        self.gcode.run_script_from_command.assert_any_call(
            "SAVE_VARIABLE VARIABLE=oc_air_clean_minutes VALUE=15.0")
        self.run_for(4)
        self.assertEqual(self.fans(), (.1, 0.))
        self.run_for(2)
        self.assertEqual(self.fans(), (0., .2))
        self.run_for(3)
        self.assertEqual(self.fans(), (0., 0.))

    def test_saved_values_win_over_the_config(self):
        self.make(saved={"oc_air_clean_speed": .7, "oc_air_clean_exhaust": 5.,
                         "oc_air_clean_minutes": 15.})
        self.assertEqual(self.plugin.clean_minutes, 15.)
        self.assertEqual(self.plugin.inner_speed, .7)
        self.assertEqual(self.plugin.exhaust_minutes, 5.)

    def test_set_without_values_saves_nothing(self):
        self.plugin.cmd_set(GCmd())
        self.gcode.run_script_from_command.assert_not_called()

    def test_manual_start_and_stop(self):
        self.temp = 25.
        self.plugin.cmd_start(GCmd(CLEAN=1, EXHAUST=1))
        self.assertEqual(self.fans(), (.1, 0.))
        self.run_for(1.1)
        self.assertEqual(self.fans(), (0., .2))
        self.plugin.cmd_stop(GCmd())
        self.assertEqual(self.fans(), (0., 0.))

    def test_manual_start_refused(self):
        self.target = 60.
        self.assertRaises(RuntimeError, self.plugin.cmd_start, GCmd())
        self.target = 0.
        self.event("start_printing")
        self.assertRaises(RuntimeError, self.plugin.cmd_start, GCmd())

    def test_missing_fan_is_a_config_error(self):
        del self.objects["fan_generic chamber_fan"]
        self.assertRaises(ValueError, self.handlers["klippy:connect"])

    def test_manifest(self):
        m = json.loads((ROOT / "opencreator-plugin.json").read_text())
        for rel in m["klippy_extras"] + [m["klipper_config"]]:
            self.assertTrue((ROOT / rel).is_file(), rel)


if __name__ == "__main__":
    unittest.main()
