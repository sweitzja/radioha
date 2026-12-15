"""Map position of a tracker that reports its own coordinates."""
from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_NEW_DEVICE
from .entity import RadioHAEntity
from .hub import ENTITY_KINDS, RadioHAHub


def has_position(dev: dict) -> bool:
    state = dev["state"]
    return dev["kind"] in ENTITY_KINDS and ("room" in state or "latitude" in state and "longitude" in state)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub: RadioHAHub = hass.data[DOMAIN]
    known: set[str] = set()

    @callback
    def add(key: str) -> None:
        dev = hub.tracker.devices.get(key)
        if dev is not None and key not in known and has_position(dev):
            known.add(key)
            async_add_entities([RadioHAPosition(hub, key)])

    for key in list(hub.tracker.devices):
        add(key)
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_DEVICE, add))


class RadioHAPosition(RadioHAEntity, TrackerEntity):
    """The last position the device reported. It stays until the device reports a newer one."""

    _attr_name = "Position"
    _attr_source_type = SourceType.GPS

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "position")

    @property
    def latitude(self) -> float | None:
        return self.dev["state"].get("latitude")

    @property
    def longitude(self) -> float | None:
        return self.dev["state"].get("longitude")

    @property
    def location_name(self) -> str | None:
        """Indoors the room is known from named beacons and access points, and says more than the last GPS fix."""
        room = self.dev["state"].get("room")
        return room if room and room != "Away" else None

    @property
    def extra_state_attributes(self) -> dict:
        state = self.dev["state"]
        attrs = {name: state[name] for name in ("positioning", "position_source", "event") if name in state}
        taken = state.get("position_time")
        if isinstance(taken, (int, float)) and taken > 0:
            attrs["position_taken"] = datetime.fromtimestamp(taken, timezone.utc).isoformat()
        return attrs
