import unittest

import loader  # noqa: F401
from radioha import lorawan_join as join
from test_lorawan_tx_power import auto, uplink
from test_lorawan_trouble import told


def hear(session, snr=13.0, rate="SF7BW125", answer=None, wide=True, at=0.0, settings=None):
    packet = uplink(snr, rate=rate, answer=answer)
    join._mac_answers(packet, session, 0, at)
    return join._adr_request(packet, session, None, settings or auto(), None, wide=wide, at=at)


def rate_of(request):
    return request[1] >> 4 if request else None


class WideRateTest(unittest.TestCase):
    def test_dr4_is_asked_when_the_weakest_report_keeps_the_reserve_there(self):
        session = {"adr": {"dr": 3, "power": 10}}
        for _ in range(9):
            self.assertEqual(hear(session), b"")
        request = hear(session)                         # 13 + 7.5 - 10 = 10.5 dB spare, DR4 costs 4
        self.assertEqual((rate_of(request), request[1] & 15), (4, 10))   # the power limit is kept
        self.assertEqual(hear(session, snr=7.0, rate="SF8BW500", answer=7), b"")
        self.assertEqual(session["adr"]["dr"], 4)
        self.assertEqual(session["adr"]["snr"], [7.0])  # readings from the narrow channel are dropped

    def test_dr4_is_not_asked_without_a_gateway_known_to_hear_it(self):
        session = {"adr": {"dr": 3, "power": 10}}
        for _ in range(12):
            self.assertNotEqual(rate_of(hear(session, wide=False)), 4)

    def test_dr4_is_not_asked_when_power_would_have_to_go_back_up(self):
        session = {"adr": {"dr": 3, "power": 10}}
        for index in range(12):
            self.assertNotEqual(rate_of(hear(session, snr=5.0 if index % 5 == 0 else 13.0)), 4)   # 2.5 dB spare at worst

    def test_a_device_that_refuses_dr4_keeps_the_rest(self):
        session = {"adr": {"dr": 3, "power": 10}}
        for _ in range(10):
            request = hear(session)
        self.assertEqual(rate_of(request), 4)
        hear(session, answer=5)                         # data rate not accepted
        self.assertNotIn("refused", session["adr"])
        self.assertEqual(session["adr"]["wide_failed"], 0.0)
        for _ in range(12):
            self.assertNotEqual(rate_of(hear(session, at=3600.0)), 4)
        requests = [rate_of(hear(session, at=90000.0)) for _ in range(12)]
        self.assertIn(4, requests)                      # tried again a day later

    def test_a_device_still_heard_at_the_old_rate_is_left_there(self):
        session = {"adr": {"dr": 3, "power": 10}}
        for _ in range(10):
            hear(session)
        for _ in range(3):
            self.assertEqual(hear(session, at=50.0), b"")
        self.assertNotIn("pending", session["adr"])
        self.assertEqual(session["adr"]["wide_failed"], 50.0)
        self.assertNotIn("refused", session["adr"])

    def test_a_device_that_fell_back_from_dr4_is_not_sent_straight_back(self):
        session = {"adr": {"dr": 4, "power": 10, "snr": [7.0] * 10}}
        hear(session, rate="SF7BW125", at=100.0)
        self.assertEqual((session["adr"]["dr"], session["adr"]["wide_failed"]), (3, 100.0))
        self.assertNotIn("power", session["adr"])
        for _ in range(12):
            self.assertNotEqual(rate_of(hear(session, at=200.0)), 4)

    def test_power_is_still_managed_at_dr4(self):
        session = {"adr": {"dr": 4}}
        for _ in range(10):
            request = hear(session, snr=6.0, rate="SF8BW500", settings=auto(lowest=10))   # 6 + 10 - 10 = 6 dB of room
        self.assertEqual((rate_of(request), request[1] & 15), (4, 3))

    def test_names(self):
        self.assertEqual(join._rate_name(4), "DR4 (SF8, 500 kHz)")
        lines = join.trouble_texts(told(missed=2, was=4, now=3, sent=0), at=0, recent=[], gateway="a", started=0)
        self.assertIn("it slowed from SF8 at 500 kHz to SF7", lines[0])

    def test_a_node_that_kept_its_power_is_believed(self):
        adr = {"dr": 3, "power": 10, "snr": [12.0, 13.0]}
        self.assertIsNone(join.power_given_up(told(missed=1) + bytes([10]), adr))
        self.assertEqual(adr["power"], 10)
        self.assertEqual(join.power_given_up(told(missed=2) + bytes([0]), adr), 10)
        self.assertNotIn("power", adr)

    def test_joining_again_says_what_the_last_message_asked(self):
        self.assertEqual(join._last_words(None), "")
        self.assertEqual(join._last_words({"confirmed": True, "wants_answer": False, "mac": "", "answered": False}),
                         ". Its last message asked for an acknowledgement; RadioHA sent no answer")
        self.assertEqual(join._last_words({"confirmed": False, "wants_answer": False, "mac": "", "answered": True}),
                         ". Its last message asked for nothing; RadioHA answered it")


if __name__ == "__main__":
    unittest.main()
