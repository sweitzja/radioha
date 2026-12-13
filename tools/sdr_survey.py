"""Long survey of a frequency range with an RTL-SDR: where is there radio activity, how often, and what does it look like.

The SDR hops across the range in 1.6 MHz steps and listens about one second on each. Every transmission it sees is
logged (time, frequency, width, length, strength). A report with a ranked table and a heat map is rewritten as it goes.

    python sdr_survey.py --out C:/somewhere/survey --hours 8
    python sdr_survey.py --out C:/somewhere/survey --report        (rebuild the report from a finished or running survey)

Needs numpy and librtlsdr.dll (the one shipped with rtl_433 for Windows). No other packages.
Limits: each frequency is watched only about 1/50 of the time, so rare, short signals need a long run. A signal that
overloads the SDR ("clipped") splatters across its whole 2 MHz window; those events are marked and not ranked.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import json
import os
import struct
import time
import zlib
from pathlib import Path

import numpy as np

FS = 2_048_000
NFFT = 256                      # 8 kHz bins, 125 us frames
BIN_HZ = FS // NFFT
AVG = 4                         # frames averaged: 0.5 ms time step
DWELL_SAMPLES = 1 << 21         # 1.024 s
STEP_HZ = 1_600_000
EDGE_BINS = 12                  # ignored at each edge of the window
SUB_BINS = 8                    # bursts are found in 64 kHz sub-bands, then joined
THRESHOLD = 4.0                 # times the median power of the bin (6 dB)
GAP_FRAMES = 10                 # 5 ms of quiet ends a burst
SAVE_SNR_DB = 15.0
SAVE_PER_SLOT = 2
SAVE_MAX_SAMPLES = FS // 5      # 200 ms of signal per saved example
HEAT_MINUTES = 10
HEAT_HZ = 100_000
KNOWN = [(433.603, 0.15, "Lutron Caseta (433.603)"), (433.92, 0.05, "433.92 ISM remotes and sensors"),
         (433.898, 0.02, "WirelessTag-profile train found 2026-12-07 (433.898)"),
         (431.012, 0.03, "WirelessTag Base hub (431.012)"), (437.092, 0.03, "WirelessTag Garage hub (437.092)"),
         (390.0, 0.3, "garage door openers (390)"), (418.0, 0.2, "older remotes (418)"),
         (462.6, 0.2, "FRS/GMRS walkie-talkies"), (446.0, 4.0, "amateur radio 440-450"), (403.0, 3.0, "radiosondes 400-406")]


class Sdr:
    def __init__(self, dll_dir: str, gain_db: float) -> None:
        os.add_dll_directory(dll_dir)
        self.lib = ctypes.CDLL(str(Path(dll_dir) / "librtlsdr.dll"))
        self.lib.rtlsdr_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32]
        for name in ("rtlsdr_set_sample_rate", "rtlsdr_set_center_freq"):
            getattr(self.lib, name).argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        for name in ("rtlsdr_set_tuner_gain_mode", "rtlsdr_set_tuner_gain", "rtlsdr_set_agc_mode"):
            getattr(self.lib, name).argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.rtlsdr_get_tuner_gains.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        self.lib.rtlsdr_reset_buffer.argtypes = [ctypes.c_void_p]
        self.lib.rtlsdr_close.argtypes = [ctypes.c_void_p]
        self.lib.rtlsdr_read_sync.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        self.gain_db = gain_db
        self.dev = ctypes.c_void_p()
        self.buffer = (ctypes.c_ubyte * (DWELL_SAMPLES * 2))()
        self.open()

    def open(self) -> None:
        if self.lib.rtlsdr_open(ctypes.byref(self.dev), 0) != 0:
            raise RuntimeError("Could not open the RTL-SDR (is another program using it?)")
        self.lib.rtlsdr_set_sample_rate(self.dev, FS)
        self.lib.rtlsdr_set_agc_mode(self.dev, 0)
        self.lib.rtlsdr_set_tuner_gain_mode(self.dev, 1)
        gains = (ctypes.c_int * 64)()
        count = self.lib.rtlsdr_get_tuner_gains(self.dev, gains)
        choice = min(gains[:count], key=lambda g: abs(g - self.gain_db * 10)) if count > 0 else int(self.gain_db * 10)
        self.lib.rtlsdr_set_tuner_gain(self.dev, choice)
        self.gain_used = choice / 10

    def reopen(self) -> None:
        try:
            self.lib.rtlsdr_close(self.dev)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
        self.dev = ctypes.c_void_p()
        self.open()

    def read(self, centre_hz: int) -> tuple[np.ndarray, float]:
        """Tune and return one dwell of raw bytes (I, Q, I, Q...) and the time its first sample was taken."""
        self.lib.rtlsdr_set_center_freq(self.dev, centre_hz)
        self.lib.rtlsdr_reset_buffer(self.dev)
        got = ctypes.c_int(0)
        skip = (ctypes.c_ubyte * 131072)()                         # 32 ms for the tuner to settle
        self.lib.rtlsdr_read_sync(self.dev, skip, len(skip), ctypes.byref(got))
        started = time.time()
        total, size = 0, len(self.buffer)
        while total < size:
            chunk = min(262144, size - total)
            result = self.lib.rtlsdr_read_sync(self.dev, ctypes.byref(self.buffer, total), chunk, ctypes.byref(got))
            if result != 0 or got.value <= 0:
                raise RuntimeError(f"SDR read failed ({result})")
            total += got.value
        return np.frombuffer(self.buffer, dtype=np.uint8), started


def find_events(raw: np.ndarray, centre_hz: int, started: float) -> tuple[list[dict], np.ndarray, np.ndarray, np.ndarray, bool]:
    """Events in one dwell, plus per-bin active frame counts, strongest excess (dB) and noise level (dB)."""
    clipped = float(((raw == 0) | (raw == 255)).mean()) > 0.005
    data = raw.astype(np.float32) - 127.5
    iq = (data[0::2] + 1j * data[1::2]).reshape(-1, NFFT)
    spectrum = np.fft.fftshift(np.fft.fft(iq * np.hanning(NFFT).astype(np.float32), axis=1), axes=1)
    power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32)
    power = power.reshape(-1, AVG, NFFT).mean(axis=1)             # 0.5 ms frames
    median = np.median(power, axis=0) + 1e-6
    ratio = power / median
    ratio[:, :EDGE_BINS] = 0
    ratio[:, NFFT - EDGE_BINS:] = 0
    ratio[:, NFFT // 2 - 1:NFFT // 2 + 2] = 0                      # the SDR's own spike at the centre
    mask = ratio > THRESHOLD
    mask[1:] &= mask[:-1].copy() | np.roll(mask, -1, axis=0)[1:]   # keep cells with an active neighbour in time
    mask[0] = False
    frames = mask.shape[0]
    frame_s = AVG * NFFT / FS
    pieces = []
    for sub in range(NFFT // SUB_BINS):
        cols = slice(sub * SUB_BINS, (sub + 1) * SUB_BINS)
        active = np.flatnonzero(mask[:, cols].any(axis=1))
        if not len(active):
            continue
        breaks = np.flatnonzero(np.diff(active) > GAP_FRAMES)
        starts = np.concatenate(([active[0]], active[breaks + 1]))
        ends = np.concatenate((active[breaks], [active[-1]]))
        for first, last in zip(starts, ends):
            if last - first < 1:                                    # under 1 ms
                continue
            pieces.append([sub, int(first), int(last)])
    # Join pieces that overlap in time in neighbouring sub-bands: one wide signal.
    pieces.sort(key=lambda p: p[1])
    groups: list[dict] = []
    for sub, first, last in pieces:
        for group in groups:
            if group["last"] >= first - 2 and group["sub_lo"] - 1 <= sub <= group["sub_hi"] + 1:
                group["last"] = max(group["last"], last)
                group["sub_lo"], group["sub_hi"] = min(group["sub_lo"], sub), max(group["sub_hi"], sub)
                break
        else:
            groups.append({"first": first, "last": last, "sub_lo": sub, "sub_hi": sub})
    events = []
    for group in groups[:300]:
        rows = slice(group["first"], group["last"] + 1)
        cols = slice(group["sub_lo"] * SUB_BINS, (group["sub_hi"] + 1) * SUB_BINS)
        region_mask = mask[rows, cols]
        if region_mask.sum() < 4:
            continue
        excess = np.where(region_mask, ratio[rows, cols], 0)
        weight = excess.sum(axis=0)
        bins = np.arange(cols.start, cols.stop)
        used = bins[weight > 0]
        centre_bin = float((weight * bins).sum() / weight.sum())
        length_ms = (group["last"] - group["first"] + 1) * frame_s * 1000
        peak_db = float(10 * np.log10(excess.max()))
        if length_ms < 3 and peak_db < 20:                          # millisecond crackle (impulse noise) is everywhere
            continue
        events.append({
            "t": started + group["first"] * frame_s,
            "mhz": (centre_hz + (centre_bin - NFFT / 2 + 0.5) * BIN_HZ) / 1e6,
            "bw_khz": (used.max() - used.min() + 1) * BIN_HZ / 1000,
            "ms": (group["last"] - group["first"] + 1) * frame_s * 1000,
            "snr_db": float(10 * np.log10(excess.max())),
            "duty": float(region_mask.any(axis=1).mean()),
            "cut": group["first"] <= 1 or group["last"] >= frames - 2,
            "clipped": clipped,
            "first": group["first"], "last": group["last"],
        })
    return events, mask.sum(axis=0), 10 * np.log10(ratio.max(axis=0) + 1e-6), 10 * np.log10(median), clipped


def write_png(path: Path, rgb: np.ndarray) -> None:
    height, width, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[row].tobytes() for row in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def label(mhz: float) -> str:
    for centre, half, name in KNOWN:
        if abs(mhz - centre) <= half:
            return name
    return ""


def build_report(out: Path) -> None:
    state_file = out / "state.json"
    if not state_file.exists():
        return
    state = json.loads(state_file.read_text())
    lo, hi = state["lo_hz"], state["hi_hz"]
    events = []
    with open(out / "events.csv", newline="") as handle:
        for row in csv.DictReader(handle):
            events.append({"t": float(row["unix"]), "mhz": float(row["mhz"]), "bw": float(row["bw_khz"]), "ms": float(row["ms"]),
                           "snr": float(row["snr_db"]), "duty": float(row["duty"]), "cut": row["cut"] == "1",
                           "clipped": row["clipped"] == "1"})
    good = [e for e in events if not e["clipped"]]
    hours = max((state["updated"] - state["started"]) / 3600, 1e-6)
    # Cluster by frequency: events within 40 kHz of a cluster's running centre belong to it.
    clusters: list[dict] = []
    for event in sorted(good, key=lambda e: e["mhz"]):
        if clusters and event["mhz"] - clusters[-1]["hi"] <= 0.04:
            clusters[-1]["events"].append(event)
            clusters[-1]["hi"] = event["mhz"]
        else:
            clusters.append({"events": [event], "hi": event["mhz"]})
    rows = []
    for cluster in clusters:
        items = cluster["events"]
        snr = np.array([e["snr"] for e in items])
        best = items[int(snr.argmax())]
        times = sorted(e["t"] for e in items)
        dwells = len({round(t) for t in times})
        whole = [e["ms"] for e in items if not e["cut"]] or [e["ms"] for e in items]
        steady = float(np.mean([e["cut"] and e["ms"] > 900 for e in items]))
        rows.append({
            "mhz": float(np.average([e["mhz"] for e in items], weights=10 ** (snr / 10))),
            "count": len(items), "dwells": dwells, "snr_max": float(snr.max()), "snr_med": float(np.median(snr)),
            "ms_med": float(np.median(whole)), "ms_max": float(max(e["ms"] for e in items)),
            "bw_med": float(np.median([e["bw"] for e in items])), "bw_best": best["bw"],
            "first": times[0], "last": times[-1], "steady": steady,
            "span": (min(e["mhz"] for e in items), max(e["mhz"] for e in items)),
        })
    seen = np.array(state["obs_frames"], dtype=np.float64)
    per_slice_s = float(np.median(seen[seen > 0])) * AVG * NFFT / FS if (seen > 0).any() else 0
    clock = lambda t: time.strftime("%H:%M:%S", time.localtime(t))  # noqa: E731
    lines = [f"# SDR survey {lo / 1e6:.1f}-{hi / 1e6:.1f} MHz", "",
             f"Started {time.strftime('%Y-%m-%d %H:%M', time.localtime(state['started']))}, last update {clock(state['updated'])} "
             f"({hours:.1f} h, {state['cycles']} passes, gain {state['gain_db']} dB). "
             f"Each frequency was listened to for about {per_slice_s:.0f} s in total "
             f"({100 * per_slice_s / (hours * 3600):.1f}% of the time).", "",
             f"{len(events)} transmissions logged; {len(events) - len(good)} of them while the SDR was overloaded (not ranked). "
             f"Overloaded listens: {state['clipped_dwells']} of {state['dwells']}.", "",
             "## Where to look (ranked by how often something was heard)", "",
             "| Frequency MHz | Heard | In listens | Typical length | Longest | Width kHz | Strongest dB | First - last | Notes |",
             "|---|---|---|---|---|---|---|---|---|"]
    ranked = sorted(rows, key=lambda r: (-r["dwells"], -r["snr_max"]))
    for row in ranked[:60]:
        notes = [label(row["mhz"])]
        if row["steady"] > 0.6 and row["bw_med"] <= 24:
            notes.append("steady narrow carrier: may come from the SDR or the PC, not from the air")
        elif row["steady"] > 0.6:
            notes.append("on for whole listens: continuous transmitter")
        if row["span"][1] - row["span"][0] > 0.15:
            notes.append(f"spread {row['span'][0]:.3f}-{row['span'][1]:.3f}")
        lines.append(f"| {row['mhz']:.3f} | {row['count']} | {row['dwells']} | {row['ms_med']:.0f} ms | {row['ms_max']:.0f} ms | "
                     f"{row['bw_med']:.0f} | {row['snr_max']:.0f} | {clock(row['first'])} - {clock(row['last'])} | "
                     f"{'; '.join(n for n in notes if n)} |")
    if not ranked:
        lines.append("| (nothing yet) | | | | | | | | |")
    saved = sorted((out / "iq").glob("*.cu8")) if (out / "iq").exists() else []
    lines += ["", "\"Heard\" counts separate transmissions; \"In listens\" counts the one-second listens that contained any. "
              "Lengths are cut off when a transmission ran past the edge of a listen. Width is to the nearest 8 kHz.", "",
              f"## Saved examples ({len(saved)} files in `iq/`)", "",
              "Raw recordings of the strongest transmissions per 100 kHz, 2.048 MS/s. Try "
              "`rtl_433 -A -r <file>`; the file name carries the tuned frequency and the signal's own frequency.", "",
              "## Heat map", "", "`heatmap.png`: frequency left to right "
              f"({lo / 1e6:.0f} to {hi / 1e6:.0f} MHz, {HEAT_HZ // 1000} kHz per pixel column, drawn 2 px wide), "
              f"time top to bottom ({HEAT_MINUTES} minutes per row, drawn 6 px high). Dark = nothing heard; "
              "blue to yellow to red = share of the listening time with a signal. Grey = not listened to yet.", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    act, obs = np.array(state["heat_act"], dtype=np.float64), np.array(state["heat_obs"], dtype=np.float64)
    if act.size:
        share = np.where(obs > 0, act / np.maximum(obs, 1), -1)
        level = np.clip(np.log10(np.maximum(share, 1e-4)) / 4 + 1, 0, 1)      # 0.01% .. 100% on a log scale
        rgb = np.zeros(share.shape + (3,), dtype=np.uint8)
        rgb[..., 0] = np.clip(level * 3 - 1, 0, 1) * 255
        rgb[..., 1] = np.clip(1.5 - np.abs(level * 3 - 1.5), 0, 1) * 220
        rgb[..., 2] = np.clip(1 - np.abs(level * 3 - 0.8), 0, 1) * 255
        rgb[share == 0] = (12, 14, 20)
        rgb[share < 0] = (70, 70, 70)
        rgb = np.repeat(np.repeat(rgb, 6, axis=0), 2, axis=1)
        write_png(out / "heatmap.png", rgb)


def run(args: argparse.Namespace) -> None:
    out = Path(args.out)
    (out / "iq").mkdir(parents=True, exist_ok=True)
    lo, hi = int(args.lo * 1e6), int(args.hi * 1e6)
    usable = (NFFT - 2 * EDGE_BINS) * BIN_HZ
    first = lo + usable // 2
    centres = list(range(first, hi + STEP_HZ // 2, STEP_HZ))
    total_bins = (hi - lo) // BIN_HZ + 1
    obs = np.zeros(total_bins)
    act = np.zeros(total_bins)
    excess_max = np.full(total_bins, -30.0)
    heat_cols = (hi - lo) // HEAT_HZ + 1
    heat_rows = int(args.hours * 60 / HEAT_MINUTES) + 2
    heat_act, heat_obs = np.zeros((heat_rows, heat_cols)), np.zeros((heat_rows, heat_cols))
    saved: dict[int, list[tuple[float, Path]]] = {}
    sdr = Sdr(args.dll, args.gain)
    started = time.time()
    deadline = started + args.hours * 3600
    events_path = out / "events.csv"
    with open(events_path, "w", newline="") as handle:
        csv.writer(handle).writerow(["time", "unix", "mhz", "bw_khz", "ms", "snr_db", "duty", "cut", "clipped", "tuned_mhz"])
    cycles = dwells = clipped_dwells = failures = 0
    frames_per_dwell = DWELL_SAMPLES // NFFT // AVG
    print(f"survey {lo / 1e6}-{hi / 1e6} MHz, {len(centres)} windows, gain {sdr.gain_used} dB, until "
          f"{time.strftime('%H:%M', time.localtime(deadline))}", flush=True)
    while time.time() < deadline:
        shift = (cycles % 2) * (STEP_HZ // 2)                       # alternate passes cover each other's blind spots
        for centre in centres:
            if time.time() >= deadline:
                break
            tuned = centre - shift
            try:
                raw, when = sdr.read(tuned)
                failures = 0
            except Exception as err:  # noqa: BLE001 - keep the survey alive
                failures += 1
                print(f"{time.strftime('%H:%M:%S')} read error: {err}", flush=True)
                if failures > 20:
                    raise
                try:
                    sdr.reopen()
                except Exception as err2:  # noqa: BLE001
                    print(f"reopen failed: {err2}", flush=True)
                    time.sleep(10)
                continue
            events, bin_act, bin_excess, _noise, clipped = find_events(raw, tuned, when)
            dwells += 1
            clipped_dwells += clipped
            bins = (tuned - lo) // BIN_HZ + np.arange(NFFT) - NFFT // 2
            ok = (bins >= 0) & (bins < total_bins) & (np.arange(NFFT) >= EDGE_BINS) & (np.arange(NFFT) < NFFT - EDGE_BINS)
            ok[NFFT // 2 - 1:NFFT // 2 + 2] = False
            obs[bins[ok]] += frames_per_dwell
            if not clipped:
                act[bins[ok]] += bin_act[ok]
                excess_max[bins[ok]] = np.maximum(excess_max[bins[ok]], bin_excess[ok])
                row = min(heat_rows - 1, int((when - started) / (HEAT_MINUTES * 60)))
                cols = np.clip((bins[ok] * BIN_HZ) // HEAT_HZ, 0, heat_cols - 1)
                np.add.at(heat_obs[row], cols, frames_per_dwell)
                np.add.at(heat_act[row], cols, bin_act[ok])
            if events:
                with open(events_path, "a", newline="") as handle:
                    writer = csv.writer(handle)
                    for event in events:
                        writer.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(event["t"])), f"{event['t']:.3f}",
                                         f"{event['mhz']:.4f}", f"{event['bw_khz']:.0f}", f"{event['ms']:.1f}",
                                         f"{event['snr_db']:.1f}", f"{event['duty']:.2f}", int(event["cut"]),
                                         int(event["clipped"]), f"{tuned / 1e6:.4f}"])
                for event in events:
                    if event["clipped"] or event["snr_db"] < SAVE_SNR_DB:
                        continue
                    slot = int(event["mhz"] * 10)
                    kept = saved.setdefault(slot, [])
                    if len(kept) >= SAVE_PER_SLOT and event["snr_db"] <= min(k[0] for k in kept):
                        continue
                    a = max(0, event["first"] * AVG * NFFT - FS // 100)
                    b = min(DWELL_SAMPLES, a + SAVE_MAX_SAMPLES, (event["last"] + 1) * AVG * NFFT + FS // 100)
                    name = (f"g_{tuned / 1e6:.4f}M_2048k_sig{event['mhz']:.3f}_{time.strftime('%H%M%S', time.localtime(event['t']))}"
                            f"_{event['snr_db']:.0f}dB.cu8")
                    path = out / "iq" / name
                    path.write_bytes(raw[2 * a:2 * b].tobytes())
                    kept.append((event["snr_db"], path))
                    if len(kept) > SAVE_PER_SLOT:
                        kept.sort(key=lambda k: k[0])
                        kept.pop(0)[1].unlink(missing_ok=True)
        cycles += 1
        state = {"lo_hz": lo, "hi_hz": hi, "started": started, "updated": time.time(), "cycles": cycles, "dwells": dwells,
                 "clipped_dwells": int(clipped_dwells), "gain_db": sdr.gain_used, "obs_frames": obs.tolist(),
                 "act_frames": act.tolist(), "excess_max_db": np.round(excess_max, 1).tolist(),
                 "heat_act": heat_act.tolist(), "heat_obs": heat_obs.tolist()}
        tmp = out / "state.json.tmp"
        tmp.write_text(json.dumps(state))
        tmp.replace(out / "state.json")
        if cycles % 10 == 1:
            build_report(out)
            print(f"{time.strftime('%H:%M:%S')} pass {cycles}, {dwells} listens, {int(clipped_dwells)} overloaded", flush=True)
    build_report(out)
    print(f"finished: {cycles} passes, {dwells} listens", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--lo", type=float, default=387.0)
    parser.add_argument("--hi", type=float, default=464.0)
    parser.add_argument("--hours", type=float, default=8.0)
    parser.add_argument("--gain", type=float, default=19.7)
    parser.add_argument("--dll", default=str(Path.home() / "rtl_433"))
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args()
    if options.report:
        build_report(Path(options.out))
    else:
        run(options)
