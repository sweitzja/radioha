"""Adopt an ABP device (YoLink) by its AppKey: RadioHA hears the device's uplinks in the clear (DevAddr visible)
but holds no keys, so it cannot decrypt them. The user retrieves the AppKey with an external tool; the backend
scans the heard-traffic pool for an uplink whose MIC that key authenticates, which reveals the DevAddr, then
registers the device ABP with it.

All values here are fake test data. The D8:8B:4C prefix is only the public YoLink OUI, used to exercise vendor
recognition; no real device identifier or key belongs in this repository. Every frame is built with the module's
own _crypt_data/_data_mic, so its MIC authenticates against exactly the (invented) key the test signed it with --
the test is self-consistent and needs no captured traffic.
"""

import unittest

import loader  # noqa: F401
from radioha import lorawan_traffic as traffic
from radioha.lorawan_join import JoinManager, _MAX_FCNT_GAP, _crypt_data, _data_mic, _uplink_counter

FAKE_KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90"    # NwkSKey == AppSKey == AppKey, as YoLink uses; invented for the test
WRONG_KEY = "ffeeddccbbaa99887766554433221100"   # a different, equally fake key that authenticates no frame here
DEV_EUI = "D88B4C00DEADBEEF"                      # the D8:8B:4C prefix marks a YoLink device; the rest is fake
OTHER_EUI = "D88B4C00CAFEBABE"
ADDR = 0x26011F42                                 # a fake DevAddr -> "26011F42" big-endian
ADDR2 = 0x14ABCDEF                                # a second fake DevAddr -> "14ABCDEF" big-endian


def abp_uplink(key_hex: str, addr_int: int, fcnt: int, port: int = 1, payload: bytes = b"\x18\x2a",
               confirmed: bool = False) -> bytes:
    """A full uplink PHYPayload as an ABP device sends it, signed with key_hex so its MIC authenticates against it.
    Only the low 16 bits of fcnt go on the air; the MIC uses the full counter, exactly as a real device computes it."""
    key = bytes.fromhex(key_hex)
    addr = addr_int.to_bytes(4, "little")
    body = (b"\x80" if confirmed else b"\x40") + addr + b"\x00" + (fcnt & 0xFFFF).to_bytes(2, "little")
    body += bytes([port]) + _crypt_data(key, payload, addr, fcnt, 0)
    return body + _data_mic(key, body, fcnt, 0)


def heard_packet(frame: bytes, *, at: float, rssi: int = -55, gateways=("lilygo-sc",),
                 frequency_hz: int = 903_900_000) -> dict:
    """A heard-traffic pool entry (lorawan_traffic packet dict) for one uplink, the shape hub.lorawan_traffic logs."""
    return {"data": frame.hex(), "frame": traffic.parse(frame, True), "dir": "up", "at": at,
            "frequency_hz": frequency_hz,
            "gateways": [{"gateway": gw, "rssi": rssi, "snr": 8.0} for gw in gateways]}


class _ManagerCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved = {}

        async def save(value):
            self.saved = value

        async def send(gateway, source, packet):
            return "NONE"

        self.manager = JoinManager({}, {}, save, send, lambda: None)

    async def asyncTearDown(self):
        await self.manager.async_stop()


class AdoptByKeyTests(_ManagerCase):
    async def test_matching_frame_adopts_and_registers_listen_only_yolink(self):
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, 2), at=1000.0)
        result = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, device_type="YS7804 YoLink", frames=[pkt])

        self.assertEqual(result["adopted"], True)
        self.assertEqual(result["dev_eui"], DEV_EUI)
        self.assertEqual(result["dev_addr"], "26011F42")     # the DevAddr the MIC match revealed, big-endian
        self.assertEqual(result["frames_matched"], 1)

        device = self.saved["devices"][DEV_EUI]
        self.assertEqual(device["active"]["address"], ADDR)
        self.assertEqual(device["active"]["nwk_key"], FAKE_KEY)      # for YoLink NwkSKey == AppSKey == AppKey
        self.assertEqual(device["active"]["app_key"], FAKE_KEY)
        self.assertEqual(device["active"]["fcnt"], -1)
        self.assertTrue(device["abp"])
        self.assertTrue(device["listen_only"])                      # RadioHA never answers it
        self.assertEqual(device["vendor"], "yolink")                # recognised from the D8:8B:4C OUI
        self.assertEqual(device["device_type"], "YS7804 YoLink")    # stored for display, never used as a profile

    async def test_no_frames_when_pool_is_empty(self):
        result = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[])
        self.assertEqual(result, {"adopted": False, "dev_eui": DEV_EUI, "reason": "no_frames"})
        self.assertEqual(self.saved, {})          # nothing registered

    async def test_no_match_when_key_is_wrong(self):
        # A real uplink is in the pool (so it is not "no_frames"), but the entered key does not authenticate it.
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, 5), at=1000.0)
        result = await self.manager.adopt_by_key(DEV_EUI, WRONG_KEY, frames=[pkt])
        self.assertEqual(result["adopted"], False)
        self.assertEqual(result["reason"], "no_match")
        self.assertEqual(self.saved, {})

    async def test_already_added_when_dev_eui_is_known(self):
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, 2), at=1000.0)
        first = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[pkt])
        self.assertTrue(first["adopted"])
        again = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[pkt])
        self.assertEqual(again, {"adopted": False, "dev_eui": DEV_EUI, "reason": "already_added"})

    async def test_multiple_matches_when_two_addresses_share_the_key(self):
        pkts = [heard_packet(abp_uplink(FAKE_KEY, ADDR, 2), at=1000.0),
                heard_packet(abp_uplink(FAKE_KEY, ADDR2, 2), at=1001.0)]
        result = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=pkts)
        self.assertEqual(result["adopted"], False)
        self.assertEqual(result["reason"], "multiple_matches")
        self.assertEqual(self.saved, {})          # ambiguous: register nothing

    async def test_bad_key_is_rejected_before_any_scan(self):
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, 2), at=1.0)
        result = await self.manager.adopt_by_key(DEV_EUI, "0123", frames=[pkt])    # not 32 hex
        self.assertEqual(result, {"adopted": False, "dev_eui": DEV_EUI, "reason": "bad_key"})

    async def test_counter_above_fcnt_gap_still_matches(self):
        # A device whose 16-bit counter is above _uplink_counter's gap guard still authenticates, because
        # adopt_by_key calls _data_mic directly rather than going through _uplink_counter.
        fcnt = _MAX_FCNT_GAP + 1          # 16385: still inside 16 bits, so the whole value is on the air
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, fcnt), at=2000.0)
        self.assertEqual(pkt["frame"]["fcnt"], fcnt)

        # Prove the point: the normal uplink path would reject this frame from a fresh (fcnt == -1) session.
        payload = bytes.fromhex(pkt["data"])
        self.assertIsNone(_uplink_counter(payload, {"fcnt": -1, "nwk_key": FAKE_KEY}))

        result = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[pkt])
        self.assertEqual(result["adopted"], True)
        self.assertEqual(result["dev_addr"], "26011F42")
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["address"], ADDR)

    async def test_high_lifetime_counter_beyond_low_half_still_matches(self):
        # A device whose true 32-bit uplink counter is past 0x3FFFF: only the low 16 bits are on the air, so the
        # high=0 fast path fails and adopt_by_key must fall back to the full 16-bit high-half search to match.
        true_fcnt = (0x0004 << 16) | 0x0005       # 0x40005 = 262149, well beyond the old fixed 0..0x3FFFF range
        pkt = heard_packet(abp_uplink(FAKE_KEY, ADDR, true_fcnt), at=3000.0)
        self.assertEqual(pkt["frame"]["fcnt"], 0x0005)       # only the low 16 bits are visible on the air
        result = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[pkt])
        self.assertEqual(result["adopted"], True)
        self.assertEqual(result["dev_addr"], "26011F42")
        self.assertEqual(self.saved["devices"][DEV_EUI]["active"]["address"], ADDR)


class UnadoptedCandidatesTests(_ManagerCase):
    async def test_lists_heard_addresses_newest_first_and_excludes_adopted(self):
        heard_a = heard_packet(abp_uplink(FAKE_KEY, ADDR, 2), at=1000.0, gateways=("gw-a", "gw-b"), rssi=-70)
        heard_b = heard_packet(abp_uplink(FAKE_KEY, ADDR2, 7), at=2000.0, frequency_hz=904_100_000)
        frames = [heard_a, heard_b]

        before = self.manager.unadopted_candidates(frames)
        self.assertEqual([row["dev_addr"] for row in before], ["14ABCDEF", "26011F42"])   # newest (at=2000) first
        a_row = next(row for row in before if row["dev_addr"] == "26011F42")
        self.assertEqual(a_row["gateways"], 2)        # two distinct gateways heard it

        adopted = await self.manager.adopt_by_key(DEV_EUI, FAKE_KEY, frames=[heard_a])
        self.assertTrue(adopted["adopted"])

        after = self.manager.unadopted_candidates(frames)
        self.assertEqual([row["dev_addr"] for row in after], ["14ABCDEF"])   # the adopted DevAddr is gone
        row = after[0]
        self.assertEqual(row["fcnt"], 7)
        self.assertEqual(row["frames"], 1)
        self.assertEqual(row["gateways"], 1)
        self.assertEqual(row["frequency_hz"], 904_100_000)
        self.assertEqual(row["last_seen"], 2000.0)

    async def test_repeated_uplinks_group_into_one_candidate(self):
        pkts = [heard_packet(abp_uplink(FAKE_KEY, ADDR2, 3), at=1000.0),
                heard_packet(abp_uplink(FAKE_KEY, ADDR2, 4), at=1500.0, gateways=("gw-x",), rssi=-40,
                             frequency_hz=904_300_000)]
        rows = self.manager.unadopted_candidates(pkts)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["dev_addr"], "14ABCDEF")
        self.assertEqual(row["frames"], 2)
        self.assertEqual(row["fcnt"], 4)              # the newest frame's counter
        self.assertEqual(row["last_seen"], 1500.0)
        self.assertEqual(row["frequency_hz"], 904_300_000)
        self.assertEqual(row["rssi"], -40)            # the newest frame's strongest copy
        self.assertEqual(row["gateways"], 2)          # distinct gateways across both frames: lilygo-sc, gw-x

    async def test_candidate_row_carries_undecrypted_detail_for_the_drawer(self):
        frame = abp_uplink(FAKE_KEY, ADDR, 5, port=2)
        pkt = heard_packet(frame, at=3000.0, gateways=("gw-a", "gw-b"), rssi=-61)
        rows = self.manager.unadopted_candidates([pkt])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["dev_addr"], "26011F42")
        self.assertEqual(row["first_seen"], 3000.0)
        self.assertEqual(row["snr"], 8.0)
        # the most recent frame's per-gateway signal, kept in order, for "Signal by gateway"
        self.assertEqual([h["gateway"] for h in row["heard"]], ["gw-a", "gw-b"])
        self.assertTrue(all(h["rssi"] == -61 and h["snr"] == 8.0 for h in row["heard"]))
        # the envelope the drawer shows — decrypted nothing, only what is readable in the clear
        lf = row["last_frame"]
        self.assertEqual(lf["type"], "Unconfirmed uplink")
        self.assertFalse(lf["confirmed"])
        self.assertEqual(lf["fport"], 2)
        self.assertEqual(lf["data"], frame.hex())     # the raw PHYPayload hex
        self.assertTrue(lf["frm_payload"])            # still-encrypted app payload, present
        self.assertEqual(len(lf["mic"]), 8)           # 4-byte MIC as hex


if __name__ == "__main__":
    unittest.main()
