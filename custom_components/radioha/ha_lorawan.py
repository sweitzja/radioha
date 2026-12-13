"""Show RadioHA's LoRaWAN devices in Home Assistant's own LoRaWAN hub (2026.11 and later).

RadioHA registers as a connection, beside ChirpStack and The Things Network. The hub then lists the devices,
their last uplink and the gateways that heard it. RadioHA still decodes and creates the entities itself.
Everything here is optional: on a Home Assistant without the hub, or if it refuses, RadioHA runs as before.
"""
from __future__ import annotations

from dataclasses import fields, is_dataclass
from functools import partial
from datetime import UTC, datetime
import logging

_LOGGER = logging.getLogger(__name__)

STACK = "radioha"


class _Tolerant:
    """Build the library's event types, leaving out fields its installed version does not have yet."""

    def __init__(self, events) -> None:
        self._events = events

    def __getattr__(self, name: str):
        kind = getattr(self._events, name)
        if not is_dataclass(kind):
            return kind
        known = {field.name for field in fields(kind) if field.init}
        return partial(lambda kind, known, *args, **values: kind(
            *args, **{key: value for key, value in values.items() if key in known}), kind, known)


class Connection:
    """The lorawan-connection Connection protocol, fed by the RadioHA hub."""

    stack_type = STACK

    def __init__(self, events, network_id: str, describe) -> None:
        self._events = _Tolerant(events)       # the lorawan_connection module (or a stand-in with the same classes)
        self._network = network_id
        self._describe = describe              # () -> {dev_eui: {"name", "profile", "manufacturer", "model", "address", "last"}}
        self._listeners: list = []
        self._disconnect: list = []
        self._known: dict[str, object] = {}
        self._status_at: dict[str, float] = {}

    def _descriptor(self, dev_eui: str, info: dict):
        return self._events.DeviceDescriptor(
            self._network, stack=STACK, dev_eui=dev_eui, name=info.get("name") or dev_eui, application_id="radioha",
            profile_id=info.get("profile") or "", model_id=info.get("profile") or "",
            model=info.get("model") or "", manufacturer=info.get("manufacturer") or "")

    def _emit(self, event) -> None:
        for listener in tuple(self._listeners):
            try:
                listener(event)
            except Exception:  # noqa: BLE001 - a hub fault must not reach the radio path
                _LOGGER.exception("Home Assistant's LoRaWAN hub rejected an event")

    async def async_subscribe(self, *, brands=None, listener):
        self._listeners.append(listener)
        for dev_eui, info in self._describe().items():
            descriptor = self._known[dev_eui] = self._descriptor(dev_eui, info)
            listener(self._events.AddedEvent(descriptor=descriptor))
            if info.get("last"):
                listener(self._events.UplinkEvent(
                    received_at=datetime.fromtimestamp(info["last"]["at"], UTC), descriptor=descriptor, data=b"",
                    historical=True, receptions=self._receptions(info["last"]["heard"])))
        return lambda: listener in self._listeners and self._listeners.remove(listener)

    def on_disconnect(self, listener):
        self._disconnect.append(listener)
        return lambda: listener in self._disconnect and self._disconnect.remove(listener)

    async def async_send_downlink(self, downlink) -> str:
        raise self._events.DownlinkError("RadioHA does not accept commands from the LoRaWAN hub yet")

    def _receptions(self, heard: dict) -> tuple:
        return tuple(self._events.GatewayReception(gateway, rssi, snr) for gateway, (rssi, snr) in heard.items())

    def sync(self) -> None:
        """Report devices that joined, changed profile or name, or were removed."""
        current = self._describe()
        for dev_eui in self._known.keys() - current.keys():
            self._emit(self._events.RemovedEvent(descriptor=self._known.pop(dev_eui)))
        for dev_eui, info in current.items():
            descriptor = self._descriptor(dev_eui, info)
            previous = self._known.get(dev_eui)
            if previous == descriptor:
                continue
            self._known[dev_eui] = descriptor
            if previous is None:
                self._emit(self._events.AddedEvent(descriptor=descriptor))
                self._emit(self._events.JoinEvent(received_at=datetime.now(UTC), descriptor=descriptor,
                                                  dev_addr=info.get("address") or ""))
            else:
                self._emit(self._events.UpdatedEvent(descriptor=descriptor))

    def uplink(self, dev_eui: str, port: int, data: bytes, at: float, heard: dict) -> None:
        if dev_eui not in self._known:
            self.sync()
        if (descriptor := self._known.get(dev_eui)) is None or not 1 <= port <= 223:
            return
        self._emit(self._events.UplinkEvent(received_at=datetime.fromtimestamp(at, UTC), descriptor=descriptor,
                                            data=bytes(data), f_port=port, receptions=self._receptions(heard)))

    def status(self, dev_eui: str, status: dict) -> None:
        """Pass on a device's own battery and link-margin report, once per report."""
        descriptor = self._known.get(dev_eui)
        if descriptor is None or self._status_at.get(dev_eui) == status["at"]:
            return
        self._status_at[dev_eui] = status["at"]
        self._emit(self._events.StatusEvent(
            received_at=datetime.fromtimestamp(status["at"], UTC), descriptor=descriptor, margin=status["margin_db"],
            external_power_source=status["power"] == "external", battery_level_unavailable=status["power"] != "battery",
            battery_level=float(status["battery_percent"] or 0)))

    def close(self) -> None:
        for listener in tuple(self._disconnect):
            listener()


async def async_register(hass, entry, describe):
    """Return (connection, unregister), or (None, None) when the hub is missing or declines."""
    try:
        from homeassistant.setup import async_setup_component
        if not await async_setup_component(hass, "lorawan", {}):
            return None, None
        from homeassistant.components import lorawan as hub
        import lorawan_connection

        connection = Connection(lorawan_connection, entry.entry_id, describe)
        unregister = await hub.async_register_connection(hass, entry, connection=connection)
    except Exception as err:  # noqa: BLE001 - optional feature on an interface marked internal
        _LOGGER.warning("RadioHA is not shown in Home Assistant's LoRaWAN hub: %s", err)
        return None, None
    _LOGGER.info("RadioHA registered with Home Assistant's LoRaWAN hub")
    return connection, unregister
