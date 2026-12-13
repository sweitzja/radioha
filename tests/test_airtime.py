"""Live channel view: bins from the gateway become a trace, bursts and busy statistics."""
import unittest

import loader  # noqa: F401
from radioha import airtime


def encode(levels):
    return "".join(f"{round((peak + 160) * 2):02x}{round((mean + 160) * 2):02x}" for peak, mean in levels)


class AirtimeTest(unittest.TestCase):
    def test_bins_decode_and_reject_bad_input(self):
        self.assertEqual(airtime.decode_bins(encode([(-60, -100.5), (-110, -111)])), [(-60, -100.5), (-110, -111)])
        for bad in ("abc", "zzzz", None, "00" * 201):
            self.assertEqual(airtime.decode_bins(bad), [])

    def feed(self, watch, levels, t0, now):
        return watch.add(t0, t0 + 10 * (len(levels) - 1), levels, now)

    def test_burst_is_found_timed_and_named_by_its_packet(self):
        watch = airtime.Watch(433.6028, listening=True)
        quiet = [(-108.0, -110.0)] * 20
        self.feed(watch, quiet, 0, 1000.19)                       # floor settles at -110, threshold -102
        burst = quiet[:5] + [(-62.0, -70.0)] * 4 + quiet[:11]
        watch.note_packet(1000.30, 22, "Office Pico", "lutron_caseta", "Button press", -63)
        out = self.feed(watch, burst, 200, 1000.39)
        self.assertEqual((len(out["points"]), out["bursts"]), (20, []))      # shown once its packet had time to arrive
        out = self.feed(watch, quiet, 400, 1000.79)
        (found,) = out["bursts"]
        self.assertEqual((found["ms"], found["peak"], found["bytes"], found["source"], found["packets"]),
                         (30, -62.0, 22, "Office Pico", 1))
        self.assertAlmostEqual(found["t"], 1000.25, places=2)
        stats = out["stats"]
        self.assertEqual((stats["floor"], stats["threshold"]), (-110.0, -102.0))
        self.assertAlmostEqual(stats["busy"], 100 * 4 / 60, places=1)

    def test_packets_in_a_train_each_go_to_their_own_burst(self):
        watch = airtime.Watch(433.6028, listening=True)
        quiet, loud = [(-108.0, -110.0)], [(-60.0, -70.0)]
        self.feed(watch, quiet * 20, 0, 500.19)
        train = (quiet * 2 + loud * 2 + quiet * 6) * 3            # bursts end at 0.23, 0.33 and 0.43 s
        for index, when in enumerate((500.25, 500.35)):            # the third burst is not decoded
            watch.note_packet(when, 22, f"Pico {index}", "lutron_caseta", "Button press", -60)
        self.feed(watch, train, 200, 500.49)
        out = self.feed(watch, quiet * 20, 500, 501.0)
        self.assertEqual([(row["source"], row["packets"]) for row in sorted(out["bursts"], key=lambda row: row["t"])],
                         [("Pico 0", 1), ("Pico 1", 1), (None, 0)])

    def test_weak_packet_is_listed_without_a_burst_and_repeats_are_ignored(self):
        watch = airtime.Watch(915.0, listening=True)
        quiet = [(-118.0, -120.0)] * 10
        self.feed(watch, quiet, 0, 50.09)
        watch.note_packet(50.2, 14, None, "makerfabs", "Soil reading", -119)
        self.assertEqual(self.feed(watch, quiet, 100, 50.19)["bursts"], [])
        self.assertEqual(self.feed(watch, quiet, 100, 50.3)["points"], [])     # the same batch again
        out = self.feed(watch, quiet, 1800, 51.89)
        (row,) = out["bursts"]
        self.assertEqual((row["weak"], row["bytes"], row["ms"], row["peak"]), (True, 14, None, -119))

    def test_parked_watch_does_not_claim_packets_and_old_points_expire(self):
        watch = airtime.Watch(433.92, listening=False)
        watch.note_packet(1.0, 9, "x", "lutron_caseta", None, -50)
        self.feed(watch, [(-100.0, -105.0)] * 5, 0, 10.04)
        self.feed(watch, [(-100.0, -105.0)] * 5, 100000, 110.04)
        view = watch.view(110.04)
        self.assertEqual((len(view["points"]), view["bursts"]), (5, []))


    def test_failed_checksum_marks_its_burst_and_stray_rejects_are_dropped(self):
        watch = airtime.Watch(433.6028, listening=True)
        quiet, loud = [(-108.0, -110.0)], [(-70.0, -80.0)]
        self.feed(watch, quiet * 20, 0, 700.19)
        watch.note_reject(700.26, "lutron_caseta", "checksum", "88" * 24, -71)
        watch.note_reject(703.0, "lutron_caseta", "framing", "00", -100)       # noise: no burst near it
        self.feed(watch, quiet * 2 + loud * 2 + quiet * 16, 200, 700.39)
        out = self.feed(watch, quiet * 20, 400, 701.0)
        (found,) = out["bursts"]
        self.assertEqual((found["packets"], found["failed"], found["reason"], found["protocol"], found["bytes"]),
                         (0, 1, "checksum", "lutron_caseta", None))
        out = self.feed(watch, quiet * 20, 4800, 705.0)
        self.assertEqual((out["bursts"], len(watch.bursts)), ([], 1))

    def test_export_holds_every_frame_with_its_header(self):
        import csv, io, struct
        watch = airtime.Watch(433.6028, listening=True)
        quiet, loud = [(-108.0, -110.0)], [(-60.0, -70.0)]
        self.feed(watch, quiet * 20, 0, 900.19)
        watch.note_packet(900.25, 22, "Office Pico", "lutron_caseta", "on press", -61, "88 01 " + "aa " * 19 + "bb")
        watch.note_reject(900.35, "lutron_caseta", "checksum", "89" * 24, -62)
        self.feed(watch, (quiet * 2 + loud * 2 + quiet * 6) * 2 + quiet * 10, 200, 900.49)
        self.feed(watch, quiet * 20, 600, 901.2)
        files = watch.export()
        data = files["capture.pcapng"]
        self.assertEqual(struct.unpack("<II", data[:8])[0], 0x0A0D0D0A)
        blocks, at = [], 0
        while at < len(data):                                      # every block is framed by its own length
            kind, size = struct.unpack("<II", data[at:at + 8])
            self.assertEqual(struct.unpack("<I", data[at + size - 4:at + size])[0], size)
            blocks.append((kind, data[at + 8:at + size - 4]))
            at += size
        self.assertEqual([kind for kind, _ in blocks], [0x0A0D0D0A, 1, 6, 6])
        self.assertEqual(struct.unpack("<H", blocks[1][1][:2])[0], 147)
        frames = []
        for _, body in blocks[2:]:
            _, high, low, length, _ = struct.unpack("<IIIII", body[:20])
            frames.append((((high << 32) | low) / 1e6, body[20:20 + length]))
        (t_ok, ok), (t_bad, bad) = frames
        self.assertEqual(struct.unpack(">2sBBBbIH", ok[:12]), (b"RH", 1, 1, 3, -61, 433603, 10))
        self.assertEqual((len(ok) - 12, ok[12:14]), (22, bytes.fromhex("8801")))
        self.assertEqual((bad[4], len(bad) - 12), (2, 24))
        self.assertAlmostEqual(t_ok, 900.22, places=2)
        self.assertAlmostEqual(t_bad, 900.32, places=2)
        rows = list(csv.DictReader(io.StringIO(files["bursts.csv"].decode())))
        self.assertEqual([(row["result"], row["source"]) for row in rows], [("decoded", "Office Pico"), ("failed checksum", "")])
        self.assertEqual(len(files["signal.csv"].splitlines()), 1 + 70)
        self.assertEqual([row["result"] for row in csv.DictReader(io.StringIO(files["packets.csv"].decode()))],
                         ["decoded", "failed checksum"])


    def test_pulse_capture_arrives_in_pieces_marks_its_burst_and_exports_for_rtl_433(self):
        watch = airtime.Watch(433.3, listening=False)
        quiet, loud = [(-108.0, -110.0)], [(-60.0, -70.0)]
        self.feed(watch, quiet * 20, 0, 300.19)
        # Edges: 2 ms of quiet before the burst, then pulse 400 / gap 800, pulse 400 / gap 400, pulse 1200 us.
        edges = [(0, 2000), (1, 400), (0, 800), (1, 400), (0, 400), (1, 1200)]
        words = "".join(f"{(level << 15) | micros:04x}" for level, micros in edges)
        watch.note_pulses(300.3, 1, 220, 0, 6, "ook", words[:16])
        self.assertEqual(len(watch.pulses), 0)
        watch.note_pulses(300.31, 1, 220, 4, 6, "ook", words[16:])
        watch.note_pulses(300.32, 2, 400, 3, 6, "ook", words[:8])            # a capture whose first piece was lost
        (capture,) = watch.pulses
        self.assertEqual((capture["pairs"], capture["modulation"]), ([(400, 800), (400, 400), (1200, 30000)], "ook"))
        self.assertAlmostEqual(capture["t"], 300.22, places=2)
        self.feed(watch, quiet * 2 + loud * 2 + quiet * 16, 200, 300.39)
        out = self.feed(watch, quiet * 20, 400, 301.0)
        (found,) = out["bursts"]
        self.assertEqual((found["pulses"], out["stats"]["captures"]), (3, 1))
        files = watch.export()
        text = files["pulses.ook"].decode().splitlines()
        self.assertEqual(text[:3], [";pulse data", ";version 1", ";timescale 1us"])
        self.assertIn(";ook 3 pulses", text)
        self.assertIn(";freq1 433300000", text)
        self.assertEqual(text[-4:], ["400 800", "400 400", "1200 30000", ";end"])
        self.assertEqual(len([name for name in files if name.startswith("pulses/")]), 1)


if __name__ == "__main__":
    unittest.main()
