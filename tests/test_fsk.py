"""FSK payloads from a generic gateway: radio settings and Lutron framing."""
import unittest

import loader  # noqa: F401
from radioha import fsk, lora
from radioha.tracker import Tracker

# A bridge set-level packet as the CC1101 gateway reports it (checksum already removed), heard 2026-12-22.
SET_LEVEL = bytes.fromhex("83bdab7fa900210e0004ac59bdfe400279100001 0000".replace(" ", ""))


def on_air(message: bytes, tail: bytes = b"") -> bytes:
    """The bytes a gateway takes after the FA DE marker: each byte as start 0, data least significant bit first,
    stop 1, with the checksum added, then whatever followed on the air."""
    packet = message + fsk.crc16_ca0f(message).to_bytes(2, "big")
    bits = "".join("0" + f"{byte:08b}"[::-1] + "1" for byte in packet)
    bits += "".join(f"{byte:08b}" for byte in tail)
    bits = bits.ljust(240, "0")[:240]
    return int(bits, 2).to_bytes(30, "big")


class FskTests(unittest.TestCase):
    def test_settings_line(self):
        line = fsk.settings("lutron_caseta")
        self.assertEqual(line, "id=lutron_caseta bitrate=62500 deviation=41260 bandwidth=100000 marker=fcf7 bytes=64")
        self.assertLessEqual(len(line), 160)                      # the gateway's Radio Settings entity holds 160
        self.assertEqual(fsk.profile_of(line), "lutron_caseta")
        self.assertIsNone(fsk.profile_of("id=something_else bitrate=1"))
        self.assertIsNone(fsk.profile_of(None))

    def test_long_packet(self):
        self.assertEqual(len(SET_LEVEL), 22)
        self.assertEqual(fsk.messages("lutron_caseta", on_air(SET_LEVEL)), [("lutron_caseta", SET_LEVEL, None)])

    def test_short_reply_followed_by_noise(self):
        reply = bytes.fromhex("0b4110")
        payload = on_air(reply, tail=bytes.fromhex("a5c3f00f9966aa5501fe7733"))
        self.assertEqual(fsk.messages("lutron_caseta", payload), [("lutron_caseta", reply, None)])

    def test_damaged_and_unknown_give_nothing(self):
        good = bytearray(on_air(SET_LEVEL))
        good[12] ^= 0x10
        self.assertEqual(fsk.messages("lutron_caseta", bytes(good)), [])       # one wrong bit: checksum fails
        self.assertEqual(fsk.messages("lutron_caseta", bytes(30)), [])          # all zeros: no stop bit
        self.assertEqual(fsk.messages("lutron_caseta", bytes.fromhex("ff" * 30)), [])
        self.assertEqual(fsk.messages("no_such_profile", on_air(SET_LEVEL)), [])
        self.assertEqual(fsk.messages(None, on_air(SET_LEVEL)), [])

    def test_two_gateways_merge_on_the_message(self):
        """The noise after a short packet differs between gateways; the message does not."""
        reply, tracker = bytes.fromhex("0b4110"), Tracker()
        first = fsk.messages("lutron_caseta", on_air(reply, tail=b"\x12\x34\x56\x78\x9a"))[0][1]
        second = fsk.messages("lutron_caseta", on_air(reply, tail=b"\xfe\xdc\xba\x98\x76"))[0][1]
        tracker.handle(100.0, "cc1101", first.hex(), -53, protocol="lutron_caseta")
        rec = tracker.handle(100.01, "lilygo", second.hex(), -56, protocol="lutron_caseta")
        self.assertEqual(rec["heard"], {"cc1101": -53, "lilygo": -56})
        self.assertEqual(len(tracker.packets), 1)

    def test_reply_then_repeater_copy_in_one_capture(self):
        """A dimmer's reply, 13 bits of nothing, then a repeater's copy of the command with its own preamble and
        marker, all in one 64-byte capture: both are found, the second at a bit that is not a byte boundary."""
        def serial(message: bytes) -> str:
            packet = message + fsk.crc16_ca0f(message).to_bytes(2, "big")
            return "".join("0" + f"{byte:08b}"[::-1] + "1" for byte in packet)
        reply = bytes.fromhex("0b4110")
        bits = serial(reply) + "1011001110001" + "10" * 20 + "0111111111" + fsk.LUTRON_MARKER + serial(SET_LEVEL)
        payload = int(bits.ljust(512, "0")[:512], 2).to_bytes(64, "big")
        self.assertEqual(fsk.messages("lutron_caseta", payload),
                         [("lutron_caseta", reply, None), ("lutron_caseta", SET_LEVEL, None)])
        # the first packet damaged: the one behind it is still found
        broken = bytearray(payload)
        broken[2] ^= 0x04
        self.assertEqual(fsk.messages("lutron_caseta", bytes(broken)), [("lutron_caseta", SET_LEVEL, None)])

    def test_wirelesstag_profile(self):
        """A network's sync word goes to the gateway as the marker and comes back as the network of each frame."""
        line = fsk.settings("wirelesstag", "52 97")
        self.assertEqual(line, "id=wirelesstag.5297 bitrate=9600 deviation=3200 bandwidth=29000 marker=5297 bytes=64 afc=1")
        self.assertEqual((fsk.profile_of(line), fsk.detail_of(line)), ("wirelesstag", "5297"))
        frame = bytes.fromhex("0054697f5a6a80b1a0071b")
        payload = frame + fsk.crc32_bzip2(frame).to_bytes(4, "big") + bytes.fromhex("a5c31e") * 16
        self.assertEqual(fsk.crc32_bzip2(b"123456789"), 0xFC891918)
        self.assertEqual(fsk.messages("wirelesstag.5297", payload[:64]), [("wirelesstag", frame, "5297")])
        damaged = bytearray(payload[:64])
        damaged[4] ^= 1
        self.assertEqual(fsk.messages("wirelesstag.5297", bytes(damaged)), [])
        self.assertEqual(fsk.messages("wirelesstag.5297", b"\xff" * 64), [])       # a run of ones is not a frame

    def test_lora_profiles(self):
        self.assertEqual(lora.settings("makerfabs"), "id=makerfabs sf=9 bandwidth=125000 cr=7 sync=12 crc=1")
        self.assertEqual(lora.profile_of(lora.settings("esphome_radio")), "esphome_radio")
        self.assertEqual(lora.messages("makerfabs", b"ID010203 REPLY"), [("makerfabs", b"ID010203 REPLY", None)])
        self.assertEqual(lora.messages("unknown", b"abc"), [])

    def test_payload_with_no_message_is_raw(self):
        rec = Tracker().handle(100.0, "lilygo", "00" * 30, -70, protocol="fsk")
        self.assertEqual((rec["kind"], rec["device"]), ("raw", None))


if __name__ == "__main__":
    unittest.main()
