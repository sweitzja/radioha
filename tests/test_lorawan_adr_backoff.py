import unittest
from types import SimpleNamespace

import loader  # noqa: F401
from radioha import lorawan_join as join


def uplink(rate, snr=12.0):
    return SimpleNamespace(payload=bytes([0x40, 1, 2, 3, 4, 0x80, 0, 0]), data_rate=rate, snr=snr)


class AdrBackOffTest(unittest.TestCase):
    def test_a_device_that_slowed_by_itself_is_measured_again_before_it_is_raised(self):
        session = {"adr": {"dr": 3, "snr": [12.0] * 20}}
        # Heard a rate slower than the one it was given: no request yet, and the old readings are dropped.
        self.assertEqual(join._adr_request(uplink("SF8BW125"), session, None), b"")
        self.assertEqual((session["adr"]["dr"], session["adr"]["lowered"], len(session["adr"]["snr"])), (2, 1, 1))
        self.assertEqual(join.JoinManager._rate_view(session)["state"], "lowered")
        for _ in range(8):
            self.assertEqual(join._adr_request(uplink("SF8BW125"), session, None), b"")
        request = join._adr_request(uplink("SF8BW125"), session, None)
        self.assertEqual((request[0], request[1] >> 4), (0x03, 3))


if __name__ == "__main__":
    unittest.main()
