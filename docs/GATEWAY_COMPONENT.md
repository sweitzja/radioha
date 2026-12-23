# The `radioha` gateway component

One ESPHome external component turns a board with a radio chip into a RadioHA gateway. The board's YAML says which chip it has and which pins it is on. Everything the radio does after that (frequency, signal type, bit rate, sync marker, LoRa channel settings) is sent by RadioHA through Home Assistant entities. The firmware holds no knowledge of any device: it forwards the pulses, bytes or packets it hears, and RadioHA decodes them and merges what several gateways heard.

## A complete gateway

```yaml
esphome:
  name: my-gateway
esp32:
  board: esp32dev
  framework: {type: esp-idf}
wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password
api:
ota:
  - platform: esphome
logger:

external_components:
  - source: github://sweitzja/radioha@main
    components: [radioha]

spi: {clk_pin: GPIO5, miso_pin: GPIO19, mosi_pin: GPIO27}

radioha:
  chip: sx1278
  cs_pin: GPIO18
  rst_pin: GPIO23
  dio0_pin: GPIO26
  data_pin: GPIO32
```

Flash it, add the device to Home Assistant's ESPHome integration, and allow it to perform Home Assistant actions (the ESPHome device's **Configure** dialog). It appears in RadioHA under **Gateways**, where **Listen for** offers every system its chip can receive.

## Options

| Option | Meaning |
| --- | --- |
| `chip` | `sx1276`, `sx1278` (also RFM95/96/98), `sx1262`, or `cc1101` |
| `band` | `433`, `868` or `915`: what the board's antenna and filter are built for. Default: 433 for `sx1278` and `cc1101`, 915 for `sx1276` and `sx1262`. Sets the frequency range RadioHA may tune to. |
| `cs_pin` | Chip select. The chip is on the `spi:` bus (`spi_id` picks one of several). |
| `rst_pin` | Reset. Needed for SX127x and SX1262; the CC1101 has none. |
| `dio0_pin` | SX127x, optional: packet-ready line. Without it the chip is polled. |
| `data_pin` | The demodulated signal, for on/off keying: DIO2 on an SX127x, GDO0 on a CC1101. Leave it out and the gateway does not offer `ook`. |
| `busy_pin` | SX1262: BUSY. |
| `tcxo_voltage` | SX1262 boards whose oscillator is powered from DIO3 (Heltec: `1.8V`). |
| `front_end` | SX1262 boards with an amplifier the firmware must switch: `heltec_v4`. |

What each chip can do:

| Chip | Signal types | Notes |
| --- | --- | --- |
| SX1276 / SX1278 / RFM9x | `ook`, `fsk`, `lora` | FSK captures up to 64 bytes after the marker |
| SX1262 | `lora` | |
| CC1101 | `ook`, `fsk` | FSK captures up to 255 bytes; marker is 16 bits |

## What RadioHA sends

The component creates four entities, which RadioHA finds by name and writes to. A person can set them by hand too.

| Entity | Content |
| --- | --- |
| Radio Protocol (select) | The signal type: `ook`, `fsk` or `lora` |
| Radio Frequency (number) | MHz |
| Radio Settings (text) | `name=value` pairs for the signal type, below |
| Crystal Correction (number) | ppm, for a chip whose crystal is off. Matters for narrow FSK such as WirelessTag. |

All four are saved in flash and applied 300 ms after the last change.

Radio Settings:

| Name | Signal type | Meaning |
| --- | --- | --- |
| `id` | all | A label RadioHA picks. It comes back with every packet as `profile`, so RadioHA knows which decoder the bytes are for. |
| `bitrate` | fsk | bits per second |
| `deviation` | fsk | Hz |
| `bandwidth` | fsk, ook | receive filter, Hz each side of the carrier. lora: the channel width (125000, 250000, 500000). |
| `marker` | fsk | hex bytes that start a capture (the sync word). The CC1101 uses the last two. |
| `bytes` | fsk | how many bytes to capture after the marker |
| `invert` | fsk | `1` when the sender's 1 is the lower frequency |
| `afc` | fsk | `1` to follow the sender's frequency. Needed when the deviation is small against the crystals' error (WirelessTag, 3.2 kHz). The CC1101 always does this. |
| `floor` | ook | dBm below which nothing counts as a signal (default -90) |
| `sf`, `cr`, `sync`, `crc`, `iq`, `preamble` | lora | spreading factor 6–12, coding rate 5–8 (4/5–4/8), sync word in hex, CRC on/off, inverted IQ, preamble symbols |
| `regs` | all | chip registers written last, for experiments: four hex digits each (address, value), separated by commas, such as `regs=16f0,0d08` |

Examples RadioHA sends today:

```
fsk  433.6028  id=lutron_caseta bitrate=62500 deviation=41260 bandwidth=100000 marker=fcf7 bytes=64
fsk  431.0125  id=wirelesstag.5297 bitrate=9600 deviation=3200 bandwidth=29000 marker=5297 bytes=64 afc=1
lora 915.0     id=makerfabs sf=9 bandwidth=125000 cr=7 sync=12 crc=1
ook  433.92    (no settings needed)
```

## What the gateway sends back

Every reception is one Home Assistant event, `esphome.radioha_packet`:

| Field | Content |
| --- | --- |
| `gateway` | the ESPHome node name |
| `radio` | the chip family (`sx127x`, `sx126x`, `cc1101`) |
| `protocol` | `ook`, `fsk` or `lora` |
| `profile` | the `id` from Radio Settings |
| `frequency` | Hz |
| `rssi`, `snr` | dBm; `snr` for lora |
| `offset` | Hz the sender was off the gateway's frequency, where the chip reports it |
| `data` | hex. ook: four digits per edge, the time in microseconds with the top bit set while the carrier was on. fsk: the bytes after the marker. lora: the packet. |

Framing, checksums, device identity and removing repeats heard by more than one gateway are all done in RadioHA: `ook.py`, `fsk.py` and `lora.py` hold one profile per system, and each profile names the decoder its messages go to. Adding a system is a profile and a decoder in the integration; the gateways need no new firmware.

## Measuring the band

Two actions serve RadioHA's Airtime tab on every chip. Both are plain measurements of signal level.

| Action | What it does |
| --- | --- |
| `scan_radio_channels(start_khz, end_khz, scan_id)` | Steps through the range 50 kHz at a time (at most 8 MHz), 8 readings a channel, and sends them as `esphome.radioha_spectrum` events. Nothing is received during the few seconds it takes. |
| `watch_radio_channel(khz, seconds, watch_id)` | Sends the level about 60 times a second as `esphome.radioha_watch` events. `khz` 0 stays on the receive frequency and keeps receiving; another frequency parks the radio there until the time is up. |

## Transmit

The driver interface has a `send()` hook and no driver implements it. Nothing in the component transmits, and no entity or action exposes it.

## What the component does not do

The CC1101 gateway firmware before this component had device rules built in. These were removed with it, because they cannot be expressed as radio settings:

- **WirelessTag replies** (acknowledging a tag, the recovery wake poll). These are transmissions timed to a tag's frame. The earlier firmware is in the repository history (`esphome/radioha-gateway.yaml` before 2026-12-23).
- **Pulse capture on a parked channel.** On/off keyed bursts now arrive continuously in `ook` mode instead.
- **Counting rejected packets on the gateway.** RadioHA keeps captures with no valid message as raw packets instead.

Crystal correction for WirelessTag moved into RadioHA: the gateway reports each frame's frequency offset and RadioHA adjusts the Crystal Correction entity from the average.

## Boards in this repository

| File | Board | Chip |
| --- | --- | --- |
| `esphome/radioha-lilygo-433.yaml` | LilyGO T3 V1.6.1, 433 MHz | SX1278 |
| `esphome/radioha-lilygo-915.yaml` | LilyGO T3 V1.6.1, 868/915 MHz | SX1276 |
| `esphome/radioha-gateway.yaml` | ESP32-S3 with W5500 Ethernet and an E07-M1101D | CC1101 |
| `esphome/radioha-makerfabs.yaml` | Seeed XIAO ESP32-S3 with an RFM95W, 915 MHz | SX1276 |
| `esphome/heltec-v4/radioha-heltec-v4-gateway.yaml` | Heltec WiFi LoRa 32 V4, 915 MHz | SX1262 |
