"""Single-channel "lite" LoRaWAN: an ABP device whose session keys RadioHA holds, heard on one fixed channel by a
generic one-channel gateway (LilyGO/Heltec). RadioHA decrypts its uplinks from the first one, never answers it, and
picks the strongest gateway when more than one hears it.

All values here are fake test data. The D8:8B:4C prefix is only the public YoLink OUI, used to test vendor
recognition; no real device identifier or key belongs in this repository.
"""

import asyncio
import unittest

import loader  # noqa: F401
from radioha import lora
from radioha.lorawan import Reception
from radioha.lorawan_join import JoinManager, _crypt_data, _data_mic

KEY = bytes.fromhex("000102030405060708090a0b0c0d0e0f")   # NwkSKey == AppSKey, as YoLink uses
DEV_EUI = "D88B4C00DEADBEEF"     # the D8:8B:4C prefix marks a YoLink device; the rest is fake
ADDR = 0x26011F42                # a fake DevAddr


def abp_uplink(fcnt: int, port: int, payload: bytes, confirmed: bool = False) -> bytes:
    """An uplink frame as an ABP device sends it: no join, a fixed DevAddr, the session keys set when it was made."""
    addr = ADDR.to_bytes(4, "little")
    body = (b"\x80" if confirmed else b"\x40") + addr + b"\x00" + (fcnt & 0xFFFF).to_bytes(2, "little")
    body += bytes([port]) + _crypt_data(KEY, payload, addr, fcnt, 0)
    return body + _data_mic(KEY, body, fcnt, 0)


def heard(frame: bytes, rssi: int, snr: float) -> Reception:
    return Reception(frame, 910_300_000, rssi, snr, "SF7BW125", 1, None)


class ReceptionFrequencyTests(unittest.TestCase):
    """A forwarded packet's frequency is already in Hz; the profile's own frequency (MHz) is only a fallback. A
    regression here (treating the gateway's Hz value as MHz) made last_frequency_hz 1e6 too large, which made the
    panel read a sub-GHz LoRaWAN device as a 2.4 GHz ESP-NOW node and mislabel the receiving gateway."""

    def test_reported_hz_is_used_as_is(self):
        self.assertEqual(lora.reception_frequency_hz(910_300_000, lora.PROFILES[lora.LORAWAN_SINGLE]), 910_300_000)

    def test_missing_frequency_falls_back_to_profile_mhz(self):
        self.assertEqual(lora.reception_frequency_hz(None, lora.PROFILES[lora.LORAWAN_SINGLE]), 910_300_000)
        self.assertEqual(lora.reception_frequency_hz(0, lora.PROFILES[lora.LORAWAN_SINGLE]), 910_300_000)

    def test_a_retuned_gateway_frequency_wins_over_the_profile(self):
        self.assertEqual(lora.reception_frequency_hz(904_600_000, lora.PROFILES[lora.LORAWAN_SINGLE]), 904_600_000)


class SingleChannelAbpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved, self.sent = {}, []

        async def save(value):
            self.saved = value

        async def send(gateway, source, packet):
            self.sent.append((gateway, packet))
            return "NONE"

        self.manager = JoinManager({}, {}, save, send, lambda: None)
        await self.manager.async_register_abp(DEV_EUI, "26:01:1F:42", KEY.hex(), KEY.hex())

    async def asyncTearDown(self):
        await self.manager.async_stop()

    async def test_registration_seeds_an_abp_session_and_recognises_yolink(self):
        device = self.saved["devices"][DEV_EUI]
        self.assertEqual(device["active"]["address"], ADDR)
        self.assertEqual(device["active"]["nwk_key"], KEY.hex())
        self.assertEqual(device["active"]["app_key"], KEY.hex())
        self.assertEqual(device["active"]["fcnt"], -1)
        self.assertTrue(device["listen_only"])
        self.assertTrue(device["abp"])
        self.assertEqual(device["vendor"], "yolink")

    async def test_confirmed_uplink_decrypts_and_is_never_answered(self):
        decoded, uplinks = [], []
        frame = abp_uplink(2, 1, b"\x11\x22\x33\x44", confirmed=True)
        queued = self.manager.observe("lilygo-sc", heard(frame, -50, 8.0),
                                      on_uplink=lambda eui, addr: uplinks.append(eui),
                                      on_decode=lambda eui, report, result: decoded.append(report))
        self.assertTrue(queued)
        await asyncio.sleep(0.35)
        self.assertEqual(decoded, [(1, b"\x11\x22\x33\x44")])
        self.assertEqual(uplinks, [DEV_EUI])
        self.assertEqual(self.sent, [])      # listen-only: a confirmed uplink is never acknowledged, nothing transmitted

    async def test_strongest_of_two_single_channel_gateways_is_chosen(self):
        decoded = []
        frame = abp_uplink(3, 1, b"\xAA\xBB")
        for gateway, rssi, snr in (("lilygo-weak", -90, 1.0), ("lilygo-strong", -40, 9.0)):
            self.manager.observe(gateway, heard(frame, rssi, snr),
                                 on_decode=lambda eui, report, result: decoded.append(report))
        await asyncio.sleep(0.5)
        self.assertEqual(len(decoded), 1)                # the same frame from two gateways is decoded once
        gateways = self.manager.frames(DEV_EUI)[0]["gateways"]
        self.assertEqual(gateways[0]["gateway"], "lilygo-strong")     # best signal first


if __name__ == "__main__":
    unittest.main()
