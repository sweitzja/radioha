"""YoLink (YoSmart) LoRaWAN devices: model catalog and payload decoders.

YoLink sensors are OTAA LoRaWAN 1.1 devices with a factory-persisted session: they
join once and resume it across power-cycles, so on the air they behave like ABP. RadioHA
holds their derived session keys and decodes their uplinks locally, with no YoLink hub or
cloud. Each model's decoder maps the decrypted application payload to readings; the model
number selects the decoder automatically at adoption (see JoinManager._profile_for_model).

No Home Assistant imports here, so the decoders stay unit-testable in isolation.
"""
from __future__ import annotations

MANUFACTURER = "YoLink"
OUI = "D88B4C"  # YoSmart IEEE MA-L prefix; a DevEUI starting with this is a YoLink device.

# YoLink message type, carried in the application payload's second byte. These mirror the
# vendor's hub-side LoRa command catalog (40 = Alert, 129 = StatusChange, 131 = Report).
MSG_ALERT = 0x28         # 40  — an event the device raises now (PIR motion, leak, door open, …)
MSG_STATUSCHANGE = 0x81  # 129 — a state-change report
MSG_REPORT = 0x83        # 131 — a periodic status report


def profile_key(model: str) -> str:
    """Stable PROFILES / catalog key for a YoLink model number (e.g. YS7804 -> yolink-ys7804)."""
    return "yolink-" + model.strip().lower().replace(" ", "-")


def decode_ys7804(port: int, payload: bytes) -> dict:
    """YS7804 PIR motion sensor (confirmed-data-up, FPort 1).

    Decrypted application payload shape:  00 | TYPE | STATE | <status block …>
    An Alert (0x28) is a PIR motion event; a StatusChange/Report settles the device to
    no-motion. Returns {"motion": bool}. The trailing status block (battery/level/config)
    is not decoded yet and is deliberately left out until confirmed against known values
    from the YoLink cloud integration (see docs/YOLINK.md §23.8–23.9).
    """
    if port != 1 or len(payload) < 3:
        return {}
    return {"motion": payload[1] == MSG_ALERT}


# (model, name, description). The native decoder for each model is wired in lorawan_profiles.py.
CATALOG = (
    ("YS7804", "Motion Sensor",
     "Outdoor PIR motion sensor (YL09 SiP: STM32L073 + SX1276), LoRaWAN 1.1, 910.3 MHz."),
)

# model -> native Python decoder. A model listed in CATALOG without a decoder here is
# catalog/display only (adoptable, decrypts, but emits no entities until a decoder is added).
DECODERS = {
    "YS7804": decode_ys7804,
}
