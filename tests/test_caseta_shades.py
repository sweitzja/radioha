"""Caseta shades: bridge commands name the shade, the shade's short reply confirms the position.

Packets are from the SDR capture of 2026-12-05 (three office tilt blinds moved one at a time).
"""
import asyncio
import unittest

import loader  # noqa: F401 - bootstrap the RadioHA modules without Home Assistant
from radioha.caseta_groups import device_rooms, read_pico_groups
from radioha.decoder import decode
from radioha.tracker import Tracker

WEST, NORTH_LEFT, NORTH_RIGHT = "030ae63b", "030ae63a", "030ae63c"
DIMMER = "0230f595"
PICO = "lutron:02dd75de"


def command(target: str, level: str, typ: str = "81", slot: str = "01", flags: str = "a9") -> str:
    return f"{typ} {slot} {flags} 7f a9 00 21 0e 00 {' '.join(target[i:i + 2] for i in range(0, 8, 2))} " \
           f"fe 40 02 {level} 00 00 00 00"


class CasetaShadeTest(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker()
        self.tracker.is_shade = lambda target: target in (WEST, NORTH_LEFT, NORTH_RIGHT)
        self.new = []
        self.tracker.on_new_device = lambda dev: self.new.append((dev["key"], sorted(dev["state"])))

    def feed(self, t: float, hex_data: str, rssi: int = -60):
        return self.tracker.handle(t, "gw", hex_data, rssi)

    def test_decoder_gives_the_expected_reply_level(self):
        for level, reply in (("7f 80", 0x7F), ("66 00", 0x66), ("98 ff", 0x98), ("3d d2", 0x3E), ("00 00", 0)):
            self.assertEqual(decode(bytes.fromhex(command(WEST, level)))["reply_level"], reply)

    def test_command_creates_shade_and_reply_confirms_it(self):
        self.feed(100.00, command(WEST, "7f 80"))
        self.feed(100.01, command(WEST, "7f 80", slot="02", flags="ab"))      # relayed copy: same event
        dev = self.tracker.devices["lutron:" + WEST]
        self.assertEqual(dev["kind"], "shade")
        self.assertEqual(dev["state"]["position_pct"], 50.0)
        self.assertFalse(dev["state"]["confirmed"])
        self.assertEqual(dev["events"], 1)
        self.assertEqual(dev["signal"], {})            # the bridge's signal is not the shade's
        self.assertEqual(self.new, [("lutron:" + WEST, []), ("lutron:" + WEST, ["at", "confirmed", "position_pct"])])

        rec = self.feed(100.71, "07 39 7f", rssi=-88)
        self.assertEqual(rec["device"], "lutron:" + WEST)
        self.assertTrue(dev["state"]["confirmed"])
        self.assertEqual(dev["signal"]["gw"]["rssi"], -88)

    def test_three_shades_stay_separate(self):
        self.feed(100.0, command(WEST, "7f 80"))
        self.feed(129.0, command(NORTH_LEFT, "66 00", typ="83"))
        self.feed(129.7, "06 3a 66")
        self.feed(148.0, command(NORTH_RIGHT, "98 ff", typ="82"))
        self.feed(148.7, "07 3a 98")
        self.feed(158.0, command(NORTH_RIGHT, "00 00", typ="83"))
        self.feed(158.7, "07 3a 00")
        state = {key[-8:]: dev["state"] for key, dev in self.tracker.devices.items()}
        self.assertEqual({k: (s["position_pct"], s["confirmed"]) for k, s in state.items()},
                         {WEST: (50.0, False), NORTH_LEFT: (40.0, True), NORTH_RIGHT: (0.0, True)})

    def test_unrelated_or_late_replies_are_ignored(self):
        self.feed(100.0, command(WEST, "7f 80"))
        self.assertIsNone(self.feed(100.7, "0b 01 3e")["device"])         # another device's level
        self.assertIsNone(self.feed(110.0, "07 39 7f")["device"])         # right level, far too late
        self.assertFalse(self.tracker.devices["lutron:" + WEST]["state"]["confirmed"])

    def test_dimmer_command_does_not_create_a_device(self):
        self.assertIsNone(self.feed(100.0, command(DIMMER, "40 65"))["device"])
        self.assertEqual(self.tracker.devices, {})

    def test_command_to_a_known_dimmer_tracks_it_by_its_radio_id(self):
        self.tracker.light_key = lambda target: "lutron:" + target if target == DIMMER else None
        self.feed(100.00, command(DIMMER, "5e 00"))
        self.feed(100.01, command(DIMMER, "5e 00", slot="02", flags="ab"))    # relayed copy: same event
        dev = self.tracker.devices["lutron:" + DIMMER]
        self.assertEqual(dev["kind"], "light")
        self.assertEqual(dev["state"], {"level_pct": 37, "at": 100.0, "confirmed": False, "dimmable": True})
        self.assertEqual((dev["events"], dev["signal"]), (1, {}))             # the bridge's signal is not the dimmer's

        rec = self.feed(100.6, "05 12 5e", rssi=-71)
        self.assertEqual(rec["device"], "lutron:" + DIMMER)
        self.assertTrue(dev["state"]["confirmed"])
        self.assertEqual(dev["signal"]["gw"]["rssi"], -71)

        self.feed(200.0, command(DIMMER, "00 00"))
        self.assertEqual((dev["state"]["level_pct"], dev["state"]["confirmed"]), (0, False))
        self.assertIsNone(self.feed(100.0, command(WEST[:-1] + "0", "5e 00"))["device"])   # not a known device

    def test_command_to_a_dimmer_known_by_network_address_updates_that_device(self):
        known = "lutron_net:7fa9:0b"
        self.tracker.light_key = lambda target: known
        self.feed(90.0, "81 00 80 7f a9 0b 00 04 00 1b 01 fe 00 00 00 00 00 00 00 00 00 00")   # its own report: 100%
        self.feed(100.0, command(DIMMER, "5e 00"))
        self.feed(100.6, "05 12 5e")
        dev = self.tracker.devices[known]
        self.assertEqual(list(self.tracker.devices), [known])
        self.assertEqual((dev["state"]["level_pct"], dev["state"]["confirmed"]), (37, True))
        self.feed(110.0, "81 00 80 7f a9 0b 00 04 00 1b 01 00 00 00 00 00 00 00 00 00 00 00")  # switched off at the wall
        self.assertEqual(dev["state"]["level_pct"], 0)
        self.assertNotIn("confirmed", dev["state"])

    def test_room_ids_come_from_bridge_assignments_for_shades_remotes_and_dimmers(self):
        rooms = [{"href": "/area/1", "Name": "root", "IsLeaf": False},
                 {"href": "/area/21", "Name": "Guest Bedroom"}]
        devices = [{"SerialNumber": serial, "DeviceType": kind, "AssociatedArea": {"href": "/area/21"}}
                   for serial, kind in ((51045941, "SerenaTiltOnlyWoodBlind"), (48068045, "Pico3ButtonRaiseLower"),
                                        (36882500, "WallDimmer"), (13546135, "RPSOccupancySensor"))]
        devices.extend([
            {"SerialNumber": 123, "FullyQualifiedName": ["Guest Bedroom", "Unassigned"]},
            {"SerialNumber": 124, "AssociatedArea": {"href": "/area/1"}},
        ])
        self.assertEqual(device_rooms(devices, rooms), {
            f"lutron:{d['SerialNumber']:08x}": {"id": 21, "name": "Guest Bedroom"} for d in devices[:4]
        })

    def test_groups_use_bridge_assignments_and_direct_pico_activity(self):
        def reference(path):
            return {"href": path}

        zones = ["/zone/49", "/zone/50"]
        responses = {
            "/device": {"Devices": [
                {"SerialNumber": int(WEST, 16), "LocalZones": [reference(zones[0])]},
                {"SerialNumber": int(NORTH_LEFT, 16), "LocalZones": [reference(zones[1])]},
                {"SerialNumber": int(PICO.split(":")[1], 16), "DeviceType": "Pico3ButtonRaiseLower",
                 "FullyQualifiedName": ["Office", "Shades"], "ButtonGroups": [reference("/buttongroup/10")]},
            ]},
            "/button": {"Buttons": [{"ButtonNumber": 1, "Parent": reference("/buttongroup/10"),
                                     "ProgrammingModel": reference("/programmingmodel/192")}]},
            "/programmingmodel": {"ProgrammingModels": [
                {"href": "/programmingmodel/192", "Preset": reference("/preset/214")},
            ]},
            "/zone": {"Zones": [{"href": zone, "ControlType": "Tilt"} for zone in zones]},
            "/preset/214": {"Preset": {"TiltAssignments": [reference("/tiltassignment/177"),
                                                           reference("/tiltassignment/182")]}},
            "/tiltassignment/177": {"TiltAssignment": {"AssignableResource": reference(zones[0]), "Tilt": 20}},
            "/tiltassignment/182": {"TiltAssignment": {"AssignableResource": reference(zones[1]), "Tilt": 75}},
        }

        async def read(path):
            return responses[path]

        groups = asyncio.run(read_pico_groups(read))
        self.assertEqual(set(groups), {f"lutron:{WEST}", f"lutron:{NORTH_LEFT}"})
        self.assertEqual(groups[f"lutron:{WEST}"][PICO]["name"], "Office Shades")
        for serial in (WEST, NORTH_LEFT, NORTH_RIGHT):
            self.feed(100.0, command(serial, "00 00"))
        self.tracker.pico_groups = {PICO: {shade: remotes[PICO] for shade, remotes in groups.items()}}
        west = self.tracker.devices[f"lutron:{WEST}"]
        north = self.tracker.devices[f"lutron:{NORTH_LEFT}"]
        self.feed(105.0, "88 06 02 dd 75 de 21 04 03 00 02 00 " + "cc " * 10)  # unassigned button
        self.assertNotIn("last_pico_press", west["state"])
        direct = self.feed(106.0, "8a 06 02 dd 75 de 21 04 03 00 03 00 " + "cc " * 10)
        relay = self.feed(106.1, "8a 07 02 dd 75 de 21 04 03 00 03 00 " + "cc " * 10)
        self.feed(106.2, "8b 06 02 dd 75 de 21 0e 03 00 03 01 02 dd 75 de 00 40 00 21 00 00")
        self.assertFalse(direct["relayed"])
        self.assertTrue(relay["relayed"])
        self.assertEqual(west["state"]["last_pico_press"], {"pico": PICO, "button": "favorite", "at": 106.0,
                                                          "preset": {"tilt": 20}})
        self.assertEqual(north["state"]["last_pico_press"]["preset"], {"tilt": 75})
        self.assertEqual(west["state"]["position_pct"], 0)
        self.assertEqual(west["last_seen"], 100.0)
        self.assertNotIn("last_pico_press", self.tracker.devices[f"lutron:{NORTH_RIGHT}"]["state"])

    def test_captured_guest_pico_broadcast_names_both_blinds_without_confirming_tilt(self):
        pico = "lutron:02dd75cd"
        left, right = "lutron:030ae635", "lutron:030ae949"
        group = {"name": "Guest Bedroom Pico", "buttons": {"off": {"tilt": 0}}}
        for key in (left, right):
            self.tracker._device(key, "shade", 0)
        self.tracker.pico_groups[pico] = {left: group, right: group}

        packet = self.feed(100.0, "81 07 a9 7f a9 c5 21 0b 00 02 dd 75 cd 00 40 00 22 00 00 cc cc cc")
        self.feed(100.2, "81 08 ab 7f a9 c5 21 0b 00 02 dd 75 cd 00 40 00 22 00 00 cc cc cc")
        self.assertEqual(packet["summary"], "Guest Bedroom Pico · group close")
        self.assertEqual(packet["shade_targets"], [left, right])
        self.assertIsNone(packet["device"])
        for key in (left, right):
            blind = self.tracker.devices[key]
            self.assertEqual(blind["state"], {
                "last_group_command": {"pico": pico, "button": "off", "at": 100.0, "preset": {"tilt": 0},
                                       "source": "bridge"},
            })
            self.assertEqual((blind["packets"], blind["last_seen"], blind["signal"]), (0, 0, {}))

        other = self.feed(105.0, "81 07 a9 7f a9 00 21 0b 00 00 00 75 cd ef 40 00 22 00 00 cc cc cc")
        self.assertEqual(other["kind"], "broadcast")
        self.assertNotIn("shade_targets", other)  # a generic preset can share the Pico ID's low 16 bits

    def test_captured_basement_pico_updates_each_light_from_the_group_press(self):
        pico = "lutron:028fe857"
        stairs, cans = "lutron:02308741", "lutron_net:7fa9:1c"
        for key in (stairs, cans):
            self.tracker._device(key, "light", 0)
        group = {"name": "Basement Stairs All Basement", "kind": "light",
                 "buttons": {"on": {"level": 100}, "off": {"level": 0}}}
        self.tracker.pico_groups[pico] = {stairs: group, cans: group}

        packet = self.feed(100.0, "88 00 02 8f e8 57 21 04 03 00 02 00 " + "cc " * 10)
        self.feed(100.2, "89 00 02 8f e8 57 21 0e 03 00 02 01 02 8f e8 57 00 40 00 20 00 00")
        self.assertEqual(packet["group_targets"], [stairs, cans])
        self.assertNotIn("shade_targets", packet)
        self.assertEqual(packet["summary"], "Basement Stairs All Basement · group on")
        for key in (stairs, cans):
            self.assertEqual(self.tracker.devices[key]["state"]["last_group_command"],
                             {"pico": pico, "button": "on", "at": 100.0, "preset": {"level": 100}, "source": "pico"})

        self.feed(103.0, "8b 00 02 8f e8 57 21 0e 03 00 04 01 02 8f e8 57 00 40 00 22 00 00")
        for key in (stairs, cans):
            light = self.tracker.devices[key]
            self.assertEqual(light["packets"], 0)
            self.assertNotIn("level_pct", light["state"])
            self.assertEqual(light["state"]["last_group_command"]["preset"], {"level": 0})


if __name__ == "__main__":
    unittest.main()
