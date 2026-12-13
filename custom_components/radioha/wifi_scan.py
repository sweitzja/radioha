"""Wi-Fi channel surveys from gateways that use ESP-NOW: traffic and access points on each 2.4 GHz channel."""
from __future__ import annotations

_NON_OVERLAPPING = (1, 6, 11)


def parse(rows: str, dwell_ms: int, home_channel: int, at: float) -> dict | None:
    """Decode a survey ("channel:frames:strongest:average:access points", comma separated). None if malformed."""
    channels = []
    try:
        for row in rows.split(","):
            channel, frames, strongest, average, access_points = (int(part) for part in row.split(":"))
            if not 1 <= channel <= 14 or frames < 0 or access_points < 0:
                return None
            channels.append({"channel": channel, "frames_per_s": round(frames * 1000 / dwell_ms, 1),
                             "strongest_dbm": strongest if frames else None,
                             "average_dbm": average if frames else None, "access_points": access_points})
    except (ValueError, ZeroDivisionError):
        return None
    if not channels or len({entry["channel"] for entry in channels}) != len(channels) or not 50 <= dwell_ms <= 10_000:
        return None
    return {"at": at, "dwell_ms": dwell_ms, "home_channel": home_channel, "channels": channels,
            "quietest": quietest(channels)}


def quietest(channels: list[dict]) -> int | None:
    """The least busy of channels 1, 6 and 11, counting what spills over from the two channels on each side.

    Wi-Fi on a neighbouring channel still jams a 20 MHz channel, so each candidate is scored by the traffic within
    two channels of it, with nearer channels counting more.
    """
    rate = {entry["channel"]: entry["frames_per_s"] for entry in channels}
    scores = {}
    for candidate in _NON_OVERLAPPING:
        if candidate in rate:
            scores[candidate] = sum(rate.get(candidate + offset, 0) * weight
                                    for offset, weight in ((-2, 0.25), (-1, 0.5), (0, 1), (1, 0.5), (2, 0.25)))
    return min(scores, key=lambda channel: (scores[channel], channel)) if scores else None
