"""Validate LoRaWAN profile configuration fields and submitted values."""
from __future__ import annotations

import json
from math import isfinite
import re


def _number(value: object) -> bool:
    return (type(value) is int and abs(value) <= 2**53 - 1) or (type(value) is float and isfinite(value))


def _valid_value(field: dict, value: object) -> bool:
    kind = field["type"]
    if kind == "boolean":
        return type(value) is bool
    if kind == "text":
        return isinstance(value, str) and 0 < len(value) <= field.get("max_length", 256)
    if kind == "select":
        return any(value == option and (type(value) is type(option) or (_number(value) and _number(option)))
                   for option in (entry["value"] for entry in field["options"]))
    return (_number(value) and (kind != "integer" or type(value) is int)
            and field.get("min", value) <= value <= field.get("max", value))


def parse_definition(text: str) -> dict | None:
    if not text.strip():
        return None
    if len(text) > 16_384:
        raise ValueError("Configuration fields can contain up to 16,384 characters.")
    try:
        definition = json.loads(text)
    except ValueError as err:
        raise ValueError("Enter valid JSON for configuration fields.") from err
    if not isinstance(definition, dict):
        raise ValueError("Enter an object with fport and fields.")
    port, fields = definition.get("fport"), definition.get("fields")
    if type(port) is not int or not 1 <= port <= 223:
        raise ValueError("Set fport to an integer from 1 to 223.")
    if not isinstance(fields, list) or not 1 <= len(fields) <= 24:
        raise ValueError("Define between 1 and 24 configuration fields.")
    seen = set()
    normalized = []
    for field in fields:
        if not isinstance(field, dict):
            raise ValueError("Each configuration field must be an object.")
        name, label, kind = field.get("name"), field.get("label"), field.get("type")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", name) or name in seen:
            raise ValueError("Give each field a unique name using letters, numbers, underscores or hyphens.")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 100:
            raise ValueError(f"Give {name} a label of up to 100 characters.")
        if kind not in ("integer", "number", "boolean", "text", "select"):
            raise ValueError(f"Choose integer, number, boolean, text or select for {name}.")
        required = field.get("required", True)
        if type(required) is not bool:
            raise ValueError(f"Set required to true or false for {name}.")
        item = {"name": name, "label": label.strip(), "type": kind, "required": required}
        if kind in ("integer", "number"):
            for bound in ("min", "max"):
                if bound in field:
                    value = field[bound]
                    if not _number(value) or (kind == "integer" and type(value) is not int):
                        raise ValueError(f"Set {bound} for {name} to a {kind}.")
                    item[bound] = value
            if item.get("min", -float("inf")) > item.get("max", float("inf")):
                raise ValueError(f"The minimum must be at most the maximum for {name}.")
        elif kind == "text" and "max_length" in field:
            maximum = field["max_length"]
            if type(maximum) is not int or not 1 <= maximum <= 256:
                raise ValueError(f"Set max_length to an integer from 1 to 256 for {name}.")
            item["max_length"] = maximum
        elif kind == "select":
            options = field.get("options")
            if not isinstance(options, list) or not 1 <= len(options) <= 32:
                raise ValueError(f"Define between 1 and 32 choices for {name}.")
            item["options"] = []
            for option in options:
                if not isinstance(option, dict):
                    raise ValueError(f"Each choice for {name} needs a label and a value.")
                option_label, value = option.get("label"), option.get("value")
                if (not isinstance(option_label, str) or not 1 <= len(option_label.strip()) <= 100
                        or not (isinstance(value, str) and len(value) <= 256 or _number(value) or type(value) is bool)
                        or _valid_value(item, value)):
                    raise ValueError(f"Give each choice for {name} a label and a unique text, number or boolean value.")
                item["options"].append({"label": option_label.strip(), "value": value})
        if "default" in field:
            if not _valid_value(item, field["default"]):
                raise ValueError(f"The default value is invalid for {name}.")
            item["default"] = field["default"]
        normalized.append(item)
        seen.add(name)
    return {"fport": port, "fields": normalized}


def validate_values(definition: dict, values: dict) -> dict:
    fields = {field["name"]: field for field in definition["fields"]}
    if values.keys() - fields.keys():
        raise ValueError("The request includes fields outside this profile's configuration.")
    for name, field in fields.items():
        if name not in values:
            if field.get("required", True):
                raise ValueError(f"Enter a value for {field['label']}.")
        elif not _valid_value(field, values[name]):
            raise ValueError(f"Enter a valid value for {field['label']}.")
    if not values:
        raise ValueError("Enter at least one configuration value.")
    return values
