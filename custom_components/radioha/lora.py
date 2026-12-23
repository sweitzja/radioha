"""LoRa packets from a generic gateway. Pure Python, no Home Assistant imports.

A generic gateway in lora mode knows no device. RadioHA sends it the channel settings (spreading factor, width, coding
rate, sync word) and gets every packet back as it came off the air, tagged with the profile id it was given. Each
profile says what the radio needs and which RadioHA decoder its packets go to.
"""
from __future__ import annotations

PROTOCOL = "lora"         # what a gateway calls LoRa packets

PROFILES: dict[str, dict] = {
    # Stock Makerfabs soil sensors: private sync word, coding rate 4/7.
    "makerfabs": {"protocol": "makerfabs", "frequency": 915.0, "sf": 9, "bandwidth": 125000, "cr": 7, "sync": "12",
                  "crc": 1},
    # RadioHA's own sensor reports over raw LoRa: public sync word, coding rate 4/5.
    "esphome_radio": {"protocol": "esphome_radio", "frequency": 915.0, "sf": 9, "bandwidth": 125000, "cr": 5,
                      "sync": "34", "crc": 1},
}
RADIO_FIELDS = ("sf", "bandwidth", "cr", "sync", "crc")


def settings(profile_id: str, detail: str | None = None) -> str:
    """The line a gateway's Radio Settings entity takes for this profile."""
    profile = PROFILES[profile_id]
    return " ".join([f"id={profile_id}"] + [f"{field}={profile[field]}" for field in RADIO_FIELDS if field in profile])


def profile_of(settings_text: str | None) -> str | None:
    """The profile id in a gateway's Radio Settings, if it is one RadioHA knows."""
    for part in (settings_text or "").split():
        name, _, value = part.partition("=")
        if name == "id":
            return value if value in PROFILES else None
    return None


def messages(profile_id: str | None, payload: bytes) -> list[tuple[str, bytes, str | None]]:
    """(protocol, message, network) for a packet a gateway forwarded: a LoRa packet is one message as it is."""
    profile = PROFILES.get(profile_id or "")
    return [(profile["protocol"], payload, None)] if profile is not None and payload else []


def describe(data: bytes) -> dict:
    """A packet no profile claimed, kept as a raw packet."""
    return {"kind": "raw", "summary": f"LoRa packet, {len(data)} bytes, no decoder"}
