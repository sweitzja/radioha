"""RadioHA: decode packets heard by RadioHA gateways (ESPHome + radio) and show them in Home Assistant."""
from __future__ import annotations

import logging
from pathlib import Path

import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.typing import ConfigType

from .battery import POWER_OPTIONS
from .const import DOMAIN, PANEL_URL_PATH, STATIC_URL
from .hub import RadioHAHub, WIRELESSTAG_ROLES, WatchInUse

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.EVENT, Platform.DEVICE_TRACKER]
PANEL_VERSION = "0.4.77"
_DATA_LORAWAN = "radioha_lorawan_config"
_DATA_ESPHOME_RADIO = "radioha_esphome_radio_keys"
_LORAWAN_SCHEMA = vol.Schema({
    vol.Required("bind"): str,
    vol.Optional("port", default=1700): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
    vol.Optional("gateways", default=dict): {
        vol.All(vol.Match(r"^[a-fA-F0-9]{16}$"), str.lower): {
            vol.Required("name"): str,
            vol.Optional("channel_plan", default="US915"): str,
            vol.Optional("tx_power", default=14): vol.All(vol.Coerce(int), vol.Range(min=0, max=27)),
        },
    },
})
CONFIG_SCHEMA = vol.Schema({
    vol.Optional(DOMAIN): vol.Any(None, vol.Schema({
        vol.Optional("lorawan"): _LORAWAN_SCHEMA,
        vol.Optional("esphome_radio"): {
            vol.All(vol.Match(r"^[a-fA-F0-9]{12}$"), str.lower):
                vol.All(vol.Match(r"^[a-fA-F0-9]{64}$"), bytes.fromhex),
        },
    }, extra=vol.ALLOW_EXTRA)),
}, extra=vol.ALLOW_EXTRA)
_DATA_STATIC = "radioha_static_registered"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """`radioha:` in configuration.yaml creates the config entry on first start."""
    hass.data[_DATA_LORAWAN] = (config.get(DOMAIN) or {}).get("lorawan")
    hass.data[_DATA_ESPHOME_RADIO] = (config.get(DOMAIN) or {}).get("esphome_radio", {})
    if DOMAIN in config and not hass.config_entries.async_entries(DOMAIN):
        hass.async_create_task(
            hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data={}))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub = RadioHAHub(hass, entry, hass.data.get(_DATA_LORAWAN))
    hub.tracker.esphome_radio.keys = hass.data.get(_DATA_ESPHOME_RADIO, {})
    await hub.async_start()
    hass.data[DOMAIN] = hub

    websocket_api.async_register_command(hass, ws_snapshot)
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_test_packet_decode)
    websocket_api.async_register_command(hass, ws_update_device)
    websocket_api.async_register_command(hass, ws_configure_gateway)
    websocket_api.async_register_command(hass, ws_configure_wirelesstag)
    websocket_api.async_register_command(hass, ws_read_spectrum)
    websocket_api.async_register_command(hass, ws_scan_spectrum)
    websocket_api.async_register_command(hass, ws_watch_channel)
    websocket_api.async_register_command(hass, ws_approve_lorawan_join)
    websocket_api.async_register_command(hass, ws_configure_lorawan_device)
    websocket_api.async_register_command(hass, ws_remove_lorawan_device)
    websocket_api.async_register_command(hass, ws_lorawan_tx_power)
    websocket_api.async_register_command(hass, ws_lorawan_plugin_settings)
    websocket_api.async_register_command(hass, ws_lorawan_plugin_action)
    websocket_api.async_register_command(hass, ws_lorawan_place)
    websocket_api.async_register_command(hass, ws_lorawan_gateway_power)
    websocket_api.async_register_command(hass, ws_gateway_wifi_scan)
    websocket_api.async_register_command(hass, ws_lorawan_profiles)
    websocket_api.async_register_command(hass, ws_protocols)
    websocket_api.async_register_command(hass, ws_manage_lorawan_profile)
    websocket_api.async_register_command(hass, ws_read_lorawan_formatter)
    websocket_api.async_register_command(hass, ws_test_lorawan_profile)
    websocket_api.async_register_command(hass, ws_queue_lorawan_formatter)
    websocket_api.async_register_command(hass, ws_queue_lorawan_configuration)
    websocket_api.async_register_command(hass, ws_set_soil_calibration)
    websocket_api.async_register_command(hass, ws_lorawan_frames)
    websocket_api.async_register_command(hass, ws_lorawan_candidate_frames)
    websocket_api.async_register_command(hass, ws_lorawan_traffic)
    websocket_api.async_register_command(hass, ws_lorawan_downlink)
    websocket_api.async_register_command(hass, ws_lorawan_update)
    websocket_api.async_register_command(hass, ws_register_lorawan_device)
    websocket_api.async_register_command(hass, ws_register_lorawan_abp)
    websocket_api.async_register_command(hass, ws_adopt_lorawan_by_key)
    websocket_api.async_register_command(hass, ws_gateway_setup)
    websocket_api.async_register_command(hass, ws_save_lorawan_gateway)
    websocket_api.async_register_command(hass, ws_remove_lorawan_gateway)
    websocket_api.async_register_command(hass, ws_pending_gateway)

    try:
        if not hass.data.get(_DATA_STATIC):
            await hass.http.async_register_static_paths(
                [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)])
            hass.data[_DATA_STATIC] = True
        await panel_custom.async_register_panel(
            hass, frontend_url_path=PANEL_URL_PATH, webcomponent_name="radioha-panel", sidebar_title="RadioHA",
            sidebar_icon="mdi:radio-tower", module_url=f"{STATIC_URL}/radioha-panel.js?v={PANEL_VERSION}",
            embed_iframe=False, require_admin=False, config={})
    except Exception:  # noqa: BLE001 - entities must still work if the panel cannot be registered
        _LOGGER.exception("RadioHA could not register its sidebar panel")

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_remove_config_entry_device(hass: HomeAssistant, entry: ConfigEntry, device_entry) -> bool:
    """Allow deleting a LoRaWAN device from its device page; this also forgets its keys and session."""
    hub = hass.data.get(DOMAIN)
    keys = [key for domain, key in device_entry.identifiers if domain == DOMAIN and key.startswith("lorawan:")]
    if hub is None or not keys:
        return False
    for key in keys:
        await hub.async_remove_lorawan_device(key)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hub: RadioHAHub | None = hass.data.pop(DOMAIN, None)
        if hub is not None:
            await hub.async_stop()
        try:
            frontend.async_remove_panel(hass, PANEL_URL_PATH)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("RadioHA panel was not registered", exc_info=True)
    return unloaded


def _hub(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> RadioHAHub | None:
    hub = hass.data.get(DOMAIN)
    if hub is None:
        connection.send_error(msg["id"], "not_loaded", "RadioHA is not loaded")
    return hub


@websocket_api.websocket_command({vol.Required("type"): "radioha/snapshot"})
@callback
def ws_snapshot(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], hub.snapshot())


@websocket_api.websocket_command({vol.Required("type"): "radioha/subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return

    @callback
    def forward(payload: dict) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], payload))

    connection.subscriptions[msg["id"]] = hub.async_subscribe(forward)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "radioha/packet/test_decode", vol.Required("seq"): int,
                                  vol.Required("captured_at"): vol.Coerce(float)})
@websocket_api.async_response
async def ws_test_packet_decode(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_test_packet_decode(msg["seq"], msg["captured_at"])
    except ValueError as err:
        connection.send_error(msg["id"], "packet_test_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/join/approve",
                                  vol.Required("dev_eui"): vol.All(vol.Match(r"^[0-9a-fA-F]{16}$"), str.upper),
                                  vol.Required("gateway"): str, vol.Optional("app_key"): vol.Any(str, None),
                                  vol.Optional("profile"): vol.Any(str, None)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_approve_lorawan_join(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        approval = await hub.async_approve_lorawan_join(msg["dev_eui"], msg["gateway"], msg.get("app_key"), msg.get("profile"))
    except ValueError as err:
        connection.send_error(msg["id"], "join_failed", str(err))
    except OSError:
        _LOGGER.exception("Could not save the LoRaWAN approval for %s", msg["dev_eui"])
        connection.send_error(msg["id"], "join_failed", "Could not save the approval. Check the RadioHA log.")
    else:
        connection.send_result(msg["id"], approval)


@websocket_api.websocket_command({vol.Required("type"): "radioha/protocols"})
@websocket_api.async_response
async def ws_protocols(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], await hub.async_protocols())


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/profiles"})
@callback
def ws_lorawan_profiles(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], hub.lorawan_joins.profile_library())


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/profiles/update",
                                  vol.Required("action"): vol.In(("create", "update", "delete")),
                                  vol.Optional("profile_id"): str, vol.Optional("manufacturer", default=""): str,
                                  vol.Optional("name", default=""): str, vol.Optional("model", default=""): str,
                                  vol.Optional("description"): str, vol.Optional("formatter"): str,
                                  vol.Optional("deployment_notes"): str, vol.Optional("configuration"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_manage_lorawan_profile(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        entries = await hub.lorawan_joins.async_manage_profile(msg["action"], msg.get("profile_id"),
                                                               manufacturer=msg["manufacturer"], name=msg["name"], model=msg["model"],
                                                               description=msg.get("description"), formatter=msg.get("formatter"),
                                                               deployment_notes=msg.get("deployment_notes"),
                                                               configuration=msg.get("configuration"))
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "profile_failed", str(err))
    else:
        if msg["action"] == "update":
            hub.lorawan_profile_updated(msg["profile_id"])
        connection.send_result(msg["id"], entries)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/profiles/formatter", vol.Required("profile_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_read_lorawan_formatter(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        sources = await hub.lorawan_joins.async_profile_formatter_sources(msg["profile_id"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "profile_failed", str(err))
    else:
        connection.send_result(msg["id"], sources)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/profiles/test",
                                  vol.Optional("profile_id"): str, vol.Optional("formatter"): str,
                                  vol.Required("direction"): vol.In(("decode", "encode")),
                                  vol.Required("payload"): str,
                                  vol.Optional("fport", default=2): vol.All(int, vol.Range(min=1, max=223)),
                                  vol.Optional("encoding", default="auto"): vol.In(("auto", "hex", "base64", "json")),
                                  vol.Optional("dry_adc"): int, vol.Optional("wet_adc"): int})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_test_lorawan_profile(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.lorawan_joins.async_test_profile(msg.get("profile_id"), msg.get("formatter"), msg["direction"],
                                                           msg["payload"], msg["fport"], msg["encoding"],
                                                           msg.get("dry_adc"), msg.get("wet_adc"))
    except ValueError as err:
        connection.send_error(msg["id"], "payload_test_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/command", vol.Required("key"): str,
                                  vol.Required("fport"): vol.All(int, vol.Range(min=1, max=223)),
                                  vol.Required("command"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_queue_lorawan_formatter(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_queue_formatter(msg["key"], msg["fport"], msg["command"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "queue_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/configuration", vol.Required("key"): str,
                                  vol.Required("profile_id"): str, vol.Required("values"): dict})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_queue_lorawan_configuration(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_queue_lorawan_configuration(msg["key"], msg["profile_id"], msg["values"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "queue_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/frames", vol.Required("key"): str})
@websocket_api.require_admin
@callback
def ws_lorawan_frames(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        connection.send_result(msg["id"], hub.lorawan_frames(msg["key"]))
    except ValueError as err:
        connection.send_error(msg["id"], "frames_failed", str(err))


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/candidate/frames",
                                  vol.Required("dev_addr"): str})
@websocket_api.require_admin
@callback
def ws_lorawan_candidate_frames(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], hub.lorawan_candidate_frames(msg["dev_addr"]))


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/traffic",
                                  vol.Optional("span", default=3600): vol.All(int, vol.Range(min=300, max=86400)),
                                  vol.Optional("limit", default=300): vol.All(int, vol.Range(min=0, max=1000))})
@websocket_api.require_admin
@callback
def ws_lorawan_traffic(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], hub.lorawan_traffic_view(msg["span"], msg["limit"]))


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/downlink", vol.Required("key"): str,
                                  vol.Required("action"): vol.In(("queue", "cancel", "class", "reset_counters",
                                                                  "reprovision", "reprovision_mode")),
                                  vol.Optional("fport"): vol.All(int, vol.Range(min=1, max=223)),
                                  vol.Optional("payload"): vol.All(str, vol.Length(max=600)),
                                  vol.Optional("confirm"): bool, vol.Optional("command_id"): str,
                                  vol.Optional("class_c"): bool, vol.Optional("mode"): vol.In(("manual", "auto"))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_downlink(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_lorawan_downlink(
            msg["key"], msg["action"], fport=msg.get("fport", 0), payload=msg.get("payload", ""),
            confirm=msg.get("confirm", False), command_id=msg.get("command_id", ""), class_c=msg.get("class_c", False),
            mode=msg.get("mode", ""))
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "downlink_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/update", vol.Required("key"): str,
                                  vol.Required("action"): vol.In(("status", "start", "cancel", "speed")),
                                  vol.Optional("data"): vol.All(str, vol.Length(max=6_000_000)),
                                  vol.Optional("name"): vol.All(str, vol.Length(max=200)),
                                  vol.Optional("speed"): vol.Any(None, vol.All(int, vol.Range(min=7, max=10)))})
@websocket_api.require_admin
@callback
def ws_lorawan_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        connection.send_result(msg["id"], hub.lorawan_update(msg["key"], msg["action"], msg.get("data", ""), msg.get("name", ""), msg.get("speed")))
    except ValueError as err:
        connection.send_error(msg["id"], "update_failed", str(err))


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/register",
                                  vol.Required("dev_eui"): vol.All(str, vol.Length(max=40)),
                                  vol.Required("app_key"): vol.All(str, vol.Length(max=80)),
                                  vol.Optional("join_eui"): vol.Any(vol.All(str, vol.Length(max=40)), None),
                                  vol.Optional("profile"): vol.Any(str, None)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_register_lorawan_device(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_register_lorawan_device(msg["dev_eui"], msg["app_key"], msg.get("join_eui") or None,
                                                         msg.get("profile") or None)
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "register_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/register_abp",
                                  vol.Required("dev_eui"): vol.All(str, vol.Length(max=40)),
                                  vol.Required("dev_addr"): vol.All(str, vol.Length(max=20)),
                                  vol.Required("nwk_key"): vol.All(str, vol.Length(max=80)),
                                  vol.Required("app_key"): vol.All(str, vol.Length(max=80)),
                                  vol.Optional("join_eui"): vol.Any(vol.All(str, vol.Length(max=40)), None),
                                  vol.Optional("profile"): vol.Any(str, None)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_register_lorawan_abp(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_register_lorawan_abp(msg["dev_eui"], msg["dev_addr"], msg["nwk_key"], msg["app_key"],
                                                      msg.get("join_eui") or None, msg.get("profile") or None)
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "register_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/adopt_by_key",
                                  vol.Required("app_key"): vol.All(str, vol.Length(max=80)),
                                  vol.Required("dev_eui"): vol.All(str, vol.Length(max=40)),
                                  vol.Optional("device_type"): vol.Any(vol.All(str, vol.Length(max=64)), None),
                                  vol.Optional("join_eui"): vol.Any(vol.All(str, vol.Length(max=40)), None),
                                  vol.Optional("app_eui"): vol.Any(vol.All(str, vol.Length(max=40)), None)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_adopt_lorawan_by_key(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_adopt_lorawan_by_key(msg["dev_eui"], msg["app_key"], msg.get("device_type") or None,
                                                      msg.get("join_eui") or msg.get("app_eui") or None)
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "register_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/device/soil/calibrate", vol.Required("key"): str,
                                  vol.Optional("dry_adc"): int, vol.Optional("wet_adc"): int})
@websocket_api.require_admin
@callback
def ws_set_soil_calibration(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = hub.set_soil_calibration(msg["key"], msg.get("dry_adc"), msg.get("wet_adc"))
    except ValueError as err:
        connection.send_error(msg["id"], "calibration_failed", str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/configure", vol.Required("key"): str,
                                  vol.Optional("profile"): vol.Any(str, None),
                                  vol.Optional("interval_minutes"): vol.All(int, vol.Range(min=5, max=1440))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_configure_lorawan_device(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    if ("profile" in msg) == ("interval_minutes" in msg):
        connection.send_error(msg["id"], "invalid_config", "Choose a profile or a reporting interval.")
        return
    try:
        view = await hub.async_configure_lorawan_device(msg["key"], msg.get("profile"), msg.get("interval_minutes"))
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "configure_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/settings", vol.Required("key"): str,
                                  vol.Required("values"): {str: vol.Any(bool, int, float, str)}})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_plugin_settings(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Ask a device to change settings that its profile declares."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_set_lorawan_plugin_settings(msg["key"], msg["values"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "configure_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/action", vol.Required("key"): str,
                                  vol.Required("name"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_plugin_action(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Queue the command behind one of the buttons a device's profile declares."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_run_lorawan_action(msg["key"], msg["name"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "configure_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/place", vol.Required("key"): str,
                                  vol.Required("mac"): str, vol.Optional("name", default=""): str,
                                  vol.Optional("offset", default=0): vol.All(int, vol.Range(min=-30, max=30))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_place(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Name the place of a beacon or access point a tracker heard, or forget it with an empty name."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_set_place(msg["key"], msg["mac"], msg["name"], msg["offset"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "configure_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/tx_power", vol.Required("key"): str,
                                  vol.Required("mode"): vol.In(["off", "auto", "fixed"]),
                                  vol.Optional("reserve", default=10): vol.All(int, vol.Range(min=3, max=25)),
                                  vol.Optional("second", default=False): bool,
                                  vol.Optional("lowest_dbm", default=10): vol.All(int, vol.Range(min=2, max=30)),
                                  vol.Optional("level_dbm", default=30): vol.All(int, vol.Range(min=2, max=30))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_tx_power(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_set_lorawan_tx_power(msg["key"], msg["mode"], msg["reserve"], msg["second"],
                                                    msg["lowest_dbm"], msg["level_dbm"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "configure_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/device/remove", vol.Required("key"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_remove_lorawan_device(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        await hub.async_remove_lorawan_device(msg["key"], registry=True)
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "remove_failed", str(err))
    else:
        connection.send_result(msg["id"], {"removed": msg["key"]})


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/wifi_scan", vol.Required("key"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_gateway_wifi_scan(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_scan_wifi(msg["key"])
    except Exception as err:  # noqa: BLE001 - the gateway's own refusal is shown to the user
        connection.send_error(msg["id"], "scan_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateways/setup"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_gateway_setup(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], await hub.async_gateway_setup())


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateways/lorawan/save", vol.Required("eui"): str,
                                  vol.Required("name"): str, vol.Required("channel_plan"): str,
                                  vol.Optional("new", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_lorawan_gateway(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_save_lorawan_gateway(msg["eui"], msg["name"], msg["channel_plan"], msg["new"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "gateway_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateways/lorawan/remove", vol.Required("key"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_remove_lorawan_gateway(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        await hub.async_remove_lorawan_gateway(msg["key"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "gateway_failed", str(err))
    else:
        connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateways/pending", vol.Required("eui"): str,
                                  vol.Required("action"): vol.In(("ignore", "restore"))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_pending_gateway(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_ignore_gateway(msg["eui"], msg["action"] == "ignore")
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "gateway_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/lorawan/gateway/power", vol.Required("key"): str,
                                  vol.Required("dbm"): vol.All(int, vol.Range(min=0, max=27))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_lorawan_gateway_power(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_set_lorawan_gateway_power(msg["key"], msg["dbm"])
    except (ValueError, OSError) as err:
        connection.send_error(msg["id"], "power_failed", str(err))
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/device/update", vol.Required("key"): str,
                                  vol.Optional("name"): vol.Any(str, None), vol.Optional("area"): vol.Any(str, None),
                                  vol.Optional("area_id"): str, vol.Optional("power_source"): vol.In(POWER_OPTIONS)})
@websocket_api.require_admin
@callback
def ws_update_device(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = hub.async_update_device(msg["key"], msg.get("name"), msg.get("area"), msg.get("area_id"), msg.get("power_source"))
    except ValueError as err:
        connection.send_error(msg["id"], "update_failed", str(err))
        return
    if view is None:
        connection.send_error(msg["id"], "not_found", "Unknown device")
    else:
        connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/configure", vol.Required("key"): str,
                                  vol.Optional("protocol"): vol.Any(str, None),
                                  vol.Optional("frequency"): vol.Any(vol.Coerce(float), None),
                                  vol.Optional("sync"): vol.Any(str, None),
                                  vol.Optional("correction"): vol.Any(vol.Coerce(float), None),
                                  vol.Optional("auto"): vol.Any(bool, None)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_configure_gateway(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_configure_gateway(msg["key"], msg.get("protocol"), msg.get("frequency"), msg.get("sync"),
                                                 msg.get("correction"), msg.get("auto"))
    except Exception as err:  # noqa: BLE001 - report the reason to the panel
        connection.send_error(msg["id"], "configure_failed", str(err))
        return
    connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/wirelesstag", vol.Required("key"): str,
                                  vol.Required("action"): vol.In(("setup", "cutover", "ack", "wake")),
                                  vol.Optional("role"): vol.In(WIRELESSTAG_ROLES),
                                  vol.Optional("frequency"): vol.Coerce(float), vol.Optional("sync"): str,
                                  vol.Optional("slot"): vol.All(int, vol.Range(min=0, max=254))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_configure_wirelesstag(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        view = await hub.async_configure_wirelesstag(msg["key"], msg["action"], role=msg.get("role"),
                                                    frequency=msg.get("frequency"), sync=msg.get("sync"),
                                                    slot=msg.get("slot"))
    except Exception as err:  # noqa: BLE001 - report the reason to the panel
        connection.send_error(msg["id"], "configure_failed", str(err))
        return
    connection.send_result(msg["id"], view)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/spectrum", vol.Required("key"): str})
@callback
def ws_read_spectrum(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        connection.send_result(msg["id"], hub.spectrum_view(msg["key"]))
    except ValueError as err:
        connection.send_error(msg["id"], "not_found", str(err))


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/scan", vol.Required("key"): str,
                                  vol.Required("start"): vol.Coerce(float), vol.Required("end"): vol.Coerce(float)})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_scan_spectrum(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    if (hub := _hub(hass, connection, msg)) is None:
        return
    try:
        result = await hub.async_start_spectrum(msg["key"], msg["start"], msg["end"], connection.user.name)
    except Exception as err:  # noqa: BLE001 - report the reason to the panel
        connection.send_error(msg["id"], "scan_failed", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): "radioha/gateway/watch", vol.Required("key"): str,
                                  vol.Required("action"): vol.In(("start", "stop", "read", "export")),
                                  vol.Optional("mhz"): vol.Any(None, vol.Coerce(float)),
                                  vol.Optional("seconds", default=60): vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
                                  vol.Optional("client", default=""): vol.All(str, vol.Length(max=40)),
                                  vol.Optional("takeover", default=False): bool,
                                  vol.Optional("capture", default="off"): vol.In(("off", "ook", "fsk"))})
@websocket_api.async_response
async def ws_watch_channel(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Live signal level of one channel: start (or keep going), stop, or read what has been collected."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    if msg["action"] in ("start", "stop") and not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Watching a channel needs an administrator")
        return
    try:
        if msg["action"] == "start":
            result = await hub.async_watch_channel(msg["key"], msg.get("mhz"), msg["seconds"], msg["client"],
                                                   connection.user.name, msg["takeover"], msg["capture"])
        elif msg["action"] == "stop":
            result = await hub.async_stop_watch(msg["key"], msg["client"])
        elif msg["action"] == "export":
            result = await hub.async_export_watch(msg["key"])
        else:
            result = hub.watch_view(msg["key"])
    except WatchInUse as err:
        connection.send_error(msg["id"], "watch_in_use", str(err))
        return
    except Exception as err:  # noqa: BLE001 - report the reason to the panel
        connection.send_error(msg["id"], "watch_failed", str(err))
        return
    connection.send_result(msg["id"], result)
