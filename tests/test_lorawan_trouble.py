import unittest

import loader  # noqa: F401
from radioha import lorawan_join as join


def told(*, restart=0, missed=0, was=3, now=3, joins=0, sent=0, since=0, gap=0xFFFFFFFF, rssi=-45, snr=6, rejoin=0, lora=1):
    return (bytes([1, lora, restart, missed, was, now, joins]) + sent.to_bytes(2, "little") + since.to_bytes(4, "little")
            + gap.to_bytes(4, "little") + rssi.to_bytes(1, "little", signed=True) + snr.to_bytes(1, "little", signed=True)
            + bytes([rejoin]))


def info(key):
    return {"a": ("Garage gateway", 1000.0 - 7200), "b": ("Attic gateway", 999.0)}[key]


class TroubleTest(unittest.TestCase):
    def test_gateway_went_down_and_the_node_slowed_to_reach_another(self):
        recent = [[counter, "a"] for counter in range(40, 50)]
        lines = join.trouble_texts(told(missed=2, was=3, now=1, sent=5, since=50, gap=7260), at=1000.0, recent=recent,
                                   gateway="b", started=-1e6, gateway_info=info)
        self.assertEqual(lines, [
            "Back in contact after 2 h without an answer. The device says: 2 checks went unanswered, it slowed from SF7 to SF9, "
            "it now hears the gateway at -45 dBm, SNR 6 dB. RadioHA heard 0 of the 5 messages it sent in that time: nothing "
            "from the device reached a gateway. Before, it was heard best through Garage gateway; now through Attic gateway. "
            "Garage gateway was last heard from 2 h ago"])

    def test_answers_were_lost_and_home_assistant_restarts_are_named(self):
        recent = [[counter, "b"] for counter in range(40, 53)]
        lines = join.trouble_texts(told(missed=1, was=3, now=2, sent=3, since=50, gap=1800), at=1000.0, recent=recent,
                                   gateway="b", started=-1e6, gateway_info=info)
        self.assertIn("RadioHA heard 3 of the 3 messages it sent in that time: they arrived, so it was the answers", lines[0])
        self.assertIn("Heard through Attic gateway before and after", lines[0])
        self.assertNotIn("Home Assistant", lines[0])
        lines = join.trouble_texts(told(missed=1, sent=2, since=50, gap=1800), at=1000.0, recent=recent[:10], gateway="b",
                                   started=700.0, gateway_info=info)
        self.assertIn("RadioHA heard 0 of the 2 messages it sent in that time: Home Assistant was down or starting then "
                      "(it came up 5 min ago)", lines[0])

    def test_restart_reason_and_rejoin(self):
        lines = join.trouble_texts(told(restart=9), at=1000.0, recent=[], gateway="b", started=-1e6)
        self.assertEqual(lines, ["The device says it restarted: brownout: its supply voltage dropped too low"])
        lines = join.trouble_texts(told(missed=2, was=1, now=1, joins=7, sent=4, since=20, rejoin=1, rssi=-128), at=1000.0,
                                   recent=[[19, "a"]], gateway="a", started=-1e6)
        self.assertEqual(lines, [
            "Back in contact after missed answers. The device says: 2 checks went unanswered, it joined again after 7 requests. "
            "RadioHA heard 0 of the 4 messages it sent in that time: nothing from the device reached a gateway. "
            "Heard through a before and after"])
        self.assertEqual(join.trouble_texts(b"\x02" * 20, at=0, recent=[], gateway="a", started=0), [])

    def test_a_missed_check_forgets_the_lowered_power(self):
        adr = {"dr": 3, "power": 10, "snr": [12.0, 13.0, 14.0], "snr2": [None, None, 9.0],
               "pending": {"dr": 3, "power": 10, "what": "power", "waited": 0, "tries": 1}}
        self.assertEqual(join.power_given_up(told(missed=1), adr), 10)
        self.assertEqual(adr, {"dr": 3, "snr": [14.0], "snr2": [9.0]})
        self.assertIsNone(join.power_given_up(told(missed=1), adr))               # already at full power
        self.assertIsNone(join.power_given_up(told(restart=9), {"power": 10}))    # a restart alone keeps the session
        self.assertIsNone(join.power_given_up(told(missed=2, rejoin=1), {"power": 10}))   # a new session starts fresh


if __name__ == "__main__":
    unittest.main()
