"""Device plugins: settings a profile declares, the commands they become, and rooms from named transmitters."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import loader  # noqa: F401
from radioha import device_plugins, places
from radioha.lorawan_join import JoinManager
from radioha.lorawan_profiles import PROFILES
from radioha.lorawan_sensecap import decode_t1000, t1000_commands

EUI = "2CF7F1C070300001"
GARAGE, KITCHEN, STRANGER = "AA:AA:AA:AA:AA:01", "AA:AA:AA:AA:AA:02", "AA:AA:AA:AA:AA:03"
NAMED = {GARAGE: {"name": "Garage"}, KITCHEN: {"name": "Kitchen"}}


def heard(**levels):
    return [{"mac": mac, "rssi": rssi, "kind": "bluetooth"} for mac, rssi in levels.items()]


class T1000PluginTest(unittest.TestCase):
    def test_commands_match_seeeds_examples(self):
        self.assertEqual(t1000_commands({"periodic_minutes": 30}, {})[0][:2], (5, bytes.fromhex("810000001E0000")))
        self.assertEqual(t1000_commands({"work_mode": "standby"}, {}), [(5, bytes.fromhex("8300"), ("work_mode",))])
        self.assertEqual(t1000_commands({"positioning": 0}, {}), [(5, bytes.fromhex("8600"), ("positioning",))])
        self.assertEqual(t1000_commands({"sos_mode": 1}, {}), [(5, bytes.fromhex("8001"), ("sos_mode",))])

    def test_the_work_mode_changes_last_so_intervals_are_in_place_first(self):
        commands = t1000_commands({"work_mode": "event", "event_minutes": 10, "heartbeat_minutes": 60}, {})
        self.assertEqual([names for _, _, names in commands], [("heartbeat_minutes", "event_minutes"), ("work_mode",)])
        self.assertEqual(commands[0][1], bytes.fromhex("81003C0000000A"))

    def test_a_bluetooth_scan_lists_each_beacon_strongest_first(self):
        head = "000000" + "00" + "65000000"
        scan = "aaaaaaaaaa01" + "bc" + "aaaaaaaaaa02" + "c9" + "ffffffffffff" + "ff"
        readings = decode_t1000(5, bytes.fromhex("0b" + head + scan + "50"))
        self.assertEqual(readings["_scan"], [{"mac": KITCHEN, "rssi": -55, "kind": "bluetooth"},
                                             {"mac": GARAGE, "rssi": -68, "kind": "bluetooth"}])
        self.assertEqual(readings["bluetooth_seen"], 2)

    def test_the_status_report_is_the_settings_read_back(self):
        told = decode_t1000(5, bytes.fromhex("025601050105010002d0003c003c0000"))["_settings"]     # Seeed's example
        self.assertEqual(told, {"work_mode": "periodic", "sos_mode": 0, "positioning": 0, "heartbeat_minutes": 720,
                                "periodic_minutes": 60, "event_minutes": 60})


class PlacesTest(unittest.TestCase):
    def test_the_first_report_sets_the_room(self):
        room = {}
        self.assertEqual(places.update(room, heard(**{GARAGE: -60, STRANGER: -40}), NAMED, 1.0), "Moved to Garage")
        self.assertEqual((room["name"], room["since"], room["seen_at"]), ("Garage", 1.0, 1.0))

    def test_a_clearly_stronger_room_wins_at_once(self):
        room = {"name": "Garage"}
        places.update(room, heard(**{GARAGE: -70, KITCHEN: -64}), NAMED, 2.0)
        self.assertEqual(room["name"], "Kitchen")
        self.assertEqual(room["history"][-1]["why"], "Kitchen stronger by 6 dB")

    def test_a_slightly_stronger_room_must_win_twice(self):
        room = {"name": "Garage"}
        self.assertIsNone(places.update(room, heard(**{GARAGE: -70, KITCHEN: -67}), NAMED, 2.0))
        self.assertEqual(room["name"], "Garage")
        self.assertIsNone(places.update(room, heard(**{GARAGE: -60, KITCHEN: -67}), NAMED, 3.0))   # the garage won again
        self.assertNotIn("pending", room)
        places.update(room, heard(**{GARAGE: -70, KITCHEN: -67}), NAMED, 4.0)
        self.assertEqual(places.update(room, heard(**{GARAGE: -70, KITCHEN: -67}), NAMED, 5.0), "Moved from Garage to Kitchen")

    def test_away_needs_two_reports_and_coming_back_needs_one(self):
        room = {"name": "Garage"}
        self.assertIsNone(places.update(room, heard(**{STRANGER: -50}), NAMED, 2.0))
        self.assertEqual(places.update(room, [], NAMED, 3.0), "Moved from Garage to Away")
        self.assertEqual(places.update(room, heard(**{KITCHEN: -88}), NAMED, 4.0), "Moved from Away to Kitchen")

    def test_a_correction_tames_a_loud_transmitter(self):
        room = {}
        named = {GARAGE: {"name": "Garage", "offset": -15}, KITCHEN: {"name": "Kitchen"}}
        places.update(room, heard(**{GARAGE: -50, KITCHEN: -60}), named, 1.0)
        self.assertEqual(room["name"], "Kitchen")

    def test_naming_a_place_judges_the_last_report_again_without_a_second_one(self):
        room = {"name": "Garage", "since": 1.0}
        self.assertIsNone(places.update(room, heard(**{GARAGE: -60}), NAMED, 9.0, settle=False))
        self.assertEqual(len(room.get("history", [])), 0)
        places.update(room, heard(**{GARAGE: -60, KITCHEN: -58}), NAMED, 9.0, settle=False)
        self.assertEqual(room["name"], "Kitchen")

    def test_addresses_are_stored_in_one_form(self):
        self.assertEqual(places.address("aa-aa-aa-aa-aa-01"), GARAGE)
        with self.assertRaises(ValueError):
            places.address("AA:AA")


class SettingsFlowTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved = {"devices": {EUI: {"profile": "sensecap-t1000-b", "active": {"address": 1, "fcnt": 5},
                                        "plugin": {"reported": {"work_mode": "periodic", "periodic_minutes": 5,
                                                                "heartbeat_minutes": 720, "positioning": 1, "sos_mode": 0}}}}}

        async def save(value):
            self.saved = deepcopy(value)

        async def send(*_):
            return "NONE"

        self.manager = JoinManager({}, deepcopy(self.saved), save, send, lambda: None)
        self.profile = PROFILES["sensecap-t1000-b"]

    async def asyncTearDown(self):
        await self.manager.async_stop()

    def device(self):
        return self.saved["devices"][EUI]

    def commands(self):
        device = self.device()
        return [command for command in [device.get("formatter_request"), *device.get("downlinks", [])] if command]

    async def test_a_change_becomes_commands_and_then_a_request_to_report(self):
        await self.manager.async_set_plugin_settings(EUI, {"work_mode": "standby", "periodic_minutes": 5})
        self.assertEqual(self.device()["plugin"]["wanted"], {"work_mode": "standby"})     # the interval was already 5
        self.assertEqual([(c["payload"], c["confirm"]) for c in self.commands()], [("8300", True), ("88", True)])
        view = self.manager.app_view(EUI)["plugin"]
        self.assertEqual(view["wanted"]["work_mode"], {"value": "standby", "state": "queued", "tries": 1})
        self.assertIn("Asked for Report: On a timer → Only when the button is pressed", view["history"][0]["text"])

    async def test_saving_again_replaces_what_has_not_been_sent(self):
        await self.manager.async_set_plugin_settings(EUI, {"positioning": 4})
        await self.manager.async_set_plugin_settings(EUI, {"positioning": 5, "sos_mode": 1})
        self.assertEqual([c["payload"] for c in self.commands()], ["8605", "8001", "88"])

    async def test_setting_a_value_back_withdraws_the_change(self):
        await self.manager.async_set_plugin_settings(EUI, {"positioning": 4})
        await self.manager.async_set_plugin_settings(EUI, {"positioning": 1})
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.device()["plugin"]["wanted"], {})

    async def test_the_devices_own_report_confirms_a_change(self):
        await self.manager.async_set_plugin_settings(EUI, {"positioning": 4})
        device = deepcopy(self.device())
        self.manager._settings_told(device, self.profile, {"positioning": 1}, 10.0)      # it has not changed yet
        self.assertEqual(device["plugin"]["wanted"], {"positioning": 4})
        self.manager._settings_told(device, self.profile, {"positioning": 4}, 20.0)
        self.assertEqual(device["plugin"]["wanted"], {})
        self.assertEqual(device["plugin"]["history"][-1]["text"], "Confirmed by the device. Find position using: Bluetooth beacons only")

    async def test_a_change_made_on_the_device_is_noted(self):
        device = deepcopy(self.device())
        self.manager._settings_told(device, self.profile, {"work_mode": "event"}, 10.0)
        self.assertTrue(device["plugin"]["history"][-1]["warn"])
        self.assertIn("Changed on the device itself. Report: On a timer → When something happens", device["plugin"]["history"][-1]["text"])

    async def test_values_outside_the_declared_limits_are_refused(self):
        for values in ({"periodic_minutes": 0}, {"work_mode": "sometimes"}, {"volume": 3}, {}):
            with self.assertRaises(ValueError):
                await self.manager.async_set_plugin_settings(EUI, values)

    async def test_a_button_queues_its_command_once(self):
        await self.manager.async_run_action(EUI, "locate")
        self.assertEqual([c["payload"] for c in self.commands()], ["85"])
        with self.assertRaises(ValueError):
            await self.manager.async_run_action(EUI, "locate")
        self.assertTrue(next(a for a in self.manager.app_view(EUI)["plugin"]["actions"] if a["name"] == "locate")["pending"])

    async def test_naming_a_transmitter_gives_the_tracker_a_room(self):
        self.manager._data["devices"][EUI]["scan"] = {"at": 5.0, "seen": heard(**{GARAGE: -60, STRANGER: -50})}
        self.assertEqual(await self.manager.async_set_place(GARAGE.lower(), " Garage "), [EUI])
        self.assertEqual(self.device()["room"]["name"], "Garage")
        self.assertEqual(self.manager._readings(self.device())["room"], "Garage")
        view = self.manager.app_view(EUI)["location"]
        self.assertEqual([entry["name"] for entry in view["scan"]["seen"]], ["Garage", None])
        await self.manager.async_set_place(GARAGE, "")
        self.assertNotIn("room", self.device())


class LoaderTest(unittest.TestCase):
    def test_a_broken_plugin_is_skipped_and_a_good_one_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "good.py").write_text(
                "from radioha.lorawan_profiles import DeviceProfile\n"
                "PROFILES = {'acme-one': DeviceProfile('Acme', 'One', 'A1', lambda port, payload: {'battery_pct': payload[0]})}\n")
            Path(folder, "broken.py").write_text("PROFILES = {'x': 1}\n")
            Path(folder, "crash.py").write_text("raise RuntimeError('boom')\n")
            profiles, problems = device_plugins.load(Path(folder))
        self.assertEqual(list(profiles), ["acme-one"])
        self.assertEqual(profiles["acme-one"].decode(1, b"\x32"), {"battery_pct": 50})
        self.assertEqual(sorted(line.split(":")[0] for line in problems), ["broken.py", "crash.py"])


if __name__ == "__main__":
    unittest.main()
