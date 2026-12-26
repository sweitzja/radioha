"""Binary sensors: occupancy per Lutron motion sensor, motion and water per WirelessTag."""
from __future__ import annotations

import time

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import esphome_radio
from .const import DOMAIN, KIND_MOTION, SIGNAL_NEW_DEVICE
from .entity import RadioHAEntity
from .hub import RadioHAHub

STALE_S = 3600   # vacant Lutron sensors check in about every 16 minutes; tags report at least every 10 minutes

# suffix -> (name, device class, key in the device's state)
DESCRIPTIONS = {
    "occupancy": ("Occupancy", BinarySensorDeviceClass.OCCUPANCY, "occupied"),
    "motion": ("Motion", BinarySensorDeviceClass.MOTION, "motion"),
    "moisture": ("Water", BinarySensorDeviceClass.MOISTURE, "wet"),
    "sos": ("SOS", BinarySensorDeviceClass.SAFETY, "sos"),
    "tamper": ("Tamper", BinarySensorDeviceClass.TAMPER, "tamper"),
    "battery_low": ("Battery", BinarySensorDeviceClass.BATTERY, "battery_low"),
}


def _wanted(dev: dict) -> list[str]:
    if dev["kind"] == KIND_MOTION:
        return ["occupancy"]
    if dev.get("protocol") == "wirelesstag":
        return [suffix for suffix in ("motion", "moisture") if DESCRIPTIONS[suffix][2] in dev["state"]]
    if dev.get("protocol") == "lorawan" and ({"sos", "tamper", "motion"} & dev["state"].keys()):
        return [suffix for suffix in ("sos", "tamper", "motion") if suffix in dev["state"]]
    if dev.get("protocol") == "acurite":
        return ["battery_low"] if "battery_low" in dev["state"] else []
    if dev.get("esphome_sensors"):
        return [f"esphome_{key}" for key, descriptor in dev.get("esphome_sensors", {}).items()
                if descriptor["kind"] == esphome_radio.BINARY]
    return []


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub: RadioHAHub = hass.data[DOMAIN]
    known: set[tuple[str, str]] = set()

    @callback
    def add(key: str) -> None:
        dev = hub.tracker.devices.get(key)
        if dev is None:
            return
        new = [suffix for suffix in _wanted(dev) if (key, suffix) not in known]
        known.update((key, suffix) for suffix in new)
        if new:
            async_add_entities([(RadioHAESPHomeBinarySensor if suffix.startswith("esphome_") else RadioHABinarySensor)
                                (hub, key, suffix) for suffix in new])

    for key in list(hub.tracker.devices):
        add(key)
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_DEVICE, add))


class RadioHABinarySensor(RadioHAEntity, BinarySensorEntity):
    """One on/off value reported by a radio device."""

    def __init__(self, hub: RadioHAHub, key: str, suffix: str) -> None:
        super().__init__(hub, key, suffix)
        self._attr_name, self._attr_device_class, self._state_key = DESCRIPTIONS[suffix]

    @property
    def is_on(self) -> bool | None:
        dev = self.dev
        if self._state_key not in dev["state"] or time.time() - (dev.get("last_seen") or 0) > STALE_S:
            return None
        return bool(dev["state"][self._state_key])

    @property
    def extra_state_attributes(self) -> dict:
        state = self.dev["state"]
        attrs: dict = {"radio_id": self.key.split(":", 1)[-1]}
        if "last_report" in state:
            attrs["last_report"] = state["last_report"]
        if self._state_key == "wet":
            attrs["wet_probes"] = state.get("wet_probes")
        return attrs


class RadioHAESPHomeBinarySensor(RadioHAEntity, BinarySensorEntity):
    """An on/off state declared by an ESPHome node over radio."""

    def __init__(self, hub: RadioHAHub, key: str, suffix: str) -> None:
        super().__init__(hub, key, suffix)
        self._channel = suffix.removeprefix("esphome_")
        descriptor = self.dev["esphome_sensors"][self._channel]
        self._attr_name = descriptor["name"]
        self._attr_device_class = BinarySensorDeviceClass._value2member_map_.get(descriptor["device_class"])

    @property
    def is_on(self) -> bool | None:
        return esphome_radio.sensor_value(self.dev, self._channel, time.time())
