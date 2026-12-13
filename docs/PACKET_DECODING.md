# RadioHA — Packet Decoding Reference (listen-only)

**Purpose: receive and decode only.** Every protocol below is documented so the gateway can *hear* and
parse it. Nothing here is for transmitting, sending commands, replaying, or spoofing a device — that is out of
scope by design. Rolling-code systems (Somfy, car fobs, garage remotes) are listed only so their telemetry /
state can be mirrored; they cannot be meaningfully replayed from a capture and we don't try.

This companions the "Candidate protocols and frequency map" section of
[GATEWAY_DESIGN.md](GATEWAY_DESIGN.md) and uses the same tiering. The frequency map says *whether* a system is
reachable; this doc says *how the bits are laid out*.

## CC1101 reality check
The gateway radio (CC1101) **tunes** 300–348 / 387–464 / 779–928 MHz and **demodulates OOK/ASK and
2-/4-FSK/GFSK/MSK only**. Two firmware reception styles cover everything below:
- **OOK PWM/PPM** (most 315/433 sensors): run the CC1101 in async/unframed OOK mode and time the pulses in
  firmware (short vs long = 1/0), then decode. No hardware sync word.
- **FSK packet** (Honeywell 345, Bresser 868, wM-Bus mode C, HomeMatic, TPMS): use the CC1101's native packet
  engine with a sync word, bit rate and deviation set per protocol — the same way Caseta and WirelessTag already
  work on our board.

## Confidence legend
- **confirmed (SDR):** there is a working rtl_433 / rtlamr decoder; the format is well established. Not yet run on *our* CC1101.
- **likely:** documented in one good source, not cross-checked.
- **guess:** inferred, flagged for verification.

Everything in this file is **research, not verified on our hardware** unless it points to one of our own captures.
The only two protocols confirmed on our board are cross-referenced, not repeated here:
- **Lutron Caseta / Clear Connect** — [GATEWAY_DESIGN.md](GATEWAY_DESIGN.md), `docs/LUTRON_CASETA.md`.
- **WirelessTag** — the separate Wireless Tag project's notes (`RADIO.md`, `FRAME_FORMAT.md`; not in this repository).

---

# Band 300–348 MHz (North American device / security band)

| System | Freq | Mod | Encoding | CC1101 style | Confidence |
|---|---|---|---|---|---|
| Interlogix/GE/UTC security | 319.5 | OOK | PPM, 64-bit | async OOK + pulse timing | confirmed (SDR) |
| Honeywell/Ademco 5800 security | 345.0 | FSK | Manchester, 64-bit | FSK packet, sync 0xFFFE | confirmed (SDR) |
| PT2262 / EV1527 remotes | 315 | OOK | PWM | async OOK + pulse timing | confirmed (SDR) |
| TPMS (US) | 315 | FSK | Manchester/diff-Manchester | FSK packet | confirmed (SDR) |
| Car RKE / garage remotes | 315 / 390 | OOK/FSK | varies, rolling code | receive-only | likely |

## Interlogix / GE / UTC / NetworX / Caddx — 319.5 MHz
- **Modulation:** OOK, pulse-position. ~976 µs front-porch wake pulse, 12 sync zero-pulses, then a start 1 bit.
- **Frame (64 bits)** per US patent 5761206: 20-bit sensor ID, 4-bit device type (door/window/PIR/smoke/…),
  3-bit trigger count (anti-replay rolling counter), low-battery bit, F1–F5 latch + debounced input bits
  (F3 = cover tamper on contacts), even/odd parity bits, a mod-8 count of the ones in bits 15–54, stop bit.
- **Integrity:** two parity bits + the mod-8 ones-count. No CRC.
- Tested in rtl_433 with ELK-319DWM and Alula RE101. **confirmed (SDR).**
- Source: [rtl_433 interlogix.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/interlogix.c), patent US5761206.

## Honeywell / Ademco / 2GIG / Resideo 5800 series — 345.0 MHz
- **Modulation:** FSK, Manchester-encoded, demodulated as raw PCM at ~136 µs half-bit (≈3.7 kbps bit rate).
- **Preamble/sync:** decoded `0xFFFE` (raw Manchester `0x555556`, 24 bits) — use as the CC1101 sync anchor.
- **Frame (64 bits):** `PP PP C IIIII EE SS SS` — 16-bit preamble/sync (`ff fe`), 4-bit channel, 20-bit device
  serial, 8-bit event (`0x80` = open/close loop, `0x04` = heartbeat), 16-bit CRC. A 96-bit variant exists (DW11).
- Confirmed against real captures; covers 5811 door/window, 2GIG DW10, 2GIG-GB1-345 glass-break (channel 0x9),
  Resolution RE208 repeater. **confirmed (SDR).** Relevant to you — Resideo gear.
- Source: [rtl_433 honeywell.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/honeywell.c);
  protocol whitepaper "DEF CON 22: Home Insecurity," Logan Lamb.

## PT2262 / EV1527 generic OOK remotes — 315 (US) / 433.92 (EU/Asia)
- **EV1527:** learning-code OOK, PWM. 20-bit chip ID (factory-unique) + 4-bit data (button), preceded by a long
  preamble gap and one sync bit; 24 payload bits total (+1 sync, so look for 25). Fixed per remote, no rolling code.
- **PT2262:** older, tri-state address pins (fixed code); shorter range in practice.
- rtl_433 decodes these as `[30] Generic Remote SC226x / EV1527`. Exact short/long pulse widths vary per remote —
  measure from a capture. **confirmed (SDR)** for the family; per-device timing **likely**.
- Source: [done.land EV1527 writeup](https://done.land/components/data/datatransmission/wireless/shortrangedevice/am/ask/ev1527/),
  [rtl_433 list thread](https://groups.google.com/g/rtl_433/c/g6ovnpU5CiM).

## TPMS (US) — 315 MHz (see also 433 MHz in the next band)
See the TPMS entry under 433 MHz — same decoders, US units sit at 315 MHz. **confirmed (SDR).**

---

# Band 387–464 MHz (the dense ISM band — most value here)

| System | Freq | Mod | Encoding | CC1101 style | Confidence |
|---|---|---|---|---|---|
| Acurite weather family | 433.92 | OOK | PWM/ASK | async OOK + pulse timing | confirmed (SDR) |
| Fine Offset / Ecowitt / Ambient (433) | 433.92 | OOK | PWM / Manchester | async OOK + pulse timing | confirmed (SDR) |
| LaCrosse TX141 family | 433.92 | OOK | PWM | async OOK + pulse timing | confirmed (SDR) |
| Oregon Scientific | 433.92 | OOK | Manchester (v2.1/v3) | async OOK + pulse timing | confirmed (SDR) |
| DSC security contacts | 433.92 | OOK | pulse, 48-bit | async OOK + pulse timing | confirmed (SDR) |
| Somfy RTS shades | 433.42 | OOK | Manchester, 56-bit | async OOK (state mirror only) | confirmed (SDR) |
| TPMS (EU) | 433.92 | FSK | Manchester | FSK packet | confirmed (SDR) |

## Acurite weather family — 433.92 MHz
- **Modulation:** OOK, PWM (ASK). Frame length depends on model: 592TXR tower (temp/humidity) = 56 bits / 7 bytes;
  5-in-1 / 3-in-1 = 64 bits / 8 bytes; Atlas 7-in-1 = 80 bits; 515 fridge = 50 bits; 6045M lightning = 72 bits;
  1190/1192 leak detector = 7 bytes (msgtype `0x01`).
- Message type is carried in a nibble (e.g. tower sensor = `0x04`). Per-model field maps are in the decoder.
- **confirmed (SDR).** Source: [rtl_433 acurite.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/acurite.c).

## Fine Offset / Ecowitt / Ambient WH-family — 433.92 MHz (some models 868/915)
- **WH2 temp/humidity:** OOK PWM, two identical 48-bit packets ~48 s apart. Layout (6 bytes / 12 nibbles):
  `[FF pre][4 type][id id][temp 12-bit signed-mag ×10 °C][humi 8-bit %][crc][crc]`. WH2A adds a sum byte.
- Collides with several rebrands (Agimex Rosenborg, ClimeMET CM9088, TFA 30.3157). **confirmed (SDR).**
- Note: the **915 MHz WH\* family uses different modulation/encoding** — separate decoder, SDR-only at 915.
- Source: [rtl_433 fineoffset.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/fineoffset.c),
  [lucsmall.com WH2 teardown](http://lucsmall.com/2012/04/29/weather-station-hacking-part-2/).

## LaCrosse TX141TH-Bv2 family — 433.92 MHz
- **Modulation:** OOK PWM, 625 µs data-bit period. Preamble = 4 long start pulses (~1666 µs each, 833 µs
  high / 833 µs low). Then 40 data bits: logical 1 = 417 µs high + 208 µs low; logical 0 = 208 µs high + 417 µs low.
- 12 identical packets per burst, bursts ~every 50 s, with two 833 µs post-amble pulses.
- Covers many TFA rebrands (30.3221/30.3222/30.3243/30.3249/30.3251). **confirmed (SDR).**
- Source: [rtl_433 lacrosse_tx141x.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/lacrosse_tx141x.c).

## Oregon Scientific — 433.92 MHz (and 315)
- **Modulation:** OOK, Manchester (protocol v2.1) or v3. Sensor model is identified by a 16-bit ID word
  (e.g. THGR122N = `0x1d20`, THN132N = `0xec40`, PCR800 rain = `0x2914`, WGR800 wind = `0x1984`). Temp is BCD-packed
  nibbles. Channel 1/2/4. **confirmed (SDR).**
- Source: [rtl_433 oregon_scientific.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/oregon_scientific.c),
  [Oregon RF protocol PDF](http://wmrx00.sourceforge.net/Arduino/OregonScientific-RF-Protocols.pdf).

## Ambient Weather F007TH / F012TH — 433.92 MHz (also 868)
- **Modulation:** OOK, Manchester. 6-byte frame: `xxxxMMMM IIIIIIII BCCCTTTT TTTTTTTT HHHHHHHH MMMMMMMM` —
  4-bit model (`0x05`), 8-bit volatile ID, battery-low bit, 3-bit channel (1–8), 12-bit temp (°F ×10 + 400),
  8-bit humidity, 8-bit LFSR Digest-8 check (gen `0x98`, key `0x3e`, init `0x64`).
- **confirmed (SDR).** The 915 MHz WH\* family is different (SDR-only).
- Source: [rtl_433 ambient_weather.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/ambient_weather.c).

## DSC security contacts — 433.92 MHz
- **Modulation:** OOK. Packet ~26.5 ms, starts with 2.5 ms constant carrier (5.6 ms for smoke/CO/fire). Bit = 500 µs
  (two 250 µs halves): 0 = 500 µs silence; 1 = 250 µs silence + 250 µs keying. 4 leading sync 1-bits; a sync 1-bit
  sits between every 8 data bits.
- **Frame (48 bits incl. sync):** 8-bit status (open/closed/tamper/repeat), 4-bit type, 20-bit ESN (printed as
  6 hex digits on the device), 8-bit CRC (**reflected, poly `0xF5`, init `0x3D`**).
- **confirmed (SDR).** Source: [rtl_433 dsc.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/dsc.c),
  FCC ID F5300NB912 report.

## Somfy RTS — 433.42 MHz (note: 433.**42**, not 433.92)
- **Modulation:** OOK, Manchester (rising edge = 1, falling = 0), ~604 µs symbol. Hardware + software sync preamble
  (different for first frame vs retransmissions).
- **Frame:** 56 bits = 7 **scrambled** bytes (each byte XORed with the previous scrambled byte). After descrambling:
  byte 0 = seed/key, byte 1 = 4-bit control command + 4-bit checksum (XOR of all nibbles), bytes 2–3 = 16-bit
  rolling-code counter, bytes 4–6 = 24-bit remote address. Some devices use 80 bits.
- **Rolling code → receive mirrors shade state only; replay is not meaningful and not attempted here.**
- **confirmed (SDR).** Source: [rtl_433 somfy_rts.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/somfy_rts.c),
  [pushstack RTS protocol](https://pushstack.wordpress.com/somfy-rts-protocol/).

## TPMS (tire pressure) — 433.92 (EU) / 315 (US)
- **Modulation:** FSK, (differential) Manchester. Example — Toyota/Pacific PMV-C210: 14-bit sync + 72 Manchester
  bits + 3-bit trailer. 32-bit sensor ID, 1+7-bit status, 8-bit pressure (¼ PSI, offset −7 PSI), 8-bit temp
  (offset −40 °C), 8-bit inverted-pressure check, CRC-8 (poly `0x07`, init `0x80`). Every brand has its own
  `tpms_*.c` decoder with its own layout. **confirmed (SDR).**
- Source: [rtl_433 tpms_toyota.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/tpms_toyota.c)
  (and the other `tpms_*.c` files).

---

# Band 779–928 MHz (EU 868 + North American 900)

| System | Freq | Mod | Encoding | CC1101 style | Confidence |
|---|---|---|---|---|---|
| Bresser 5-in-1 / 6-in-1 / 7-in-1 | 868.3 | FSK | PCM/NRZ | FSK packet, sync 2D D4 | confirmed (SDR) |
| HomeMatic / BidCos | 868.3 | 2-FSK/GFSK | NRZ, whitened | FSK packet (CC1101-native) | likely |
| FS20 / FHT (ELV) | 868.35 | OOK/ASK | PWM | async OOK | likely |
| Wireless M-Bus (meters) | 868.95 / 868.3 | 2-FSK | NRZ (C) / 3-of-6 (T) | FSK packet | confirmed (SDR) |
| Itron ERT SCM / SCM+ / IDM | 912–915 | OOK | Manchester | async OOK + pulse timing | confirmed (SDR) |
| Neptune R900 water meter | 912–920 | OOK | PPM | async OOK + pulse timing | confirmed (SDR) |
| Ambient / Ecowitt WH\* (US) | 915 | FSK/other | — | SDR-only, different from 433 | likely |

## Bresser 5-in-1 (and 6-in-1 / 7-in-1) — 868.3 MHz
- **Modulation:** FSK-PCM, NRZ. Transmits every 12 s. Preamble `aa aa aa aa aa 2d d4` (use `2d d4` as the CC1101
  sync word). Payload 203 bits. First 13 bytes are the bitwise-inverted copy of the following 13 (built-in
  redundancy); a separate checksum byte = count of set bits in bytes 14–25. Fields: station ID, startup bit,
  wind gust/dir/avg, temp, humidity, rain. **confirmed (SDR).**
- Source: [rtl_433 bresser_5in1.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/bresser_5in1.c).

## HomeMatic / BidCos — 868.3 MHz
- **Modulation:** 2-FSK/GFSK, ~10 kbps — this is a **native CC1101 protocol** (the CUL/culfw stack uses a CC1101).
  Data is whitened; messages carry length, message counter, flags, type, 3-byte sender, 3-byte receiver, payload.
  **likely** on the framing; exact registers/sync should be lifted from the culfw/a-culfw `CUL_HM` source or
  recomputed in TI SmartRF Studio for 868.3 MHz / 10 kbps / 2-FSK.
- Source: [culfw / CUL (busware)](https://web.busware.de/produkte/cul/); a-culfw source `clib/`.

## FS20 / FHT (ELV home automation) — 868.35 MHz
- **Modulation:** OOK/ASK, PWM bit timing (~400/600 µs), repeated frames; simple sum checksum. Older, sparse.
  **likely** — verify against culfw before relying on it.
- Source: culfw/a-culfw `clib/fht.c`, `clib/fs20.c`.

## Wireless M-Bus (utility meters) — 868.95 MHz (mode S at 868.3)
- **Modes:** mode **C** = 2-FSK NRZ at 100 kbps; mode **T** = 3-of-6 line coding at 100 kchip/s (≈66.7 kbps payload);
  mode **S** at 868.3. rtl_433's "Mode C&T" decoder tunes 868.95 MHz. C vs T is told apart by the C-mode sync bit
  pattern, which can never be a valid 3-of-6 T-mode symbol.
- **Frame format A:** L (length), C (control), 2-byte manufacturer ID, device ID, version, device type, header CRC,
  CI field, then data blocks each with their own CRC. Meter payloads may be AES-encrypted per meter (listen-only
  still gets headers / meter ID even when the consumption field is encrypted).
- **confirmed (SDR)** via rtl-wmbus / wmbusmeters; mostly EU meters. Source:
  [rtl-wmbus](https://github.com/weetmuts/rtl-wmbus),
  [TI SWRA522](https://ti.com/lit/swra522),
  [Silicon Labs AN1119](https://www.silabs.com/documents/public/application-notes/an1119-rail-wmbus.pdf).

## Itron ERT — SCM / SCM+ / IDM — 912–915 MHz (North American utility AMR)
- **Modulation:** OOK, Manchester. **SCM (96-bit):** sync + preamble, 2-bit ID MSB, reserved, physical-tamper,
  4-bit ERT type, encoder-tamper, 24-bit consumption, ID LSBs, 16-bit CRC (poly `0x6F63`). **IDM** = 92-byte /
  720-bit interval message (freq ~912.6 MHz); NetIDM is near-identical. ERT type nibble gives commodity
  (electric / gas / water).
- **confirmed (SDR)** via rtlamr and rtl_433. These are **US electric/gas/water smart-meter** reads — often an
  overlooked win. Source: [rtl_433 ert_scm.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/ert_scm.c),
  [ert_idm.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/ert_idm.c),
  [rtlamr wiki](https://github.com/bemasher/rtlamr/wiki/Protocol).

## Neptune R900 water meter — 912–920 MHz
- **Modulation:** OOK, PPM — 1 = 30 µs pulse, 0 = 30 µs gap; a gap > 320 µs ends the transmission.
- **Preamble (zero-based):** `55 55 55 55 A9 66 69 65` (i.e. find `55 55 55 A9 66 69 65`). Payload 104 bits:
  32-bit little-endian ID, 4-bit unknown, 4-bit meter type, NoUse/backflow bits, 24-bit consumption (binary with a
  3-bit wrap, or 6-digit BCD on T-10 meters), leak bits. Two decoder variants (`Neptune-R900` / `Neptune-R900BCD`).
- **confirmed (SDR).** Source: [rtl_433 neptune_r900.c](https://github.com/merbanan/rtl_433/blob/master/src/devices/neptune_r900.c),
  [rtlamr wiki](https://github.com/bemasher/rtlamr/wiki/Protocol#r900-consumption-message).

---

# Tier 3 — in band but NOT on the CC1101 (why not, one line each)
- **LoRa / LoRaWAN / Meshtastic** (902–928): chirp spread spectrum — needs an SX127x/SX126x, not a CC1101.
- **Z-Wave** (908.42 US / 868.42 EU): GFSK carrier is reachable, but the stack is proprietary and largely encrypted.
- **Davis Vantage** (902–928): frequency-hopping; an SDR tool (`rtldavis`) exists, but the CC1101 can't follow the hops.
- **WeatherFlow Tempest** (902–912): OQPSK + DSSS (802.15.4-class) — undecodable here; use the hub's local UDP:50222
  instead (see GATEWAY_DESIGN.md).

# Checksums seen across these protocols (for the firmware/decoder layer)
- CRC-16 poly `0x6F63` (ERT SCM); CRC-8 poly `0x07` init `0x80` (TPMS Toyota); reflected CRC-8 poly `0xF5` init
  `0x3D` (DSC); LFSR Digest-8 gen `0x98`/key `0x3e`/init `0x64` (Ambient); XOR-nibble checksum (Somfy); set-bit
  counts and inverted-copy redundancy (Bresser); parity + mod-8 ones-count (Interlogix); plain byte sums
  (Fine Offset WH2A, FS20). wM-Bus and HomeMatic carry per-block CRCs the CC1101 can't auto-check — do it in firmware.

# Sources (primary)
- rtl_433 device decoders: <https://github.com/merbanan/rtl_433/tree/master/src/devices>
- rtlamr (ERT/Neptune): <https://github.com/bemasher/rtlamr>
- rtl-wmbus (wireless M-Bus): <https://github.com/weetmuts/rtl-wmbus>
- culfw / a-culfw (HomeMatic, FS20, CC1101 registers): <https://web.busware.de/produkte/cul/>
- Somfy RTS protocol: <https://pushstack.wordpress.com/somfy-rts-protocol/>
- Oregon Scientific RF protocols: <http://wmrx00.sourceforge.net/Arduino/OregonScientific-RF-Protocols.pdf>
