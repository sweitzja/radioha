# Protocols

The **Protocols** tab lists every radio protocol RadioHA knows of and says what the gateways deployed here can do with each. A protocol is how a device talks on the air. For simple sensors it also fixes the data format; LoRaWAN adds a per-model *profile* on top (see [LoRaWAN device profiles](lorawan-device-profiles.md)).

The top of the tab shows each gateway's radio: chip type, the frequencies it tunes, the signal types it receives, whether its firmware has pulse capture, and the protocol it is set to. A radio listens to one protocol at a time.

| Status | Meaning |
|---|---|
| Decoding now | A gateway is set to this protocol; RadioHA decodes it and creates devices. |
| Ready to switch on | A gateway supports it but is set to another protocol. Change it on the Gateways tab. |
| Record only | On/off-keyed protocol in range of a gateway with pulse capture. **Record** opens the live view with capture on; decoding is a manual export through rtl_433 and no entities are created. |
| No decoder yet | A gateway's radio can receive it, but RadioHA has no decoder (FSK sensors, or no pulse capture in the firmware). |
| Needs another radio | No deployed gateway can tune it or receive its signal type. |

Where the data comes from: five protocols RadioHA decodes itself (`protocols.py`), and the rtl_433 decoder list in `device_library.json`, rebuilt by `tools/build_device_library.py` (see [Device library](DEVICE_LIBRARY.md)). A gateway's radio type is inferred from the protocols its firmware offers, and its range from the frequency limits it reports; where rtl_433 states no frequency for a device, only the signal type is checked.
