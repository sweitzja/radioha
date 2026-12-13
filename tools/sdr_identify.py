"""Work out what a recorded radio burst is: modulation, symbol rate, deviation, preamble and raw bytes.

Reads .cu8 recordings (unsigned 8-bit I/Q, as saved by sdr_survey.py and rtl_433). The sample rate and tuned frequency
are taken from the file name (`..._433.5280M_2048k_...`), and `sig433.853` in the name says where the signal is.

    python sdr_identify.py ~/rtl_433/survey-20261207/iq            (a folder: writes identify.md there)
    python sdr_identify.py some.cu8 --rate 1000000 --centre 433.9
    python sdr_identify.py --selftest

How it works, for each file: find the strongest signal (or the one named), filter down to its own width, cut it into
bursts, then try readers in order: bare carrier, 2-FSK, on/off keying, BPSK/QPSK, chirp. A reader only reports bytes
when the signal is strong enough and its symbol timing is regular; noise and bare carriers must give no bytes.
Limits: nothing is decoded for 4-FSK, PSK or chirp (they are only named); Manchester and whitening are not undone;
a "bit" here is one symbol on the air. Needs numpy only.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

NFFT = 256
AVG = 4
KNOWN = [("2-FSK", 20283, "WirelessTag radio profile (20.28 kBd, as in the 433.898 train)"),
         ("2-FSK", 62500, "Lutron Clear Connect / Caseta rate (62.5 kBd)"),
         ("2-FSK", 38400, "common CC1101/RFM default (38.4 kBd)"),
         ("2-FSK", 9600, "common sensor rate (9.6 kBd)"), ("2-FSK", 4800, "common sensor rate (4.8 kBd)")]


def load(path: Path, rate: float | None, centre: float | None) -> tuple[np.ndarray, float, float, float | None]:
    name = path.name
    found = re.search(r"_([\d.]+)M_(\d+)k", name)
    if found:
        centre = centre or float(found.group(1))
        rate = rate or float(found.group(2)) * 1000
    if not rate or not centre:
        raise ValueError(f"{name}: give --rate and --centre (not in the file name)")
    hint = re.search(r"sig([\d.]+?)_", name)
    raw = np.fromfile(path, dtype=np.uint8).astype(np.float32) - 127.5
    z = (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)
    return z, rate, centre * 1e6, (float(hint.group(1)) * 1e6 if hint else None)


def locate(z: np.ndarray, fs: float, hint_hz: float | None) -> tuple[float, float, float] | None:
    """Offset (Hz) and width (Hz) of the signal to look at, and the noise power per sample over the whole band."""
    frames = len(z) // (NFFT * AVG)
    if frames < 8:
        return None
    window = np.hanning(NFFT).astype(np.float32)
    spec = np.fft.fftshift(np.fft.fft(z[:frames * AVG * NFFT].reshape(-1, NFFT) * window, axis=1), axes=1)
    power = (spec.real ** 2 + spec.imag ** 2).reshape(frames, AVG, NFFT).mean(axis=1)
    floor = np.percentile(power, 10, axis=0) * 2.1 + 1e-9          # about the median of pure noise
    ratio = power / floor
    bin_hz = fs / NFFT
    freqs = (np.arange(NFFT) - NFFT // 2) * bin_hz
    valid = np.ones(NFFT, dtype=bool)
    valid[:8] = valid[-8:] = False
    valid[NFFT // 2 - 1:NFFT // 2 + 2] = False
    top = np.percentile(ratio, 99, axis=0)
    top[~valid] = 0
    if hint_hz is not None:
        near = np.abs(freqs - hint_hz) <= 60e3
        if not near.any():
            return None
        col = int(np.flatnonzero(near)[np.argmax(top[near])])
    else:
        col = int(np.argmax(top))
    if top[col] < 6:
        return None
    active = ratio[:, max(0, col - 2):col + 3].max(axis=1) > 5
    if active.sum() < 2:
        return None
    mean = np.clip(power[active].mean(axis=0) - floor, 0, None)
    mean[~valid] = 0
    reach = np.abs(freqs - freqs[col]) <= 400e3
    peak = int(np.flatnonzero(reach)[np.argmax(mean[reach])])
    level = 0.03 * mean[peak]
    gap = max(2, int(170e3 / bin_hz))
    lo = hi = peak
    for step, limit in ((-1, -1), (1, NFFT)):
        edge, miss, at = peak, 0, peak + step
        while at != limit and reach[at] and miss <= gap:
            if mean[at] > level:
                edge, miss = at, 0
            else:
                miss += 1
            at += step
        if step < 0:
            lo = edge
        else:
            hi = edge
    width = max(freqs[hi] - freqs[lo] + 2 * bin_hz, 3 * bin_hz)
    noise = float(np.median(floor[valid])) / float((window ** 2).sum()) / 0.918
    return float((freqs[lo] + freqs[hi]) / 2), float(width), noise


def channelize(z: np.ndarray, fs: float, offset: float, width: float) -> tuple[np.ndarray, float]:
    """Shift the signal to 0 Hz, keep 1.2 times its width and lower the sample rate to about 4 times its width."""
    n = len(z) - len(z) % 2
    spectrum = np.fft.fft(z[:n])
    step = max(1, int(fs / (4 * width)))
    m = n // step
    m -= m % 2
    half = min(int(width * 0.6 * n / fs), m // 2 - 1)
    k0 = int(round(offset * n / fs))
    index = np.arange(-half, half + 1)
    taper = np.ones(len(index), dtype=np.float32)
    ramp = max(1, int(half * 0.15))
    edge = 0.5 - 0.5 * np.cos(np.pi * np.arange(ramp) / ramp)
    taper[:ramp], taper[-ramp:] = edge, edge[::-1]
    out = np.zeros(m, dtype=np.complex64)
    out[index % m] = spectrum[(k0 + index) % n] * taper
    return np.fft.ifft(out) * (m / n), fs * m / n


def smooth(values: np.ndarray, length: int) -> np.ndarray:
    return values if length <= 1 else np.convolve(values, np.ones(length, dtype=np.float32) / length, mode="same")


def split_bursts(y: np.ndarray, fs: float, noise: float) -> list[tuple[int, int]]:
    k = max(1, int(fs * 0.0002))
    power = smooth((y.real ** 2 + y.imag ** 2).astype(np.float32), k)
    on = np.flatnonzero(power > 4 * noise)
    if not len(on):
        return []
    breaks = np.flatnonzero(np.diff(on) > fs * 0.004)
    starts = np.concatenate(([on[0]], on[breaks + 1]))
    ends = np.concatenate((on[breaks], [on[-1]]))
    return [(int(a), int(b) + 1) for a, b in zip(starts, ends) if b - a >= fs * 0.0008]


def line_share(values: np.ndarray) -> tuple[float, int]:
    """Share of the power sitting in one narrow spectral line, and where it is."""
    spectrum = np.abs(np.fft.fft(values * np.hanning(len(values)))) ** 2
    peak = int(np.argmax(spectrum))
    around = np.arange(peak - 2, peak + 3) % len(spectrum)
    return float(spectrum[around].sum() / (spectrum.sum() + 1e-12)), peak


def symbols(stream: np.ndarray) -> tuple[float, float, str, np.ndarray]:
    """Symbol length in samples, how irregular the timing is (0 good, 0.25 random), bits, and the run lengths."""
    level = stream > 0
    edges = np.flatnonzero(np.diff(level.astype(np.int8)))
    if len(edges) < 6:
        return 0.0, 1.0, "", np.array([])
    runs = np.diff(np.concatenate(([-1], edges, [len(level) - 1]))).astype(np.float64)
    values = np.concatenate(([level[0]], level[edges + 1]))
    unit = np.percentile(runs[runs >= 2], 15) if (runs >= 2).any() else 0
    if unit < 2:
        return 0.0, 1.0, "", runs
    keep_runs, keep_values = [runs[0]], [values[0]]
    for run, value in zip(runs[1:], values[1:]):                  # glitches join the run before them
        if run < 0.4 * unit or value == keep_values[-1]:
            keep_runs[-1] += run
        else:
            keep_runs.append(run)
            keep_values.append(value)
    runs, values = np.array(keep_runs), np.array(keep_values)
    inner = runs[1:-1] if len(runs) > 4 else runs
    for _ in range(4):
        count = np.round(inner / unit)
        use = (count >= 1) & (count <= 6)
        if use.sum() < 4:
            return 0.0, 1.0, "", runs
        unit = inner[use].sum() / count[use].sum()
    count = np.round(inner / unit)
    use = (count >= 1) & (count <= 6)
    jitter = float(np.mean(np.abs(inner[use] / unit - count[use]))) if use.any() else 1.0
    if use.mean() < 0.8:
        jitter = max(jitter, 0.3)
    bits = "".join(("1" if value else "0") * int(max(1, min(64, round(run / unit)))) for run, value in zip(runs, values))
    return float(unit), jitter, bits, runs


def preamble(bits: str) -> tuple[int, int]:
    """Start and end of the longest run of alternating bits."""
    best, start = (0, 0), 0
    for at in range(1, len(bits) + 1):
        if at == len(bits) or bits[at] == bits[at - 1]:
            if at - start > best[1] - best[0]:
                best = (start, at)
            start = at
    return best


def to_hex(bits: str) -> str:
    bits = bits[:len(bits) - len(bits) % 8]
    return "".join(f"{int(bits[i:i + 8], 2):02x}" for i in range(0, len(bits), 8))


def widths(runs: np.ndarray, fs: float) -> str:
    groups: list[list[float]] = []
    for run in sorted(runs):
        if groups and run <= groups[-1][0] * 1.3:
            groups[-1].append(run)
        else:
            groups.append([run])
    groups = sorted((g for g in groups if len(g) >= max(2, len(runs) // 12)), key=len, reverse=True)[:3]
    return "/".join(f"{np.median(g) / fs * 1e6:.0f}" for g in sorted(groups, key=np.median))


def read_burst(seg: np.ndarray, fs: float, noise: float) -> dict:
    amp = smooth(np.abs(seg).astype(np.float32), 3)
    high = float(np.percentile(amp, 90))
    strong = np.flatnonzero(amp > 0.5 * high)
    seg, amp = seg[strong[0]:strong[-1] + 1], amp[strong[0]:strong[-1] + 1]
    snr = 10 * np.log10(max(high ** 2 / (noise + 1e-12), 1e-6))
    result = {"ms": len(seg) / fs * 1000, "snr": snr, "mod": "unknown", "baud": 0.0, "dev": 0.0, "offset": 0.0, "bits": "",
              "conf": 0.0, "note": ""}
    if len(seg) < 48 or snr < 6:
        result["mod"] = "too weak or short"
        return result
    strength = float(np.clip((snr - 6) / 10, 0, 1))
    step = seg[1:] * np.conj(seg[:-1])
    freq = smooth(np.angle(step).astype(np.float32), 3) * fs / (2 * np.pi)
    result["offset"] = float(np.median(freq))
    low_share = float(np.mean(amp < 0.35 * high))
    if low_share > 0.15:                                             # the carrier is switched on and off
        unit, jitter, bits, runs = symbols(amp - 0.5 * high)
        on = amp > 0.5 * high
        edges = np.flatnonzero(np.diff(on.astype(np.int8)))
        lengths = np.diff(edges)
        first_on = not on[0]
        marks, spaces = (lengths[0::2], lengths[1::2]) if first_on else (lengths[1::2], lengths[0::2])
        result["note"] = f"on {widths(marks, fs)} us, off {widths(spaces, fs)} us"
        if unit and jitter < 0.15 and len(bits) >= 16:
            result.update(mod="OOK", baud=fs / unit, bits=bits, conf=strength * float(np.clip((0.25 - jitter) / 0.2, 0, 1)))
        else:
            result.update(mod="irregular on/off pulses", conf=strength * 0.5)
            result["note"] += "; not whole symbols: pulse-width coding or noise, try rtl_433 -A"
        return result
    share, _ = line_share(seg)
    if share > 0.7:
        result.update(mod="bare carrier", conf=strength)
        return result
    lo, hi = np.percentile(freq, [10, 90])
    for _ in range(12):
        upper = freq > (lo + hi) / 2
        if upper.all() or not upper.any():
            break
        lo, hi = float(freq[~upper].mean()), float(freq[upper].mean())
    upper = freq > (lo + hi) / 2
    spread = float(np.sqrt((freq[upper].var() * upper.sum() + freq[~upper].var() * (~upper).sum()) / len(freq))) + 1e-9
    two_level = (hi - lo) / (2 * spread) if 0.1 < upper.mean() < 0.9 else 0
    unit, jitter, bits, _runs = symbols(freq - (lo + hi) / 2)
    regular = bool(unit) and jitter < 0.15 and len(bits) >= 16
    if two_level > 2.0 or (regular and two_level > 1.2):
        result.update(mod="2-FSK", dev=(hi - lo) / 2, offset=(lo + hi) / 2)
        inner_hi, inner_lo = freq[upper], freq[~upper]
        if regular:
            result.update(baud=fs / unit, bits=bits, conf=strength * float(np.clip((0.25 - jitter) / 0.2, 0, 1)))
        else:
            split = [abs(np.percentile(part, 85) - np.percentile(part, 15)) / (2 * np.std(part) + 1e-9) for part in (inner_hi, inner_lo)]
            result["note"] = "two frequencies but no regular symbol timing" + (" (may be 4-FSK)" if min(split) > 1.2 else "")
            result["conf"] = strength * 0.3
        return result
    unit_vector = seg / (np.abs(seg) + 1e-9)
    if line_share(unit_vector ** 2)[0] > 0.4:
        result.update(mod="BPSK (not decoded)", conf=strength * 0.6)
    elif line_share(unit_vector ** 4)[0] > 0.25:
        result.update(mod="QPSK (not decoded)", conf=strength * 0.5)
    else:
        slope = np.diff(smooth(freq, 8))
        typical = np.median(slope)
        steady = float(np.mean(np.abs(slope - typical) < 0.5 * abs(typical) + 1e-9))
        if steady > 0.6 and np.ptp(freq) > 0.3 * fs / 4:
            result.update(mod="chirp, LoRa-like (not decoded)", conf=strength * 0.5)
        else:
            result.update(mod="unknown, constant level", note=f"frequency spread {spread / 1000:.1f} kHz")
    return result


def identify(z: np.ndarray, fs: float, hint_hz: float | None) -> tuple[dict | None, list[dict]]:
    place = locate(z, fs, hint_hz)
    if place is None:
        return None, []
    offset, width, noise_per_sample = place
    y, fs2 = channelize(z, fs, offset, width)
    noise = noise_per_sample * min(1.0, 1.2 * width / fs)
    bursts = []
    for start, end in split_bursts(y, fs2, noise)[:60]:
        burst = read_burst(y[start:end], fs2, noise)
        burst["at_ms"] = start / fs2 * 1000
        bursts.append(burst)
    return {"offset": offset, "width": width, "fs2": fs2}, bursts


def describe(bursts: list[dict]) -> dict:
    """One line for a file: the commonest reading among its bursts."""
    good = [b for b in bursts if b["mod"] != "too weak or short"]
    if not good:
        return {"mod": "nothing readable", "count": len(bursts)}
    mod = Counter(b["mod"] for b in good).most_common(1)[0][0]
    same = [b for b in good if b["mod"] == mod]
    rated = [b for b in same if b["baud"]]
    best = max(same, key=lambda b: (b["conf"], len(b["bits"])))
    out = {"mod": mod, "count": len(good), "same": len(same), "conf": float(np.median([b["conf"] for b in same])),
           "snr": float(np.median([b["snr"] for b in same])), "ms": float(np.median([b["ms"] for b in same])),
           "baud": float(np.median([b["baud"] for b in rated])) if rated else 0.0,
           "dev": float(np.median([b["dev"] for b in same])), "offset": float(np.median([b["offset"] for b in same])),
           "note": best["note"], "bits": "", "hex": "", "pre": 0, "repeat": 0, "gap_ms": 0.0, "nbits": 0}
    if len(same) > 1:
        out["gap_ms"] = float(np.median(np.diff([b["at_ms"] for b in same])))
    readable = [b for b in rated if b["conf"] >= 0.5 and len(b["bits"]) >= 16]
    if readable:
        frames = Counter(b["bits"] for b in readable)
        bits, repeat = frames.most_common(1)[0]
        if repeat == 1:
            bits = max(readable, key=lambda b: b["conf"])["bits"]
        a, b = preamble(bits)
        out.update(bits=bits, nbits=len(bits), repeat=repeat, pre=b - a if b - a >= 8 else 0,
                   hex=to_hex(bits[b:]) if b - a >= 8 else to_hex(bits))
    return out


def known(mod: str, baud: float) -> str:
    for kind, rate, name in KNOWN:
        if mod == kind and baud and abs(baud - rate) / rate < 0.03:
            return name
    return ""


def run_folder(paths: list[Path], rate: float | None, centre: float | None, out: Path | None) -> None:
    rows = []
    for path in paths:
        try:
            z, fs, fc, hint = load(path, rate, centre)
            where, bursts = identify(z, fs, hint - fc if hint else None)
        except Exception as err:  # noqa: BLE001 - one bad file must not stop the rest
            print(f"{path.name}: {err}")
            continue
        if where is None:
            rows.append((path.name, fc, None, {"mod": "no signal found", "count": 0}))
            continue
        rows.append((path.name, fc + where["offset"], where, describe(bursts)))
    rows.sort(key=lambda row: row[1])
    lines = ["# What the recordings are", "",
             "Read by `tools/sdr_identify.py`. Confidence 0-1 combines signal strength and how regular the symbol timing is; "
             "bytes are only shown at 0.5 or more. A \"bit\" is one symbol on the air (Manchester and whitening are not undone). "
             "Bytes start after the preamble when one is found.", "",
             "| MHz | Kind | Rate | Deviation | Width kHz | Bursts | Length | Every | SNR dB | Conf | Bits | Bytes (hex) | Notes | File |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, mhz, where, d in rows:
        if "conf" not in d:
            lines.append(f"| {mhz / 1e6:.3f} | {d['mod']} | | | | {d['count']} | | | | | | | | {name} |")
            continue
        notes = "; ".join(n for n in (known(d["mod"], d["baud"]), d["note"],
                                       f"same frame x{d['repeat']}" if d["repeat"] > 1 else "",
                                       f"{d['pre']}-bit preamble" if d["pre"] else "") if n)
        lines.append(f"| {(mhz + (d['offset'] if d['mod'] == '2-FSK' else 0)) / 1e6:.3f} | {d['mod']} | "
                     f"{d['baud'] / 1000:.2f} kBd |" if d["baud"] else f"| {mhz / 1e6:.3f} | {d['mod']} | |")
        lines[-1] += (f" {'+-%.0f kHz' % (d['dev'] / 1000) if d['dev'] else ''} | {where['width'] / 1000:.0f} | {d['same']}/{d['count']} | "
                      f"{d['ms']:.1f} ms | {'%.1f ms' % d['gap_ms'] if d['gap_ms'] else ''} | {d['snr']:.0f} | {d['conf']:.2f} | "
                      f"{d['nbits'] or ''} | {d['hex'][:64]} | {notes} | {name} |")
    text = "\n".join(lines) + "\n"
    if out:
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)


def selftest() -> int:
    rng = np.random.default_rng(1)
    fs, n = 2_048_000.0, 400_000
    payload = "10101010" * 4 + "0010110111010100" + "".join(rng.choice(["0", "1"], 96))

    def noise() -> np.ndarray:
        return (rng.normal(0, 1, n) + 1j * rng.normal(0, 1, n)) * 2.0

    def place(wave: np.ndarray, offset: float, amplitude: float) -> np.ndarray:
        out = noise()
        start = 60_000
        t = np.arange(len(wave)) / fs
        out[start:start + len(wave)] += amplitude * wave * np.exp(2j * np.pi * offset * t)
        return out.astype(np.complex64)

    def fsk(baud: float, dev: float) -> np.ndarray:
        sps = fs / baud
        idx = (np.arange(int(len(payload) * sps)) / sps).astype(int)
        f = np.array([dev if c == "1" else -dev for c in payload])[idx]
        return np.exp(2j * np.pi * np.cumsum(f) / fs)

    def ook(baud: float) -> np.ndarray:
        sps = fs / baud
        idx = (np.arange(int(len(payload) * sps)) / sps).astype(int)
        return np.array([1.0 if c == "1" else 0.0 for c in payload])[idx].astype(complex)

    def bpsk(baud: float) -> np.ndarray:
        sps = fs / baud
        idx = (np.arange(int(len(payload) * sps)) / sps).astype(int)
        return np.array([1.0 if c == "1" else -1.0 for c in payload])[idx].astype(complex)

    cases = [("2-FSK 20 kBd +-50 kHz", place(fsk(20000, 50000), 300e3, 30), "2-FSK", 20000, True),
             ("2-FSK 4.8 kBd +-10 kHz, weak", place(fsk(4800, 10000), -420e3, 6), "2-FSK", 4800, True),
             ("OOK 2 kBd", place(ook(2000), 250e3, 30), "OOK", 2000, True),
             ("bare carrier", place(np.ones(120_000, dtype=complex), -200e3, 30), "bare carrier", 0, False),
             ("BPSK 10 kBd", place(bpsk(10000), 200e3, 30), "BPSK (not decoded)", 0, False),
             ("noise only", noise().astype(np.complex64), None, 0, False)]
    failed = 0
    for name, z, want, baud, want_bits in cases:
        where, bursts = identify(z, fs, None)
        d = describe(bursts) if where else {"mod": None, "baud": 0, "bits": ""}
        ok = d["mod"] == want or (want is None and d["mod"] in (None, "nothing readable"))
        if baud:
            ok &= abs(d.get("baud", 0) - baud) / baud < 0.02
        if want_bits:
            ok &= payload[40:] in d.get("bits", "")
        else:
            ok &= not d.get("bits")
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {d['mod']}, {d.get('baud', 0):.0f} Bd, {len(d.get('bits', ''))} bits")
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?")
    parser.add_argument("--rate", type=float)
    parser.add_argument("--centre", type=float, help="tuned frequency in MHz")
    parser.add_argument("--selftest", action="store_true")
    options = parser.parse_args()
    if options.selftest:
        sys.exit(selftest())
    target = Path(options.path)
    if target.is_dir():
        run_folder(sorted(target.glob("*.cu8")), options.rate, options.centre, target.parent / "identify.md")
    else:
        run_folder([target], options.rate, options.centre, None)
