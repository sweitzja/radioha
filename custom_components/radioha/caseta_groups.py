"""Read room and Pico group assignments from a paired Caséta bridge."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable

_PICO_BUTTONS = {0: "on", 1: "favorite", 2: "off", 3: "raise", 4: "lower"}
_ASSIGNMENTS = (
    ("TiltAssignment", "Tilt", "tilt"),
    ("ShadeLevelAssignment", "Level", "position"),
    ("DimmedLevelAssignment", "Level", "level"),
    ("PresetAssignment", "Level", None),
)
_ZONE_AXES = {"Tilt": "tilt", "Shade": "position", "Dimmed": "level", "Switched": "level", "FanSpeed": "level"}


def _href(reference: dict | None, resource: str) -> str | None:
    path = (reference or {}).get("href", "")
    return path if isinstance(path, str) and re.fullmatch(rf"/{resource}/[0-9]+", path) else None


def device_key(serial: int | None) -> str | None:
    return f"lutron:{serial:08x}" if type(serial) is int and 0 < serial <= 0xFFFFFFFF else None


def device_rooms(devices: list[dict], areas: list[dict]) -> dict:
    """Match each factory serial to its programmed Caséta room."""
    rooms = {}
    for area in areas:
        path = _href(area, "area")
        if path and area.get("Name") and area.get("IsLeaf") is not False:
            rooms[path] = {"id": int(path.rsplit("/", 1)[1]), "name": area["Name"]}
    assignments = {}
    for device in devices:
        key = device_key(device.get("SerialNumber"))
        room = rooms.get(_href(device.get("AssociatedArea"), "area"))
        if key and room:
            assignments[key] = room
    return assignments


async def read_pico_groups(read: Callable[[str], Awaitable[dict]], devices: list[dict] | None = None) -> dict:
    """Return actuator groups indexed by device serial, then by Pico serial and button."""
    if devices is None:
        devices = (await read("/device"))["Devices"]
    picos = {}
    devices_by_zone = {}
    for device in devices:
        if (key := device_key(device.get("SerialNumber"))) is None:
            continue
        for zone in device.get("LocalZones") or ():
            if path := _href(zone, "zone"):
                devices_by_zone[path] = key
        if device.get("DeviceType") != "Pico3ButtonRaiseLower":
            continue
        name = " ".join(device.get("FullyQualifiedName") or ()) or device.get("Name") or key
        for group in device.get("ButtonGroups") or ():
            if path := _href(group, "buttongroup"):
                picos[path] = (key, name)
    if not picos:
        return {}

    buttons = (await read("/button"))["Buttons"]
    models = {model["href"]: model for model in (await read("/programmingmodel"))["ProgrammingModels"]}
    zone_axes = {zone["href"]: _ZONE_AXES.get(zone.get("ControlType")) for zone in (await read("/zone"))["Zones"]}
    groups = {}
    for button in buttons:
        pico = picos.get(_href(button.get("Parent"), "buttongroup"))
        action = _PICO_BUTTONS.get(button.get("ButtonNumber"))
        if pico is None or action is None:
            continue
        model = models.get(_href(button.get("ProgrammingModel"), "programmingmodel"), {})
        preset_path = _href(model.get("Preset"), "preset")
        if not preset_path:
            continue
        preset = (await read(preset_path))["Preset"]
        pico_key, name = pico
        for field, value_field, assignment_axis in _ASSIGNMENTS:
            for reference in preset.get(f"{field}s") or ():
                if (path := _href(reference, field.lower())) is None:
                    continue
                assignment = (await read(path))[field]
                zone = _href(assignment.get("AssignableResource") or assignment.get("AffectedZone"), "zone")
                target = devices_by_zone.get(zone)
                if not target:
                    continue
                axis = assignment_axis or zone_axes.get(zone)
                kind = "shade" if axis in ("tilt", "position") else "light" if axis == "level" else "device_unknown"
                group = groups.setdefault(target, {}).setdefault(pico_key, {"name": name, "kind": kind, "buttons": {}})
                if group["kind"] == "device_unknown" and kind != "device_unknown":
                    group["kind"] = kind
                targets = group["buttons"].setdefault(action, {})
                value = assignment.get(value_field)
                if axis and action in ("on", "off", "favorite") and type(value) is int and 0 <= value <= 100:
                    targets.setdefault(axis, value)
    return groups
