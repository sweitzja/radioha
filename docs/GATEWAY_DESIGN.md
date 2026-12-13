# RadioHA gateway — design decisions (2026-12-01)

Status: **design only, nothing built yet.** Decisions below are the user's unless marked "proposed".

## Shape
- **Gateway** = ESP32 + radio module running ESPHome with a `radioha` external component (pulled from the RadioHA GitHub repo).
- **RadioHA** = Home Assistant custom integration (HACS / `custom_components`). Decodes packets, discovers devices, owns entities.
- **No MQTT.** Gateway → HA: one Home Assistant event per packet over ESPHome's own API. HA → gateway: ESPHome actions.
- Setup goal: install the integration, drop the gateway on the network, click Add on the discovered ESPHome device.
  RadioHA attaches to any ESPHome device that identifies as a RadioHA gateway.

## The gateway says what it is
The YAML names the radio chip and the protocol. The protocol selects a built-in profile (frequency, bit rate, deviation,
sync pattern, framing, checksum).

```yaml
radioha:
  radio: cc1101             # cc1101 | sx1262 | sx1276 (LoRa needs an SX chip)
  protocol: lutron_caseta   # lutron_caseta | wirelesstag | radioha_lora | raw
  cs_pin: GPIO10
  gdo0_pin: GPIO4
```

### `raw` protocol
For exploring an unknown signal without writing a profile. Everything is given directly:

```yaml
radioha:
  radio: cc1101
  protocol: raw
  frequency: 436.45MHz
  bit_rate: 9600
  deviation: 3.2kHz
  rx_bandwidth: 58kHz        # optional, default derived from bit rate + deviation
  modulation: 2fsk           # 2fsk | gfsk | ook
  sync: "2a d1"              # hex; optional — without it, carrier-sense capture
  packet_length: 32          # bytes captured after sync (fixed length)
```
Raw packets are forwarded with no checksum check and tagged `protocol: raw`.

## YAML sets defaults, the UI can override, overrides are saved in flash
- Every setting above (protocol and each raw parameter) is also exposed as a configuration entity on the gateway's device
  page in Home Assistant: a Protocol select, number entities for frequency / bit rate / deviation / bandwidth / length,
  a text entity for the sync pattern.
- **Precedence:** YAML value is the default. A value changed in the UI is written to flash and wins from then on,
  including across reboots and firmware updates.
- **Reset to YAML** button clears all saved overrides.
- A diagnostic entity shows whether the gateway is running on YAML defaults or UI overrides, so a forgotten override is visible.
- Flash is written only when a value actually changes. (proposed)
- Changing a setting retunes the radio immediately; no reboot. (proposed)

## Multi-radio gateways (user requirement: one gateway, several frequencies)
The config is a **list of radios** from the start, so a single-radio gateway is just a list of one and nothing changes later.

```yaml
radioha:
  radios:
    - id: caseta
      radio: cc1101
      protocol: lutron_caseta
      cs_pin: GPIO10
      gdo0_pin: GPIO4
    - id: tags_west
      radio: cc1101
      protocol: wirelesstag
      frequency: 431.0125MHz     # a profile's defaults can be overridden per radio
      sync: "2a d1"
      cs_pin: GPIO11
      gdo0_pin: GPIO5
    - id: tags_garage
      radio: cc1101
      protocol: wirelesstag
      frequency: 437.092MHz
      sync: "52 97"
      cs_pin: GPIO12
      gdo0_pin: GPIO6
```
- Each radio has an `id`. Every packet event carries `gateway` **and** `radio`.
- Each radio gets its own set of configuration entities (Protocol, frequency, …), its own flash-saved overrides, its own
  Reset to YAML button and its own status entity. Entity names are prefixed with the radio id.
- Radios of different chip types can be mixed on one gateway (e.g. two CC1101 + one SX1262 for LoRa).
- Wiring: radios on the same SPI bus share clock and data lines; each needs its own chip-select and its own status pin.
  Two pins per extra radio. An ESP32-S3 has the pins and a second SPI controller for Ethernet.
- Firmware: one receive path per radio, serviced from interrupts on each status pin, so a burst on one radio does not
  block another. (proposed)
- **Transmit interlock (proposed):** while one radio transmits, the others on the same board are deafened by it. The firmware
  marks packets received on other radios during a transmit window as suspect, and never transmits on two radios at once.
- Antennas: one per radio, spaced apart; or one antenna through a splitter for receive-only gateways. Hardware choice, not firmware.
- Scanning alternative for slow protocols (proposed, later): one radio hopping between two channels. Not suitable for
  Caseta (5 ms packets) or for WirelessTag acks; a dedicated radio per channel is the default.

## Packet event (gateway → HA)
| Field | Example | Notes |
|---|---|---|
| protocol | `lutron_caseta` | selects the decoder in RadioHA |
| gateway | `radioha-office` | where it was heard |
| radio | `caseta` | which radio on that gateway |
| data | hex bytes | checksum already verified, except `raw` |
| rssi | `-62` | at that gateway |
| repeats | `12` | identical copies collapsed on the gateway (a Pico press is ~40 packets) |
| frequency | `433602844` | so raw captures are self-describing (proposed) |

## Limits
- One protocol and one frequency per radio at a time; a gateway can carry several radios (see Multi-radio gateways).
- Packet framing and checksum live in firmware (needed to find packet boundaries); meaning of the bytes lives in RadioHA.
- Slot timing and repeats for transmitting live in firmware. Transmit is not part of the first build.
- Unverified: whether ESPHome lets its SPI component and W5500 Ethernet coexist on a C3's single SPI controller;
  whether device-fired events need the ESPHome "allow actions" checkbox on the user's HA version.

## Build order (proposed)
1. Receive-only component, `lutron_caseta` + `raw`, firing events. Check against the SDR captures in the Wireless Tag project.
2. RadioHA integration with the Caseta decoder; names from the Lutron integration's serials (serial = radio ID in decimal).
3. `wirelesstag` profile and decoder.
4. Transmit (virtual Pico first).

Hardware not yet chosen: PoE ESP32-C3 on hand (Wi-Fi for the first test), ESP32-S3 preferred for a controller. Radio: Ebyte E07-M1101D (CC1101).

## Decided 2026-12-01
- **RadioHA is a companion to the Lutron integration** (user: "your approach is fine"): its entities (per-sensor motion, check-in age,
  direct Pico events, signal strength) attach to the devices the Lutron integration already created. Lights and shades stay with the bridge.
- **Transmit will likely be added later** (user). Keep the firmware and event format ready for it; first build stays receive-only.
- **Expected speed gain is small.** Measured bridge reaction on the air is about 0.15 s (sensor event → room broadcast; Pico release →
  relay). The bridge → HA delay could not be resolved below a few tenths of a second (see LUTRON_CASETA.md, Timing). A gateway
  would deliver a packet to HA in tens of milliseconds, so the gain is roughly 0.1–0.3 s — not the reason to build this.

## Bring-up on the PoE ESP32-S3 (HA device "BME690") — 2026-12-01
- ESPHome config `/config/esphome/bme690.yaml` on the HA host now holds a CC1101 probe; the original BME690 config is
  `/config/esphome/bme690.yaml.bak-20261201` (same folder, secrets intact). Device name unchanged so OTA and HA still find it.
- Wiring (user): GDO0=GPIO1, CSN=GPIO2, SCK=GPIO9, MOSI=GPIO10, MISO/GDO1=GPIO11, GDO2=GPIO12. W5500: CLK37 MOSI35 MISO36 CS38 INT34 RST33.
- **Two SPI buses work in ESPHome 2026.11.1 — confirmed.** Ethernet (W5500) takes `spi2` by default; `spi: interface: spi3` for the radio
  validates, builds and runs alongside it. (ESPHome refuses the config if both are on the same interface.) `spi_device` option is `spi_mode`, not `mode`.
- **SPI link to the CC1101 — confirmed.** PARTNUM `00`, VERSION `14` (genuine CC1101), reset defaults read correctly (IOCFG2 `29`, FREQ2 `1E`),
  SYNC1 write/read-back `A5`, GDO0 and GDO2 both follow forced high/low.
- **Open problem — the module hangs when its synthesizer starts (6 probe builds, 2026-12-01):**
  - SCAL, SFSTXON and SRX are each accepted (status `0F`); from then on the chip holds its data-out pin high with chip-select low
    ("not ready"), every read is `FF`, register writes no longer land, SIDLE does nothing, and it stays that way for at least 2 s.
    Only SRES brings it back. Same result with reset defaults and with a full 433.6 MHz register set (read back correctly: `10AD4A`).
  - The chip is not unpowered while hung: a GDO pin forced high by register stays high, and no clock edges appear. User measured
    3.27 V across the module's VCC/GND (meter; cannot show millisecond dips).
  - Conclusion (likely): hardware at the module — a supply dip when the synthesizer turns on that latches the chip up, or a faulty
    module (crystal / decoupling / chip). Not a wiring-to-ESP or software fault: bus, chip ID, registers and both GDO lines work.
  - Capacitor across the module's VCC/GND fitted by the user (2026-12-01 23:12): **no change**, still `rxstate=FF`. A supply dip is now
    unlikely; the module itself is the likely fault. Next: a replacement CC1101 module (not yet tried).
  - Probe 7 (config causes ruled out): datasheet manual-reset sequence used (chip ready at once, 0 µs wait); before SRX both GDO pins
    follow register writes (`1010`); 5 ms after SRX the PLL-lock output is 0, the data-out pin never goes low within 3 ms of chip-select,
    and neither GDO pin follows writes any more (`0000`). So the chip's SPI logic has stopped — its internal clock (crystal oscillator)
    is not running once the synthesizer starts. That is inside the module; no ESPHome or register setting reaches it. (confirmed)
- **GDO0 and GDO2 look swapped** relative to the stated wiring: with IOCFG0 = forced-high and IOCFG2 = chip-ready, GPIO12 read high and
  GPIO1 read low. So GPIO1 is on the module's GDO2 and GPIO12 on GDO0 (likely; one test). Harmless — the config can simply swap them.
- How builds are driven: ESPHome Device Builder in the browser pane (user signs in); files edited over SSH with `sudo`.
  Docker on the HA host is blocked by the SSH add-on's protection mode (left on).


## Replacement module and first receive-only listener — 2026-12-04
- **Replacement CC1101 module works — confirmed.** Probe: `ver=14`, `rxstate=0D` (enters receive), noise floor about -95 dBm.
  The first module was faulty.
- **Build-order step 1 (receive-only listener) is running — confirmed.** `/config/esphome/bme690.yaml` on the HA host; the probe is
  kept as `bme690.yaml.probe-20261204`. Built locally with ESPHome 2025.12.2 and installed over the network (not validated in the
  HA Device Builder, 2026.11.1). The transmit strobe is never sent.
- Radio settings that decode: FREQ `10AD52` (433.6028 MHz), GFSK 62.5 kbps (`MDMCFG4/3 = 8B 3B`), deviation 41.26 kHz (`DEVIATN 45`),
  RX filter 203 kHz, sync word `FC F7` (last 16 on-air bits of the `FA DE` marker) 16/16, fixed length 30 bytes, CC1101 CRC and
  whitening off, RSSI/LQI appended, stay in RX after a packet. **Bit polarity normal** (CC1101 '1' = Lutron '1').
- Firmware polls the RX FIFO every 2 ms (GDO pins unused), strips start/stop bits, applies the length rule and CRC, and fires
  `esphome.lutron_caseta_packet` `{hex (no CRC), type, rssi, lqi}`. **Device-fired events reached HA without any extra checkbox — confirmed.**
- First 150 s in HA: 50 events — sensor check-ins, a vacancy event, the bridge room broadcast, `07` short replies. RSSI -55 to -73 dBm.
  No FIFO overflows.
- Limits / open: 53-byte pairing packets are counted but not decoded (FIFO is 64 bytes). About 0.7 false syncs per second on noise,
  all rejected by framing/CRC (counted in "Caseta Packets Rejected"). In repeated trains the copies in slots 1/2, 7/8, … were heard
  but slots 0, 6, 12 … were not, while lone check-ins were heard only in slot 0 — not explained; compare with the SDR captures.

## RadioHA integration v0.1 and panel — 2026-12-04
- **Repeat-copy pattern explained — confirmed against the overnight SDR capture.** A sensor sends one copy (slot 0); the bridge and
  repeater relay it in slots 1/2, 7/8, 13/14 …; lone check-ins are slot 0 only. The listener was not dropping copies.
  RadioHA therefore treats slot multiples of 6 as the device's own transmission (its signal strength) and the rest as relays.
- **Source in this folder:** `custom_components/radioha/` (integration), `esphome/radioha-gateway.yaml` (gateway firmware, secrets
  removed), `tests/` (capture replay, panel mock), `radioha_seed.json` (names for devices HA cannot name), `TODO.md`.
- **Gateway event is now `esphome.radioha_packet`** `{protocol, gateway, radio, frequency, data, rssi, lqi}` (+ `device_id` added by HA).
  Device renamed to **RadioHA Gateway** (`radioha-gateway`).
- **Integration (installed in `/config/custom_components/radioha`, loads on the next HA restart; `radioha:` added to
  configuration.yaml creates the config entry):**
  - `decoder.py` / `tracker.py` are pure Python and tested by replaying 8,787 captured packets (none unclassified).
  - Multi-gateway from the start: identical packets heard by several gateways within 0.5 s are merged; each device keeps
    last / average signal per gateway, direct copies separate from relayed ones.
  - Entities: per-sensor Occupancy (the bridge only exposes room groups), Radio signal (best gateway; every gateway in the
    attributes), Radio last seen, and a Radio button event entity per Pico. Picos attach to the Lutron integration's device
    (serial = radio ID in decimal); sensors get their own devices. Lights/switches are shown in the panel only.
  - Sidebar panel "RadioHA" (`frontend/radioha-panel.js`, no build step): stat tiles, device table with signal bars, hover for
    signal by gateway, detail drawer with rename, gateway cards, live packet log. WebSocket: `radioha/snapshot`,
    `radioha/subscribe`, `radioha/device/update`.
  - State is kept in HA storage `radioha_devices`.
- **Not yet verified:** the integration has never run inside Home Assistant (code reviewed against the 2026.11.3 source, panel
  checked in a browser with replayed data). First real run is after the user's restart.

## Gateway configuration and WirelessTag reception — 2026-12-04 (evening)
- **WirelessTag received on the CC1101 — confirmed live.** Both tag networks decode on the RadioHA Gateway: West
  (431.0125 MHz, sync `2a d1`; slots 2, 5, 7, 8 heard at -43 to -78 dBm) and Garage (437.092 MHz, sync `52 97`; slot 10 at
  -32 dBm). Bit polarity is normal. Values match the hub's (temperature / humidity; PIR status record `6c`).
- **This board's CC1101 crystal is about 110 ppm low — confirmed.** At the nominal frequency the demodulator output was
  all ones (signal entirely on one side of centre); tag frames only appeared 32 kHz higher, and the chip's own offset
  estimate reads about 0 with a 110 ppm correction (47 kHz at 431 MHz). Caseta never showed it (203 kHz filter). The
  firmware has a per-gateway **Crystal Correction** setting (ppm, saved in flash); each good WirelessTag packet logs the
  remaining offset (`offset +1.6 kHz`), which is how to calibrate another gateway: change the correction by
  offset / frequency (1 kHz at 431 MHz = 2.3 ppm) until it reads near zero. If nothing is received at all, step the
  correction in 15 ppm steps first.
- **CC1101 settings for WirelessTag:** MDMCFG4/3 `F8 83` (9.6 kbps, 58 kHz filter), MDMCFG2 `02` (2-FSK, 16/16 sync),
  DEVIATN `10`, PKTCTRL1/0 `00 02` (infinite length, no CC1101 CRC), PKTLEN `FF`; the rest as for Caseta.
  Frames carry no length the radio can use, so the firmware reads the FIFO as it fills and ends the frame at the first
  length whose next four bytes are its CRC-32/BZIP2; it gives up at the length the header implies (+2 bytes). The RSSI
  register freezes at sync, so "carrier gone" cannot be used to end a frame. The CRC-less hub ack `13 <slot> 08` is dropped
  without counting as rejected. An all-ones run passes the CRC and is rejected explicitly.
- **Gateway settings are entities on the gateway (saved in flash):** select *Radio Protocol* (`lutron_caseta` |
  `wirelesstag`), number *Radio Frequency* (MHz), text *WirelessTag Sync*, number *Crystal Correction* (ppm), plus text
  *Radio Register Overrides* (tuning only, not saved: `addr=value` hex pairs applied after the protocol's registers).
  Choosing a protocol loads its usual frequency; settings apply 0.8 s after the last change. Diagnostics were renamed
  from "Caseta …" to generic names. Event now also carries `network` (the sync word, e.g. `2ad1`); `radio` is `radio1`.
- **One radio = one protocol at a time.** On WirelessTag the gateway hears no Caseta and the other way round.
- **Integration v0.2 (deployed to `/config/custom_components/radioha`; needs a Home Assistant restart to load):**
  - `wirelesstag.py` decoder (tag readings `69/66/6a/6b`, PIR `6c`, leak `56/8a`, hub commands, acks), tested against
    the 2026-11-29 SDR trial log: 2,466 frames, 0 value mismatches. Devices are keyed `wirelesstag:<sync>:<slot>`.
  - Entities per tag: Temperature, Humidity, Illuminance (when the tag has a light sensor), Battery voltage, Motion
    (PIR), Water (leak sensor), Radio signal, Radio last seen. Created when the tag first reports that value.
    Names come from `radioha_seed.json` (… Tag) so they do not collide with the MQTT WirelessTag devices, which are untouched.
  - Panel: Tags filter, tag states, and a **Radio configuration** form on each gateway card (protocol, WirelessTag
    network preset, frequency, sync word, crystal trim → WebSocket `radioha/gateway/configure`, admin only), which sets
    the gateway's entities.
- **Not yet verified:** the v0.2 integration code has not run inside Home Assistant (old code was still loaded during the
  radio tests; the events were checked with the new decoder outside HA, the panel in the mock). Hub commands were rare
  during the test, so only tag readings and acks were seen live.

## Auto crystal correction — 2026-12-04 (night)

- **Switch *Auto Crystal Correction*** on the gateway (default on, saved). Works only while the radio is on WirelessTag
  and no register overrides are set; Caseta is too wide to measure against and does not need it.
- **Tracking:** every valid frame's CC1101 FREQEST (1.587 kHz per count; Hz / MHz = ppm) is averaged over 16 frames.
  If the average is 1.5 ppm or more, 70 % of it is added to *Crystal Correction* and the synthesizer is retuned
  (FREQ registers only, no reset). It tunes to the transmitters heard, not to true frequency.
- **Search:** with no valid frame for 60 s after a settings change (15 min otherwise) the gateway steps through
  +25, -25, +50 ... -150 ppm around the saved value, 30 s each, then repeats with the other bit polarity. Nothing is
  saved until a frame decodes; the first frame's own offset is added at once.
- **Test (confirmed):** correction set to 0 on West. Search started after 60 s, decoded the first frame at +75 ppm
  (frame offset +12.7 kHz) 3 min 20 s after the change and saved +104.5 ppm. The first estimate is short because the
  CC1101's offset compensation saturates near +-14 kHz; tracking closes the rest.

## WirelessTag acknowledgement transmit (test) — 2026-12-04 (late)

- **First transmit capability, asked for by the user for one test tag.** Number *WirelessTag Ack Slot* on the gateway
  (0 = off; not saved, so every restart turns it off). When set, a CRC-valid tag reading (`xx 54 ...`) from that slot on
  the current network is answered as the Tag Manager does: 240 bits of `55` preamble, `d3 d5 <sync>`, `13 <slot> 08`,
  no checksum (Wireless Tag/docs/RADIO.md). Sent as 37 data bytes with the CC1101's own preamble/sync off
  (MDMCFG2 `00`, fixed length), 0 dBm (PATABLE `60`), from IDLE; then back to infinite-length receive. Sensor *Acks Sent*.
- The network's Tag Manager must be unplugged during a test or both answer at once.
- **Status: built and flashed, not yet tested on air.** Test tag: Office (Garage network, slot 10). Never the shower tags.
- Baseline with the Garage Tag Manager on (23:12-23:16): slot 10 heard at -31 to -43 dBm, hub ack at -79 dBm.

### Ack test, first attempt — 2026-12-04 23:31 to 2026-12-05 00:16 (Garage Tag Manager unplugged by the user)

- **Tag behaviour with no Tag Manager (confirmed):** the Office tag (slot 10) sent the same reading 19 times in 2 min 45 s
  (23:32:00-23:34:45), retry byte `6f 7f 8f ... ef ff` then `ff` repeated, gaps growing from 1 s to 17 s, then stopped
  transmitting altogether. Nothing more was heard in the next 42 minutes.
- **Acks were armed only after the tag had stopped (23:37), so no ack was ever sent (Acks Sent = 0): the ack itself is
  still untested.** A tag that has lost its manager waits to be called (Wireless Tag/docs/CLOUD_PROTOCOL.md, "Hub
  power-cycle and recovery": the cloud's `42 <interval>` poll every 2 min brings it back, first answer type `38`).
- **Next attempt:** arm the ack while the tag is still reporting (Tag Manager on), then unplug the Tag Manager; or send
  the `42` call from the gateway (`[len] 42 <slot> <args>` + CRC-32, repeated about every 52 ms until the tag answers).
- **Auto correction fix:** the search no longer starts after 15 quiet minutes (it took the gateway off-frequency on this
  one-tag network). It now runs only when the correction is still 0 (60 s) or after six hours of silence, and the
  WirelessTag bit polarity is never flipped (known normal on the CC1101).

### Ack test, second attempt — 2026-12-05 morning (Garage Tag Manager plugged back in by the user)

- **Recovery seen on air (confirmed):** 08:57:24 the Tag Manager sent `04 42 0a 03 0a` (cloud `42`, slot 10, interval
  `03 0a` = 30 s) about every 52 ms for 2 s (32 copies); the Office tag answered at once and began sending its stored
  log (`3a` records, 9 samples, slot byte still second from the end) plus live readings. The train repeats every 2 min
  (09:03:30, 09:05:30) while the cloud's recovery loop runs. The Tag Manager did not call the tag until about 20 min
  after it was back on the network.
- **First acks transmitted 09:01:50** (slot 10, 7 acks in 4 min, Tag Manager also answering). Inconclusive with both
  answering: the tag kept resending the same `3a` chunk with its retry byte climbing (`7f 8f 9f af`), as it did before
  the gateway's acks were armed (`6f 7f`).
- Acks left armed for slot 10 from 09:05:40, waiting for the user to unplug the Tag Manager.

- **Result, Tag Manager unplugged about 09:08 (acks armed, one sent for every frame heard): the tag did NOT accept
  the gateway's ack.** It kept resending the same live reading (`d4 63 04 66`, from 09:10:55) and the same `3a` chunk,
  retry byte climbing `6f ... ef ff` and staying at `ff`, in bursts every 100 s (09:16, 09:18, 09:21), with no new
  sample in 11 minutes. Unlike the night test it was still transmitting 14 min after the unplug (it was in recovery
  mode). Acks turned off 09:23, gateway back on Caseta. Work on the transmit side stopped here.

## Gateway manager and spectrum scans

- Each gateway card shows the system and operating frequency reported by its ESPHome settings. Select
  **Configure** or **Reconfigure** to edit the radio settings. The WirelessTag network and slot controls
  appear while the gateway is set to WirelessTag. Last reception is shown separately for each radio on
  the current system. Browsing a different network's slots leaves the radio tuned where it was.
- WirelessTag setup offers **Be the gateway**, **Listen to another gateway**, and **Migrate tags**. The
  manager lists known slots for the selected network, with an option to show all 254 addresses. Migration
  starts with ACKs disarmed and counts reports received by this gateway at the migration frequency. Once
  the old Tag Manager is off, confirm that on the card and select a slot for ACKs. The current firmware
  acknowledges one slot at a time. The tag keeps its existing network and slot in this workflow.
- **Scan and history** runs a receive-only sweep on the selected gateway. The current CC1101 scans at
  50 kHz steps with a 58 kHz receive filter and reports eight samples per channel. Busy means RSSI at or
  above −85 dBm, including from desired traffic. RadioHA stores the latest reading and cumulative sample
  count, mean, peak and busy percentage per gateway, radio and frequency. Scanning briefly pauses packet
  reception on the radio and requires ACKs disarmed. Firmware restores the original receiver settings.
  The gateway completed a 430–438 MHz bench sweep of 161 channels and 1,288 samples in roughly six
  seconds, then returned to Caseta at 433.6028 MHz.
- **Add device** asks for the technology, lists compatible RadioHA gateways and watches for reports from
  the selected listener. Pair WirelessTag through the existing Tag Manager and Caseta through the Lutron
  app. In a device's actions, **Check activity** watches for a new report. **Wake tag** sends a recovery
  poll through a compatible RadioHA gateway already serving the network. **Unpair tag** guides the user
  to Unassociate the selected WirelessTag in the manufacturer app. Direct RadioHA pairing, unassociation
  and tag reassignment require a separate validated radio or vendor integration path.

## Candidate protocols and frequency map — 2026-12-05

The CC1101 **tunes** three windows — 300–348, 387–464, 779–928 MHz — and **demodulates OOK/ASK and
2-/4-FSK/GFSK/MSK only**. "In band" means the carrier lands in one of those windows; it does **not** mean the
CC1101 can decode the modulation. Sorted below by how much work each one is as a receive-only RadioHA profile.
rtl_433 support is the shorthand for "an SDR already decodes it," which usually means the CC1101 can too with
the right registers.

### Tier 1 — easy: OOK/FSK with documented framing (write a profile, not a reverse-engineering job)
| System | Freq (MHz) | Modulation | Notes |
|---|---|---|---|
| 433 sensor zoo — Acurite, Oregon, LaCrosse, Fine Offset/Ecowitt/Ambient, Bresser | 433.92 | OOK (PWM/PPM) | ~200+ devices in rtl_433: temp/humidity, rain, wind, **leak**, soil |
| Honeywell/Resideo/2GIG 5800 security | 345.0 | 2-FSK | door/window, PIR, glass-break, smoke — **you have Resideo** |
| GE/Interlogix/NetworX/Caddx security | 319.5 | OOK | door/window, PIR |
| DSC security | 433.92 | 2-FSK | door/window, PIR |
| PT2262 / EV1527 remotes | 315 / 433.92 | OOK | power sockets, doorbells, fans, generic kits — trivial |
| Wireless M-Bus utility meters | 868.95 | 2-FSK | water/gas/electric/heat AMR (EU-centric) |
| Itron ERT / Neptune R900 utility meters | 912–920 | OOK/FSK | US electric/gas/water AMR (rtlamr) — a sleeper win |
| HomeMatic/BidCos, FS20/FHT | 868.3 | 2-FSK | CC1101-native (culfw lineage); EU home automation |
| TPMS (tire pressure) | 315 (US) / 433 (EU) | FSK | receive-only telemetry |
| Car RKE / garage remotes | 315 / 390 / 433 | OOK/FSK | rolling code ⇒ receive-only (can't replay) |

### Tier 2 — moderate: in band and decodable, but needs reverse engineering or fussy framing
| System | Freq (MHz) | Modulation | Notes |
|---|---|---|---|
| Lutron Caseta / Clear Connect | ~434 | GFSK | **done** — this project |
| WirelessTag | 431 / 433 / 437 | 2-FSK | **done** — this project |
| Somfy RTS shades | 433.42 | OOK | rolling code; receive mirrors state, control is transmit |
| EnOcean switches/sensors | 868.3 (EU) / 902 (US) | ASK/FSK | energy-harvesting; awkward PHY |

### Tier 3 — hard: needs a different radio chip or heavy DSP (not the CC1101)
| System | Freq (MHz) | Modulation | Why |
|---|---|---|---|
| LoRa / LoRaWAN / Meshtastic | 902–928 | CSS (chirp) | needs SX127x/SX126x; carrier visible, chirp not demodulable |
| Z-Wave | 908.42 (US) / 868.42 (EU) | GFSK | proprietary, largely encrypted stack |
| Davis Vantage | 902–928 | FHSS | frequency-hopping (SDR: rtldavis; not CC1101) |
| Hörmann BiSecur garage | 868.3 | FSK | encrypted rolling code |

### Not on the CC1101 — carrier in band, modulation unreachable
- **WeatherFlow Tempest** (detail below) — 902–912, **OQPSK + DSSS** (802.15.4-class PHY). CC1101 can't; rtl_433 won't.
- FM voice — FRS/GMRS (462/467), PMR446, ham FM, NOAA weather radio: the CC1101 has no audio path.
- Any DSSS / FHSS spread-spectrum data radio.

### Out of band — not seen at all
2.4 GHz (Zigbee, BLE, Wi-Fi, Thread, many newer TPMS); ADS-B (1090); AIS (162); GPS; cellular above 928 MHz.

### WeatherFlow Tempest — asked 2026-12-05: can RadioHA decode it?
**No on the CC1101, and the SDR is the wrong tool for it anyway.**
- **RF link (US):** 902–912 MHz, five channels (902/906/908/910/912), **OQPSK at 100 kbps with DSSS** — effectively
  the IEEE 802.15.4 915 MHz O-QPSK PHY. (EU variant ~863 MHz, 2-GFSK.) The carrier sits in the CC1101's 900 MHz
  window, but O-QPSK and direct-sequence spreading are outside everything the CC1101 can demodulate. Source: FCC
  ID 2AEQB-WXFLW001; WeatherFlow channel plan quoted on the rtl_433 list.
- **SDR:** technically possible with a DSSS despreader + OQPSK demod in GNU Radio, but rtl_433 does **not** support it
  and the maintainer (B. Larsson) called support "unlikely" because the current code can't handle the modulation.
  Not a weekend decoder.
- **The actual local path:** the **Tempest hub already broadcasts every observation as plaintext JSON over UDP on
  port 50222** on the LAN — no cloud, no SDR. Home Assistant's native WeatherFlow integration reads exactly that.
  Unlike the WirelessTag Tag Manager (cloud-only, which is why the gateway/SDR earns its keep), the Tempest hub hands
  you a clean local feed for free. Decoding the RF would be reinventing a feed you already have.
- **Verdict:** not a RadioHA candidate. For "Tempest in HA without the cloud," point HA at the hub's UDP:50222.
