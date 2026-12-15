"""Room-level location from the beacons and access points a tracker hears.

A tracker reports a few transmitters by address and signal strength. The user names the ones they know after the
place each sits in; the tracker is in the place of the strongest named one. Signal through a wall can beat a
beacon across a large room, so a change of room has to win clearly, or win twice in a row.
"""
from __future__ import annotations

import re

AWAY = "Away"
MARGIN_DB = 6       # a new room that is this much stronger than the current one wins at once
HISTORY = 100       # room changes kept for each tracker
_MAC = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")


def address(text: str) -> str:
    """A transmitter address in the one form RadioHA stores: AA:BB:CC:DD:EE:FF."""
    digits = re.sub(r"[^0-9A-Fa-f]", "", text or "").upper()
    value = ":".join(digits[at:at + 2] for at in range(0, len(digits), 2))
    if _MAC.fullmatch(value) is None:
        raise ValueError("Enter the address as six pairs of digits, such as AA:BB:CC:DD:EE:FF.")
    return value


def levels(seen: list[dict], named: dict) -> dict[str, int]:
    """The strongest signal heard from each named place, after its transmitter's correction."""
    found: dict[str, int] = {}
    for entry in seen:
        place = named.get(entry["mac"])
        if place:
            level = entry["rssi"] + place.get("offset", 0)
            found[place["name"]] = max(level, found.get(place["name"], level))
    return found


def choose(seen: list[dict], named: dict, room: dict) -> tuple[str, str] | None:
    """The room to move to and why, or None to stay. Keeps the count of a room that has won only once in `room`."""
    found = levels(seen, named)
    best = max(found, key=found.get) if found else AWAY
    current = room.get("name")
    if best == current:
        room.pop("pending", None)
        return None
    if current is None:
        return best, "first report"
    if current == AWAY:
        return best, f"heard at {found[best]} dBm"
    if best != AWAY and current in found and found[best] - found[current] >= MARGIN_DB:
        return best, f"{best} stronger by {found[best] - found[current]} dB"
    if room.get("pending") == best:
        return best, "nothing named was heard twice in a row" if best == AWAY else "strongest 2 reports in a row"
    room["pending"] = best
    return None


def update(room: dict, seen: list[dict], named: dict, at: float, *, settle: bool = True) -> str | None:
    """Apply one report to a tracker's room. Returns a line for its history when the room changed."""
    was = room.get("name")
    if not settle:      # the named places changed: judge the last report afresh, without waiting for a second one
        room.pop("name", None)
        room.pop("pending", None)
    move = choose(seen, named, room)
    if not settle:
        if was is not None:
            room["name"] = was
        move = None if move[0] == was else (move[0], "the named places changed")
    if room.get("name") not in (None, AWAY) and room["name"] in levels(seen, named):
        room["seen_at"] = at
    if move is None:
        return None
    name, why = move
    room.update(name=name, since=at)
    room.pop("pending", None)
    if name != AWAY:
        room["seen_at"] = at
    history = room.setdefault("history", [])
    history.append({"at": at, "from": was, "to": name, "why": why})
    del history[:-HISTORY]
    return f"Moved to {name}" if was is None else f"Moved from {was} to {name}"
