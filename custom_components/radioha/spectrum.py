"""Receive-only spectrum scan measurements and history."""

from __future__ import annotations

import math

STEP_KHZ = 50
MAX_SPAN_KHZ = 8000
BUSY_DBM = -85
CC1101 = {"min_mhz": 387, "max_mhz": 464, "start_mhz": 430, "end_mhz": 438, "bandwidth_khz": 58}
SX127X = {"min_mhz": 902, "max_mhz": 928, "start_mhz": 908, "end_mhz": 916, "bandwidth_khz": 125}


def scan_range(start: float, end: float, profile: dict = CC1101) -> tuple[int, int]:
    """Validate MHz inputs and return channel centers in integer kHz."""
    low, high = profile["min_mhz"], profile["max_mhz"]
    if not (math.isfinite(start) and math.isfinite(end) and low <= start <= end <= high):
        raise ValueError(f"Choose a scan range between {low} and {high} MHz")
    first, last = round(start * 1000), round(end * 1000)
    if (first % STEP_KHZ or last % STEP_KHZ or abs(start * 1000 - first) > 0.0001
            or abs(end * 1000 - last) > 0.0001 or last - first > MAX_SPAN_KHZ):
        raise ValueError("Use 0.05 MHz steps and a range at most 8 MHz wide")
    return first, last


def record(history: dict, rows: str, pending: dict, now: float) -> None:
    """Merge each frequency once per scan. The radio reports RSSI in half-dBm units."""
    floor = pending.get("rssi_floor", -276)
    for row in rows.split(";"):
        try:
            khz, samples, total, peak, busy = (int(part) for part in row.split(","))
        except (TypeError, ValueError):
            continue
        if (not pending["first"] <= khz <= pending["last"] or khz % STEP_KHZ or khz in pending["seen"]
                or samples != 8 or not 0 <= busy <= samples or not floor <= peak <= -21
                or not floor * samples <= total <= peak * samples):
            continue
        pending["seen"].add(khz)
        channel = history.setdefault(str(khz), {"samples": 0, "sum": 0, "busy": 0, "peak": floor, "scans": 0})
        channel["samples"] += samples
        channel["sum"] += total
        channel["busy"] += busy
        channel["peak"] = max(peak, channel["peak"])
        channel["scans"] += 1
        channel.update(last=now, last_mean=total / (2 * samples), last_peak=peak / 2, last_busy=100 * busy / samples)


def channel_views(history: dict) -> list[dict]:
    """Describe the latest scan and an aggregate across repeated scans."""
    return [
        {"mhz": int(khz) / 1000, "mean": row["sum"] / (2 * row["samples"]), "peak": row["peak"] / 2,
         "busy": 100 * row["busy"] / row["samples"], "scans": row["scans"], "samples": row["samples"],
         "last": row["last"], "last_mean": row["last_mean"], "last_peak": row["last_peak"], "last_busy": row["last_busy"]}
        for khz, row in sorted(history.items(), key=lambda item: int(item[0]))
    ]
