"""The packet-forwarder gateways RadioHA admits, and the unknown ones that are sending to it."""
from __future__ import annotations

import re

PENDING_MAX = 20            # unknown gateways remembered at once
PENDING_KEEP_S = 86400      # an unknown gateway is forgotten after this long without a packet
IGNORED_MAX = 200
NAME_MAX = 60
CHANNEL_PLANS = ("US915", *(f"US915 sub-band {band}" for band in range(1, 9)))
_PLANS = {plan.lower(): plan for plan in CHANNEL_PLANS}
_EUI = re.compile(r"[0-9a-f]{16}")


def clean_eui(value: object) -> str:
    """A gateway EUI as 16 lower-case hex digits; separators people copy along with it are dropped."""
    eui = re.sub(r"[\s:.\-]", "", value).lower() if isinstance(value, str) else ""
    if _EUI.fullmatch(eui) is None:
        raise ValueError("A gateway EUI is 16 hexadecimal digits.")
    return eui


def _clean_name(value: object) -> str:
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if not name or len(name) > NAME_MAX:
        raise ValueError(f"Give the gateway a name of up to {NAME_MAX} characters.")
    return name


def _clean_plan(value: object) -> str:
    plan = _PLANS.get(value.strip().lower()) if isinstance(value, str) else None
    if plan is None:
        raise ValueError("Choose one of the listed channel plans.")
    return plan


class GatewayRegistry:
    """Admitted gateways are saved. Unknown ones are kept in memory only, and nothing they hear is used."""

    def __init__(self, saved: dict | None = None, yaml_gateways: dict | None = None) -> None:
        saved = saved if isinstance(saved, dict) else {}
        self.gateways: dict[str, dict] = {}
        for eui, settings in (saved.get("gateways") or {}).items():
            try:
                self.gateways[clean_eui(eui)] = {
                    "name": _clean_name(settings.get("name")), "channel_plan": _clean_plan(settings.get("channel_plan")),
                    "tx_power": settings.get("tx_power", 14) if type(settings.get("tx_power", 14)) is int else 14}
            except (ValueError, AttributeError):
                continue
        self.ignored: set[str] = {eui for eui in saved.get("ignored") or [] if isinstance(eui, str) and _EUI.fullmatch(eui)}
        # Gateways once listed in configuration.yaml are taken over a single time, so removing one in the panel
        # sticks even while the old YAML is still there.
        self._imported: set[str] = {eui for eui in saved.get("imported") or [] if isinstance(eui, str)}
        self._pending: dict[str, dict] = {}
        self.changed = False
        for eui, settings in (yaml_gateways or {}).items():
            if eui in self._imported:
                continue
            self._imported.add(eui)
            self.changed = True
            if eui not in self.gateways:
                plan = settings.get("channel_plan", "US915")
                self.gateways[eui] = {"name": settings["name"], "channel_plan": _PLANS.get(str(plan).lower(), plan),
                                      "tx_power": settings.get("tx_power", 14)}
                self.ignored.discard(eui)

    def data(self) -> dict:
        return {"gateways": self.gateways, "ignored": sorted(self.ignored), "imported": sorted(self._imported)}

    # ---- admitted gateways ----------------------------------------------------------------------------------------
    def add(self, eui: object, name: object, channel_plan: object) -> str:
        eui = clean_eui(eui)
        if eui in self.gateways:
            raise ValueError("This gateway has already been added.")
        self.gateways[eui] = {"name": _clean_name(name), "channel_plan": _clean_plan(channel_plan), "tx_power": 14}
        self._pending.pop(eui, None)
        self.ignored.discard(eui)
        return eui

    def update(self, eui: object, name: object, channel_plan: object) -> str:
        eui = clean_eui(eui)
        if eui not in self.gateways:
            raise ValueError("Unknown gateway.")
        self.gateways[eui].update(name=_clean_name(name), channel_plan=_clean_plan(channel_plan))
        return eui

    def remove(self, eui: object) -> str:
        eui = clean_eui(eui)
        if self.gateways.pop(eui, None) is None:
            raise ValueError("Unknown gateway.")
        return eui

    # ---- unknown gateways -----------------------------------------------------------------------------------------
    def knock(self, eui: str, ip: str, now: float) -> bool:
        """Note a packet from a gateway that has not been added. False when it is not being listed."""
        if eui in self.gateways or eui in self.ignored or _EUI.fullmatch(eui) is None:
            return False
        entry = self._pending.get(eui)
        if entry is None:
            self._expire(now)
            if len(self._pending) >= PENDING_MAX:
                return False
            entry = self._pending[eui] = {"eui": eui, "ip": ip, "first_seen": now, "last_seen": now, "packets": 0}
        entry.update(ip=ip, last_seen=now)
        entry["packets"] += 1
        return True

    def _expire(self, now: float) -> None:
        for eui in [eui for eui, entry in self._pending.items() if now - entry["last_seen"] > PENDING_KEEP_S]:
            del self._pending[eui]

    def pending(self, now: float) -> list[dict]:
        self._expire(now)
        return sorted((dict(entry) for entry in self._pending.values()), key=lambda entry: entry["first_seen"])

    def ignore(self, eui: object) -> str:
        eui = clean_eui(eui)
        if eui in self.gateways:
            raise ValueError("This gateway has been added. Remove it instead.")
        if len(self.ignored) >= IGNORED_MAX and eui not in self.ignored:
            raise ValueError("Too many ignored gateways. Restore some first.")
        self.ignored.add(eui)
        self._pending.pop(eui, None)
        return eui

    def restore(self, eui: object) -> str:
        eui = clean_eui(eui)
        self.ignored.discard(eui)
        return eui
