"""Device plugins: LoRaWAN device profiles added by files in a folder, without changing RadioHA.

A plugin is one Python file in the `radioha_devices` folder of the Home Assistant configuration. It defines
`PROFILES`, a dict of profile key to `DeviceProfile` (imported from `custom_components.radioha.lorawan_profiles`).
A profile says how to decode the device's reports, which settings it has and how to turn a change into commands;
the device's card in the panel is drawn from that. See `lorawan_sensecap.T1000_SETTINGS` for a worked example.

Plugins are Python that runs inside Home Assistant: only add files you trust.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

from .lorawan_profiles import DeviceProfile

_LOGGER = logging.getLogger(__name__)
FOLDER = "radioha_devices"
problems: list[str] | None = None     # set once the folder has been read


def load(folder: Path) -> tuple[dict[str, DeviceProfile], list[str]]:
    """Import every plugin in the folder. Returns the profiles found, and a line for each file that could not be used."""
    profiles: dict[str, DeviceProfile] = {}
    problems: list[str] = []
    if not folder.is_dir():
        return profiles, problems
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"radioha_device_plugin_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            found = getattr(module, "PROFILES", None)
            if not isinstance(found, dict) or not found:
                raise ValueError("it defines no PROFILES")
            for key, profile in found.items():
                if not isinstance(key, str) or not isinstance(profile, DeviceProfile):
                    raise ValueError("PROFILES must map a name to a DeviceProfile")
                if key in profiles:
                    raise ValueError(f"another plugin already defines {key}")
            profiles.update(found)
        except Exception as err:  # noqa: BLE001 - a broken plugin must not stop RadioHA
            _LOGGER.warning("RadioHA device plugin %s was skipped: %s", path.name, err)
            problems.append(f"{path.name}: {err}")
    return profiles, problems
