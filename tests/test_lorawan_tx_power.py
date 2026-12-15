import unittest
from types import SimpleNamespace

import loader  # noqa: F401
from radioha import lorawan_join as join

FLOOR = -7.5  # SF7BW125


def uplink(snr=12.0, rate="SF7BW125", answer=None):
    """An uplink with ADR on; answer is the status byte of a LinkADRAns carried in its header."""
    options = b"" if answer is None else bytes([0x03, answer])
    return SimpleNamespace(payload=bytes([0x40, 1, 2, 3, 4, 0x80 | len(options), 0, 0]) + options + bytes(4),
                           data_rate=rate, snr=snr, rssi=-60, gps_time_ms=None)


def hear(session, settings, snr=12.0, second=None, answer=None):
    packet = uplink(snr, answer=answer)
    join._mac_answers(packet, session, 0, 0.0)
    return join._adr_request(packet, session, None, settings, second)


def auto(**changes):
    return {"mode": "auto", "reserve": 10, "second": False, "lowest": 10, "level": 0, **changes}


class TransmitPowerTest(unittest.TestCase):
    def test_nothing_is_asked_while_power_is_not_managed(self):
        session = {"adr": {"dr": 3}}
        for _ in range(30):
            self.assertEqual(hear(session, {"mode": "off"}), b"")
        self.assertNotIn("power", session["adr"])

    def test_automatic_lowers_power_by_the_room_above_the_reserve(self):
        session = {"adr": {"dr": 3}}
        for _ in range(9):
            self.assertEqual(hear(session, auto(), snr=9.0), b"")
        request = hear(session, auto(), snr=9.0)       # 9 + 7.5 - 10 = 6.5 dB of room: three 2 dB steps
        self.assertEqual((request[0], request[1] >> 4, request[1] & 15), (0x03, 3, 3))
        self.assertEqual(session["adr"]["pending"]["what"], "power")
        self.assertNotIn("power", session["adr"])      # not until the device says yes
        self.assertEqual(hear(session, auto(), snr=9.0, answer=7), b"")
        self.assertEqual(session["adr"]["power"], 3)
        self.assertEqual(len(session["adr"]["snr"]), 1)  # old readings dropped, this uplink is the first new one

    def test_the_worst_recent_uplink_decides(self):
        session = {"adr": {"dr": 3}}
        for index in range(10):
            request = hear(session, auto(), snr=3.0 if index == 4 else 14.0)   # one uplink with 0.5 dB of room
        self.assertEqual(request, b"")

    def test_power_never_goes_under_the_lowest_limit(self):
        session = {"adr": {"dr": 3, "power": 9}}
        for _ in range(10):
            request = hear(session, auto(lowest=10), snr=14.0)
        self.assertEqual(request[1] & 15, 10)

    def test_power_comes_back_up_when_the_reserve_is_lost(self):
        session = {"adr": {"dr": 3, "power": 6}}
        self.assertEqual(hear(session, auto(), snr=-2.0), b"")
        self.assertEqual(hear(session, auto(), snr=10.0), b"")      # one bad uplink among good ones changes nothing
        self.assertEqual(hear(session, auto(), snr=10.0), b"")
        self.assertEqual(hear(session, auto(), snr=-2.0), b"")
        request = hear(session, auto(), snr=-2.0)                    # 5.5 dB short of the reserve: back up two steps
        self.assertEqual(request[1] & 15, 4)

    def test_the_second_gateway_can_be_the_one_measured(self):
        session = {"adr": {"dr": 3}}
        for _ in range(10):
            request = hear(session, auto(second=True), snr=14.0, second=4.0)  # 4 + 7.5 - 10 = 1.5 dB: not enough
        self.assertEqual(request, b"")
        session = {"adr": {"dr": 3}}
        for _ in range(10):
            request = hear(session, auto(second=True), snr=14.0, second=None)  # nobody else hears it
        self.assertEqual(request, b"")
        session = {"adr": {"dr": 3, "power": 5}}
        for _ in range(3):
            request = hear(session, auto(second=True), snr=14.0, second=None)
        self.assertEqual(request[1] & 15, 0)                         # the second gateway lost it: full power again

    def test_a_fixed_limit_is_asked_once_and_switching_off_restores_full_power(self):
        session = {"adr": {"dr": 3}}
        request = hear(session, {"mode": "fixed", "level": 7})
        self.assertEqual(request[1] & 15, 7)
        self.assertEqual(hear(session, {"mode": "fixed", "level": 7}, answer=7), b"")
        self.assertEqual(hear(session, {"mode": "fixed", "level": 7}), b"")
        request = hear(session, {"mode": "off"})
        self.assertEqual(request[1] & 15, 0)
        hear(session, {"mode": "off"}, answer=7)
        self.assertEqual(session["adr"]["power"], 0)

    def test_a_refusal_stops_the_asking_without_touching_the_data_rate(self):
        session = {"adr": {"dr": 3}}
        hear(session, {"mode": "fixed", "level": 7})
        self.assertEqual(hear(session, {"mode": "fixed", "level": 7}, answer=3), b"")   # power bit not set
        self.assertTrue(session["adr"]["power_refused"])
        self.assertNotIn("refused", session["adr"])
        for _ in range(12):
            self.assertEqual(hear(session, {"mode": "fixed", "level": 7}), b"")

    def test_an_unanswered_request_is_sent_three_times_then_dropped(self):
        session = {"adr": {"dr": 3}}
        sent = [bool(hear(session, {"mode": "fixed", "level": 7})) for _ in range(12)]
        self.assertEqual(sent.count(True), 3)
        self.assertTrue(session["adr"]["power_refused"])

    def test_power_waits_for_the_fastest_data_rate_and_a_raise_keeps_the_power(self):
        session = {"adr": {"dr": 2, "power": 4, "snr": [12.0] * 20}}
        packet = uplink(12.0, rate="SF8BW125")
        request = join._adr_request(packet, session, None, auto(), None)
        self.assertEqual((request[1] >> 4, request[1] & 15), (3, 4))
        self.assertNotIn("what", session["adr"]["pending"])

    def test_a_device_that_slowed_by_itself_is_taken_to_be_at_full_power(self):
        session = {"adr": {"dr": 3, "power": 6, "snr": [12.0] * 20}}
        join._adr_request(uplink(12.0, rate="SF8BW125"), session, None, auto(), None)
        self.assertNotIn("power", session["adr"])

    def test_slowing_down_is_noticed_while_a_power_request_waits(self):
        session = {"adr": {"dr": 3, "snr": [12.0] * 20}}
        self.assertTrue(hear(session, {"mode": "fixed", "level": 7}))
        join._adr_request(uplink(12.0, rate="SF8BW125"), session, None, {"mode": "fixed", "level": 7}, None)
        self.assertEqual((session["adr"]["dr"], session["adr"]["lowered"]), (2, 1))
        self.assertNotIn("pending", session["adr"])

    def test_a_power_request_does_not_read_as_a_data_rate_request(self):
        session = {"adr": {"dr": 3}}
        hear(session, {"mode": "fixed", "level": 7})
        self.assertEqual(join.JoinManager._rate_view(session)["state"], "raised")

    def test_the_drawer_view(self):
        device = {"active": {"adr": {"dr": 3, "power": 5, "snr": [9.0, 11.0], "snr2": [None, 4.0]}},
                  "tx_power": auto(second=True, lowest=12)}
        view = join.JoinManager._power_view(device)
        self.assertEqual((view["state"], view["dbm"], view["lowest_dbm"], view["samples"], view["worst_snr"]),
                         ("set", 20, 6, 2, 4.0))
        self.assertEqual(join.JoinManager._power_view({"active": {}, "tx_power": {"mode": "off"}})["state"], "off")
        self.assertEqual(join.JoinManager._power_view({"active": {}})["mode"], "auto")

    def test_power_is_managed_automatically_unless_the_device_says_otherwise(self):
        session = {"adr": {"dr": 3}}
        for _ in range(10):
            request = hear(session, None, snr=9.0)
        self.assertEqual(request[1] & 15, 3)
        self.assertIn("6.5 dB above the 10 dB reserve at the strongest gateway", session["adr"]["pending"]["why"])


if __name__ == "__main__":
    unittest.main()
