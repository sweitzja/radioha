"""Pico button presses heard directly off the air."""
from __future__ import annotations

import time
from typing import Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, KIND_PICO, SIGNAL_NEW_DEVICE
from .decoder import BUTTONS
from .entity import RadioHAEntity
from .hub import RadioHAHub

EVENT_TYPES = [f"{button}_{action}" for button in BUTTONS.values() for action in ("press", "release")]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub: RadioHAHub = hass.data[DOMAIN]
    known: set[str] = set()

    @callback
    def add(key: str) -> None:
        dev = hub.tracker.devices.get(key)
        if dev is None or key in known or dev["kind"] != KIND_PICO:
            return
        known.add(key)
        async_add_entities([RadioHAPicoEvent(hub, key)])

    for key in list(hub.tracker.devices):
        add(key)
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_DEVICE, add))


class RadioHAPicoEvent(RadioHAEntity, EventEntity):
    """Fires on_press, on_release, off_press, ... for one Pico."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = EVENT_TYPES
    _attr_name = "Radio button"

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "button")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        state = self.dev["state"]
        if state.get("button") and time.time() - state.get("at", 0) < 2:      # the press that discovered this Pico
            self._handle_update({"kind": "pico", "button": state["button"], "action": state["action"]})

    @callback
    def _handle_update(self, info: dict[str, Any] | None) -> None:
        if info is None or info.get("kind") != "pico":
            return
        event_type = f"{info['button']}_{info['action']}"
        if event_type not in EVENT_TYPES:
            return
        self._trigger_event(event_type, {"button": info["button"], "action": info["action"]})
        self.async_write_ha_state()
