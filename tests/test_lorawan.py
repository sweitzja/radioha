"""Exercise the Semtech UDP framing and LoRaWAN gateway metadata."""
import base64
import json
import unittest

import loader  # noqa: F401 - bootstrap RadioHA without Home Assistant
from radioha.lorawan import PacketForwarder
from radioha.tracker import Tracker

EUI = "3c8427fffeee8134"
SENDER = ("192.0.2.10", 1234)
JOIN = bytes.fromhex("00 0102030405060708 8877665544332211 0000 00000000")


class Transport:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


class LoRaWANGatewayTests(unittest.TestCase):
    def setUp(self):
        self.contacts = []
        self.packets = []
        self.transport = Transport()
        self.protocol = PacketForwarder(
            [EUI], self.contacts.append,
            lambda eui, packet: self.packets.append((eui, packet)),
        )
        self.protocol.connection_made(self.transport)

    def test_gateway_statistics_are_reported(self):
        stats = []
        self.protocol.on_stat = lambda eui, stat: stats.append((eui, stat))
        body = json.dumps({"stat": {"time": "2026-12-12 20:00:00 GMT", "rxnb": 9, "rxok": 7, "rxfw": 7, "ackr": 100.0,
                                    "dwnb": 1, "txnb": 1, "lati": "x"}}).encode()
        self.protocol.datagram_received(bytes.fromhex("02 03 04 00") + bytes.fromhex(EUI) + body, SENDER)
        self.assertEqual(stats, [(EUI, {"rxnb": 9, "rxok": 7, "rxfw": 7, "ackr": 100.0, "dwnb": 1, "txnb": 1})])
        self.protocol.datagram_received(bytes.fromhex("02 03 04 00") + bytes.fromhex(EUI) + b'{"rxpk":[]}', SENDER)
        self.assertEqual(len(stats), 1)

    def test_pull_and_push(self):
        self.protocol.datagram_received(bytes.fromhex("02 01 02 02") + bytes.fromhex(EUI), SENDER)
        self.assertEqual(self.transport.sent, [(bytes.fromhex("02 01 02 04"), SENDER)])
        reception = {"modu": "LORA", "stat": 1, "freq": 904.3, "rssi": -82.5, "lsnr": 9.1, "datr": "SF9BW125",
                     "tmst": 12345678, "tmms": 1470000000000, "size": len(JOIN),
                     "data": base64.b64encode(JOIN).decode()}
        rejected = ({**reception, "stat": -1}, {**reception, "size": 0}, {**reception, "data": "bad!"})
        payload = json.dumps({"rxpk": [reception, *rejected]}).encode()
        self.protocol.datagram_received(bytes.fromhex("02 03 04 00") + bytes.fromhex(EUI) + payload, SENDER)
        self.assertEqual(self.transport.sent[-1], (bytes.fromhex("02 03 04 01"), SENDER))
        self.assertEqual(self.contacts, [EUI, EUI])
        self.assertEqual(len(self.packets), 1)
        eui, packet = self.packets[0]
        self.assertEqual(eui, EUI)
        self.assertEqual(packet.payload, JOIN)
        self.assertEqual(packet.frequency_hz, 904300000)
        self.assertEqual(packet.timestamp_us, 12345678)
        self.assertEqual(packet.gps_time_ms, 1470000000000)

    def test_frames_heard_on_the_gateways_espnow_radio(self):
        record = {"modu": "ESPNOW", "datr": "ESPNOW", "stat": 1, "chan": 1, "freq": 2412.0, "rssi": -61, "tmst": 99,
                  "size": len(JOIN), "data": base64.b64encode(JOIN).decode()}
        rejected = ({**record, "chan": 0}, {**record, "chan": "1"}, {**record, "size": 1},
                    {**record, "modu": "LORA"})          # 2412 MHz is no LoRa channel
        payload = json.dumps({"rxpk": [record, *rejected]}).encode()
        self.protocol.datagram_received(bytes.fromhex("02 03 04 00") + bytes.fromhex(EUI) + payload, SENDER)
        self.assertEqual(len(self.packets), 1)
        packet = self.packets[0][1]
        self.assertEqual((packet.payload, packet.frequency_hz, packet.rssi, packet.data_rate, packet.timestamp_us),
                         (JOIN, 2_412_000_000, -61, "ESPNOW", 0))
        lora = {"modu": "LORA", "stat": 1, "freq": 904.3, "rssi": -82, "datr": "ESPNOW", "tmst": 1, "size": len(JOIN),
                "data": base64.b64encode(JOIN).decode()}
        self.protocol.datagram_received(bytes.fromhex("02 03 04 00") + bytes.fromhex(EUI)
                                        + json.dumps({"rxpk": [lora]}).encode(), SENDER)
        self.assertIsNone(self.packets[1][1].data_rate)

    def test_unknown_gateway_and_malformed_packet(self):
        self.protocol.datagram_received(bytes.fromhex("02 01 02 02") + bytes(8), SENDER)
        self.protocol.datagram_received(bytes.fromhex("01 01 02 00") + bytes.fromhex(EUI) + b"{}", SENDER)
        self.assertEqual(self.contacts, [])
        self.assertEqual(self.transport.sent, [])
        self.protocol.datagram_received(bytes.fromhex("02 01 02 00") + bytes.fromhex(EUI) + b"{", SENDER)
        self.assertEqual(self.packets, [])

    def test_tracker_reports_join_without_creating_device(self):
        tracker = Tracker()
        record = tracker.handle(100, EUI, JOIN.hex(), -80, radio="sx1302", protocol="lorawan", frequency=904300000)
        self.assertEqual(record["kind"], "join_request")
        self.assertIn("1122334455667788", record["summary"])
        self.assertEqual(tracker.devices, {})


if __name__ == "__main__":
    unittest.main()
