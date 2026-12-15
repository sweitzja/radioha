"""Sensors: signal strength (best gateway, every gateway in the attributes), last seen, and WirelessTag readings."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (LIGHT_LUX, PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory,
                                 UnitOfElectricPotential, UnitOfPrecipitationDepth, UnitOfPressure, UnitOfSpeed, UnitOfTemperature,
                                 UnitOfTime, UnitOfVolumetricFlux)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import esphome_radio
from .const import DOMAIN, KIND_MAKERFABS_SOIL, KIND_SHADE, MAKERFABS_STALE_S, SIGNAL_NEW_DEVICE
from .entity import RadioHAEntity
from .hub import ENTITY_KINDS, RadioHAHub
from .tracker import Tracker

STALE_S = 3600

# suffix -> (name, device class, unit, key in the device's state, diagnostic?, decimals)
READINGS = {
    "temperature": ("Temperature", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, "temperature", False, 1),
    "humidity": ("Humidity", SensorDeviceClass.HUMIDITY, PERCENTAGE, "humidity", False, 1),
    "illuminance": ("Illuminance", SensorDeviceClass.ILLUMINANCE, LIGHT_LUX, "lux", False, 1),
    "battery_voltage": ("Battery voltage", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT, "battery_v", True, 2),
    "battery": ("Battery", SensorDeviceClass.BATTERY, PERCENTAGE, "battery_pct", True, 0),
    "battery_estimate": ("Estimated battery", SensorDeviceClass.BATTERY, PERCENTAGE, "battery_estimate_pct", True, 0),
    "pipe_pressure": ("Pipe pressure", SensorDeviceClass.PRESSURE, UnitOfPressure.KPA, "pressure_kpa", False, 2),
    "pressure_sensor_voltage": ("Pressure sensor voltage", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT, "pressure_sensor_v", True, 3),
    "soil_adc": ("Soil moisture ADC", None, None, "soil_adc", False, 0),
    "soil_moisture": ("Soil moisture", SensorDeviceClass.MOISTURE, PERCENTAGE, "soil_moisture_pct", False, 1),
    "co2": ("CO₂", SensorDeviceClass.CO2, "ppm", "co2_ppm", False, 0),
    "soil_ph": ("Soil pH", SensorDeviceClass.PH, None, "soil_ph", False, 2),
    "soil_ec": ("Soil conductivity", SensorDeviceClass.CONDUCTIVITY, "mS/cm", "soil_ec", False, 2),
    "soil_pore_ec": ("Soil pore water conductivity", SensorDeviceClass.CONDUCTIVITY, "mS/cm", "soil_pore_ec", False, 2),
    "soil_permittivity": ("Soil relative permittivity", None, None, "soil_permittivity", False, 2),
    "position": ("Radio position", None, PERCENTAGE, "position_pct", False, 0),
    "light_level": ("Light level", None, PERCENTAGE, "light_pct", False, 0),
    "temperature_2": ("Temperature 2", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, "temperature_2", False, 1),
    "temperature_3": ("Temperature 3", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS, "temperature_3", False, 1),
    "air_pressure": ("Air pressure", SensorDeviceClass.ATMOSPHERIC_PRESSURE, UnitOfPressure.KPA, "air_pressure_kpa", False, 2),
    "wind_speed": ("Wind speed", SensorDeviceClass.WIND_SPEED, UnitOfSpeed.METERS_PER_SECOND, "wind_speed_ms", False, 1),
    "wind_gust": ("Wind gust", SensorDeviceClass.WIND_SPEED, UnitOfSpeed.METERS_PER_SECOND, "wind_gust_ms", False, 1),
    "wind_direction": ("Wind direction", None, "°", "wind_direction_deg", False, 0),
    "rain_rate": ("Rain rate", SensorDeviceClass.PRECIPITATION_INTENSITY, UnitOfVolumetricFlux.MILLIMETERS_PER_HOUR, "rain_mm_h", False, 2),
    "rain_total": ("Rain total", SensorDeviceClass.PRECIPITATION, UnitOfPrecipitationDepth.MILLIMETERS, "rain_accumulation_mm", False, 1),
    "uv_index": ("UV index", None, None, "uv_index", False, 1),
    "detections": ("Detections", None, None, "detections", False, 0),
    "top_confidence": ("Top detection confidence", None, PERCENTAGE, "top_confidence_pct", False, 0),
    "report_interval": ("Confirmed report interval", SensorDeviceClass.DURATION, UnitOfTime.SECONDS, "report_interval_s", True, 0),
}


def _wanted(dev: dict) -> list[str]:
    if dev["kind"] not in ENTITY_KINDS:
        return []
    if dev.get("protocol") == esphome_radio.PROTOCOL:
        measurements = []
    else:
        measurements = [suffix for suffix, desc in READINGS.items() if desc[3] in dev["state"]]
    # ESPHome nodes describe their own sensors, whether they report directly or joined over LoRaWAN.
    measurements += [f"esphome_{key}" for key, descriptor in dev.get("esphome_sensors", {}).items()
                     if descriptor["kind"] != esphome_radio.BINARY]
    margin = ["link_margin"] if dev.get("protocol") in ("lorawan", "makerfabs") or any(
        "snr" in sig for sig in dev["signal"].values()) else []
    room = ["room"] if "room" in dev["state"] else []
    return ["signal", "last_seen", *margin, *room, *measurements]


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
        entities: list[SensorEntity] = []
        for suffix in new:
            if suffix == "signal":
                entities.append(RadioHASignal(hub, key))
            elif suffix == "last_seen":
                entities.append(RadioHALastSeen(hub, key))
            elif suffix == "link_margin":
                entities.append(RadioHALinkMargin(hub, key))
            elif suffix == "room":
                entities.append(RadioHARoom(hub, key))
            elif suffix.startswith("esphome_"):
                entities.append(RadioHAESPHomeReading(hub, key, suffix))
            else:
                entities.append(RadioHAReading(hub, key, suffix))
        if entities:
            async_add_entities(entities)

    for key in list(hub.tracker.devices):
        add(key)
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_DEVICE, add))


class RadioHASignal(RadioHAEntity, SensorEntity):
    """Signal strength at the gateway that hears the device best; every gateway is in the attributes."""

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Radio signal"

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "signal")

    @property
    def native_value(self) -> int | None:
        return Tracker.best_signal(self.dev, time.time())[1]

    @property
    def extra_state_attributes(self) -> dict:
        dev = self.dev
        best_gw = Tracker.best_signal(dev, time.time())[0]
        names = {k: self.hub.gateway_name(g) for k, g in self.hub.tracker.gateways.items()}
        gateways = {names.get(gw, gw): sig["rssi"] for gw, sig in dev["signal"].items()
                    if sig.get("rssi") is not None}
        relayed = {names.get(gw, gw): sig["relay_rssi"] for gw, sig in dev["signal"].items()
                   if sig.get("relay_rssi") is not None}
        attributes = {"best_gateway": names.get(best_gw, best_gw) if best_gw else None, "gateways": gateways,
                      "relayed_copies": relayed}
        snr = {names.get(gw, gw): sig["snr"] for gw, sig in dev["signal"].items() if "snr" in sig}
        if snr:
            attributes["snr_db"] = snr
        return attributes


class RadioHARoom(RadioHAEntity, SensorEntity):
    """The place of the strongest named beacon or access point a tracker last heard. It stays until a report moves it."""

    _attr_name = "Room"
    _attr_icon = "mdi:map-marker-radius"

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "room")

    @property
    def native_value(self) -> str | None:
        return self.dev["state"].get("room")


class RadioHALinkMargin(RadioHAEntity, SensorEntity):
    """How far the device's last report was from being lost, at the gateway that had the most to spare.

    For LoRa this is the signal-to-noise ratio above the floor for the data rate in use; for ESP-NOW, the signal
    above -95 dBm. Near 0 dB the device is about to drop out.
    """

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = "dB"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1
    _attr_name = "Link margin"

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "link_margin")

    @property
    def native_value(self) -> float | None:
        best = Tracker.best_margin(self.dev, time.time())
        return best["margin"] if best else None

    @property
    def extra_state_attributes(self) -> dict:
        best = Tracker.best_margin(self.dev, time.time())
        if best is None:
            return {}
        gateway = self.hub.tracker.gateways.get(best["gateway"])
        attributes = {"gateway": self.hub.gateway_name(gateway) if gateway else best["gateway"],
                      "data_rate": best["data_rate"], "rssi_dbm": best["rssi"]}
        if best["data_rate"] == "ESPNOW":
            attributes["floor_dbm"] = best["floor"]
        else:
            attributes["snr_db"] = best["snr"]
            attributes["snr_floor_db"] = best["floor"]
        return attributes


class RadioHALastSeen(RadioHAEntity, SensorEntity):
    """When any gateway last heard the device (direct or relayed)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Radio last seen"

    def __init__(self, hub: RadioHAHub, key: str) -> None:
        super().__init__(hub, key, "last_seen")

    @property
    def native_value(self) -> datetime | None:
        seen = self.dev.get("last_seen")
        return datetime.fromtimestamp(int(seen), tz=timezone.utc) if seen else None


class RadioHAReading(RadioHAEntity, SensorEntity):
    """A measured value from a radio device."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: RadioHAHub, key: str, suffix: str) -> None:
        super().__init__(hub, key, suffix)
        name, device_class, unit, self._state_key, diagnostic, decimals = READINGS[suffix]
        self._attr_name = name
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_suggested_display_precision = decimals
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> float | None:
        dev = self.dev
        if dev["kind"] == KIND_SHADE:               # a shade stays where it was sent; silence does not make that stale
            return dev["state"].get(self._state_key)
        stale_after = MAKERFABS_STALE_S if dev["kind"] == KIND_MAKERFABS_SOIL else STALE_S
        stale_after = max(stale_after, 2 * dev["state"].get("report_interval_s", 0))
        if time.time() - (dev.get("last_seen") or 0) > stale_after:
            return None
        return dev["state"].get(self._state_key)


class RadioHAESPHomeReading(RadioHAEntity, SensorEntity):
    """A numeric or text sensor declared by an ESPHome node over radio."""

    def __init__(self, hub: RadioHAHub, key: str, suffix: str) -> None:
        super().__init__(hub, key, suffix)
        self._channel = suffix.removeprefix("esphome_")
        descriptor = self.dev["esphome_sensors"][self._channel]
        self._attr_name = descriptor["name"]
        self._attr_native_unit_of_measurement = descriptor["unit"] or None
        self._attr_device_class = SensorDeviceClass._value2member_map_.get(descriptor["device_class"])
        if descriptor["kind"] == esphome_radio.NUMERIC:
            self._attr_suggested_display_precision = descriptor["decimals"]
            state_class = (None, "measurement", "total_increasing", "total", "measurement_angle")[descriptor["state_class"]]
            self._attr_state_class = SensorStateClass._value2member_map_.get(state_class)
        if descriptor["category"] == 2:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> float | str | None:
        return esphome_radio.sensor_value(self.dev, self._channel, time.time())
