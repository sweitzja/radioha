"""LoRa packets from a generic gateway. Pure Python, no Home Assistant imports.

A generic gateway in lora mode knows no device. RadioHA sends it the channel settings (spreading factor, width, coding
rate, sync word) and gets every packet back as it came off the air, tagged with the profile id it was given. Each
profile says what the radio needs and which RadioHA decoder its packets go to.
"""
from __future__ import annotations

PROTOCOL = "lora"         # what a gateway calls LoRa packets

# A single-channel "lite" LoRaWAN listen. A generic one-channel gateway (LilyGO, Heltec) camps on one fixed LoRaWAN
# channel and RadioHA feeds every frame it hears straight into the LoRaWAN decoder, never asking the device to change
# rate or channel. The default is the channel and rate YoLink sensors transmit on (910.3 MHz, SF7); YoLink devices
# only ever use ABP, so RadioHA holds their session keys and decrypts from the first uplink it hears.
LORAWAN_SINGLE = "lorawan_sc"

PROFILES: dict[str, dict] = {
    # Stock Makerfabs soil sensors: private sync word, coding rate 4/7.
    "makerfabs": {"protocol": "makerfabs", "frequency": 915.0, "sf": 9, "bandwidth": 125000, "cr": 7, "sync": "12",
                  "crc": 1},
    # RadioHA's own sensor reports over raw LoRa: public sync word, coding rate 4/5.
    "esphome_radio": {"protocol": "esphome_radio", "frequency": 915.0, "sf": 9, "bandwidth": 125000, "cr": 5,
                      "sync": "34", "crc": 1},
    # Single fixed LoRaWAN channel (public sync word 0x34). Packets go to the LoRaWAN decoder, not a raw decoder.
    LORAWAN_SINGLE: {"protocol": "lorawan", "frequency": 910.3, "sf": 7, "bandwidth": 125000, "cr": 5, "sync": "34",
                     "crc": 1, "lorawan": True},
}
RADIO_FIELDS = ("sf", "bandwidth", "cr", "sync", "crc")


def is_lorawan(profile_id: str | None) -> bool:
    """A single-channel LoRaWAN listen profile: its packets go to the LoRaWAN decoder, not a raw decoder."""
    return bool(PROFILES.get(profile_id or "", {}).get("lorawan"))


def data_rate(profile: dict) -> str:
    """The LoRaWAN data-rate name for a profile's spreading factor and bandwidth, e.g. SF7BW125."""
    return f"SF{int(profile.get('sf', 7))}BW{int(profile.get('bandwidth', 125000)) // 1000}"


def reception_frequency_hz(reported_hz: int | None, profile: dict) -> int:
    """The on-air frequency in Hz for a forwarded packet. A gateway reports it in Hz, as in every RadioHA packet
    event; only when it sends none do we fall back to the profile's own frequency, which is written in MHz."""
    if reported_hz:
        return int(reported_hz)
    return round((profile.get("frequency") or 0.0) * 1_000_000)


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
    """(protocol, message, network) for a packet a gateway forwarded: a LoRa packet is one message as it is.
    Single-channel LoRaWAN packets are handled in the hub's LoRaWAN path, not here, so they yield nothing."""
    profile = PROFILES.get(profile_id or "")
    if profile is None or not payload or profile.get("lorawan"):
        return []
    return [(profile["protocol"], payload, None)]


def describe(data: bytes) -> dict:
    """A packet no profile claimed, kept as a raw packet."""
    return {"kind": "raw", "summary": f"LoRa packet, {len(data)} bytes, no decoder"}
