"""Live view of one radio channel: signal level over time, bursts, and how busy the channel is.

The gateway parks on one frequency (or stays on the channel it is already receiving) and streams signal-level bins.
Each bin is four hex digits: the strongest and the average level in that bin, in half-dBm above -160 dBm.
"""

from __future__ import annotations

import csv
import io
import struct
import time
from bisect import bisect_left
from collections import deque

WINDOW_S = 60          # how much history the view and its statistics cover
MAX_SECONDS = 120      # longest watch one request can ask the gateway for
MARGIN_DB = 8          # a bin is "busy" when its strongest level is this far above the noise floor
END_QUIET_BINS = 2     # quiet bins that end a burst
MAX_BURSTS = 40
# A decoded packet is reported right after its burst ends. It goes to the one burst whose end is nearest in time.
PACKET_EARLY_S = 0.15  # the packet may be reported this long before the burst's measured end
PACKET_LATE_S = 0.3    # ... or this long after it
MATCH_AFTER_S = 0.3    # wait this long after a packet, so the bursts around it have all ended
SETTLE_S = 0.45        # a finished burst is shown only after this long, once its packets had time to arrive
PACKET_ALONE_S = 1.5   # a decoded packet with no burst is listed on its own after this long
HISTORY_S = 300        # how much signal-level history a capture export holds
CAPTURE_MAX = 2000     # packets and bursts a capture export holds
PULSE_MAX = 300        # pulse captures (one per burst on a parked channel) a capture export holds
PULSE_EDGES_MAX = 4096
PULSE_WAIT_S = 2.0     # how long a pulse capture waits for its burst to be found
# Capture file: one record per frame, link type "user 0", each starting with this 12-byte header:
#   "RH", version 1, protocol id, flags (1 = checksum good, 2 = matched to a burst), signal dBm (signed),
#   frequency in kHz (4 bytes), burst length in ms (2 bytes, ffff = not known). All big-endian. radioha.lua reads it.
CAPTURE_PROTOCOLS = {"lutron_caseta": 1, "wirelesstag": 2, "makerfabs": 3}
REASONS = {"checksum": "failed checksum", "framing": "broken framing", "pairing": "pairing packet, not decoded",
           "cut_short": "signal ended early", "timeout": "no valid end found"}


def decode_bins(text: str) -> list[tuple[float, float]]:
    """Turn the gateway's hex string into (strongest, average) levels in dBm. Bad input gives no bins."""
    if not isinstance(text, str) or len(text) % 4 or len(text) > 400:
        return []
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        return []
    return [(raw[i] / 2 - 160, raw[i + 1] / 2 - 160) for i in range(0, len(raw), 2)]


class Watch:
    """History and statistics for one watched channel."""

    def __init__(self, mhz: float, listening: bool) -> None:
        self.mhz = mhz
        self.listening = listening      # True: the radio keeps decoding packets on this channel while it is watched
        self.points: deque[tuple[float, float, float]] = deque()   # (time, strongest dBm, average dBm)
        self.bursts: deque[dict] = deque(maxlen=MAX_BURSTS)
        self.floor: float | None = None
        self._origin: float | None = None      # wall-clock time of the gateway's "0 ms"
        self._last_ms = -1
        self._open: dict | None = None
        self._quiet = 0
        self._packets: list[dict] = []         # decoded and rejected frames not yet matched to a burst
        self.history: deque[tuple[float, float, float]] = deque()  # like points, but HISTORY_S long, for export
        self.capture: deque[dict] = deque(maxlen=CAPTURE_MAX)      # every frame the gateway reported, for export
        self.log: deque[dict] = deque(maxlen=CAPTURE_MAX)          # every burst, for export
        self._settling: list[dict] = []        # finished bursts not yet shown
        self._burst_seq = 0
        self.pulses: deque[dict] = deque(maxlen=PULSE_MAX)         # finished pulse captures, for export
        self._pulse_parts: dict[int, dict] = {}                    # captures still arriving in pieces
        self._pulse_wait: list[dict] = []                          # finished captures not yet shown on a burst

    @property
    def threshold(self) -> float | None:
        return None if self.floor is None else self.floor + MARGIN_DB

    def add(self, t0: int, t1: int, bins: list[tuple[float, float]], now: float) -> dict:
        """Add one batch of bins covering gateway times t0..t1 (ms). Returns what is new, for the panel."""
        changed: dict[int, dict] = {}
        points: list[list[float]] = []
        if bins and 0 <= t0 <= t1 and t0 > self._last_ms:
            self._last_ms = t1
            # Events arrive late by a varying amount. The smallest delay seen gives the best clock offset.
            origin = now - t1 / 1000
            self._origin = origin if self._origin is None else min(self._origin, origin)
            step = (t1 - t0) / (len(bins) - 1) if len(bins) > 1 else 0
            for index, (peak, mean) in enumerate(bins):
                when = self._origin + (t0 + index * step) / 1000
                self.points.append((when, peak, mean))
                self.history.append((when, peak, mean))
                points.append([round(when, 3), peak, mean])
                self._detect(when, peak)
            while self.points and self.points[0][0] < now - WINDOW_S:
                self.points.popleft()
            while self.history and self.history[0][0] < now - HISTORY_S:
                self.history.popleft()
            levels = sorted(point[2] for point in self.points)
            self.floor = levels[len(levels) // 10]
        self._match(now, changed)
        return {"points": points, "bursts": list(changed.values()), "stats": self.stats(now)}

    def _detect(self, when: float, peak: float) -> None:
        threshold = self.threshold
        if threshold is not None and peak >= threshold:
            if self._open is None:
                self._burst_seq += 1
                self._open = {"id": self._burst_seq, "start": when, "end": when, "peak": peak, "open": True,
                              "packets": 0, "failed": 0, "reason": None, "bytes": None, "source": None,
                              "protocol": None, "summary": None, "pulses": 0}
                self.bursts.append(self._open)
                self.log.append(self._open)
            self._open["end"] = when
            self._open["peak"] = max(peak, self._open["peak"])
            self._quiet = 0
        elif self._open is not None:
            self._quiet += 1
            if self._quiet >= END_QUIET_BINS:
                self._open["open"] = False
                self._settling.append(self._open)
                self._open = None

    @staticmethod
    def _attach(burst: dict, packet: dict) -> None:
        packet["burst"] = burst
        if not packet["ok"]:
            burst["failed"] += 1
            burst["reason"] = burst["reason"] or packet["reason"]
            burst["protocol"] = burst["protocol"] or packet["protocol"]
            return
        burst["packets"] += 1
        if burst["bytes"] is None:
            burst.update(bytes=packet["bytes"], source=packet["source"], protocol=packet["protocol"],
                         summary=packet["summary"])

    def note_packet(self, now: float, size: int, source: str | None, protocol: str, summary: str | None,
                    rssi: int | None, data: str = "") -> None:
        """A packet the gateway decoded on the watched channel. It names the burst it arrived in."""
        if self.listening:
            packet = {"t": now, "bytes": size, "source": source, "protocol": protocol, "summary": summary,
                      "rssi": rssi, "ok": True, "reason": None, "hex": data.replace(" ", ""), "burst": None}
            self._packets.append(packet)
            self.capture.append(packet)

    def note_reject(self, now: float, protocol: str, reason: str, data: str, rssi: int | None) -> None:
        """A frame the gateway heard in the right format but did not accept (failed checksum, cut short...)."""
        if self.listening:
            packet = {"t": now, "bytes": len(data) // 2, "source": None, "protocol": protocol, "summary": None,
                      "rssi": rssi, "ok": False, "reason": reason, "hex": data, "burst": None}
            self._packets.append(packet)
            self.capture.append(packet)

    def _match(self, now: float, changed: dict[int, dict]) -> None:
        """Give each decoded packet to its nearest burst, then show the bursts that have settled."""
        for packet in [p for p in self._packets if now - p["t"] >= MATCH_AFTER_S]:
            near = [burst for burst in self.bursts if not burst["open"] and not burst.get("weak")
                    and burst["end"] - PACKET_EARLY_S <= packet["t"] <= burst["end"] + PACKET_LATE_S]
            if near:
                burst = min(near, key=lambda item: abs(packet["t"] - item["end"]))
                self._attach(burst, packet)
                if burst not in self._settling:
                    changed[burst["id"]] = self._burst_view(burst)
            elif now - packet["t"] < PACKET_ALONE_S:
                continue
            elif packet["ok"]:
                # No burst claimed it: the signal was too weak to stand out from the noise.
                self._burst_seq += 1
                burst = {"id": self._burst_seq, "start": packet["t"], "end": packet["t"], "peak": packet["rssi"],
                         "open": False, "packets": 0, "failed": 0, "reason": None, "bytes": None, "source": None,
                         "protocol": None, "summary": None, "weak": True, "pulses": 0}
                self._attach(burst, packet)
                self.bursts.append(burst)
                self.log.append(burst)
                changed[burst["id"]] = self._burst_view(burst)
            self._packets.remove(packet)
        for capture in list(self._pulse_wait):
            near = [burst for burst in self.bursts if not burst["open"] and not burst.get("weak")
                    and burst["start"] - 0.15 <= capture["t"] <= burst["end"] + 0.15]
            if near:
                burst = min(near, key=lambda item: abs(capture["t"] - item["start"]))
                burst["pulses"] += capture["count"]
                if burst not in self._settling:
                    changed[burst["id"]] = self._burst_view(burst)
            elif now - capture["t"] < PULSE_WAIT_S:
                continue
            self._pulse_wait.remove(capture)
        for burst in [b for b in self._settling if now - b["end"] >= SETTLE_S]:
            self._settling.remove(burst)
            changed[burst["id"]] = self._burst_view(burst)

    @staticmethod
    def _burst_view(burst: dict) -> dict:
        return {"id": burst["id"], "t": round(burst["start"], 3),
                "ms": None if burst.get("weak") else round((burst["end"] - burst["start"]) * 1000),
                "peak": burst["peak"], "packets": burst["packets"], "failed": burst["failed"],
                "reason": burst["reason"], "bytes": burst["bytes"], "source": burst["source"],
                "protocol": burst["protocol"], "summary": burst["summary"], "weak": bool(burst.get("weak")),
                "pulses": burst["pulses"]}

    def stats(self, now: float) -> dict:
        threshold = self.threshold
        times = [point[0] for point in self.points]
        recent = len(times) - bisect_left(times, now - WINDOW_S)
        busy = sum(1 for point in list(self.points)[-recent:] if threshold is not None and point[1] >= threshold) if recent else 0
        span = min(WINDOW_S, now - times[0]) if times else 0
        bursts = sum(1 for burst in self.bursts if burst["start"] >= now - WINDOW_S and not burst.get("weak"))
        return {"busy": round(100 * busy / recent, 1) if recent else None,
                "floor": None if self.floor is None else round(self.floor, 1),
                "threshold": None if threshold is None else round(threshold, 1),
                "bursts_per_min": round(bursts * 60 / span, 1) if span >= 5 else None,
                "seconds": round(span), "captures": len(self.pulses)}

    def view(self, now: float) -> dict:
        """Everything the panel needs to draw the channel from scratch."""
        return {"points": [[round(when, 3), peak, mean] for when, peak, mean in self.points],
                "bursts": [self._burst_view(burst) for burst in self.bursts
                           if not burst["open"] and burst not in self._settling],
                "stats": self.stats(now)}

    def note_pulses(self, now: float, seq: int, t_ms: int, offset: int, total: int, modulation: str, data: str) -> None:
        """One piece of a burst's edge timings from a parked gateway. Four hex digits per stretch of signal:
        bits 0-14 are microseconds, bit 15 is the level (1 = carrier on, or the upper frequency)."""
        if not (0 < total <= PULSE_EDGES_MAX and 0 <= offset < total) or len(data) % 4 or modulation not in ("ook", "fsk"):
            return
        try:
            raw = bytes.fromhex(data)
        except ValueError:
            return
        if offset == 0:
            self._pulse_parts = {key: part for key, part in self._pulse_parts.items() if now - part["seen"] < 10}
            self._pulse_parts[seq] = {"seen": now, "edges": []}
        part = self._pulse_parts.get(seq)
        if part is None or offset != len(part["edges"]):
            self._pulse_parts.pop(seq, None)                       # a piece went missing: drop the capture
            return
        part["seen"] = now
        for index in range(0, len(raw), 2):
            value = (raw[index] << 8) | raw[index + 1]
            part["edges"].append((value >> 15, value & 0x7FFF))
        if len(part["edges"]) < total:
            return
        del self._pulse_parts[seq]
        pairs = pulse_pairs(part["edges"])
        if not pairs:
            return
        capture = {"t": now if self._origin is None else self._origin + t_ms / 1000, "modulation": modulation,
                   "pairs": pairs, "count": len(pairs)}
        self.pulses.append(capture)
        self._pulse_wait.append(capture)

    # ---- capture export -------------------------------------------------------------------------------------------
    def export(self) -> dict[str, bytes]:
        """The capture as files: frames for Wireshark, and the frames, bursts and signal level as tables."""
        khz = round((self.mhz or 0) * 1000)

        def table(header: list[str], rows: list[list]) -> bytes:
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            writer.writerow(header)
            writer.writerows(rows)
            return out.getvalue().encode()

        def result(ok: bool, failed: bool, reason: str | None) -> str:
            return "decoded" if ok else REASONS.get(reason or "", reason or "not decoded") if failed else "unknown signal"

        frames, packet_rows = [], []
        for packet in sorted(self.capture, key=lambda item: item["t"]):
            burst = packet["burst"]
            timed = burst is not None and not burst.get("weak")
            when = burst["start"] if timed else packet["t"]
            ms = min(0xFFFE, round((burst["end"] - burst["start"]) * 1000)) if timed else 0xFFFF
            try:
                payload = bytes.fromhex(packet["hex"])
            except ValueError:
                payload = b""
            rssi = max(-128, min(127, packet["rssi"] if packet["rssi"] is not None else -128))
            header = struct.pack(">2sBBBbIH", b"RH", 1, CAPTURE_PROTOCOLS.get(packet["protocol"], 0),
                                 (1 if packet["ok"] else 0) | (2 if burst is not None else 0), rssi, khz, ms)
            verdict = result(packet["ok"], True, packet["reason"])
            note = ", ".join(str(part) for part in (packet["protocol"], verdict, packet["source"], packet["summary"]) if part)
            frames.append((when, header + payload, note))
            packet_rows.append([f"{when:.3f}", packet["protocol"], verdict, packet["rssi"], len(payload),
                                payload.hex(), None if ms == 0xFFFF else ms, packet["source"], packet["summary"]])
        burst_rows = [[f"{burst['start']:.3f}", None if burst.get("weak") else round((burst["end"] - burst["start"]) * 1000),
                       burst["peak"], result(burst["packets"] > 0, burst["failed"] > 0, burst["reason"]),
                       burst["protocol"], burst["packets"], burst["failed"], burst["bytes"], burst["source"],
                       burst["summary"]]
                      for burst in sorted(self.log, key=lambda item: item["start"]) if not burst["open"]]
        khz_hz = khz * 1000
        pulse_files = {}
        if self.pulses:
            pulse_files["pulses.ook"] = pulse_file(list(self.pulses), khz_hz).encode()
            for index, capture in enumerate(self.pulses, 1):
                stamp = time.strftime("%H%M%S", time.localtime(capture["t"]))
                pulse_files[f"pulses/{index:03d}-{stamp}-{capture['modulation']}-{capture['count']}.ook"] = \
                    pulse_file([capture], khz_hz).encode()
        return {
            **pulse_files,
            "capture.pcapng": pcapng(frames, f"RadioHA {khz / 1000:.3f} MHz"),
            "packets.csv": table(["time_unix", "protocol", "result", "rssi_dbm", "bytes", "hex", "burst_ms", "source",
                                  "summary"], packet_rows),
            "bursts.csv": table(["start_unix", "length_ms", "peak_dbm", "result", "protocol", "decoded", "not_decoded",
                                 "bytes", "source", "summary"], burst_rows),
            "signal.csv": table(["time_unix", "strongest_dbm", "average_dbm"],
                                [[f"{when:.3f}", peak, mean] for when, peak, mean in self.history]),
        }


def pcapng(frames: list[tuple[float, bytes, str]], interface: str) -> bytes:
    """A pcapng file with one interface of link type "user 0" (147). Each frame: (time, bytes, comment)."""
    def option(code: int, value: bytes) -> bytes:
        return struct.pack("<HH", code, len(value)) + value + b"\0" * (-len(value) % 4)

    def block(kind: int, body: bytes) -> bytes:
        size = 12 + len(body)
        return struct.pack("<II", kind, size) + body + struct.pack("<I", size)

    end = struct.pack("<HH", 0, 0)
    out = [block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1) + option(4, b"RadioHA") + end),
           block(1, struct.pack("<HHI", 147, 0, 0) + option(2, interface.encode()) + end)]
    for when, data, comment in frames:
        stamp = int(when * 1_000_000)
        body = struct.pack("<IIIII", 0, stamp >> 32, stamp & 0xFFFFFFFF, len(data), len(data))
        body += data + b"\0" * (-len(data) % 4)
        if comment:
            body += option(1, comment.encode()) + end
        out.append(block(6, body))
    return b"".join(out)


def pulse_pairs(edges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Turn (level, microseconds) stretches into (pulse, gap) pairs, starting at the first pulse."""
    merged: list[list[int]] = []
    for level, micros in edges:
        if merged and merged[-1][0] == level:
            merged[-1][1] += micros
        else:
            merged.append([level, micros])
    while merged and merged[0][0] == 0:
        merged.pop(0)
    pairs = []
    for index in range(0, len(merged), 2):
        gap = merged[index + 1][1] if index + 1 < len(merged) else 30000   # the capture ended in silence
        pairs.append((min(merged[index][1], 100000), min(gap, 100000)))
    return pairs


def pulse_file(captures: list[dict], frequency_hz: int) -> str:
    """Pulse data in the text format rtl_433 reads with -r (file name ending in .ook). One package per capture."""
    lines = [";pulse data", ";version 1", ";timescale 1us",
             f";created {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}"]
    for capture in captures:
        whole = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(capture["t"]))
        lines += [f";received {whole}.{int(capture['t'] % 1 * 1e6):06d}",
                  f";{capture['modulation']} {len(capture['pairs'])} pulses",
                  f";freq1 {frequency_hz}", f";centerfreq {frequency_hz} Hz", ";samplerate 1000000 Hz"]
        lines += [f"{pulse} {gap}" for pulse, gap in capture["pairs"]]
        lines.append(";end")
    return "\n".join(lines) + "\n"
