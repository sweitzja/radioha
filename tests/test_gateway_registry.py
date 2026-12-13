"""Gateways added from the panel, and unknown gateways waiting to be added."""
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.gateway_registry import PENDING_KEEP_S, PENDING_MAX, GatewayRegistry, clean_eui
from radioha.lorawan import PacketForwarder
from radioha.lorawan_join import JoinManager

EUI = "a84041ffff000001"
OTHER = "3c8427fffeee8134"
SENDER = ("192.0.2.10", 1234)


class Transport:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


class RegistryTests(unittest.TestCase):
    def test_eui_is_cleaned_and_checked(self):
        self.assertEqual(clean_eui("A8-40-41-FF-FF-00-00-01"), EUI)
        self.assertEqual(clean_eui(" a84041ffff000001 "), EUI)
        for bad in ("", "a84041ffff20286", "a84041ffff20286g", None, 5):
            with self.assertRaises(ValueError):
                clean_eui(bad)

    def test_add_update_remove(self):
        registry = GatewayRegistry()
        self.assertEqual(registry.add(EUI.upper(), "  Attic   gateway ", "us915 SUB-BAND 2"), EUI)
        self.assertEqual(registry.gateways[EUI], {"name": "Attic gateway", "channel_plan": "US915 sub-band 2", "tx_power": 14})
        with self.assertRaises(ValueError):
            registry.add(EUI, "Again", "US915")
        for name, plan in (("", "US915"), ("x" * 61, "US915"), ("Fine", "EU868"), ("Fine", "US915 sub-band 9")):
            with self.assertRaises(ValueError):
                registry.update(EUI, name, plan)
        registry.update(EUI, "Garage", "US915")
        self.assertEqual(registry.gateways[EUI]["name"], "Garage")
        with self.assertRaises(ValueError):
            registry.update(OTHER, "Nope", "US915")
        registry.remove(EUI)
        self.assertEqual(registry.gateways, {})
        with self.assertRaises(ValueError):
            registry.remove(EUI)

    def test_saved_state_round_trips_and_bad_entries_are_dropped(self):
        registry = GatewayRegistry()
        registry.add(EUI, "Attic", "US915 sub-band 2")
        registry.ignore(OTHER)
        saved = registry.data()
        saved["gateways"]["nonsense"] = {"name": "x", "channel_plan": "US915"}
        saved["gateways"]["0000000000000001"] = {"name": "x", "channel_plan": "bogus"}
        again = GatewayRegistry(saved)
        self.assertEqual(list(again.gateways), [EUI])
        self.assertEqual(again.ignored, {OTHER})
        self.assertFalse(again.changed)

    def test_yaml_gateways_are_taken_over_once(self):
        yaml = {OTHER: {"name": "LilyGO", "channel_plan": "US915 sub-band 2", "tx_power": 20}}
        registry = GatewayRegistry(None, yaml)
        self.assertTrue(registry.changed)
        self.assertEqual(registry.gateways[OTHER], {"name": "LilyGO", "channel_plan": "US915 sub-band 2", "tx_power": 20})
        registry.remove(OTHER)
        again = GatewayRegistry(registry.data(), yaml)      # the YAML is still there after the gateway was removed
        self.assertEqual(again.gateways, {})
        self.assertFalse(again.changed)

    def test_yaml_does_not_overwrite_a_gateway_changed_in_the_panel(self):
        registry = GatewayRegistry()
        registry.add(OTHER, "Renamed", "US915 sub-band 3")
        again = GatewayRegistry(registry.data(), {OTHER: {"name": "Old", "channel_plan": "US915"}})
        self.assertEqual(again.gateways[OTHER]["name"], "Renamed")

    def test_unknown_gateways_are_listed_then_expire(self):
        registry = GatewayRegistry()
        self.assertTrue(registry.knock(EUI, "192.0.2.10", 1000))
        self.assertTrue(registry.knock(EUI, "192.0.2.11", 1010))
        self.assertEqual(registry.pending(1010), [
            {"eui": EUI, "ip": "192.0.2.11", "first_seen": 1000, "last_seen": 1010, "packets": 2}])
        self.assertEqual(registry.pending(1010 + PENDING_KEEP_S + 1), [])

    def test_pending_list_is_capped(self):
        registry = GatewayRegistry()
        for n in range(PENDING_MAX):
            self.assertTrue(registry.knock(f"{n:016x}", "192.0.2.10", 1000))
        self.assertFalse(registry.knock(EUI, "192.0.2.10", 1000))
        self.assertEqual(len(registry.pending(1000)), PENDING_MAX)
        # Once the old ones have gone quiet for a day there is room again.
        self.assertTrue(registry.knock(EUI, "192.0.2.10", 1000 + PENDING_KEEP_S + 1))
        self.assertEqual([entry["eui"] for entry in registry.pending(1000 + PENDING_KEEP_S + 1)], [EUI])

    def test_ignored_and_added_gateways_are_not_pending(self):
        registry = GatewayRegistry()
        registry.knock(EUI, "192.0.2.10", 1000)
        registry.ignore(EUI)
        self.assertEqual(registry.pending(1000), [])
        self.assertFalse(registry.knock(EUI, "192.0.2.10", 1001))
        registry.restore(EUI)
        self.assertTrue(registry.knock(EUI, "192.0.2.10", 1002))
        registry.add(EUI, "Attic", "US915")
        self.assertEqual(registry.pending(1002), [])
        self.assertFalse(registry.knock(EUI, "192.0.2.10", 1003))
        with self.assertRaises(ValueError):
            registry.ignore(EUI)

    def test_adding_an_ignored_gateway_by_hand_stops_ignoring_it(self):
        registry = GatewayRegistry()
        registry.ignore(EUI)
        registry.add(EUI, "Attic", "US915")
        self.assertEqual(registry.ignored, set())


class ForwarderTests(unittest.TestCase):
    def setUp(self):
        self.contacts, self.unknown = [], []
        self.transport = Transport()
        self.protocol = PacketForwarder([OTHER], self.contacts.append, lambda *_: None,
                                        on_unknown=lambda eui, ip: self.unknown.append((eui, ip)))
        self.protocol.connection_made(self.transport)

    def pull(self, eui):
        self.protocol.datagram_received(bytes.fromhex("02 01 02 02") + bytes.fromhex(eui), SENDER)

    def test_unknown_gateway_is_reported_and_not_answered(self):
        self.pull(EUI)
        self.protocol.datagram_received(bytes.fromhex("02 01 02 00") + bytes.fromhex(EUI) + b'{"rxpk":[]}', SENDER)
        self.assertEqual(self.unknown, [(EUI, "192.0.2.10"), (EUI, "192.0.2.10")])
        self.assertEqual(self.transport.sent, [])
        self.assertEqual(self.contacts, [])
        # Only keep-alives and uplinks count; a stray TX_ACK or a wrong protocol version does not.
        self.protocol.datagram_received(bytes.fromhex("02 01 02 05") + bytes.fromhex(EUI), SENDER)
        self.protocol.datagram_received(bytes.fromhex("01 01 02 02") + bytes.fromhex(EUI), SENDER)
        self.assertEqual(len(self.unknown), 2)

    def test_gateway_is_admitted_and_dropped_while_running(self):
        self.protocol.set_gateways([OTHER, EUI])
        self.pull(EUI)
        self.assertEqual(self.contacts, [EUI])
        self.assertEqual(self.transport.sent, [(bytes.fromhex("02 01 02 04"), SENDER)])
        self.protocol.set_gateways([OTHER])
        self.pull(EUI)
        self.assertEqual(self.contacts, [EUI])
        self.assertEqual(self.unknown, [(EUI, "192.0.2.10")])
        self.assertNotIn(EUI, self.protocol._pull)


class JoinManagerGatewayTests(unittest.TestCase):
    def test_gateway_added_and_removed_while_running(self):
        async def save(_state):
            pass

        async def transmit(*_):
            return "NONE"

        joins = JoinManager({}, {}, save, transmit, lambda: None)
        self.assertFalse(joins._usable(EUI))
        joins.set_gateway(EUI, "US915 sub-band 2", 20)
        self.assertTrue(joins._usable(EUI))
        self.assertEqual(joins.power(EUI), 20)
        self.assertEqual(joins._network_bands(), [2])
        joins.remove_gateway(EUI)
        self.assertFalse(joins._usable(EUI))
        self.assertEqual(joins.power(EUI), 14)


if __name__ == "__main__":
    unittest.main()
