"""Base entity for RadioHA devices."""
from __future__ import annotations

from typing import Any

from homeassistant.core import callback
from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, KIND_MAKERFABS_SOIL, KIND_MOTION, KIND_PICO, KIND_SHADE, SIGNAL_DEVICE_UPDATE
from .hub import RadioHAHub
from .lorawan_join import YOLINK_OUI

MODELS = {KIND_MOTION: "Occupancy sensor (Clear Connect Type A)", KIND_PICO: "Pico remote (Clear Connect Type A)",
          KIND_SHADE: "Shade (Clear Connect Type A)",
          "wt_climate": "Wireless Tag (temperature / humidity)", "wt_pir": "Wireless Tag (PIR motion)",
          "wt_leak": "Quad Water-Leak Sensor", KIND_MAKERFABS_SOIL: "LoRa Soil Moisture Sensor V3",
          "acurite_5n1": "5-in-1 weather station (Iris)"}
MANUFACTURERS = {"makerfabs": "Makerfabs", "acurite": "AcuRite", "wirelesstag": "Cao Gadgets (WirelessTag)", "lutron_caseta": "Lutron"}


class RadioHAEntity(Entity):
    """An entity that belongs to one radio device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: RadioHAHub, key: str, suffix: str) -> None:
        self.hub = hub
        self.key = key
        self._attr_unique_id = f"{key}_{suffix}"
        dev = self.dev
        linked = None
        if dev.get("linked") and dev.get("ha_device_id"):
            linked = dr.async_get(hub.hass).async_get(dev["ha_device_id"])
        if linked is not None:
            # Attach to the device the Lutron integration already created. A device belongs to one config entry,
            # so point the entity at that device directly instead of describing it with device_info.
            self._attr_device_info = None
            self.device_entry = linked
        else:
            dev["linked"] = False
            identifiers = {(DOMAIN, key)}
            merged = False
            # A YoLink device's DevEUI lower-cased is its YoLink cloud deviceId, which Home Assistant's official
            # "yolink" integration uses as its device-registry identifier: ("yolink", deviceId). Co-adding that
            # identifier for a YoLink-OUI LoRaWAN device merges RadioHA's entities onto the existing HA YoLink
            # device card, so they inherit the user's name and area. When merging we pass identifiers ONLY:
            # sending name/manufacturer/model would overwrite the YoLink integration's own values (and reshape
            # its entity names) on the shared device. Other devices keep RadioHA's full device_info unchanged.
            if dev.get("protocol") == "lorawan":
                dev_eui = key.partition(":")[2]
                if dev_eui.upper().startswith(YOLINK_OUI):
                    identifiers.add(("yolink", dev_eui.lower()))
                    merged = True
            if merged:
                self._attr_device_info = DeviceInfo(identifiers=identifiers)
            else:
                self._attr_device_info = DeviceInfo(
                    identifiers=identifiers, name=hub.display_name(dev),
                    manufacturer=MANUFACTURERS.get(dev.get("protocol", "lutron_caseta")),
                    model=MODELS.get(dev["kind"], "Radio device"))

    @property
    def dev(self) -> dict:
        return self.hub.tracker.devices[self.key]

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_DEVICE_UPDATE.format(self.key), self._handle_update))
        dev = self.dev
        entry = self.device_entry
        if entry is not None and not dev.get("linked"):
            dev["ha_device_id"] = entry.id
            if dev.get("area") and entry.area_id is None:
                registry = ar.async_get(self.hass)
                area_id = dev.get("area_id")
                area = registry.async_get_area(area_id) if area_id else registry.async_get_area_by_name(dev["area"])
                if area is not None:
                    dr.async_get(self.hass).async_update_device(entry.id, area_id=area.id)

    @callback
    def _handle_update(self, info: dict[str, Any] | None) -> None:
        """info is the decoded packet for the first copy of an event, or None for the once-a-minute refresh."""
        self.async_write_ha_state()
