"""Home Assistant side of RadioHA: event intake, persistence, names, live updates for the panel."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import re
import time
import zipfile
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from . import acurite, airtime, battery, caseta_groups, esphome_radio, gateway_registry, ha_lorawan, lora, lorawan, lorawan_esphome, lorawan_ota, makerfabs, ook, spectrum, wifi_scan
from . import fsk
from . import device_plugins
from .lorawan_join import LINK_RATE, JoinManager, register_profiles
from .lorawan_traffic import Traffic
from . import protocols
from .const import EVENT_WIFI_SCAN
from .const import (DOMAIN, EVENT_PACKET, EVENT_PULSES, EVENT_REJECT, EVENT_SPECTRUM, EVENT_WATCH, KIND_LORAWAN, KIND_MAKERFABS_SOIL, KIND_MOTION, KIND_PICO, KIND_SHADE,
                    MAKERFABS_STALE_S, SEED_FILE, SIGNAL_DEVICE_UPDATE, SIGNAL_NEW_DEVICE, STORAGE_KEY, STORAGE_VERSION)
from .tracker import Tracker, describe_packet, frame_decode, packet_view

_LOGGER = logging.getLogger(__name__)
WT_KINDS = ("wt_climate", "wt_pir", "wt_leak", "wt_tag")
OOK_UNMATCHED_S = 5
ENTITY_KINDS = (KIND_MOTION, KIND_PICO, KIND_SHADE, KIND_MAKERFABS_SOIL, KIND_LORAWAN, esphome_radio.PROTOCOL,
                acurite.KIND_5N1) + WT_KINDS
KIND_LABEL = {KIND_MOTION: "Motion sensor", KIND_PICO: "Pico remote", "light": "Dimmer or switch",
              "dimmer": "Dimmer", "switch": "Switch", KIND_SHADE: "Shade", "device_unknown": "Unknown device",
              "wt_climate": "Temperature tag", "wt_pir": "Motion tag", "wt_leak": "Water leak sensor",
              "wt_hub": "Tag Manager", "wt_tag": "Tag", KIND_MAKERFABS_SOIL: "Soil moisture sensor",
              KIND_LORAWAN: "LoRaWAN device", esphome_radio.PROTOCOL: "ESPHome node",
              acurite.KIND_5N1: "Weather station"}
# Configuration entities a RadioHA gateway exposes (ESPHome): field -> (domain, object id suffix)
GATEWAY_ENTITIES = {"protocol": ("select", "radio_protocol"), "frequency": ("number", "radio_frequency"),
                    "settings": ("text", "radio_settings"),
                    "sync": ("text", "wirelesstag_sync"), "correction": ("number", "crystal_correction"),
                    "auto": ("switch", "auto_crystal_correction"), "ack_slot": ("number", "wirelesstag_ack_slot"),
                    "makerfabs_ready": ("binary_sensor", "makerfabs_radio_ready"),
                    "espnow_ready": ("binary_sensor", "radioha_esp_now_ready")}
WIRELESSTAG_ROLES = ("primary", "listener", "migration")
PROTOCOLS = {"lorawan": {"label": "LoRaWAN"}, esphome_radio.PROTOCOL: {"label": "ESPHome sensors"},
             "makerfabs": {"label": "Makerfabs", "frequency": 915},
             ook.PROTOCOL: {"label": "433 MHz sensors (AcuRite weather)", "frequency": 433.92},
             "lutron_caseta": {"label": "Lutron Caseta", "frequency": 433.6028},
             "wirelesstag": {"label": "WirelessTag", "frequency": 431.0125,
                             "networks": [{"label": "West (431.0125 MHz, sync 2a d1)", "frequency": 431.0125, "sync": "2a d1"},
                                          {"label": "Garage (437.092 MHz, sync 52 97)", "frequency": 437.092, "sync": "52 97"}]}}
GENERIC_MODES = {fsk.PROTOCOL: fsk, lora.PROTOCOL: lora}    # signal types a generic gateway takes radio settings for
SYSTEMS = {"lorawan": "LoRaWAN", "makerfabs": "Makerfabs", "lutron_caseta": "Caseta", "wirelesstag": "WirelessTag",
           esphome_radio.PROTOCOL: "ESPHome", acurite.PROTOCOL: "AcuRite"}


def _to_int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _blank_device(key: str, kind: str) -> dict:
    protocol = key.partition(":")[0]
    if protocol not in PROTOCOLS:
        protocol = "lutron_caseta"
    return {"key": key, "kind": kind, "protocol": protocol, "name": None, "area": None, "ha_device_id": None,
            "first_seen": 0, "last_seen": 0, "packets": 0, "events": 0, "state": {}, "signal": {}}


class WatchInUse(ValueError):
    """Another panel is watching a different channel on this gateway."""


class RadioHAHub:
    """Owns the tracker and connects it to Home Assistant."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, lorawan_config: dict | None = None) -> None:
        self.hass = hass
        self.entry = entry
        self.tracker = Tracker()
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._subscribers: set[Callable[[dict], None]] = set()
        self._dirty_devices: set[str] = set()
        self._dirty_gateways: set[str] = set()
        self._dirty_packets: dict[int, dict] = {}
        self._tick_devices: set[str] = set()
        self._flush_unsub: CALLBACK_TYPE | None = None
        self._save_pending = False
        self._shade_ids: set[str] = set()
        self._crystal_offsets: dict[str, list[float]] = {}   # gateway -> offsets (ppm) of recent frames on a narrow system
        self._ook_unmatched: dict[str, float] = {}      # gateway -> when its last unmatched pulse train was kept
        self._caseta_groups_by_bridge: dict[str, dict] = {}
        self._caseta_groups: dict[str, dict] = {}
        self._caseta_rooms_by_bridge: dict[str, dict] = {}
        self._caseta_rooms: dict[str, dict] = {}
        self._caseta_config_task: asyncio.Task | None = None
        self._caseta_entity_ids: dict[str, str] = {}
        self._caseta_entity_unsub: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._gateway_locks: dict[str, asyncio.Lock] = {}
        self._spectrum_scans: dict[str, dict] = {}
        self._spectrum_status: dict[str, dict] = {}
        self._watches: dict[str, dict] = {}
        self._lorawan_config = lorawan_config
        self._lorawan_transport: asyncio.DatagramTransport | None = None
        self._lorawan_forwarder: lorawan.PacketForwarder | None = None
        self._lorawan_listen: tuple[str, int] = ("0.0.0.0", 1700)
        self._gateway_store: Store = Store(hass, 1, "radioha.gateways")
        self._gateway_registry = gateway_registry.GatewayRegistry()
        self._dirty_pending = False
        self.lorawan_joins: JoinManager | None = None
        self.plugin_problems: list[str] = []
        self.lorawan_traffic = Traffic()
        self._lorawan_esphome = lorawan_esphome.Assembler()
        self._lorawan_esphome_seen: dict[str, int] = {}
        self._wifi_scans: dict[str, tuple[str, asyncio.Future]] = {}
        self._ha_lorawan = None
        self._ha_lorawan_unregister = None
        self._dirty_joins = False
        self._dirty_candidates = False

    # ---- lifecycle ------------------------------------------------------------------------------------------------
    async def async_start(self) -> None:
        data = await self._store.async_load() or {}
        for key, saved in (data.get("devices") or {}).items():
            if isinstance(saved, dict) and "kind" in saved:
                dev = _blank_device(key, saved["kind"])
                dev.update(saved)
                dev["key"] = key
                if not isinstance(dev.get("state"), dict):
                    dev["state"] = {}
                if not isinstance(dev.get("signal"), dict):
                    dev["signal"] = {}
                self.tracker.devices[key] = dev
        for key, saved in (data.get("gateways") or {}).items():
            if isinstance(saved, dict):
                gw = {"key": key, "name": key, "ha_device_id": None, "radios": {}, "packets": 0, "first_seen": 0,
                      "last_seen": 0, "last_rssi": None}
                gw.update(saved)
                gw["key"] = key
                if not isinstance(gw.get("radios"), dict):
                    gw["radios"] = {}
                self.tracker.gateways[key] = gw
        await self._async_apply_seed()
        for dev in self.tracker.devices.values():
            if dev["kind"] == KIND_MAKERFABS_SOIL:
                makerfabs.update_soil_moisture(dev)
            if dev["protocol"] != "lorawan":
                battery.update_estimate(dev)
            self._resolve(dev)

        self.tracker.is_shade = self._is_lutron_shade
        self.tracker.light_key = self._lutron_light_key
        self.tracker.on_new_device = self._on_new_device
        self.tracker.on_device_event = self._on_device_event
        self.tracker.on_change = self._on_change
        self._caseta_groups_by_bridge = data.get("caseta_groups", data.get("caseta_shade_groups")) or {}
        self._caseta_rooms_by_bridge = data.get("caseta_rooms") or {}
        self._apply_caseta_groups()
        self._apply_caseta_rooms()
        self._refresh_caseta_entities()
        self._start_caseta_refresh()
        self._unsubs.append(async_track_time_interval(self.hass, self._start_caseta_refresh,
                                                     timedelta(minutes=10)))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_PACKET, self._handle_event))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_SPECTRUM, self._handle_spectrum))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_WATCH, self._handle_watch))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_WIFI_SCAN, self._handle_wifi_scan))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_REJECT, self._handle_reject))
        self._unsubs.append(self.hass.bus.async_listen(EVENT_PULSES, self._handle_pulses))
        self._unsubs.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._gateway_entity_changed))
        for entity in er.async_get(self.hass).entities.values():
            self._discover_gateway(entity)
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=60)))
        await self._async_start_lorawan(self._lorawan_config)
        if self.lorawan_joins is not None:
            self._ha_lorawan, self._ha_lorawan_unregister = await ha_lorawan.async_register(
                self.hass, self.entry, self._ha_lorawan_devices)

    def _ha_lorawan_devices(self) -> dict:
        """Joined devices as Home Assistant's LoRaWAN hub lists them."""
        joins = self.lorawan_joins
        if joins is None:
            return {}
        library = {entry["id"]: entry for entry in joins.profile_library()}
        devices = {}
        for dev_eui, address, observation, _uplinks in joins.joined_devices():
            app = joins.app_view(dev_eui) or {}
            profile = library.get(app.get("profile"), {})
            dev = self.tracker.devices.get(f"lorawan:{dev_eui}", {})
            last = None
            if observation and observation.get("at"):
                last = {"at": observation["at"],
                        "heard": {observation["gateway"]: (observation.get("rssi"), observation.get("snr"))}}
            # A name the user gave wins. Without one, the profile's maker and model with the end of the ID reads
            # better in Home Assistant's list than the bare 16-digit ID.
            given = dev.get("name") or dev.get("ha_name") or ""
            if not given or dev_eui.upper() in given.upper():
                label = " ".join(part for part in (profile.get("manufacturer"), profile.get("model")) if part)
                given = f"{label or 'LoRaWAN device'} {dev_eui[-4:].upper()}" if not dev.get("name") else given
            devices[dev_eui] = {"name": given, "profile": app.get("profile"), "address": f"{address:08X}",
                                "manufacturer": profile.get("manufacturer"), "model": profile.get("model"), "last": last}
        return devices

    async def async_stop(self) -> None:
        if self._ha_lorawan_unregister is not None:
            self._ha_lorawan_unregister()
            self._ha_lorawan = self._ha_lorawan_unregister = None
        if self._caseta_config_task and not self._caseta_config_task.done():
            self._caseta_config_task.cancel()
            await asyncio.gather(self._caseta_config_task, return_exceptions=True)
        if self._caseta_entity_unsub:
            self._caseta_entity_unsub()
            self._caseta_entity_unsub = None
        if self.lorawan_joins is not None:
            await self.lorawan_joins.async_stop()
            self.lorawan_joins = None
        if self._lorawan_transport is not None:
            self._lorawan_transport.close()
            self._lorawan_transport = None
        self._lorawan_forwarder = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for scan in self._spectrum_scans.values():
            scan["cancel_timeout"]()
        self._spectrum_scans.clear()
        for watch in self._watches.values():
            watch["cancel_timeout"]()
        self._watches.clear()
        if self._flush_unsub:
            self._flush_unsub()
            self._flush_unsub = None
        await self._store.async_save(self._data_to_save())

    @callback
    def _start_caseta_refresh(self, _now: Any = None) -> None:
        if not self._caseta_config_task or self._caseta_config_task.done():
            self._caseta_config_task = self.hass.async_create_background_task(
                self._async_refresh_caseta_configuration(), "RadioHA Caséta rooms and Pico groups")

    async def _async_refresh_caseta_configuration(self) -> None:
        entries = self.hass.config_entries.async_entries("lutron_caseta")
        refreshed = {entry.entry_id: self._caseta_groups_by_bridge[entry.entry_id] for entry in entries
                     if entry.entry_id in self._caseta_groups_by_bridge}
        rooms = {entry.entry_id: self._caseta_rooms_by_bridge[entry.entry_id] for entry in entries
                 if entry.entry_id in self._caseta_rooms_by_bridge}
        for entry in entries:
            bridge = getattr(getattr(entry, "runtime_data", None), "bridge", None)
            if bridge is None:
                continue

            async def read(path: str) -> dict:
                # Use the active integration's paired connection for LEAP resources without public wrappers.
                response = await bridge._request("ReadRequest", path)
                return response.Body

            devices = None
            try:
                async with asyncio.timeout(30):
                    devices = (await read("/device"))["Devices"]
                    refreshed[entry.entry_id] = await caseta_groups.read_pico_groups(read, devices)
            except Exception as err:  # A temporary bridge failure must preserve the cached assignments.
                _LOGGER.debug("Could not refresh Caseta Pico groups for %s: %s", entry.title, type(err).__name__)
            if devices is not None:
                try:
                    async with asyncio.timeout(10):
                        areas = (await read("/area"))["Areas"]
                        rooms[entry.entry_id] = caseta_groups.device_rooms(devices, areas)
                except Exception as err:
                    _LOGGER.debug("Could not refresh Caseta rooms for %s: %s", entry.title, type(err).__name__)
        if self._caseta_groups_by_bridge != refreshed:
            self._caseta_groups_by_bridge = refreshed
            self._apply_caseta_groups()
            self._schedule_save()
        if self._caseta_rooms_by_bridge != rooms:
            self._caseta_rooms_by_bridge = rooms
            self._apply_caseta_rooms()
            self._schedule_save()

    @callback
    def _apply_caseta_rooms(self) -> None:
        self._caseta_rooms = {key: room for rooms in self._caseta_rooms_by_bridge.values() for key, room in rooms.items()}
        for dev in self.tracker.devices.values():
            if dev["protocol"] == "lutron_caseta":
                self._on_change("device", dev["key"])

    @callback
    def _apply_caseta_groups(self) -> None:
        by_device: dict[str, dict] = {}
        by_pico: dict[str, dict] = {}
        aliases = {}
        for dev in self.tracker.devices.values():
            if dev["key"].startswith("lutron_net:") and (factory := self._caseta_factory_key(dev)):
                aliases.setdefault(factory, dev["key"])
        for bridge_groups in self._caseta_groups_by_bridge.values():
            for factory, groups in bridge_groups.items():
                key = aliases.get(factory, factory)
                kind = next((group.get("kind", KIND_SHADE) for group in groups.values()
                             if group.get("kind") != "device_unknown"), "device_unknown")
                dev = self.tracker.devices.get(key)
                if dev is None:
                    dev = self.tracker.devices[key] = _blank_device(key, kind)
                    self._on_new_device(dev)
                elif dev["kind"] == "device_unknown" and kind != "device_unknown":
                    dev["kind"] = kind
                    self._on_new_device(dev)
                by_device.setdefault(key, {}).update(groups)
                for pico, group in groups.items():
                    by_pico.setdefault(pico, {})[key] = group
        previous, self._caseta_groups = self._caseta_groups, by_device
        self.tracker.pico_groups = by_pico
        self._refresh_caseta_entities()
        for key in previous.keys() | by_device.keys():
            if previous.get(key) != by_device.get(key):
                self._on_change("device", key)

    async def _async_start_lorawan(self, config: dict | None) -> None:
        # The gateway list lives in RadioHA's own storage. Gateways from an older configuration.yaml are taken over once.
        registry = self._gateway_registry = gateway_registry.GatewayRegistry(
            await self._gateway_store.async_load(), config["gateways"] if config else None)
        if registry.changed:
            await self._gateway_store.async_save(registry.data())
        gateways = registry.gateways
        for eui, settings in gateways.items():
            gw = self.tracker.register_gateway(f"lorawan-{eui}")
            gw["name"] = settings["name"]
            gw["lorawan"] = {"eui": eui.upper(), "channel_plan": settings["channel_plan"]}
        store = Store(self.hass, 1, "radioha.lorawan", private=True, atomic_writes=True)

        async def save_join_state(state: dict) -> None:
            await store.async_save(state)
            # Store logs write errors internally. Verify nonce and key state before transmitting.
            if await store.async_load() != state:
                raise OSError("LoRaWAN state could not be persisted")

        forwarder = self._lorawan_forwarder = lorawan.PacketForwarder(
            gateways, self._lorawan_contact, self._lorawan_reception, self._lorawan_stat, self._lorawan_unknown)
        async def send(eui: str, source_ip: str | None, packet: dict) -> str:
            if "link" in packet:
                if eui.removeprefix("lorawan-") in gateways:      # a packet forwarder with an ESP-NOW radio
                    return await forwarder.async_transmit_link(eui.removeprefix("lorawan-"), packet["link"])
                return await self._async_link_transmit(eui, packet["link"])
            return await forwarder.async_transmit(eui, source_ip, packet)

        async def transmit(eui: str, source_ip: str | None, packet: dict) -> str:
            result = await send(eui, source_ip, packet)
            try:
                gateway = eui if eui in self.tracker.gateways else f"lorawan-{eui}"
                if "link" in packet:
                    self.lorawan_traffic.downlink(gateway, bytes(packet["link"]), data_rate=LINK_RATE,
                                                  frequency_hz=None, result=result)
                else:
                    self.lorawan_traffic.downlink(gateway, base64.b64decode(packet["data"]), data_rate=packet.get("datr"),
                                                  frequency_hz=round(packet["freq"] * 1e6), result=result,
                                                  power=packet.get("powe"))
            except (KeyError, TypeError, ValueError):
                _LOGGER.debug("Could not log a LoRaWAN downlink", exc_info=True)
            return result

        if device_plugins.problems is None:     # once for each start of Home Assistant: a profile is registered once
            found, device_plugins.problems = await self.hass.async_add_executor_job(
                device_plugins.load, Path(self.hass.config.path(device_plugins.FOLDER)))
            try:
                register_profiles(found)
            except ValueError as err:
                device_plugins.problems.append(str(err))
                _LOGGER.warning("RadioHA device plugins were not loaded: %s", err)
        self.plugin_problems = device_plugins.problems
        self.lorawan_joins = JoinManager(gateways, await store.async_load() or {}, save_join_state,
                                         transmit, self._lorawan_join_changed)
        self.lorawan_updates = lorawan_ota.Updates(self.lorawan_joins)

        def gateway_info(key: str) -> tuple[str, float | None]:
            gw = self.tracker.gateways.get(key)
            return (self._gateway_name(gw), gw.get("last_seen") or None) if gw else (key, None)

        self.lorawan_joins.gateway_info = gateway_info
        self.lorawan_joins.node_schema = (
            lambda dev_eui: self.tracker.devices.get(f"lorawan:{dev_eui}", {}).get("esphome_schema"))
        for eui in gateways:
            self.tracker.gateways[f"lorawan-{eui}"]["lorawan"]["tx_power"] = self.lorawan_joins.power(eui)
        for device in self.lorawan_joins.joined_devices():
            self.tracker.restore_lorawan_device(*device)
            self._sync_lorawan_readings(device[0])
        # Always listening, so a gateway pointed at Home Assistant can be found and added from the panel.
        bind, port = self._lorawan_listen = (config["bind"], config["port"]) if config else ("0.0.0.0", 1700)
        try:
            self._lorawan_transport, _ = await self.hass.loop.create_datagram_endpoint(
                lambda: forwarder,
                local_addr=(bind, port),
            )
        except OSError:
            _LOGGER.exception("Could not start the LoRaWAN gateway listener on %s:%s", bind, port)
        else:
            _LOGGER.info("LoRaWAN gateway listener started on %s:%s", bind, port)

    # ---- packet-forwarder gateways: added, changed and removed from the panel --------------------------------------
    @callback
    def _lorawan_unknown(self, eui: str, ip: str) -> None:
        if self._gateway_registry.knock(eui, ip, time.time()):
            self._dirty_pending = True
            self._schedule_flush()

    def pending_gateways_view(self) -> dict:
        registry = self._gateway_registry
        return {"pending": [{**entry, "eui": entry["eui"].upper()} for entry in registry.pending(time.time())],
                "ignored": [eui.upper() for eui in sorted(registry.ignored)]}

    def _pending_changed(self) -> None:
        self._send_update({"now": time.time(), "devices": [], "gateways": [], "packets": [],
                           "pending_gateways": self.pending_gateways_view()})

    def _apply_lorawan_gateway(self, eui: str) -> dict:
        settings = self._gateway_registry.gateways[eui]
        key = f"lorawan-{eui}"
        gw = self.tracker.register_gateway(key)
        gw["name"] = settings["name"]
        status = gw["lorawan"] if isinstance(gw.get("lorawan"), dict) else {}
        status.update(eui=eui.upper(), channel_plan=settings["channel_plan"])
        gw["lorawan"] = status
        self.lorawan_joins.set_gateway(eui, settings["channel_plan"], settings.get("tx_power", 14))
        status["tx_power"] = self.lorawan_joins.power(eui)
        self._lorawan_forwarder.set_gateways(self._gateway_registry.gateways)
        self._on_change("gateway", key)
        self._schedule_save()
        return gw

    async def async_save_lorawan_gateway(self, eui: str, name: str, channel_plan: str, new: bool) -> dict:
        """Add a packet-forwarder gateway, or rename one and change its channel plan. No restart is needed."""
        if self.lorawan_joins is None or self._lorawan_forwarder is None:
            raise ValueError("The LoRaWAN listener is unavailable.")
        registry = self._gateway_registry
        eui = registry.add(eui, name, channel_plan) if new else registry.update(eui, name, channel_plan)
        await self._gateway_store.async_save(registry.data())
        gw = self._apply_lorawan_gateway(eui)
        self._pending_changed()
        return self.gateway_view(gw)

    async def async_remove_lorawan_gateway(self, key: str) -> None:
        gw = self.tracker.gateways.get(key)
        if gw is None or not isinstance(gw.get("lorawan"), dict) or self.lorawan_joins is None:
            raise ValueError("This is not a LoRaWAN gateway.")
        registry = self._gateway_registry
        eui = registry.remove(gw["lorawan"]["eui"])
        await self._gateway_store.async_save(registry.data())
        self.lorawan_joins.remove_gateway(eui)
        self._lorawan_forwarder.set_gateways(registry.gateways)
        del self.tracker.gateways[key]
        for dev in self.tracker.devices.values():
            if dev["signal"].pop(key, None) is not None:
                self._dirty_devices.add(dev["key"])
        self._schedule_save()
        self._schedule_flush()
        self._send_update({"now": time.time(), "devices": [], "gateways": [], "packets": [], "removed_gateways": [key]})

    async def async_ignore_gateway(self, eui: str, ignored: bool) -> dict:
        """Hide an unknown gateway for good, or let it be listed again."""
        registry = self._gateway_registry
        registry.ignore(eui) if ignored else registry.restore(eui)
        await self._gateway_store.async_save(registry.data())
        self._pending_changed()
        return self.pending_gateways_view()

    async def async_gateway_setup(self) -> dict:
        """What the add-a-gateway wizard shows: where gateways must send, and the ESPHome devices and their state."""
        bind, port = self._lorawan_listen
        address = bind
        if bind in ("0.0.0.0", "::"):
            try:
                from homeassistant.components import network
                address = await network.async_get_source_ip(self.hass)
            except Exception:  # noqa: BLE001 - the wizard then asks for Home Assistant's address in words
                address = None
        dev_reg = dr.async_get(self.hass)
        by_device = {gw["ha_device_id"]: gw for gw in self.tracker.gateways.values() if gw.get("ha_device_id")}
        esphome = []
        for entry in self.hass.config_entries.async_entries("esphome"):
            device = next(iter(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)), None)
            gw = by_device.get(device.id) if device else None
            esphome.append({"name": (device.name_by_user or device.name if device else None) or entry.title,
                            "device_id": device.id if device else None,
                            "gateway": gw["key"] if gw else None,
                            "last_seen": (gw.get("last_seen") or None) if gw else None})
        esphome.sort(key=lambda row: (row["gateway"] is None, row["name"].lower()))
        return {"address": address, "port": port, "listening": self._lorawan_transport is not None,
                "channel_plans": list(gateway_registry.CHANNEL_PLANS), "esphome": esphome}

    @callback
    def _lorawan_join_changed(self) -> None:
        self._dirty_joins = True
        self._schedule_flush()
        if self._ha_lorawan is not None:
            self._ha_lorawan.sync()

    @callback
    def lorawan_profile_updated(self, profile_id: str) -> None:
        for entry in self.lorawan_joins.view():
            key = f"lorawan:{entry['dev_eui']}"
            if entry.get("profile") == profile_id and key in self.tracker.devices:
                self._on_change("device", key)

    async def async_approve_lorawan_join(self, dev_eui: str, gateway: str, app_key: str | None, profile: str | None = None) -> dict:
        joins = self.lorawan_joins
        if joins is None or (self._lorawan_transport is None and gateway.startswith("lorawan-")):
            raise ValueError("The LoRaWAN listener is unavailable.")
        await joins.async_approve(dev_eui, gateway, app_key, profile)
        return next(row for row in joins.view() if row["dev_eui"] == dev_eui)

    async def async_remove_lorawan_device(self, key: str, *, registry: bool = False) -> None:
        """Forget a LoRaWAN device's key and session; with registry, also delete its Home Assistant device."""
        if not key.startswith("lorawan:") or self.lorawan_joins is None:
            raise ValueError("This is not a LoRaWAN device.")
        await self.lorawan_joins.async_remove(key.partition(":")[2])
        if registry and (entry := self._find_own_device(key)) is not None:
            dr.async_get(self.hass).async_remove_device(entry.id)
        if self.tracker.devices.pop(key, None) is not None:
            self._schedule_save()

    async def async_set_lorawan_gateway_power(self, key: str, dbm: int) -> dict:
        gw = self.tracker.gateways.get(key)
        if gw is None or "lorawan" not in gw or self.lorawan_joins is None:
            raise ValueError("This is not a LoRaWAN gateway.")
        eui = gw["lorawan"]["eui"].lower()
        await self.lorawan_joins.async_set_power(eui, dbm)
        gw["lorawan"]["tx_power"] = self.lorawan_joins.power(eui)
        self._on_change("gateway", key)
        return self.gateway_view(gw)

    async def async_configure_lorawan_device(self, key: str, profile: str | None, interval: int | None) -> dict:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        dev_eui = key.partition(":")[2]
        await self.lorawan_joins.async_configure(dev_eui, profile, interval)
        self._sync_lorawan_readings(dev_eui)
        return self.device_view(dev)

    async def async_set_lorawan_tx_power(self, key: str, mode: str, reserve: int, second: bool, lowest_dbm: int,
                                         level_dbm: int) -> dict:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        await self.lorawan_joins.async_set_tx_power(key.partition(":")[2], mode, reserve, second, lowest_dbm, level_dbm)
        return self.device_view(dev)

    def _lorawan_device(self, key: str) -> tuple[dict, str]:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        return dev, key.partition(":")[2]

    async def async_set_lorawan_plugin_settings(self, key: str, values: dict) -> dict:
        dev, dev_eui = self._lorawan_device(key)
        await self.lorawan_joins.async_set_plugin_settings(dev_eui, values)
        self._on_change("device", key)
        return self.device_view(dev)

    async def async_run_lorawan_action(self, key: str, name: str) -> dict:
        dev, dev_eui = self._lorawan_device(key)
        await self.lorawan_joins.async_run_action(dev_eui, name)
        self._on_change("device", key)
        return self.device_view(dev)

    async def async_set_place(self, key: str, mac: str, name: str, offset: int) -> dict:
        """Name the place of a beacon or access point. Every tracker that heard it gets its room worked out again."""
        dev, _ = self._lorawan_device(key)
        for dev_eui in await self.lorawan_joins.async_set_place(mac, name, offset):
            if f"lorawan:{dev_eui}" in self.tracker.devices:
                self._sync_lorawan_readings(dev_eui)
        return self.device_view(dev)

    def _sync_lorawan_readings(self, dev_eui: str) -> None:
        dev = self.tracker.devices[f"lorawan:{dev_eui}"]
        app = self.lorawan_joins.app_view(dev_eui)
        readings = app["readings"] if app else {}
        dev["lorawan_soil"] = bool(app and app["profile"] in ("makerfabs_agrosense_soil", "makerfabs_lowaasr01"))
        previous = dev.pop("lorawan_readings", [])
        for field in previous:
            if field not in readings:
                dev["state"].pop(field, None)
        dev["state"].update(readings)
        if dev["lorawan_soil"]:
            makerfabs.update_soil_moisture(dev)
            if "soil_moisture_pct" in dev["state"]:
                readings["soil_moisture_pct"] = dev["state"]["soil_moisture_pct"]
        battery.update_estimate(dev, app["profile"] if app else None)
        if "battery_estimate_pct" in dev["state"]:
            readings["battery_estimate_pct"] = dev["state"]["battery_estimate_pct"]
        else:
            readings.pop("battery_estimate_pct", None)
        dev["lorawan_readings"] = list(readings)
        if set(readings).difference(previous):
            self._on_new_device(dev)
        self._on_device_event(dev, {"kind": "uplink"})
        self._on_change("device", dev["key"])

    def set_soil_calibration(self, key: str, dry_adc: int | None, wet_adc: int | None) -> dict:
        dev = self.tracker.devices.get(key)
        if dev is None or makerfabs.soil_calibration(dev) is None:
            raise ValueError("This device has no Makerfabs soil moisture converter.")
        if dry_adc is None and wet_adc is None:
            dev.pop("soil_calibration", None)
        else:
            dev["soil_calibration"] = makerfabs.check_moisture_calibration(dry_adc, wet_adc)
        before = "soil_moisture_pct" in dev["state"]
        makerfabs.update_soil_moisture(dev)
        if not before and "soil_moisture_pct" in dev["state"]:
            self._on_new_device(dev)
        self._on_device_event(dev, {"kind": "soil_calibration"})
        self._on_change("device", key)
        return self.device_view(dev)

    async def async_queue_formatter(self, key: str, fport: int, text: str) -> dict:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        await self.lorawan_joins.async_queue_formatter(key.partition(":")[2], fport, text)
        self._on_change("device", key)
        return self.device_view(dev)

    async def async_queue_lorawan_configuration(self, key: str, profile_id: str, values: dict) -> dict:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        await self.lorawan_joins.async_queue_configuration(key.partition(":")[2], profile_id, values)
        self._on_change("device", key)
        return self.device_view(dev)

    def _lorawan_application_uplink(self, packet: dict, dev_eui: str, address: int) -> None:
        self.tracker.attribute_lorawan_uplink(packet, dev_eui, address)
        application = packet.get("_lorawan_application")
        if application and application[1] in lorawan_esphome.PORTS:
            self._lorawan_esphome_payload(packet, dev_eui, application[1], application[2])
        self._sync_lorawan_readings(dev_eui)
        if self._ha_lorawan is not None and (status := self.lorawan_joins.device_status(dev_eui)):
            self._ha_lorawan.status(dev_eui, status)

    def _lorawan_packet_decoded(self, packet: dict, dev_eui: str | None,
                                report: tuple[int, bytes] | None, result: dict) -> None:
        packet["decode"] = result
        if dev_eui is not None and report is not None:
            packet["_lorawan_application"] = (dev_eui, *report)
            if self._ha_lorawan is not None:
                heard = {gateway: (rssi, packet.get("lorawan_rx", {}).get(gateway, {}).get("snr"))
                         for gateway, rssi in packet.get("heard", {}).items()}
                self._ha_lorawan.uplink(dev_eui, report[0], report[1], packet["t"], heard)
        self._on_change("packet", str(packet["seq"]))

    async def async_test_packet_decode(self, seq: int, captured_at: float) -> dict:
        packet = next((item for item in reversed(self.tracker.packets) if item["seq"] == seq and item["t"] == captured_at), None)
        if packet is None:
            raise ValueError("This packet has left the live buffer.")
        if packet["protocol"] == esphome_radio.PROTOCOL:
            return packet["decode"]
        info = describe_packet(packet["protocol"], bytes.fromhex(packet["hex"]))
        if packet["protocol"] == "lorawan" and packet["kind"] == "uplink":
            application = packet.get("_lorawan_application")
            if application is not None and self.lorawan_joins is not None:
                return await self.lorawan_joins.async_inspect_application(*application)
            result = packet["decode"]
        else:
            result = frame_decode(info)
        return {**result, "values": info} if result["ok"] else result

    @callback
    def _lorawan_contact(self, eui: str) -> None:
        key = f"lorawan-{eui}"
        gw = self.tracker.gateways[key]
        gw["lorawan"]["last_contact"] = time.time()
        self._on_change("gateway", key)

    def _lorawan_stat(self, eui: str, stat: dict) -> None:
        """Keep the gateway's own counters: the latest report and hourly totals for two days."""
        gw = self.tracker.gateways[f"lorawan-{eui}"]
        now = time.time()
        status = gw["lorawan"]
        status["stats"] = {"at": now, **stat}
        hour = int(now // 3600) * 3600
        history = status.setdefault("history", [])
        if not history or history[-1][0] != hour:
            history.append([hour, 0, 0, 0])
            del history[:-48]
        history[-1][1] += int(stat.get("rxok", 0))      # packets received with a good checksum
        history[-1][2] += int(stat.get("rxfw", 0))      # packets passed on to RadioHA
        history[-1][3] += int(stat.get("txnb", 0))      # packets transmitted
        self._dirty_gateways.add(gw["key"])
        self._schedule_flush()

    def _lorawan_device(self, key: str) -> tuple[dict, str]:
        dev = self.tracker.devices.get(key)
        if dev is None or dev.get("protocol") != "lorawan" or self.lorawan_joins is None:
            raise ValueError("Unknown LoRaWAN device.")
        return dev, key.partition(":")[2]

    def lorawan_frames(self, key: str) -> dict:
        """A device's recent frames and its command queue, for the frame log."""
        _dev, dev_eui = self._lorawan_device(key)
        gateways = {gw["key"]: self._gateway_name(gw) for gw in self.tracker.gateways.values()}
        return {"frames": self.lorawan_joins.frames(dev_eui), "downlinks": self.lorawan_joins.downlink_view(dev_eui),
                "gateways": gateways}

    def lorawan_candidate_frames(self, dev_addr: str, limit: int = 200) -> dict:
        """Recent raw uplinks heard for a DevAddr that matches no adopted session, newest first.

        A candidate ("unmatched") device is heard in the clear but RadioHA holds no keys, so these frames are
        never decrypted: only the envelope (counter, port, size, data rate) and the still-encrypted payload are
        returned, with each frame's per-gateway signal. Shaped like the uplinks of lorawan_frames so the panel's
        frame log can render them, but with no 'downlinks' section — there is no session to send to.
        """
        addr = (dev_addr or "").upper()
        gateways = {gw["key"]: self._gateway_name(gw) for gw in self.tracker.gateways.values()}
        frames: list[dict] = []
        for packet in self.lorawan_traffic.packets:
            if packet.get("dir") != "up":
                continue
            frame = packet.get("frame") or {}
            if (frame.get("dev_addr") or "").upper() != addr or "fcnt" not in frame:
                continue
            frames.append({"at": packet["at"], "kind": "uplink",
                           "confirmed": "Confirmed" in (frame.get("type") or ""),
                           "counter": frame.get("fcnt"), "fport": frame.get("fport"),
                           "payload": frame.get("frm_payload"), "gateways": packet.get("gateways") or [],
                           "data_rate": packet.get("data_rate"), "frequency_hz": packet.get("frequency_hz")})
        frames.reverse()
        return {"frames": frames[:limit], "downlinks": None, "gateways": gateways}

    def lorawan_traffic_view(self, span_s: int, limit: int) -> dict:
        """All LoRaWAN traffic: totals over time, load per channel and device, and the newest packets."""
        view = self.lorawan_traffic.view(span_s, limit)
        names, owners = {}, {}
        for row in self.lorawan_joins.view() if self.lorawan_joins is not None else ():
            device = self.tracker.devices.get(f"lorawan:{row['dev_eui']}")
            name = self.display_name(device) if device else row["dev_eui"]
            names[row["dev_eui"]] = name
            if row.get("dev_addr"):
                names[row["dev_addr"]] = name
                owners[row["dev_addr"]] = row["dev_eui"]
        logs: dict[str, dict] = {}
        packets = []
        for packet in view["packets"]:
            frame = packet["frame"]
            dev_eui = owners.get(frame.get("dev_addr"))
            if dev_eui is not None and "fcnt" in frame:
                # RadioHA holds this device's keys: add what the frame log read from it.
                if dev_eui not in logs:
                    logs[dev_eui] = {(entry["kind"], entry.get("counter", 0) & 0xFFFF): entry
                                     for entry in reversed(self.lorawan_joins.frames(dev_eui))
                                     if entry["kind"] in ("uplink", "downlink")}
                entry = logs[dev_eui].get(("uplink" if packet["dir"] == "up" else "downlink", frame["fcnt"]))
                if entry is not None and abs(entry["at"] - packet["at"]) < 30:
                    packet = {**packet, "known": {key: entry[key] for key in ("fport", "payload", "counter", "repeat")
                                                  if key in entry}}
            packets.append(packet)
        view["packets"] = packets
        view["names"] = names
        view["gateways"] = {gw["key"]: self._gateway_name(gw) for gw in self.tracker.gateways.values()}
        return view

    def lorawan_update(self, key: str, action: str, data: str = "", name: str = "", speed: int | None = None) -> dict:
        """Firmware update of an ESPHome node over the radio: start, cancel, or just read how far it is."""
        _dev, dev_eui = self._lorawan_device(key)
        if action == "start":
            self.lorawan_updates.start(dev_eui, data, name, speed)
        elif action == "cancel":
            self.lorawan_updates.cancel(dev_eui)
        elif action == "speed":
            self.lorawan_updates.change_speed(dev_eui, speed)
        return self.lorawan_updates.view(dev_eui)

    async def async_lorawan_downlink(self, key: str, action: str, *, fport: int = 0, payload: str = "",
                                     confirm: bool = False, command_id: str = "", class_c: bool = False,
                                     mode: str = "") -> dict:
        _dev, dev_eui = self._lorawan_device(key)
        joins = self.lorawan_joins
        if action == "queue":
            await joins.async_queue_downlink(dev_eui, fport, payload, confirm)
        elif action == "cancel":
            await joins.async_cancel_downlink(dev_eui, command_id)
        elif action == "class":
            await joins.async_set_class_c(dev_eui, class_c)
        elif action == "reset_counters":
            await joins.async_reset_counters(dev_eui)
        elif action == "reprovision":
            await joins.async_reprovision(dev_eui)
        elif action == "reprovision_mode":
            await joins.async_set_reprovision_mode(dev_eui, mode)
        else:
            raise ValueError("Unknown action.")
        self._on_change("device", key)
        return self.lorawan_frames(key)

    async def async_register_lorawan_device(self, dev_eui: str, app_key: str, join_eui: str | None,
                                            profile: str | None) -> dict:
        if self.lorawan_joins is None:
            raise ValueError("The LoRaWAN listener is unavailable.")
        await self.lorawan_joins.async_register(dev_eui, app_key, join_eui, profile)
        return {"devices": self.lorawan_joins.view()}

    async def async_register_lorawan_abp(self, dev_eui: str, dev_addr: str, nwk_key: str, app_key: str,
                                         join_eui: str | None, profile: str | None) -> dict:
        """Add an ABP device by its session keys (DevAddr + NwkSKey + AppSKey): it never joins, so RadioHA seeds
        the session and decrypts its uplinks from the first one heard, over a single-channel 'lite' gateway."""
        if self.lorawan_joins is None:
            raise ValueError("The LoRaWAN listener is unavailable.")
        await self.lorawan_joins.async_register_abp(dev_eui, dev_addr, nwk_key, app_key, join_eui, profile)
        return {"devices": self.lorawan_joins.view()}

    async def async_adopt_lorawan_by_key(self, dev_eui: str, app_key: str, device_type: str | None = None,
                                         join_eui: str | None = None) -> dict:
        """Adopt a heard ABP device (YoLink) by matching the entered AppKey to a heard frame's MIC, which reveals
        its DevAddr. The AppKey is never logged. See JoinManager.adopt_by_key for the match and FcNt rules."""
        if self.lorawan_joins is None:
            raise ValueError("The LoRaWAN listener is unavailable.")
        result = await self.lorawan_joins.adopt_by_key(dev_eui, app_key, device_type=device_type, join_eui=join_eui,
                                                       frames=list(self.lorawan_traffic.packets))
        return {**result, "devices": self.lorawan_joins.view()}

    def lorawan_candidates(self) -> list[dict]:
        """Heard uplink DevAddrs that match no adopted session, for the YoLink Compatible onboarding panel."""
        if self.lorawan_joins is None:
            return []
        return self.lorawan_joins.unadopted_candidates(list(self.lorawan_traffic.packets))

    def _lorawan_esphome_payload(self, packet: dict, dev_eui: str, port: int, payload: bytes) -> None:
        """A catalog or report fragment from an ESPHome node that joined over LoRaWAN."""
        dev = self.tracker.devices[f"lorawan:{dev_eui}"]
        if self._lorawan_esphome_seen.get(dev_eui) == packet["seq"]:
            return        # reported again after its answer went out
        self._lorawan_esphome_seen[dev_eui] = packet["seq"]
        message = self._lorawan_esphome.accept(dev_eui, port, payload, packet["t"])
        if message is None:
            packet["decode"] = {"ok": None, "message": "Waiting for the remaining ESPHome fragments."}
            return
        try:
            changed, summary = lorawan_esphome.apply(dev, port, message, packet["t"])
        except ValueError as err:
            packet["decode"] = {"ok": False, "message": str(err)}
            return
        packet["decode"] = {"ok": True, "message": summary}
        # The Home Assistant device is created at the join, before the node has said what it is called.
        entry = self._find_own_device(dev["key"])
        name = dev.get("esphome_name")
        if entry is not None and name and not entry.name_by_user and entry.name != name and dev_eui in (entry.name or ""):
            dr.async_get(self.hass).async_update_device(entry.id, name=name)
            dev["ha_name"] = name
            changed = True
        if changed:
            self._on_new_device(dev)
        self._schedule_save()

    @staticmethod
    def _wifi_scan_service(key: str) -> str:
        return f"{key.replace('-', '_')}_scan_wifi_channels"

    async def async_scan_wifi(self, key: str) -> dict:
        """Survey the 2.4 GHz Wi-Fi channels from a gateway's ESP-NOW radio and return the gateway with the result."""
        gw = self.tracker.gateways.get(key)
        service = self._wifi_scan_service(key)
        if gw is None or not self.hass.services.has_service("esphome", service):
            raise ValueError("This gateway cannot scan Wi-Fi channels. Update its firmware.")
        if key in self._wifi_scans:
            raise ValueError("A Wi-Fi channel scan is already running on this gateway.")
        scan_id = uuid4().hex[:12]
        done = self.hass.loop.create_future()
        self._wifi_scans[key] = (scan_id, done)
        try:
            await self.hass.services.async_call("esphome", service, {"scan_id": scan_id}, blocking=True)
            async with asyncio.timeout(20):
                await done
        except TimeoutError as err:
            raise ValueError("The gateway did not report its scan. Try again.") from err
        finally:
            self._wifi_scans.pop(key, None)
        return self.gateway_view(gw)

    @callback
    def _handle_wifi_scan(self, event: Event) -> None:
        data = event.data
        key = str(data.get("gateway") or "")
        gw = self.tracker.gateways.get(key)
        result = wifi_scan.parse(str(data.get("rows") or ""), _to_int(data.get("dwell_ms")) or 0,
                                 _to_int(data.get("home_channel")) or 1, time.time())
        if gw is None or result is None:
            return
        gw["wifi_scan"] = result
        self._on_change("gateway", key)
        self._schedule_save()
        waiting = self._wifi_scans.get(key)
        if waiting and waiting[0] == data.get("scan_id") and not waiting[1].done():
            waiting[1].set_result(None)

    @staticmethod
    def _link_service(key: str) -> str:
        return f"{key.replace('-', '_')}_lorawan_link_send"

    async def _async_link_transmit(self, key: str, payload: bytes) -> str:
        """Send a LoRaWAN downlink through an ESPHome gateway's ESP-NOW radio."""
        service = self._link_service(key)
        if not self.hass.services.has_service("esphome", service):
            return "GATEWAY_UNAVAILABLE"
        try:
            async with asyncio.timeout(1.5):
                await self.hass.services.async_call("esphome", service, {"data": payload.hex()}, blocking=True)
        except Exception:  # noqa: BLE001 - the next gateway that heard the node is tried instead
            return "GATEWAY_UNAVAILABLE"
        return "NONE"

    @callback
    def _lorawan_link_event(self, data: dict) -> None:
        """A LoRaWAN frame that an ESPHome gateway heard on ESP-NOW."""
        try:
            payload = bytes.fromhex(data["data"])
        except ValueError:
            return
        gateway = str(data.get("gateway") or data.get("device_id") or "gateway")
        channel = _to_int(data.get("channel")) or 1
        rssi = _to_int(data.get("rssi"))
        reception = lorawan.Reception(payload, (2407 + 5 * channel) * 1_000_000, rssi if rssi is not None else -100,
                                      None, LINK_RATE, 0, None)
        self._lorawan_heard(gateway, gateway, reception, "espnow", data.get("device_id"))

    @callback
    def _lorawan_reception(self, eui: str, reception: lorawan.Reception) -> None:
        key = f"lorawan-{eui}"
        if reception.data_rate == LINK_RATE:
            # Heard on the gateway's ESP-NOW radio: the join manager knows a link gateway by its RadioHA key.
            self._lorawan_heard(key, key, reception, "espnow")
        else:
            self._lorawan_heard(key, eui, reception, "sx1302")

    @callback
    def _lorawan_heard(self, key: str, eui: str, reception: lorawan.Reception, radio: str,
                       ha_device_id: str | None = None) -> None:
        now = time.time()
        self.lorawan_traffic.uplink(key, reception.payload, rssi=reception.rssi, snr=reception.snr,
                                    data_rate=reception.data_rate, frequency_hz=reception.frequency_hz, at=now)
        packet = self.tracker.handle(
            now, key, reception.payload.hex(), reception.rssi, radio=radio,
            protocol="lorawan", frequency=reception.frequency_hz, snr=reception.snr, ha_device_id=ha_device_id,
        )
        if packet is None:
            return
        packet.setdefault("lorawan_rx", {})[key] = {
            "at": now, "frequency_hz": reception.frequency_hz, "data_rate": reception.data_rate,
            "snr": reception.snr, "timestamp_us": reception.timestamp_us, "gps_time_ms": reception.gps_time_ms,
        }
        if packet["device"] is not None:
            # The tracker already authenticated this same RF packet before merging this copy.
            if self.lorawan_joins is not None:
                self.lorawan_joins.note_copy(eui, reception)      # a later gateway may still be the best one to answer
            self.tracker.attribute_lorawan_uplink(packet, packet["device"].partition(":")[2],
                                                  int.from_bytes(reception.payload[1:5], "little"))
        else:
            queued = self.lorawan_joins is not None and self.lorawan_joins.observe(
                eui, reception, received_at=now, on_uplink=partial(self._lorawan_application_uplink, packet),
                on_decode=partial(self._lorawan_packet_decoded, packet))
            if packet["kind"] == "uplink" and not queued:
                # Heard an uplink from no known session: it is (or refreshes) an unadopted "NO KEY" candidate, so
                # the onboarding panel's candidate list must be recomputed and pushed on the next flush. Nothing
                # else marks candidates dirty (an unmatched ABP uplink never changes join state).
                self._dirty_candidates = True
                self._schedule_flush()
                self._lorawan_packet_decoded(packet, None, None,
                                             {"ok": False, "message": "No matching authenticated LoRaWAN session for this uplink."})

    async def _async_apply_seed(self) -> None:
        """Optional <config>/radioha_seed.json: {device key: {name, area, kind}} for devices HA cannot name."""
        path = Path(self.hass.config.path(SEED_FILE))

        def _read() -> dict:
            if not path.is_file():
                return {}
            loaded = json.loads(path.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}

        try:
            seed = await self.hass.async_add_executor_job(_read)
        except (OSError, ValueError) as err:
            _LOGGER.warning("Could not read %s: %s", path, err)
            return
        for key, item in seed.items():
            if not isinstance(item, dict):
                continue
            dev = self.tracker.devices.get(key)
            if dev is None:
                dev = self.tracker.devices[key] = _blank_device(key, item.get("kind", "device_unknown"))
            if not dev.get("name") and item.get("name"):
                dev["name"] = item["name"]
            if not dev.get("area") and item.get("area"):
                dev["area"] = item["area"]

    def _data_to_save(self) -> dict:
        # A copy: the store writes in a worker thread while packets keep changing the live dicts.
        self._save_pending = False
        return json.loads(json.dumps({"devices": self.tracker.devices, "gateways": self.tracker.gateways,
                                      "caseta_groups": self._caseta_groups_by_bridge,
                                      "caseta_rooms": self._caseta_rooms_by_bridge}))

    def _schedule_save(self) -> None:
        if not self._save_pending:            # async_delay_save is a debounce: do not keep pushing it back
            self._save_pending = True
            self._store.async_delay_save(self._data_to_save, 120)

    # ---- names ----------------------------------------------------------------------------------------------------
    def lutron_identifier(self, dev: dict) -> tuple[str, int] | None:
        """A Caseta device's Home Assistant serial is its 4-byte radio ID in decimal."""
        key = dev["key"]
        if not key.startswith("lutron:"):
            return None
        try:
            return ("lutron_caseta", int(key.split(":", 1)[1], 16))
        except ValueError:
            return None

    def _resolve(self, dev: dict) -> None:
        """Link a device to the Lutron integration's device, if there is one, and take its name and area."""
        dev["ha_name"] = None
        dev["ha_area"] = None
        dev["ha_area_id"] = None
        dev["linked"] = False
        dev["ha_model"] = None
        ident = self.lutron_identifier(dev)
        entry = None
        if dev["kind"] == "light" and dev.get("name"):
            # Lights report under a network address, not their serial. If the name given to one (seed file or panel)
            # is the name of a Lutron device, use that device's model to tell a dimmer from a switch.
            match = self._find_lutron_by_name(dev["name"])
            if match is not None:
                dev["ha_device_id"] = match.id
                dev["ha_model"] = match.model
                if match.area_id:
                    area = ar.async_get(self.hass).async_get_area(match.area_id)
                    dev["ha_area"] = area.name if area else None
                    dev["ha_area_id"] = area.id if area else None
                return
        if ident is not None:
            entry = self._find_foreign_device(ident)
            dev["linked"] = entry is not None
        if entry is None:
            entry = self._find_own_device(dev["key"])
        if entry is None:
            dev["ha_device_id"] = None
            return
        dev["ha_device_id"] = entry.id
        dev["ha_name"] = entry.name_by_user or entry.name
        dev["ha_model"] = entry.model
        if entry.area_id:
            area = ar.async_get(self.hass).async_get_area(entry.area_id)
            dev["ha_area"] = area.name if area else None
            dev["ha_area_id"] = area.id if area else None

    def _find_own_device(self, key: str) -> dr.DeviceEntry | None:
        """The device RadioHA itself created for a radio device."""
        dev_reg = dr.async_get(self.hass)
        try:
            return dev_reg.async_get_device_by_identifier((DOMAIN, key), self.entry.entry_id)
        except (AttributeError, TypeError):
            return dev_reg.async_get_device(identifiers={(DOMAIN, key)})

    def _find_foreign_device(self, ident: tuple) -> dr.DeviceEntry | None:
        """A device with this identifier that belongs to another integration (the Lutron integration)."""
        dev_reg = dr.async_get(self.hass)
        try:
            found = list(dev_reg.async_get_devices(identifiers={ident}))
        except (AttributeError, TypeError):
            one = dev_reg.async_get_device(identifiers={ident})
            found = [one] if one else []
        for entry in found:
            # A device belongs to one config entry; only older Home Assistant versions lack config_entry_id.
            if hasattr(entry, "config_entry_id"):
                owners = {entry.config_entry_id}
            else:
                owners = set(entry.config_entries)
            if self.entry.entry_id not in owners:
                return entry
        return None

    def _is_lutron_shade(self, target: str) -> bool:
        """Whether the Lutron integration has a cover for the device with this 4-byte radio ID (hex)."""
        if target in self._shade_ids or self.tracker.devices.get(f"lutron:{target}", {}).get("kind") == KIND_SHADE:
            return True
        try:
            entry = self._find_foreign_device(("lutron_caseta", int(target, 16)))
        except ValueError:
            return False
        if entry is None:
            return False
        if any(e.domain == "cover" for e in er.async_entries_for_device(er.async_get(self.hass), entry.id)):
            self._shade_ids.add(target)
            return True
        return False

    def _lutron_light_key(self, target: str) -> str | None:
        """RadioHA's device key for the dimmer, switch or fan control with this 4-byte radio ID (hex), if the Lutron
        integration has one. A light already known by its network address and matched to that device keeps its key."""
        try:
            entry = self._find_foreign_device(("lutron_caseta", int(target, 16)))
        except ValueError:
            return None
        if entry is None:
            return None
        if not any(e.domain in ("light", "switch", "fan") and e.platform == "lutron_caseta"
                   for e in er.async_entries_for_device(er.async_get(self.hass), entry.id)):
            return None
        for key, dev in self.tracker.devices.items():
            if key.startswith("lutron_net:") and dev.get("ha_device_id") == entry.id:
                return key
        return f"lutron:{target}"

    def _find_lutron_by_name(self, name: str) -> dr.DeviceEntry | None:
        wanted = name.strip().casefold()
        dev_reg = dr.async_get(self.hass)
        for entry in dev_reg.devices:
            if isinstance(entry, str):            # older registries iterate device ids
                entry = dev_reg.async_get(entry)
            if entry is None or not any(ident[0] == "lutron_caseta" for ident in entry.identifiers):
                continue
            if (entry.name_by_user or entry.name or "").strip().casefold() == wanted:
                return entry
        return None

    def primary_entity(self, dev: dict) -> str | None:
        """The entity the panel's "Go to entity" button opens."""
        ent_reg = er.async_get(self.hass)
        if dev["kind"] == KIND_MOTION:
            return ent_reg.async_get_entity_id("binary_sensor", DOMAIN, f"{dev['key']}_occupancy")
        if dev["kind"] == KIND_PICO:
            return ent_reg.async_get_entity_id("event", DOMAIN, f"{dev['key']}_button")
        if dev["kind"] == KIND_MAKERFABS_SOIL or (dev["kind"] == KIND_LORAWAN and "soil_adc" in dev["state"]):
            return ent_reg.async_get_entity_id("sensor", DOMAIN, f"{dev['key']}_soil_adc")
        if dev["kind"] in WT_KINDS:
            for domain, suffix in (("sensor", "temperature"), ("binary_sensor", "motion"), ("binary_sensor", "moisture")):
                found = ent_reg.async_get_entity_id(domain, DOMAIN, f"{dev['key']}_{suffix}")
                if found and (suffix == "temperature") == (dev["kind"] == "wt_climate"):
                    return found
            return ent_reg.async_get_entity_id("sensor", DOMAIN, f"{dev['key']}_temperature")
        if dev.get("ha_device_id"):                 # a light or switch matched to its Lutron device
            entries = er.async_entries_for_device(ent_reg, dev["ha_device_id"])
            for domain in ("light", "switch", "fan", "cover"):
                for entry in entries:
                    if entry.domain == domain and not entry.disabled_by:
                        return entry.entity_id
        return None

    @staticmethod
    def subtype(dev: dict) -> str:
        """Kind, with lights split into dimmer / switch where that is known."""
        if dev["kind"] != "light":
            return dev["kind"]
        model = (dev.get("ha_model") or "").casefold()
        if "dimmer" in model:
            return "dimmer"
        if "switch" in model:
            return "switch"
        if dev.get("state", {}).get("dimmable"):
            return "dimmer"          # it has reported a level between off and full
        return "light"               # only off / full seen so far: could be either

    def display_name(self, dev: dict) -> str:
        if dev.get("name"):
            return dev["name"]
        if dev.get("ha_name"):
            return dev["ha_name"]
        if dev.get("esphome_name"):
            return dev["esphome_name"]
        label = KIND_LABEL.get(dev["kind"], "Device")
        parts = dev["key"].split(":")
        if parts[0] == "wirelesstag" and len(parts) == 3:
            return f"{label} ({parts[1]})" if parts[2] == "hub" else f"{label} slot {parts[2]} ({parts[1]})"
        ident = dev["key"].split(":", 1)[1] if ":" in dev["key"] else dev["key"]
        return f"{label} {ident}"

    def _gateway_name(self, gw: dict) -> str:
        if gw.get("ha_device_id"):
            entry = dr.async_get(self.hass).async_get(gw["ha_device_id"])
            if entry and gw.get("lorawan") is not None:
                # A packet forwarder is named in RadioHA's own configuration; only a rename in Home Assistant wins.
                return entry.name_by_user or gw.get("name") or entry.name or gw["key"]
            if entry:
                return entry.name_by_user or entry.name or gw["key"]
        return gw.get("name") or gw["key"]

    def _link_lorawan_gateway(self, gw: dict) -> None:
        """Find the Home Assistant device of a packet forwarder that is also an ESPHome device (same MAC as its EUI)."""
        eui = str((gw.get("lorawan") or {}).get("eui") or "").lower()
        if len(eui) != 16 or eui[6:10] != "fffe":
            return
        dev_reg = dr.async_get(self.hass)
        connections = {(dr.CONNECTION_NETWORK_MAC, dr.format_mac(eui[:6] + eui[10:]))}
        try:
            found = list(dev_reg.async_get_devices(connections=connections))
        except (AttributeError, TypeError):   # Home Assistant from before devices could share a connection
            one = dev_reg.async_get_device(connections=connections)
            found = [one] if one else []
        esphome = [entry for entry in found if getattr(entry, "config_entry_id", None) in
                   {e.entry_id for e in self.hass.config_entries.async_entries("esphome")}]
        entry = (esphome or found or [None])[0]
        gw["ha_device_id"] = entry.id if entry else None

    gateway_name = _gateway_name

    @callback
    def async_update_device(self, key: str, name: str | None, area: str | None, area_id: str | None = None,
                            power_source: str | None = None) -> dict | None:
        """Update device settings from the panel."""
        dev = self.tracker.devices.get(key)
        if dev is None:
            return None
        changes: dict[str, Any] = {}
        area_name = area.strip() if area is not None else ""
        if name is not None:
            changes["name_by_user"] = name.strip() or None
        if area_id is not None or area is not None:
            registry = ar.async_get(self.hass)
            if area_id is not None:
                area_name = ""
                selected = registry.async_get_area(area_id) if area_id else None
                if area_id and selected is None:
                    raise ValueError("That Home Assistant area no longer exists.")
            else:
                selected = registry.async_get_area_by_name(area_name) if area_name else None
            if selected or not area_name:
                changes["area_id"] = selected.id if selected else None
            if selected:
                area_name = selected.name
        dev_reg = dr.async_get(self.hass)
        entry = self._find_own_device(key)
        if entry is not None and not dev.get("linked") and changes:
            dev_reg.async_update_device(entry.id, **changes)
        if name is not None:
            dev["name"] = changes["name_by_user"]
        if area_id is not None or area is not None:
            dev["area"] = area_name or None
            dev["area_id"] = changes.get("area_id")
        self._resolve(dev)
        if dev["kind"] == "light":
            self._refresh_caseta_entities()
        if power_source is not None:
            dev["power_source"] = power_source
            if dev["protocol"] == "lorawan":
                self._sync_lorawan_readings(key.partition(":")[2])
            else:
                self._on_device_event(dev, {"kind": "battery_configuration"})
        self._dirty_devices.add(key)
        self._schedule_flush()
        self._schedule_save()
        return self.device_view(dev)

    # ---- packet intake --------------------------------------------------------------------------------------------
    @callback
    def _handle_event(self, event: Event) -> None:
        data = event.data
        hex_data = data.get("data")
        if not isinstance(hex_data, str):
            return
        if data.get("protocol") == "lorawan":
            try:
                self._lorawan_link_event(data)
            except Exception:  # noqa: BLE001 - one bad packet must not stop the listener
                _LOGGER.exception("RadioHA could not process LoRaWAN link packet %s", hex_data)
            return
        gateway = str(data.get("gateway") or data.get("device_id") or "gateway")
        now, rssi = time.time(), _to_int(data.get("rssi"))
        if data.get("protocol") == ook.PROTOCOL:
            self._handle_ook_train(data, gateway, hex_data, now, rssi)
            return
        if data.get("protocol") in (fsk.PROTOCOL, lora.PROTOCOL):
            if data.get("protocol") == lora.PROTOCOL and lora.is_lorawan(str(data.get("profile") or "")):
                try:
                    self._lorawan_single_channel(data, gateway, hex_data, now, rssi)
                except Exception:  # noqa: BLE001 - one bad packet must not stop the listener
                    _LOGGER.exception("RadioHA could not process a single-channel LoRaWAN packet %s", hex_data)
                return
            self._handle_generic_payload(data, gateway, hex_data, now, rssi)
            return
        try:
            rec = self.tracker.handle(now, gateway, hex_data, rssi, _to_int(data.get("lqi")),
                                radio=str(data.get("radio") or "radio1"),
                                protocol=str(data.get("protocol") or "lutron_caseta"),
                                frequency=_to_int(data.get("frequency")), ha_device_id=data.get("device_id"),
                                network=str(data.get("network") or "").replace(" ", "").lower() or None,
                                snr=_to_float(data.get("snr")))
            watch = self._watches.get(gateway)
            if rec is not None and watch is not None and watch["status"] == "running":
                dev = self.tracker.devices.get(rec.get("device") or "")
                watch["watch"].note_packet(now, len(rec["hex"].split()), self.display_name(dev) if dev else None,
                                           rec["protocol"], rec.get("summary"), rssi, rec["hex"])
        except Exception:  # noqa: BLE001 - one bad packet must not stop the listener
            _LOGGER.exception("RadioHA could not process packet %s", hex_data)

    def _handle_ook_train(self, data: dict, gateway: str, hex_data: str, now: float, rssi: int | None) -> None:
        """A raw pulse train from a generic on/off-keyed gateway: slice it with each known profile and pass every
        message on as that profile's protocol. A train nothing matches is kept as a raw packet, at most one every
        few seconds for each gateway, so noise cannot fill the packet list."""
        common = {"radio": str(data.get("radio") or "radio1"), "frequency": _to_int(data.get("frequency")),
                  "ha_device_id": data.get("device_id")}
        try:
            found = ook.messages(ook.parse_edges(hex_data))
            for protocol, message in found:
                self.tracker.handle(now, gateway, message.hex(), rssi, protocol=protocol, **common)
            if not found and now - self._ook_unmatched.get(gateway, 0) >= OOK_UNMATCHED_S:
                self._ook_unmatched[gateway] = now
                self.tracker.handle(now, gateway, hex_data, rssi, protocol=ook.PROTOCOL, **common)
            radio = self.tracker.gateways.get(gateway, {}).get("radios", {}).get(common["radio"])
            if radio is not None:
                radio["protocol"] = ook.PROTOCOL      # the radio is generic, whichever decoder its last train went to
        except Exception:  # noqa: BLE001 - one bad train must not stop the listener
            _LOGGER.exception("RadioHA could not process a pulse train from %s", gateway)

    def _handle_generic_payload(self, data: dict, gateway: str, hex_data: str, now: float, rssi: int | None) -> None:
        """Bytes (fsk) or a packet (lora) from a generic gateway: let the profile it was set to find the messages in
        them and pass each on as that profile's protocol. Anything with no valid message (a false lock on noise, a
        damaged packet, a profile RadioHA does not know) is kept as a raw packet, at most one every few seconds for
        each gateway."""
        module = GENERIC_MODES[data["protocol"]]
        common = {"radio": str(data.get("radio") or "radio1"), "frequency": _to_int(data.get("frequency")),
                  "ha_device_id": data.get("device_id")}
        try:
            profile = str(data.get("profile") or "")
            found = module.messages(profile, bytes.fromhex(hex_data.replace(" ", "")))
            for protocol, message, network in found:
                self.tracker.handle(now, gateway, message.hex(), rssi, protocol=protocol, network=network,
                                    snr=_to_float(data.get("snr")), **common)
            if not found and now - self._ook_unmatched.get(gateway, 0) >= OOK_UNMATCHED_S:
                self._ook_unmatched[gateway] = now
                self.tracker.handle(now, gateway, hex_data, rssi, protocol=module.PROTOCOL, **common)
            if found and module.PROFILES.get(profile.partition(".")[0], {}).get("track_offset"):
                self._track_crystal(gateway, _to_float(data.get("offset")), common["frequency"])
        except Exception:  # noqa: BLE001 - one bad payload must not stop the listener
            _LOGGER.exception("RadioHA could not process a %s payload from %s", module.PROTOCOL, gateway)

    def _lorawan_single_channel(self, data: dict, gateway: str, hex_data: str, now: float, rssi: int | None) -> None:
        """A LoRa packet from a generic one-channel gateway camped on a single fixed LoRaWAN channel: feed it
        straight into the LoRaWAN decoder. The gateway's non-hex id marks it a "link" to the join manager, so it is
        accepted without a channel plan and its copies are ranked with any other gateway's; RadioHA never asks the
        device to change rate or channel ("lite" LoRaWAN). Two single-channel gateways that both hear an uplink are
        de-duplicated and the strongest copy answers (though single-channel devices here are listened to, not answered)."""
        if self.lorawan_joins is None:
            return
        payload = bytes.fromhex(hex_data.replace(" ", ""))
        if not payload:
            return
        profile = lora.PROFILES.get(str(data.get("profile") or ""), {})
        frequency_hz = lora.reception_frequency_hz(_to_int(data.get("frequency")), profile)
        reception = lorawan.Reception(payload, frequency_hz,
                                      rssi if rssi is not None else -100, _to_float(data.get("snr")),
                                      lora.data_rate(profile), int(now * 1_000_000), None)
        self._lorawan_heard(gateway, gateway, reception, "radioha")

    def _track_crystal(self, gateway: str, offset_hz: float | None, frequency: int | None) -> None:
        """Keep a gateway's Crystal Correction on a narrow system (WirelessTag): every valid frame says how far off
        the gateway's frequency the sender was. The average over 16 frames is folded in when it is 1.5 ppm or more."""
        if offset_hz is None or not frequency:
            return
        seen = self._crystal_offsets.setdefault(gateway, [])
        seen.append(offset_hz * 1e6 / frequency)
        if len(seen) < 16:
            return
        average = sum(seen) / len(seen)
        seen.clear()
        gw = self.tracker.gateways.get(gateway)
        entity = self.gateway_config(gw)["entities"].get("correction") if gw else None
        state = self.hass.states.get(entity) if entity else None
        current = _to_float(state.state) if state is not None else None
        if current is None or abs(average) < 1.5:
            return
        value = round(max(-200.0, min(200.0, current + 0.7 * average)), 1)
        _LOGGER.info("RadioHA: %s crystal correction %+.1f -> %+.1f ppm (average offset %+.1f ppm)", gateway, current,
                     value, average)
        self.hass.async_create_task(self.hass.services.async_call(
            "number", "set_value", {"entity_id": entity, "value": value}))

    def _on_new_device(self, dev: dict) -> None:
        self._resolve(dev)
        if dev["kind"] in (KIND_SHADE, "light"):
            self._refresh_caseta_entities()
        self._schedule_save()
        if dev["kind"] in ENTITY_KINDS:
            async_dispatcher_send(self.hass, SIGNAL_NEW_DEVICE, dev["key"])

    def _on_device_event(self, dev: dict, info: dict) -> None:
        if dev["protocol"] != "lorawan" and battery.update_estimate(dev):
            self._on_new_device(dev)
        async_dispatcher_send(self.hass, SIGNAL_DEVICE_UPDATE.format(dev["key"]), info)
        self._schedule_save()

    def _on_change(self, what: str, key: str) -> None:
        if what == "device":
            self._dirty_devices.add(key)
            self._tick_devices.add(key)
        elif what == "gateway":
            self._dirty_gateways.add(key)
        elif what == "packet":
            rec = next((p for p in reversed(self.tracker.packets) if str(p["seq"]) == key), None)
            if rec is not None:
                self._dirty_packets[rec["seq"]] = rec
                if rec.get("group_targets"):
                    self._schedule_save()
        self._schedule_flush()

    @callback
    def _tick(self, _now: Any) -> None:
        """Once a minute: let entities write their state (new signal / last seen, or going stale after silence)."""
        self._tick_devices.clear()
        now = time.time()
        for key, dev in self.tracker.devices.items():
            refresh_age = 2 * MAKERFABS_STALE_S if dev["kind"] == KIND_MAKERFABS_SOIL else 7200
            if dev["kind"] == KIND_LORAWAN:
                refresh_age = max(refresh_age, 2 * dev["state"].get("report_interval_s", 0) + 120)
            elif dev["kind"] == esphome_radio.PROTOCOL:
                refresh_age = esphome_radio.stale_after(dev) + 120
            if dev["kind"] in ENTITY_KINDS and now - (dev.get("last_seen") or 0) < refresh_age:
                async_dispatcher_send(self.hass, SIGNAL_DEVICE_UPDATE.format(key), None)

    # ---- panel ----------------------------------------------------------------------------------------------------
    @callback
    def _gateway_entity_changed(self, event: Event) -> None:
        entity_id = event.data["entity_id"]
        domains = ("cover.", "light.", "switch.", "fan.")
        if entity_id.startswith(domains) or (event.data.get("old_entity_id") or "").startswith(domains):
            self._refresh_caseta_entities()
        entity = er.async_get(self.hass).async_get(entity_id)
        if entity is not None:
            self._discover_gateway(entity)

    @callback
    def _refresh_caseta_entities(self) -> None:
        """Observe reports from Caséta actuators represented in RadioHA."""
        registry = er.async_get(self.hass)
        entities = {}
        for key, dev in self.tracker.devices.items():
            if dev["protocol"] != "lutron_caseta" or not dev.get("ha_device_id"):
                continue
            if dev["kind"] not in (KIND_SHADE, "light") and key not in self._caseta_groups:
                continue
            domains = ("cover",) if dev["kind"] == KIND_SHADE else ("light", "switch", "fan")
            for entity in er.async_entries_for_device(registry, dev["ha_device_id"]):
                if entity.domain in domains and entity.platform == "lutron_caseta" and not entity.disabled_by:
                    entities[key] = entity.entity_id
                    break
        if entities == self._caseta_entity_ids:
            return
        previous, self._caseta_entity_ids = self._caseta_entity_ids, entities
        if self._caseta_entity_unsub:
            self._caseta_entity_unsub()
            self._caseta_entity_unsub = None
        if entities:
            keys: dict[str, list[str]] = {}
            for key, entity_id in entities.items():
                keys.setdefault(entity_id, []).append(key)

            @callback
            def entity_changed(event: Event) -> None:
                for key in keys[event.data["entity_id"]]:
                    self._on_change("device", key)

            self._caseta_entity_unsub = async_track_state_change_event(self.hass, keys, entity_changed)
        for key in previous.keys() | entities.keys():
            if previous.get(key) != entities.get(key):
                self._on_change("device", key)

    def _shade_cover_position(self, key: str) -> dict | None:
        entity_id = self._caseta_entity_ids.get(key)
        cover = self.hass.states.get(entity_id) if entity_id and entity_id.startswith("cover.") else None
        if cover is None or cover.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        for attr, axis in (("current_tilt_position", "tilt"), ("current_position", "position")):
            value = cover.attributes.get(attr)
            if type(value) in (float, int) and 0 <= value <= 100:
                return {"axis": axis, "value": value, "at": cover.last_updated.timestamp()}
        return None

    def _caseta_light_state(self, key: str) -> dict | None:
        entity_id = self._caseta_entity_ids.get(key)
        if not entity_id or entity_id.startswith("cover.") or (report := self.hass.states.get(entity_id)) is None:
            return None
        if report.state not in (STATE_ON, STATE_OFF):
            return None
        on = report.state == STATE_ON
        brightness = report.attributes.get("brightness")
        level = round(brightness / 255 * 100) if type(brightness) in (int, float) and 0 <= brightness <= 255 else None
        if entity_id.startswith("fan."):
            percentage = report.attributes.get("percentage")
            level = percentage if type(percentage) in (int, float) and 0 <= percentage <= 100 else None
        return {"on": on, "level": level if on else None, "at": report.last_updated.timestamp()}

    def _caseta_factory_key(self, dev: dict) -> str | None:
        if dev["protocol"] != "lutron_caseta":
            return None
        if dev["key"].startswith("lutron:"):
            return dev["key"]
        if not (device_id := dev.get("ha_device_id")):
            return None
        # Dimmers and switches report under a network address. Their matched HA device has the factory serial.
        linked = dr.async_get(self.hass).async_get(device_id)
        if linked:
            for domain, serial in linked.identifiers:
                if domain == "lutron_caseta" and (key := caseta_groups.device_key(serial)):
                    return key
        return None

    @callback
    def _discover_gateway(self, entity: er.RegistryEntry) -> None:
        """Show a RadioHA ESPHome gateway as soon as its radio controls are registered."""
        if entity.platform != "esphome" or not entity.device_id or not entity.config_entry_id:
            return
        if not any(entity.domain == domain and self._matches_entity(entity, suffix)
                   for domain, suffix in GATEWAY_ENTITIES.values()):
            return
        entry = self.hass.config_entries.async_get_entry(entity.config_entry_id)
        if entry is None or not (key := entry.data.get("device_name")):
            return
        config = self.gateway_config({"ha_device_id": entity.device_id})
        if "espnow_ready" not in config["entities"] and (
            not config["configurable"] or not {"sync", "makerfabs_ready", "settings"} & config["entities"].keys()
        ):
            return
        known = next((g for g in self.tracker.gateways.values() if g["ha_device_id"] == entity.device_id), None)
        if known is not None:
            key = known["key"]
        self.tracker.register_gateway(key, entity.device_id)
        self._dirty_gateways.add(key)
        self._schedule_flush()

    @staticmethod
    def _matches_entity(entity: er.RegistryEntry, suffix: str) -> bool:
        return entity.entity_id.endswith(suffix) or entity.unique_id.lower().endswith(suffix)

    def device_view(self, dev: dict) -> dict:
        best_gw, best_rssi = Tracker.best_signal(dev, time.time())
        subtype = self.subtype(dev)
        protocol = dev.get("protocol") or "other"
        app = self.lorawan_joins.app_view(dev["key"].partition(":")[2]) if protocol == "lorawan" and self.lorawan_joins else None
        area_id = dev.get("area_id") or (dev.get("ha_area_id") if not dev.get("area") else None)
        area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
        return {"key": dev["key"], "kind": dev["kind"], "subtype": subtype, "kind_label": KIND_LABEL.get(subtype, subtype),
                "protocol": protocol, "system": SYSTEMS.get(protocol, "Other"),
                "model": dev.get("ha_model") or (app.get("model") if app else None),
                "power_source": dev.get("power_source", ""), "power_type": battery.power_type(dev, app["profile"] if app else None),
                "entity_id": self.primary_entity(dev), "name": self.display_name(dev), "custom_name": dev.get("name"),
                "area": area.name if area else dev.get("area") or dev.get("ha_area"),
                "area_id": area.id if area else None, "linked": bool(dev.get("linked")),
                "ha_device_id": dev.get("ha_device_id"), "first_seen": dev.get("first_seen"),
                "last_seen": dev.get("last_seen"), "packets": dev.get("packets", 0), "events": dev.get("events", 0),
                "last_frequency_hz": dev.get("last_frequency_hz"),
                "state": dev.get("state", {}), "signal": dev.get("signal", {}), "best_gateway": best_gw,
                "best_rssi": best_rssi, "link_margin": Tracker.best_margin(dev, time.time()), "lorawan_app": app, "soil_calibration": makerfabs.soil_calibration(dev),
                "caseta_room": self._caseta_rooms.get(self._caseta_factory_key(dev) or ""),
                "caseta_groups": self._caseta_groups.get(dev["key"]),
                "caseta_shade_groups": self._caseta_groups.get(dev["key"]) if dev["kind"] == KIND_SHADE else None,
                "caseta_cover_position": self._shade_cover_position(dev["key"]),
                "caseta_light_state": self._caseta_light_state(dev["key"]),
                "esphome_sensors": dev.get("esphome_sensors"), "esphome_report_at": dev.get("esphome_report_at"),
                "reset_seen": app.get("reset_seen") if app else None}

    def gateway_view(self, gw: dict) -> dict:
        now = time.time()
        config = self.gateway_config(gw)
        lorawan_status = gw.get("lorawan")
        if lorawan_status is not None:
            self._link_lorawan_gateway(gw)
            config["protocol"] = "lorawan"
        heard_age = MAKERFABS_STALE_S if config["protocol"] == "makerfabs" else 3600
        heard = 0
        for dev in self.tracker.devices.values():
            sig = dev["signal"].get(gw["key"])
            if sig and sig.get("last") and now - sig["last"] < heard_age:
                heard += 1
        radios = {rid: rad for rid, rad in (gw.get("radios") or {}).items()
                  if now - (rad.get("last_seen") or 0) < 86400}
        offered = {radio["protocol"] for radio in gw.get("radios", {}).values() if radio.get("protocol")}
        if "makerfabs" in offered or "espnow_ready" in config["entities"]:
            offered.add(esphome_radio.PROTOCOL)
        if lorawan_status is not None or self.hass.services.has_service("esphome", self._link_service(gw["key"])):
            offered.add("lorawan")
        if config["configurable"]:
            offered.update(config["listen_options"])
            if "sync" in config["entities"]:
                offered.update(("lutron_caseta", "wirelesstag"))
            if "makerfabs_ready" in config["entities"]:
                offered.update(("makerfabs", esphome_radio.PROTOCOL))
        protocols_supported = sorted(offered)
        return {"key": gw["key"], "name": self._gateway_name(gw), "ha_device_id": gw.get("ha_device_id"),
                "radios": radios, "packets": gw.get("packets", 0), "first_seen": gw.get("first_seen"),
                "last_seen": gw.get("last_seen"), "last_rssi": gw.get("last_rssi"), "devices_heard": heard,
                "devices_heard_hours": heard_age // 3600, "config": config, "supported_protocols": protocols_supported,
                "protocols": {key: PROTOCOLS[key] for key in PROTOCOLS if key in offered},
                "lorawan": lorawan_status,
                "radio_types": protocols.radio_types({"lorawan": lorawan_status, "supported_protocols": protocols_supported,
                                                      "config": config, "radios": radios}),
                "wirelesstag_setup": gw.get("wirelesstag_setup"),
                "wake_supported": self.hass.services.has_service("esphome", self._wake_service(gw["key"])),
                "spectrum_supported": self.hass.services.has_service("esphome", self._scan_service(gw["key"])),
                "spectrum_profile": self._scan_profile(config) if config["configurable"] else None,
                "spectrum_scan": self._spectrum_status.get(gw["key"]),
                "watch_supported": self.hass.services.has_service("esphome", self._watch_service(gw["key"])),
                "capture_supported": self.hass.services.has_service("esphome", self._capture_service(gw["key"])),
                "watch": self._watch_status(gw["key"]),
                "wifi_scan": gw.get("wifi_scan"),
                "wifi_scan_supported": self.hass.services.has_service("esphome", self._wifi_scan_service(gw["key"]))}

    def gateway_config(self, gw: dict) -> dict:
        """Current radio settings of a gateway, read from its ESPHome configuration entities."""
        out: dict[str, Any] = {"configurable": False, "entities": {}, "protocol": None, "frequency": None, "sync": None,
                               "correction": None, "auto": None, "ack_slot": None, "makerfabs_ready": None, "espnow_ready": None,
                               "options": [], "frequency_bounds": None, "settings": None, "radio_mode": None,
                               "listen_options": []}
        device_id = gw.get("ha_device_id")
        if not device_id:
            return out
        ent_reg = er.async_get(self.hass)
        for entry in er.async_entries_for_device(ent_reg, device_id):
            for field, (domain, suffix) in GATEWAY_ENTITIES.items():
                if entry.domain != domain or entry.disabled_by:
                    continue
                if self._matches_entity(entry, suffix):
                    out["entities"][field] = entry.entity_id
                    state = self.hass.states.get(entry.entity_id)
                    if state is not None and state.state not in ("unknown", "unavailable"):
                        out[field] = state.state
                        if field == "protocol":
                            out["options"] = list(state.attributes.get("options", ()))
                        elif field == "frequency":
                            limits = [_to_float(state.attributes.get(attr)) for attr in ("min", "max")]
                            if all(value is not None for value in limits):
                                out["frequency_bounds"] = limits
        out["configurable"] = "protocol" in out["entities"] and "frequency" in out["entities"]
        # A generic gateway offers signal types ("ook", "fsk"). What it listens for in fsk mode is the profile RadioHA
        # gave it, so report that as its protocol and offer every profile in place of the bare mode.
        out["radio_mode"] = out["protocol"]
        generic = "settings" in out["entities"] and any(mode in out["options"] for mode in GENERIC_MODES)
        out["generic"] = generic
        if not generic:
            out["listen_options"] = list(out["options"])
            return out
        if (module := GENERIC_MODES.get(out["protocol"])) is not None:
            out["protocol"] = module.profile_of(out["settings"])
            if detail := getattr(module, "detail_of", lambda _text: None)(out["settings"]):
                out["sync"] = f"{detail[:2]} {detail[2:]}"       # a WirelessTag network, as the older gateway shows it
        # Offer every profile of the modes the chip has, where the profile's frequency is one it can tune to.
        bounds = out["frequency_bounds"] or [0, 1e9]
        out["listen_options"] = [option for option in out["options"] if option not in GENERIC_MODES and (
            option != ook.PROTOCOL or bounds[0] <= PROTOCOLS[ook.PROTOCOL]["frequency"] <= bounds[1])]
        for mode, module in GENERIC_MODES.items():
            if mode in out["options"]:
                out["listen_options"] += [profile for profile, spec in module.PROFILES.items()
                                          if bounds[0] <= spec["frequency"] <= bounds[1]]
        return out

    async def async_configure_gateway(self, key: str, protocol: str | None, frequency: float | None,
                                      sync: str | None, correction: float | None = None,
                                      auto: bool | None = None) -> dict:
        """Change a gateway's protocol / frequency / sync word through its ESPHome configuration entities."""
        gw = self.tracker.gateways.get(key)
        if gw is None:
            raise ValueError("Unknown gateway")
        async with self._gateway_locks.setdefault(key, asyncio.Lock()):
            return await self._async_apply_gateway_config(gw, protocol, frequency, sync, correction, auto)

    async def _async_apply_gateway_config(self, gw: dict, protocol: str | None, frequency: float | None,
                                          sync: str | None, correction: float | None, auto: bool | None) -> dict:
        if gw["key"] in self._spectrum_scans:
            raise ValueError("Wait for the spectrum scan to finish before reconfiguring the radio")
        config = self.gateway_config(gw)
        entities = config["entities"]
        if "protocol" not in entities or "frequency" not in entities:
            raise ValueError("This gateway's firmware has no configuration entities")
        if protocol is not None and config["listen_options"] and protocol not in config["listen_options"]:
            raise ValueError("This gateway does not support the selected system")
        # On a generic gateway an FSK device family is the fsk mode plus that family's radio settings.
        # On a generic gateway a device family is a signal type (fsk, lora) plus that family's radio settings.
        settings, protocol_option = None, protocol
        family = protocol if protocol is not None else config["protocol"]
        module = next((module for module in GENERIC_MODES.values() if family in module.PROFILES), None)
        if config.get("generic") and module is not None and (protocol is not None or sync is not None):
            detail = (sync or config["sync"] or "").replace(" ", "") or None
            settings, protocol_option = module.settings(family, detail), module.PROTOCOL
            if frequency is None and config["protocol"] != family:
                frequency = module.PROFILES[family]["frequency"]
        if frequency is not None and (bounds := config["frequency_bounds"]):
            if not bounds[0] <= frequency <= bounds[1]:
                raise ValueError(f"Frequency must be between {bounds[0]:g} and {bounds[1]:g} MHz")
        call = self.hass.services.async_call
        if "ack_slot" in entities and (protocol is not None or frequency is not None or sync is not None):
            await self._async_set_ack_slot(entities["ack_slot"], 0)
        # Order matters: choosing a protocol makes the gateway load that protocol's default frequency.
        if settings is not None:
            await call("text", "set_value", {"entity_id": entities["settings"], "value": settings}, blocking=True)
        if protocol_option is not None:
            await call("select", "select_option", {"entity_id": entities["protocol"], "option": protocol_option}, blocking=True)
        if frequency is not None:
            await call("number", "set_value", {"entity_id": entities["frequency"], "value": frequency}, blocking=True)
        if sync is not None and "sync" in entities:
            await call("text", "set_value", {"entity_id": entities["sync"], "value": sync}, blocking=True)
        if auto is not None and "auto" in entities:
            await call("switch", "turn_on" if auto else "turn_off", {"entity_id": entities["auto"]}, blocking=True)
        if correction is not None and "correction" in entities:
            await call("number", "set_value", {"entity_id": entities["correction"], "value": correction}, blocking=True)
        await asyncio.sleep(2)                      # let the gateway report its new settings back
        self._dirty_gateways.add(gw["key"])
        self._schedule_flush()
        return self.gateway_view(gw)

    async def _async_set_ack_slot(self, entity_id: str, slot: int) -> None:
        await self.hass.services.async_call("number", "set_value", {"entity_id": entity_id, "value": slot}, blocking=True)
        for _ in range(10):
            state = self.hass.states.get(entity_id)
            if state is not None and _to_int(state.state) == slot:
                return
            await asyncio.sleep(0.2)
        raise ValueError("The gateway did not confirm the ACK slot")

    @staticmethod
    def _on_wirelesstag_network(config: dict, setup: dict) -> bool:
        return (config["protocol"] == "wirelesstag"
                and (config["sync"] or "").replace(" ", "").lower() == setup["network"]
                and abs(float(config["frequency"] or 0) - setup["frequency"]) < 0.00006)

    def _migration_heard(self, key: str, setup: dict) -> bool:
        prefix = f"wirelesstag:{setup['network']}:"
        frequency = round(setup["frequency"] * 10000) * 100
        for device_key, dev in self.tracker.devices.items():
            if not device_key.startswith(prefix) or not device_key.removeprefix(prefix).isdecimal():
                continue
            observation = dev["signal"].get(key, {})
            if (observation.get("wirelesstag_last", 0) >= setup["listening_since"]
                    and observation.get("wirelesstag_frequency") == frequency):
                return True
        return False

    async def async_configure_wirelesstag(self, key: str, action: str, *, role: str | None = None,
                                          frequency: float | None = None, sync: str | None = None,
                                          slot: int | None = None) -> dict:
        gw = self.tracker.gateways.get(key)
        if gw is None:
            raise ValueError("Unknown gateway")
        async with self._gateway_locks.setdefault(key, asyncio.Lock()):
            config = self.gateway_config(gw)
            entity = config["entities"].get("ack_slot")
            setup = gw.get("wirelesstag_setup")
            if action == "setup":
                if role not in WIRELESSTAG_ROLES or frequency is None or not 387 <= frequency <= 464:
                    raise ValueError("Choose a gateway role and a valid frequency")
                network = (sync or "").replace(" ", "").lower()
                if not re.fullmatch(r"[0-9a-f]{4}", network) or not ("sync" in config["entities"] or config.get("generic")):
                    raise ValueError("Choose a valid two-byte WirelessTag sync word")
                setup = {"role": role, "network": network, "frequency": round(frequency, 4),
                         "listening_since": time.time(), "source_removed": False}
                await self._async_apply_gateway_config(gw, "wirelesstag", setup["frequency"],
                                                       f"{network[:2]} {network[2:]}", None, None)
                if not self._on_wirelesstag_network(self.gateway_config(gw), setup):
                    raise ValueError("The gateway did not confirm the WirelessTag network settings")
                gw["wirelesstag_setup"] = setup
            elif action == "cutover":
                if not entity or not setup or setup["role"] != "migration" or not self._on_wirelesstag_network(config, setup):
                    raise ValueError("Set up a migration on this WirelessTag network first")
                if not self._migration_heard(key, setup):
                    raise ValueError("Wait until this gateway receives a tag on the migration network")
                setup["source_removed"] = True
            elif action in ("ack", "wake"):
                if not entity or slot is None or not 0 <= slot <= 254 or action == "wake" and slot == 0:
                    raise ValueError("Choose a valid ACK slot on an ACK-capable gateway")
                if slot and (not setup or not self._on_wirelesstag_network(config, setup)
                             or not (setup["role"] == "primary" or setup["role"] == "migration" and setup["source_removed"])):
                    raise ValueError("Set up this gateway to serve the network before arming ACKs")
                if slot and f"wirelesstag:{setup['network']}:{slot}" not in self.tracker.devices:
                    raise ValueError("This slot is not in the network inventory")
                service = self._wake_service(key)
                if action == "wake" and (key in self._spectrum_scans or not self.hass.services.has_service("esphome", service)):
                    raise ValueError("Wake requires an idle gateway with WirelessTag wake support")
                previous = _to_int(config["ack_slot"])
                await self._async_set_ack_slot(entity, slot)
                if action == "wake":
                    try:
                        await self.hass.services.async_call("esphome", service, blocking=True)
                    except Exception:
                        if previous is not None and previous != slot:
                            await self._async_set_ack_slot(entity, previous)
                        raise
            else:
                raise ValueError("Unknown WirelessTag action")
            if action in ("setup", "cutover"):
                await self._store.async_save(self._data_to_save())
            self._dirty_gateways.add(key)
            self._schedule_flush()
            return self.gateway_view(gw)

    @staticmethod
    def _scan_service(key: str) -> str:
        return f"{key.replace('-', '_')}_scan_radio_channels"

    @staticmethod
    def _scan_profile(config: dict) -> dict:
        if config.get("generic") and (bounds := config["frequency_bounds"]):
            # A generic gateway sweeps the range it can tune to, with the receive filter it is set to.
            low, high = bounds
            start = next((known["start_mhz"] for known in (spectrum.CC1101, spectrum.SX127X)
                          if low <= known["start_mhz"] < high), math.ceil(low))
            return {"min_mhz": low, "max_mhz": high, "start_mhz": start, "end_mhz": min(start + 8, math.floor(high)),
                    "bandwidth_khz": 125 if config["radio_mode"] == lora.PROTOCOL else 58, "rssi_floor": -320}
        return spectrum.SX127X if "makerfabs_ready" in config["entities"] else spectrum.CC1101

    @staticmethod
    def _wake_service(key: str) -> str:
        return f"{key.replace('-', '_')}_wake_wirelesstag_slot"

    def spectrum_view(self, key: str) -> dict:
        gw = self.tracker.gateways.get(key)
        if gw is None:
            raise ValueError("Unknown gateway")
        profile = self._scan_profile(self.gateway_config(gw))
        return {"radios": {radio: spectrum.channel_views(history) for radio, history in gw.get("spectrum", {}).items()},
                "busy_dbm": spectrum.BUSY_DBM, "bandwidth_khz": profile["bandwidth_khz"],
                "scan": self._spectrum_status.get(key),
                "active_rows": self._spectrum_rows(key, self._spectrum_scans.get(key))}

    def _spectrum_rows(self, key: str, scan: dict | None) -> list[dict]:
        if not scan or not scan["seen"]:
            return []
        history = self.tracker.gateways[key]["spectrum"][scan["radio"]]
        return spectrum.channel_views({str(khz): history[str(khz)] for khz in scan["seen"]})

    def _publish_spectrum(self, key: str, scan: dict) -> None:
        if self._subscribers:
            self._send_update({"now": time.time(), "devices": [], "gateways": [], "packets": [],
                               "spectrum": {"key": key, "scan": dict(self._spectrum_status[key]),
                                            "active_rows": self._spectrum_rows(key, scan)}})

    async def async_start_spectrum(self, key: str, start: float, end: float, user: str | None = None) -> dict:
        gw = self.tracker.gateways.get(key)
        if gw is None:
            raise ValueError("Unknown gateway")
        service = self._scan_service(key)
        async with self._gateway_locks.setdefault(key, asyncio.Lock()):
            if key in self._spectrum_scans:
                by = self._spectrum_status.get(key, {}).get("started_by")
                raise ValueError(f"{by or 'Someone'} is already running a sweep on this gateway. Wait for it to finish.")
            watch = self._watches.get(key)
            if watch is not None and watch["status"] == "running" and self._watch_viewers(watch):
                raise ValueError(f"{self._watch_names(watch)} {'is' if len(self._watch_viewers(watch)) == 1 else 'are'} "
                                 f"watching {watch['mhz']:.3f} MHz live on this gateway. Stop the live view before a sweep.")
            if not self.hass.services.has_service("esphome", service):
                raise ValueError("This gateway firmware does not support spectrum scanning")
            config = self.gateway_config(gw)
            profile = self._scan_profile(config)
            first, last = spectrum.scan_range(start, end, profile)
            if config.get("generic"):
                if config["radio_mode"] is None:
                    raise ValueError("Connect the gateway before scanning")
            elif profile is spectrum.SX127X:
                if config["makerfabs_ready"] != "on" or config["protocol"] is None:
                    raise ValueError("Wait for the LoRa receiver to be ready before scanning")
            elif config["protocol"] is None or _to_int(config["ack_slot"]) != 0:
                raise ValueError("Connect the gateway and disarm ACKs before scanning")
            scan_id = uuid4().hex

            @callback
            def timeout(_now: Any) -> None:
                if self._spectrum_scans.get(key, {}).get("id") == scan_id:
                    self._finish_spectrum(key, "timed_out")

            self._spectrum_scans[key] = {"id": scan_id, "first": first, "last": last, "seen": set(),
                                         "rssi_floor": profile.get("rssi_floor", -314 if profile is spectrum.SX127X else -276),
                                         "radio": None, "cancel_timeout": async_call_later(self.hass, 20, timeout)}
            self._spectrum_status[key] = {"id": scan_id, "status": "running", "received": 0,
                                          "total": (last - first) // spectrum.STEP_KHZ + 1,
                                          "start_mhz": first / 1000, "end_mhz": last / 1000,
                                          "frequency_mhz": first / 1000, "started_by": user}
            self._publish_spectrum(key, self._spectrum_scans[key])
            try:
                await self.hass.services.async_call("esphome", service,
                                                    {"start_khz": first, "end_khz": last, "scan_id": scan_id}, blocking=True)
            except Exception:
                self._finish_spectrum(key, "rejected")
                raise
            self._dirty_gateways.add(key)
            self._schedule_flush()
            return self.spectrum_view(key)

    @callback
    def _finish_spectrum(self, key: str, status: str) -> None:
        scan = self._spectrum_scans.pop(key, None)
        if scan is None:
            return
        scan["cancel_timeout"]()
        self._spectrum_status[key]["status"] = status
        self._publish_spectrum(key, scan)
        self._dirty_gateways.add(key)
        self._schedule_flush()
        if scan["seen"]:
            self.hass.async_create_task(self._store.async_save(self._data_to_save()))

    @callback
    def _handle_spectrum(self, event: Event) -> None:
        data = event.data
        key, radio, rows = data.get("gateway"), data.get("radio"), data.get("rows")
        if not isinstance(key, str) or not isinstance(radio, str) or not isinstance(rows, str) or len(rows) > 1024:
            return
        scan = self._spectrum_scans.get(key)
        gw = self.tracker.gateways.get(key)
        if scan is None or gw is None or data.get("scan") != scan["id"] or scan["radio"] not in (None, radio):
            return
        source = data.get("device_id")
        if source and gw.get("ha_device_id") != source:
            return
        scan["radio"] = radio
        history = gw.setdefault("spectrum", {}).setdefault(radio, {})
        view = self._spectrum_status[key]
        previous = view["received"]
        spectrum.record(history, rows, scan, time.time())
        view["radio"] = radio
        view["received"] = len(scan["seen"])
        if view["received"]:
            view["frequency_mhz"] = max(scan["seen"]) / 1000
        status = data.get("status")
        if status == "completed":
            self._finish_spectrum(key, status if view["received"] == view["total"] else "partial")
        elif status in ("cancelled", "radio_error"):
            self._finish_spectrum(key, status)
        elif view["received"] != previous:
            self._publish_spectrum(key, scan)
            self._dirty_gateways.add(key)
            self._schedule_flush()

    # ---- live view of one channel ---------------------------------------------------------------------------------
    @staticmethod
    def _watch_service(key: str) -> str:
        return f"{key.replace('-', '_')}_watch_radio_channel"

    @staticmethod
    def _capture_service(key: str) -> str:
        return f"{key.replace('-', '_')}_capture_radio_pulses"

    @staticmethod
    def _watch_viewers(entry: dict) -> dict:
        """Panels that still have this watch open: {client id: {"user", "expires"}}."""
        now = time.time()
        for client in [c for c, viewer in entry["viewers"].items() if viewer["expires"] <= now]:
            del entry["viewers"][client]
        return entry["viewers"]

    def _watch_names(self, entry: dict) -> str:
        names = sorted({viewer["user"] or "Someone" for viewer in self._watch_viewers(entry).values()})
        return " and ".join(names) or "Someone"

    def _watch_status(self, key: str) -> dict | None:
        entry = self._watches.get(key)
        if entry is None:
            return None
        return {**{field: entry[field] for field in ("id", "status", "mhz", "listening", "radio", "expires", "started_by", "capture")},
                "replaced_by": entry.get("replaced_by"),
                "viewers": sorted({viewer["user"] or "Someone" for viewer in self._watch_viewers(entry).values()})}

    def watch_view(self, key: str) -> dict:
        if key not in self.tracker.gateways:
            raise ValueError("Unknown gateway")
        entry = self._watches.get(key)
        return {"watch": entry and {**self._watch_status(key), **entry["watch"].view(time.time())}}

    async def async_export_watch(self, key: str) -> dict:
        """The live view's capture as one zip file: frames for Wireshark, tables, and the Wireshark dissector."""
        entry = self._watches.get(key)
        if key not in self.tracker.gateways or entry is None:
            raise ValueError("There is no live view to export on this gateway")
        files = entry["watch"].export()
        started = time.strftime("%Y%m%d-%H%M%S", time.localtime(entry["watch"].history[0][0] if entry["watch"].history
                                                              else time.time()))
        name = f"radioha-{key}-{entry['mhz']:.3f}MHz-{started}"
        readme = (f"RadioHA capture: {key}, {entry['mhz']:.3f} MHz, started {started}.\r\n\r\n"
                  "capture.pcapng  Frames the gateway reported, decoded or not. Open in Wireshark.\r\n"
                  "radioha.lua     Wireshark dissector. Copy it to Wireshark's personal Lua plugins folder\r\n"
                  "                (Help > About Wireshark > Folders) and restart Wireshark.\r\n"
                  "packets.csv     The same frames as a table.\r\n"
                  "bursts.csv      Every burst of signal, including ones nothing was decoded from.\r\n"
                  f"signal.csv      Signal level, up to the last {airtime.HISTORY_S // 60} minutes.\r\n\r\n"
                  "pulses.ook      Edge timings of every burst captured on a parked channel (only when pulse\r\n"
                  "                capture was on). Try: rtl_433 -r pulses.ook   and   rtl_433 -A -r pulses.ook\r\n"
                  "pulses/         The same captures, one file per burst.\r\n\r\n"
                  "A burst is a rise in signal level. The gateway cannot record the raw radio signal, so a burst\r\n"
                  "with no frame has no content here: record those with a software-defined radio.\r\n")

        def pack() -> str:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for filename, content in files.items():
                    archive.writestr(f"{name}/{filename}", content)
                archive.writestr(f"{name}/radioha.lua", (Path(__file__).parent / "radioha.lua").read_bytes())
                archive.writestr(f"{name}/README.txt", readme)
            return base64.b64encode(buffer.getvalue()).decode()

        return {"export": {"name": f"{name}.zip", "zip": await self.hass.async_add_executor_job(pack),
                           "packets": len(entry["watch"].capture), "bursts": len(entry["watch"].log)}}

    def _publish_watch(self, key: str, new: dict | None = None) -> None:
        if self._subscribers:
            self._send_update({"now": time.time(), "devices": [], "gateways": [], "packets": [],
                               "watch": {"key": key, **self._watch_status(key), **(new or {})}})

    async def _set_pulse_capture(self, key: str, entry: dict, capture: str) -> None:
        """Tell a parked gateway to capture pulses (or not). Only a gateway whose firmware can do it is asked."""
        service = self._capture_service(key)
        if not self.hass.services.has_service("esphome", service):
            if capture != "off":
                raise ValueError("This gateway firmware cannot capture pulses yet. Install the updated firmware.")
            return
        if entry["listening"]:                                     # the receive channel: packets are decoded instead
            return
        if entry["capture"] != capture:
            await self.hass.services.async_call("esphome", service, {"mode": ("off", "ook", "fsk").index(capture)},
                                                blocking=True)
            entry["capture"] = capture

    async def async_watch_channel(self, key: str, mhz: float | None, seconds: int, client: str = "",
                                  user: str | None = None, takeover: bool = False, capture: str = "off") -> dict:
        """Start watching one channel, join a watch that is already running on it, or keep this panel's watch going.

        No frequency means the receive channel. Another panel watching a different channel is not interrupted
        unless takeover is set.
        """
        gw = self.tracker.gateways.get(key)
        if gw is None:
            raise ValueError("Unknown gateway")
        service = self._watch_service(key)
        async with self._gateway_locks.setdefault(key, asyncio.Lock()):
            if key in self._spectrum_scans:
                by = self._spectrum_status.get(key, {}).get("started_by")
                raise ValueError(f"{by or 'Someone'} is running a sweep on this gateway. Try again when it finishes.")
            if not self.hass.services.has_service("esphome", service):
                raise ValueError("This gateway firmware cannot watch a channel yet. Install the updated firmware.")
            config = self.gateway_config(gw)
            profile = self._scan_profile(config)
            tuned = _to_float(config["frequency"])
            if (config["radio_mode"] if config.get("generic") else config["protocol"]) is None or tuned is None:
                raise ValueError("Connect the gateway before watching a channel")
            if profile is spectrum.SX127X and config["makerfabs_ready"] != "on":
                raise ValueError("Wait for the LoRa receiver to be ready before watching a channel")
            # Within half a sweep step of the receive frequency: stay on it, so packets keep being decoded.
            listening = mhz is None or abs(mhz - tuned) <= spectrum.STEP_KHZ / 2000
            if listening:
                mhz, khz = tuned, 0
            else:
                khz = round(mhz * 1000)
                if not (math.isfinite(mhz) and profile["min_mhz"] * 1000 <= khz <= profile["max_mhz"] * 1000):
                    raise ValueError(f"Choose a channel between {profile['min_mhz']} and {profile['max_mhz']} MHz")
                if profile is spectrum.CC1101 and _to_int(config["ack_slot"]) != 0:
                    raise ValueError("Disarm ACKs before watching another channel")
                mhz = khz / 1000
            seconds = max(1, min(int(seconds), airtime.MAX_SECONDS))
            entry = self._watches.get(key)
            if entry is None or entry["status"] != "running" or entry["khz"] != khz or entry["mhz"] != mhz:
                if entry is not None and entry["status"] == "running":
                    others = {c: v for c, v in self._watch_viewers(entry).items() if c != client}
                    if others and not takeover:
                        names = " and ".join(sorted({v["user"] or "Someone" for v in others.values()}))
                        raise WatchInUse(f"{names} {'is' if len(others) == 1 else 'are'} watching "
                                         f"{entry['mhz']:.3f} MHz live on this gateway. Starting another channel ends their view.")
                    entry["status"] = "replaced" if others else "stopped"
                    entry["replaced_by"] = user
                    self._publish_watch(key)
                if entry is not None:
                    entry["cancel_timeout"]()
                entry = {"id": uuid4().hex, "status": "running", "mhz": mhz, "khz": khz, "listening": listening,
                         "radio": None, "expires": 0, "watch": airtime.Watch(mhz, listening), "viewers": {},
                         "started_by": user, "cancel_timeout": lambda: None, "capture": None}
                self._watches[key] = entry
            now = time.time()
            entry["viewers"][client] = {"user": user, "expires": now + seconds}
            try:
                await self._set_pulse_capture(key, entry, capture)
                await self.hass.services.async_call("esphome", service,
                                                    {"khz": khz, "seconds": seconds, "watch_id": entry["id"]}, blocking=True)
            except Exception:
                self._finish_watch(key, entry, "rejected")
                raise

            @callback
            def timeout(_now: Any) -> None:
                self._finish_watch(key, entry, "ended")

            entry["cancel_timeout"]()
            entry["expires"] = now + seconds
            entry["cancel_timeout"] = async_call_later(self.hass, seconds + 5, timeout)
            self._dirty_gateways.add(key)
            self._schedule_flush()
            return self.watch_view(key)

    async def async_stop_watch(self, key: str, client: str = "") -> dict:
        """This panel is done. The radio goes back to receiving once no panel is watching any more."""
        if key not in self.tracker.gateways:
            raise ValueError("Unknown gateway")
        async with self._gateway_locks.setdefault(key, asyncio.Lock()):
            entry = self._watches.get(key)
            if entry is not None and entry["status"] == "running":
                entry["viewers"].pop(client, None)
                if self._watch_viewers(entry):
                    self._publish_watch(key)
                    return self.watch_view(key)
                try:
                    await self.hass.services.async_call("esphome", self._watch_service(key),
                                                        {"khz": entry["khz"], "seconds": 0, "watch_id": entry["id"]},
                                                        blocking=True)
                except Exception:  # noqa: BLE001 - the gateway also stops on its own when the time runs out
                    _LOGGER.debug("RadioHA could not stop the channel watch on %s", key, exc_info=True)
                self._finish_watch(key, entry, "stopped")
            return self.watch_view(key)

    @callback
    def _finish_watch(self, key: str, entry: dict, status: str) -> None:
        if self._watches.get(key) is not entry or entry["status"] != "running":
            return
        entry["cancel_timeout"]()
        entry["status"] = status
        self._publish_watch(key)
        self._dirty_gateways.add(key)
        self._schedule_flush()

    @callback
    def _handle_watch(self, event: Event) -> None:
        data = event.data
        key, radio = data.get("gateway"), data.get("radio")
        entry = self._watches.get(key) if isinstance(key, str) else None
        gw = self.tracker.gateways.get(key) if entry else None
        if gw is None or not isinstance(radio, str) or entry["status"] != "running" or data.get("watch") != entry["id"]:
            return
        source = data.get("device_id")
        if source and gw.get("ha_device_id") != source:
            return
        t0, t1 = _to_int(data.get("t0")), _to_int(data.get("t1"))
        entry["radio"] = radio
        if t0 is not None and t1 is not None:
            new = entry["watch"].add(t0, t1, airtime.decode_bins(data.get("bins")), time.time())
            self._publish_watch(key, new)
        status = data.get("status")
        if status in ("ended", "cancelled", "radio_error"):
            self._finish_watch(key, entry, status)

    @callback
    def _handle_reject(self, event: Event) -> None:
        """A frame the gateway heard but did not accept. It only matters to a live view of the receive channel."""
        data = event.data
        key, hex_data = data.get("gateway"), data.get("data")
        entry = self._watches.get(key) if isinstance(key, str) else None
        gw = self.tracker.gateways.get(key) if entry else None
        if gw is None or entry["status"] != "running" or not isinstance(hex_data, str) or len(hex_data) > 200:
            return
        source = data.get("device_id")
        if source and gw.get("ha_device_id") != source:
            return
        try:
            bytes.fromhex(hex_data)
        except ValueError:
            return
        entry["watch"].note_reject(time.time(), str(data.get("protocol") or "")[:24], str(data.get("reason") or "")[:24],
                                   hex_data, _to_int(data.get("rssi")))

    @callback
    def _handle_pulses(self, event: Event) -> None:
        """One piece of a burst's edge timings from a gateway parked on a channel with pulse capture on."""
        data = event.data
        key, hex_data = data.get("gateway"), data.get("data")
        entry = self._watches.get(key) if isinstance(key, str) else None
        gw = self.tracker.gateways.get(key) if entry else None
        if (gw is None or entry["status"] != "running" or data.get("watch") != entry["id"]
                or not isinstance(hex_data, str) or len(hex_data) > 400):
            return
        source = data.get("device_id")
        if source and gw.get("ha_device_id") != source:
            return
        numbers = [_to_int(data.get(field)) for field in ("seq", "t", "offset", "total")]
        if None not in numbers:
            entry["watch"].note_pulses(time.time(), *numbers, str(data.get("modulation")), hex_data)

    async def async_protocols(self) -> dict:
        """Every known protocol with its state for the gateways deployed here."""
        library = await self.hass.async_add_executor_job(protocols.load_library)
        profiles = len(self.lorawan_joins.profile_library()) if self.lorawan_joins else 0
        counts: dict[str, int] = {}
        for dev in self.tracker.devices.values():
            counts[dev["protocol"]] = counts.get(dev["protocol"], 0) + 1
        return protocols.catalog([self.gateway_view(g) for g in self.tracker.gateways.values()], library, profiles, counts)

    def snapshot(self) -> dict:
        return {"now": time.time(),
                "power_options": battery.POWER_OPTIONS,
                "devices": [self.device_view(d) for d in self.tracker.devices.values()],
                "gateways": [self.gateway_view(g) for g in self.tracker.gateways.values()],
                "packets": [packet_view(p) for p in list(self.tracker.packets)[-200:]],
                "lorawan_joins": self.lorawan_joins.view() if self.lorawan_joins else [],
                "lorawan_candidates": self.lorawan_candidates(),
                "plugin_problems": self.plugin_problems,
                "pending_gateways": self.pending_gateways_view()}

    @callback
    def async_subscribe(self, send: Callable[[dict], None]) -> CALLBACK_TYPE:
        self._subscribers.add(send)

        @callback
        def _unsub() -> None:
            self._subscribers.discard(send)
        return _unsub

    def _schedule_flush(self) -> None:
        if not self._subscribers:
            self._dirty_devices.clear()
            self._dirty_gateways.clear()
            self._dirty_packets.clear()
            self._dirty_joins = False
            self._dirty_candidates = False
            self._dirty_pending = False
        elif self._flush_unsub is None:
            self._flush_unsub = async_call_later(self.hass, 0.5, self._flush)

    @callback
    def _flush(self, _now: Any) -> None:
        self._flush_unsub = None
        devices = self.tracker.devices
        gateways = self.tracker.gateways
        payload = {"now": time.time(),
                   "devices": [self.device_view(devices[k]) for k in self._dirty_devices if k in devices],
                   "gateways": [self.gateway_view(gateways[k]) for k in self._dirty_gateways if k in gateways],
                   "packets": [packet_view(p) for p in self._dirty_packets.values()]}
        if self.lorawan_joins is not None:
            if self._dirty_joins:
                payload["lorawan_joins"] = self.lorawan_joins.view()
            if self._dirty_joins or self._dirty_candidates:
                payload["lorawan_candidates"] = self.lorawan_candidates()
        if self._dirty_pending:
            payload["pending_gateways"] = self.pending_gateways_view()
        self._dirty_joins = self._dirty_candidates = self._dirty_pending = False
        self._dirty_devices.clear()
        self._dirty_gateways.clear()
        self._dirty_packets.clear()
        self._send_update(payload)

    def _send_update(self, payload: dict) -> None:
        for send in list(self._subscribers):
            try:
                send(payload)
            except Exception:  # noqa: BLE001
                _LOGGER.debug("RadioHA subscriber failed", exc_info=True)
