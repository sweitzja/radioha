# Lutron Caseta (Clear Connect Type A) — what the SDR heard, 2026-11-30

Side investigation while the SDR was set up for WirelessTag. **Receive-only; nothing was transmitted.**
Labels: **confirmed** = seen in this house's captures; **likely** = fits the data, not proven; **guess** = one reading of thin data;
**research** = from the two research write-ups the user supplied (public reverse-engineering, not checked at source).

The tool and captures stay in the Wireless Tag project, where the SDR is set up (`Claude Code\Wireless Tag`, beside this folder):
- Tool: `tools/lutronlisten.py` (rtl_tcp client, 1 MS/s, gain 20 dB, self-test with `--selftest`).
- Captures, in `captures/sdr_lutron/`: `lutron_20261130.jsonl` (18:53–19:02, 704 packets, CRC labels wrong in this file — the
  raw bytes are right and include the 2 CRC bytes), `lutron_20261130_b.jsonl` (19:03–20:01, 1,224 packets, CRC stripped
  from `hex`), `lutron_20261130_overnight.jsonl` (started 20:06, 11 hours), `iq/` (first 40 raw bursts, cu8 at 1 MS/s).
- Band survey that located it: Wireless Tag `docs/RADIO.md`, "Band survey 429.4–438.6 MHz".

## Radio and framing — confirmed
| Item | Value |
|---|---|
| Frequency | 433.60 MHz (research: 433.602844 MHz, Lutron channel 0x1A) |
| Modulation | 2-FSK / GFSK, 62.5 kbps, deviation measured ±38–39 kHz (research: ±41.26 kHz; my estimate reads low) |
| Byte coding | serial style: start bit 0, 8 data bits LSB first, stop bit 1 (10 bits per byte) |
| Start of packet | `1010…` preamble, then bytes `FF FA DE` |
| Checksum | CRC-16, polynomial 0xCA0F, initial 0, **non-augmented** (message bits shifted in, no 16 zero bits appended), high byte first, computed from the type byte (not over `FA DE`). Vectors: `123456789` → `1E7C`; `0B 02 7F` → `242A`. |
| Packet length | 5 bytes if `type & 0xC0 == 0`; 53 if `type & 0xE0 == 0xA0` (pairing; none seen); otherwise 24 (research rule; holds for every valid packet here) |
| Encryption / rolling code | **none.** Identical button presses give byte-identical packets; no unpredictable field anywhere. |
| Burst | about 5 ms for a 24-byte packet |

## Timing and relaying — confirmed / likely
- Byte 1 counts **12.5 ms slots**. A Pico sends a copy every 6 slots (75 ms), 12 copies per release train; a quick tap cuts the
  press train short. Dimmer reports repeat every 5 slots.
- On the air each copy is followed in the next one or two slots by copies **from other transmitters** (different signal strengths,
  counter +1 and +2). A Pico only transmits, so these are the repeater and the bridge relaying. (likely)
- An unpaired Pico (`040a5765`) is **not** relayed — relaying appears only for enrolled devices. (likely)
- Later copies in a train have bit 0x80 set in the counter (`18 99 9a`, `85 86 87`). Meaning unknown.

## Addresses — three kinds (confirmed layout, research interpretation)
| Kind | Example | Where |
|---|---|---|
| Factory ID, 4 bytes | Pico `02dd75de`; dimmer target `0230f595` | bytes 2–5 of Pico and sensor packets; bytes 9–12 of directed bridge commands |
| Network header | `<flags> 7F A9 <addr>` | bytes 2–5 of bridge and enrolled-device packets. `7F A9` = this bridge's network. `addr 00` = bridge itself. |
| Flags byte | `80 → 89 → 8b`, `a9 → ab`, `69 → 6b` | first byte of the network header. A device's first transmission is `80`, the weak relayed copy `89`, later copies `8b`. Guess: a record of who has heard the packet. |

Addresses seen under `7F A9`: `00` bridge; `09`, `0a`, `0b`, `29` devices that report a level; `ae`, `b4`, `b6`, `b8`, `be`, `c2`
`c9` used by the bridge for room broadcasts (one per occupancy room or Pico — confirmed against HA, see device tables).

## Packet layouts (offsets from the type byte)
**Pico button (types 88/8A press, 89/8B release) — confirmed on three remotes**
`<type> <slot> <id×4> 21 <fmt> 03 00 <button> <00 press|01 release> …`
- Buttons: `02` on / open, `03` favourite, `04` off / close, `05` raise, `06` lower.
- `fmt 04`: short press packet, rest is `CC` padding. `fmt 0E`: release, bytes 12–15 repeat the ID, then `00 40 00 <20 on|21 fav|22 off> 00 00`.
- Raise/lower: press is `fmt 0C` with `<id> 00 42 00 <02 lower|03 raise>`; release is `fmt 0E` with `<id> 00 42 02 <00|01> 00 <25|2d|34>`.
  Last byte unexplained (hold time? guess).
- The type's low two bits step `88 → 89 → 8a → 8b` per press/release event.

**Bridge set-level (types 81–83) — confirmed**
`<type> <slot> <flags> 7F A9 00 21 0E 00 <target id×4> FE 40 02 <level hi> <level lo> 00 <fade> 00 00`
- Level is 16-bit, linear, `FE FF` = 100 % (`40 65` = 25.3 %). Fade byte `01` on app commands (research: quarter seconds).
- The app sends one command per slider position.

**Short reply (type 0B, 5 bytes) — confirmed**
`0B <counter 01,03,05…> <level>` + CRC, first one about 10 ms after the command, then every 25 ms.
The third byte is the commanded level rounded to 8 bits (`3d d2` → `3e`). The research text called this byte uninterpreted.
Types `05`, `06`, `07` are the same reply from devices answering a broadcast; the third byte is that device's level or shade tilt (value / 255) — confirmed against HA.

**Dimmer / switch state report (types 81–83) — confirmed**
`<type> <slot> <flags> 7F A9 <addr> 00 04 00 1B 01 <level>` then `CC` padding. Level `00` off, `FE` 100 %, `89` ≈ 54 %.
Sent after a wall press (no bridge command precedes it) and after a bridge command. One report after the level settles.

**Bridge broadcast (types 80–83)**
`<type> <slot> <flags> 7F A9 <group addr> 21 0B 00 00 00 00 <xx> EF 40 00 <20|21|22> 00 00`
- Follows a Pico press (echoing the Pico's `40 00 2x`) or a motion sensor event, within the same second.
- `<xx>` differs by one between a sensor's two states (`f7`/`f8`, `e8`/`e9`, `66`/`67`).

**Motion sensor (types 88–8B, eight IDs seen)**
`<type> <slot> <id×4> 21 0E 04 00 02 <06 event|26 check-in> <03|00> <id×4> 00 47 <state> FF 00`
- Event: `06 03 … 00` = occupied, `06 00 … 01` = vacant. Check-in every 2–3 minutes: `26 03 … 06` (occupied) or `26 00 … 07` (vacant). Confirmed against HA.

## Devices identified (names from Home Assistant, 2026-11-30)
**Rule (confirmed on 4 remotes, 4 dimmers, 2 switches):** the serial number Home Assistant shows for a Caseta device is the
4-byte radio ID written in decimal (`02dd75de` = 48068062). Any HA device can be turned into its radio ID without listening.

| Radio ID | Network addr | HA device | How known |
|---|---|---|---|
| `02dd75de` | broadcasts relayed on `c2` | Office Shades Pico | serial + user |
| `028fe858` | | Basement Stairs Pico 1 | serial |
| `028fe857` | | Basement Stairs "All Basement" Pico (fires with Pico 1 in one press; release packets only) | serial |
| `02969b1c` | | Boys Upstairs Bathroom Pico | serial |
| `040a5765` | | Pico **not in HA** — not on this bridge | absent from HA; never relayed |
| `0230f595` | `0a` | Office Accent Lights (the user's "office cans") | serial + timing |
| `0232c677` (from serial) | `0b` | Office Main Lights | timing; ID computed from serial 36882039 |
| `0232c672` | | Powder Room Main Lights (**not** office mains, as first assumed) | serial + timing |
| `0232c675` | | Downstairs Hallway Middle Entry | serial |
| `021debd8` | | Powder Room Exhaust Fan Bath (switch) | serial |
| `022512ef` | | Master Bathroom Exhaust Fan Shower (switch) | serial + timing |
| | `09` | Dining Room Cans | timing (1 event) |
| | `29` | Upstairs Hallway Step Lights | timing (5 events) |
| | `19` | Girls Upstairs Bathroom Main Lights | timing (4 events; `4d` = HA brightness 79, 31 %) |
| | `1b` | Girls Upstairs Bathroom Shower Lights | timing (1 event) |

Motion sensors (HA exposes only the room's occupancy group, not the sensor serial; matched by timing):
| Sensor ID | Room | Bridge addr first seen (not stable, see honeycomb test) | Preset pair (occupied / vacant) | Matches |
|---|---|---|---|---|
| `00ceb2a2` | Downstairs Hallway | `b4` | `00f7` / `00f8` | 24 |
| `00ceb29d` | Basement Sitting Area | `b6` | `0066` / `0067` | 6 |
| `00ceb47e` | Master Bathroom | `b8` | `0116` / `0117` | 5 |
| `00ceb360` | Craft Room | `be` | `00e8` / `00e9` | 2 |
| `00cf5aae` | Master Closet | `c9` | `0136` / `0137` | 2 |
| `00cdd557` | Office | `ae` | `0086` / `0087` | 2 |
| `00cdd57d` | Kitchen | | | 2 (overnight) |
| `00ceb297` | Guest Bedroom | none sent after hours | | 1 (user trigger 22:58:53; HA occupancy on 22:58:54.7) |

Repeater: at least one (user); weak relayed copies at level 20–35 (likely).

## Compared with Home Assistant's Lutron integration (18:53–22:51, 4,029 packets vs 171 HA changes)
- **Coverage — confirmed.** 165 of 171 HA changes have a radio packet in the 3 s before them. The other six: five happened before the
  capture started, one was a trailing brightness update. The radio missed nothing HA reported.
- **Sensor polarity — confirmed.** `06 03 … 47 00` = occupied, `06 00 … 47 01` = vacant. Check-ins carry the current state:
  `26 03 … 06` while occupied, `26 00 … 07` while vacant (a sensor's check-in flips after its vacancy event).
- **Occupancy broadcast — confirmed.** The bridge answers a sensor event with `… 7F A9 <room addr> 21 0B 00 00 00 <preset hi> <preset lo> EF 40 00 20`.
  Vacant preset = occupied preset + 1. Preset numbers rise in the same order as HA's occupancy-group numbers
  (group 1 → `0066`, 7 → `0086`, 19 → `00e8`, 21 → `00f7`, 22 → `0116`, 23 → `0136`), so they are bridge-assigned IDs (likely).
  The 22:00:00 scheduled lights-off went out the same way on addr `00` with preset `00c3` — scenes and schedules use this packet too.
- **Short replies carry the device's level — confirmed.** Shade replies `7f`, `00`, `34`, `bf` match HA tilt 50, 0, 20, 75 (value / 255).
  Hallway light reply `80` matches its 50 % occupancy level (bridge command `7f 80`). Types `05`/`06`/`07` are the same kind of
  reply from different devices in a group (type = reply slot? guess).
- **After-hours occupancy — confirmed once.** Guest sensor fired at 22:58:53 (34 packets); HA marked the room occupied, but the bridge sent
  **no** room broadcast and the lights stayed off. The schedule is enforced in the bridge: no preset goes on the air.
- **Button names.** Radio button `03` (favourite) is HA's `stop`; `02` on, `04` off, `05` raise, `06` lower match.
  HA's press_start / press_end follow the radio press / release packets.
- **18:57 puzzle solved.** Office mains went off and on at the wall (addr `0b` reports). The bridge "set 100 %" in between was
  addressed to Powder Room Main Lights — a different room, unrelated.
- **What the radio shows that HA does not:** individual sensor IDs and their check-ins every 2–3 minutes; the unpaired Pico
  `040a5765`; relayed copies; the bridge's per-slider-step commands; group replies from each device.
- **What HA knows that the radio alone does not:** names and rooms; which bridge a device belongs to.
- **Timing.** HA's timestamp was a median 1.22 s after the first radio packet in the evening and 1.41 s overnight. Almost all of that is
  clock error: on 2026-12-01 21:38 this PC's clock was 2.64 s behind internet time and the HA host 2.4–2.8 s ahead of the PC (so HA is
  about right, and the PC drifts roughly 0.05 s per hour). Projecting the drift back gives a PC error of about 1.2–1.7 s during the
  capture, leaving a real bridge → HA delay of **a few tenths of a second at most** (likely). All capture timestamps are PC time and
  therefore 1–2 s early in absolute terms. On the air, the bridge reacts about 0.15 s after a sensor or Pico packet (confirmed).
- HA lists a second bridge (`L-BDG2-WH`, serial 110279889) with no devices, matching the user's note.

## Honeycomb shade from a Pico, 23:03–23:04 (user test)
- Playroom Pico `0a342790` (HA serial 171190160 — rule holds). Open at 23:03:43.6 (button `02`, relayed `… 40 00 20`), close at
  23:04:16.8 (button `04`, `… 40 00 22`). HA logged `on` 23:03:45.2 and `off` 23:04:17.6. **Byte-for-byte the same format as the
  tilt-blind Pico** — the shade type changes nothing in the remote's packet. (confirmed)
- **No reply from the shade was heard** (no `07`-style short packet near either press), unlike the office blinds. Out of the SDR's range
  or this shade does not reply — not known.
- **The "room address" is not fixed.** The bridge relayed the open on addr `ac` and the close on addr `00`; in the same minute the
  basement preset `0066` went out on addr `00`, where earlier it used `b6`. So byte 5 of a bridge broadcast is not a stable
  per-room address. The preset number and the Pico ID are the stable parts. Meaning of that byte: unknown.
- Addr `3d` reported `fe` (100 %) at 23:03:34 — later matched to the Master Closet light (its sensor fired at 23:03:30).

## Overnight capture, 20:06–07:06 (11 h, 7,607 valid packets, 21 bad CRC, 32 non-Lutron bursts)
- **No idle polling — confirmed.** Every packet is one of the known kinds: sensor event / check-in, Pico press, bridge broadcast,
  bridge set-level, dimmer report, short reply. No 53-byte packets, no new type bytes, no status pages. The bridge is silent
  unless something happens; quiet hours carried about 335–570 packets, nearly all sensor check-ins.
- **Home Assistant match — confirmed.** All 167 HA changes in the window have a radio packet in the 3 s before.
- **Sensor check-in cadence.** About every 2.5 minutes while the room is occupied (kitchen median 156 s, master bath 161 s) and about
  every 15–16 minutes while vacant (medians 914–967 s). Hallway sensor `00ceb2a2` check-ins were heard only about every 32 minutes (weak, likely missed copies).
- **Kitchen sensor confirmed:** `00cdd57d` vacant and occupied events both matched `binary_sensor.kitchen_occupancy`. All 8 sensors are now named.
- **More network addresses by timing:** `39` Master Bathroom Main Lights (6 events), `3d` Master Closet light (3), `05` Master Can (1),
  `1c` Living Room Cove (1), `2b` Craft Room Cans (1). `0d`, `15`, `2a` reported off together at 23:04:48 — the three basement
  lights (Stairs Basement Step, Basement Sitting Area Stairs, Basement Sitting Area Cans), order not separable.
- **Master Wall Pico** `0297fd04` (HA serial 43515140), off at 23:04:57.6 — serial rule holds on a sixth remote.

## Research documents checked (user-supplied 2026-11-30)
1. "Lutron Caseta RF and Protocol Specification v0.1" (docx): radio, framing, CRC, length rule, Pico layout, set-level layout —
   every testable claim matched. Differences: short-reply third byte **is** the level here; on-air timing shows relayed copies
   in adjacent slots; its 15-channel table (431.5–436.6 MHz) sits oddly with FCC tests it cites at 431 and 437 MHz; one FCC ID
   quoted for two products. Citations not opened.
2. Pairing analysis (pasted): structured network header, directed-packet layout, `0B` reply cadence — matched. Enrollment
   (53-byte packets, announcements, `C1…E0` status pages after a poll) could not be tested: none seen in 67 minutes.

## Open
- Second Caseta bridge: has no devices yet, so nothing to hear. Bridge hardware can use other channels (research, FCC tests).
- Flags byte meaning; counter bit 0x80; raise/lower last byte; what selects reply type 05/06/07; network addr for most devices.
- Whether a device accepts a forged packet: not tested, would need transmitting.
- Non-dimmer devices (switch, fan), scenes, 53-byte pairing traffic: not captured. Plug-in dimmer: bridge commands and
  replies seen 2026-12-22 (below); its own level report after a button press not yet.

## Dimmers commanded by the bridge, 2026-12-22 (plug-in dimmer PD-3PCL, gateway)
- **A dimmer is addressed by its factory ID too — confirmed on one plug-in dimmer.** Setting Kitchen Holiday Tree
  (`0347cfcf`, HA serial 55037903) from Home Assistant put the ordinary bridge set-level packet on the air with that ID in
  bytes 9–12, the same as for a shade.
- **A bridge command produces no level report.** Stepping the dimmer 37 % → off → 37 % → 79 % from HA gave no `00 04 00 1b 01`
  report on any network address. Reports under a network address are only sent for changes made at the device or by a Pico
  (likely; the wall-button case was not retested on this dimmer).
- **Short replies follow at once.** Replies carrying the commanded level arrived within about 10 ms of the first command copy
  and kept coming through the train (128 replies for 4 commands), at −66 dBm on the gateway. They are attributed to the
  dimmer because they repeat its commanded level within 3 s; a reply has no ID of its own.
- RadioHA now makes a `light` device from these commands for any ID the Lutron integration lists with a light, switch or
  fan entity (`Tracker.light_key`, `Hub._lutron_light_key`). It is linked to the Lutron device by ID, so no naming is
  needed. A light already known by its network address and named after its Lutron device keeps that record and gets the
  command there. An unnamed network-address record and the ID record of the same dimmer stay separate: nothing on the air
  ties the two together.
- A new Caseta device only appears in Home Assistant after the Lutron Caseta integration is reloaded.

## Office tilt blinds moved one at a time from HA, 2026-12-05 22:19 (SDR, 149 packets)
Capture: Wireless Tag `captures/sdr_lutron/lutron_20261205_shades.jsonl`.
- **A shade is addressed by its own factory ID — confirmed on three blinds.** HA's cover command goes out as the ordinary
  bridge set-level packet; bytes 9–12 are the shade's ID and that ID is the Lutron integration's device identifier in hex:
  Office West Window `030ae63b` (51045947), Office North Left `030ae63a` (51045946), Office North Right `030ae63c` (51045948).
- **Level = tilt — confirmed.** Tilt 50 / 40 / 60 went out as `7f 80` / `66 00` / `98 ff`.
- **The shade answers about 0.7 s after the first copy** with a short reply whose level byte is the commanded level rounded to
  8 bits (`7f`, `66`, `98`, `00`). West's reply to its close command was not heard (its other reply was very weak at the SDR).
- **Reply type is not a per-shade ID — confirmed.** West and North Right both answered as `07`, North Left as `06`.
- RadioHA now makes a `shade` device from these commands (only for IDs the Lutron integration lists with a cover) and marks
  the position confirmed when the matching reply follows within 3 s.
- A Pico packet carries the remote's factory ID and button. Its bridge group broadcast also carries the full Pico ID
  at bytes 9–12 (from zero), followed by `00 40 00` and the open/favorite/close action. RadioHA reads the programmed
  memberships from Home Assistant's paired Caséta bridge over LEAP and matches both packet forms to those assignments.
  The import supports the five-button Pico 3-button raise/lower model.
- The devices list and each shade's **Pico groups** section show the imported remotes. The section shows the last heard
  press and any programmed preset target. A Pico press leaves the shade's reported position, signal, and last-seen time
  untouched. Group replies lack the shade serial needed to confirm each member's position.
- Confirmed against the Office bridge programming: **Office Shades** (Pico `02dd75de`) controls West Window
  (`030ae63b`), North Left (`030ae63a`), and North Right (`030ae63c`). Open is programmed to 50% tilt on all three.
  Favorite is 20% on West Window and 75% on both north shades. Close is 0% tilt on all three.
- The receiver heard Guest Bedroom Pico `02dd75cd` itself near −54 dBm and the bridge's matching group broadcasts.
  `… 21 0b 00 02 dd 75 cd 00 40 00 22 …` closed both blinds, while action `20` opened them to their 50% tilt preset.
  The group broadcast and anonymous replies are visible independently from the blinds' addressed RF packets.
- The Lutron bridge's **Open blinds** schedule sets both Guest Bedroom blinds to 50% two hours after sunrise.
  **Sunset Shades** and **Dusk On** target 0% at sunset and 15 minutes before sunset, respectively. Home Assistant
  recorded both blinds opening at 9:51 a.m. on December 6, 2026. RadioHA displays the linked Lutron cover's position
  as **Lutron bridge** and preserves separate radio position, last-heard time, counts, and signal.
- The December 6 10 p.m. **Night** schedule repeated its RF preset `00c3` with the `ef 40 00 20` suffix.
  Its programmed LEAP preset is `/preset/156` (hex `009c`). The LEAP resource number alone cannot identify a
  scheduled group on the air.
- Post-deployment live test on December 6: RadioHA named both Guest Bedroom blinds in the 10:02:47 p.m. group open
  and 10:02:51 p.m. group close. Both Lutron cover entities reported 50% and then 0% tilt, while their individual RF
  packet counts stayed at zero.
- The December 6 All Basement test captured `02 8f e8 57` sending On and Off. Home Assistant recorded both the
  stairs and cans changing together. There was no matching Pico-shaped bridge broadcast in that capture. RadioHA
  imports the Pico's assigned dimmer and switch zones alongside shade zones and records a **Group update** for each
  known member from the Pico packet itself. An identified bridge broadcast can also record the group update.
  Each member's linked Lutron entity supplies its current reported state.

## Received on an SX1278 (LilyGO T3), 2026-12-22

The LilyGO 433 MHz board ([`esphome/radioha-lilygo-433.yaml`](../esphome/radioha-lilygo-433.yaml)) receives Caseta
when its Radio Protocol is set to `lutron_caseta`. One radio, one protocol: while it listens for Caseta it does not
hear on/off-keyed sensors, and the other way round.

| Setting | Value |
|---|---|
| Frequency | 433.6028 MHz |
| Modulation | FSK, 62.5 kbps, deviation 41.26 kHz |
| Receive filter | 100 kHz each side, and the same for the filter used while frequency correction settles (register 0x13; the ESPHome driver leaves it at 50 kHz) |
| Start of reception | 2 preamble bytes detected, automatic gain and frequency correction |
| Marker | `FC F7`: the last 16 on-air bits of `FA DE`. Normal polarity (a 1 is the upper frequency) |
| Payload | 30 bytes fixed = 24 Lutron bytes at 10 bits each; framing and CRC checked in the firmware as on the CC1101 |
| SPI clock | 1 MHz |

What was measured, with a bridge command to one dimmer every 6 s:

- 199 packets in 50 s in RadioHA: 88 heard by both gateways, 34 by the CC1101 only, 77 by the LilyGO only.
- Of the 122 bridge set-level packets RadioHA saw, the CC1101 heard all and the LilyGO 88 (72 %).
- All 77 short replies from the dimmer were heard by the LilyGO only. The two gateways are in different places; which
  one is nearer that dimmer was not checked.
- Level: CC1101 median -53 dBm, LilyGO median -56 dBm.
- Packets heard by both merged into one record with both gateways' levels, as intended.

What went wrong on the way, in order:

1. **SPI clock.** At the driver's default 8 MHz the first bit of each byte read from the radio's buffer came back
   wrong on this board. Every packet arrived aligned (all 24 stop bits right) and every packet failed its checksum.
   Filter width (100 to 250 kHz) and tuning (-30 to +30 kHz) made no difference, which is what pointed away from the
   radio. Comparing the bytes with the CC1101's copy of the same packets showed the wrong bits at bit 0, 8, 16, ...
   of the buffer. `data_rate: 1MHz` fixed it. Single register reads were not visibly affected.
2. **Reject logging that stops.** A log line limited to the first 40 rejects hid the real packets. It is now limited
   per second.

Not done: no test of how many packets it misses from far devices, no long run, no test with the radio left on
Caseta. The 28 % of set-level packets it missed against the CC1101 is not explained; packets in a train are about
10 ms apart and reception restarts after each 30-byte payload.

### Generic gateway, later the same day

The Caseta settings and the framing came out of the LilyGO firmware. The gateway now offers two signal types, `ook`
and `fsk`, and knows no device. For Caseta RadioHA sets three entities on it, in this order:

| Entity | Value |
|---|---|
| Radio Settings | `id=lutron_caseta bitrate=62500 deviation=41260 bandwidth=100000 marker=fcf7 bytes=30` |
| Radio Protocol | `fsk` |
| Radio Frequency | 433.6028 |

The gateway forwards the 30 bytes after the marker as they are, with the `id` it was given. In RadioHA,
[`fsk.py`](../custom_components/radioha/fsk.py) holds the profile and turns the bytes into a Lutron packet (10-bit
serial bytes, the length rule, CRC-16 0xCA0F) before the Caseta decoder sees it. Two gateways that hear the same
packet merge on that packet, not on the noise that follows a short one. Bytes with no valid packet are kept as a raw
packet, at most one every 5 s for each gateway.

Measured after the change, 40 s with a bridge command every 6 s: set-level 64 by both gateways and 30 by the CC1101
only; short replies 81 by the LilyGO only and 1 by both; motion 4 and broadcast 15 by both; 4 raw payloads kept.
The LilyGO heard 68 % of the set-level packets, the same as with the framing in its firmware (72 %).

Not tested: the settings surviving a gateway restart, and a profile other than Caseta.

### Why the two gateways heard different packets, 2026-12-22/23

What is on the air for one bridge command to an outdoor dimmer (SDR at 1 MS/s, recording kept in
`captures/lutron_timing/`): twelve frames 75 ms apart. In each frame the bridge sends the command (5.4 ms), a
repeater sends the same command 12.6 ms later (5.2 ms, 16 dB stronger at the CC1101, a few kHz apart), and the dimmer
answers in 25 ms slots with 2 ms replies that are weak here (7 dB over the SDR's noise). The first reply of a frame
ends 0.2 ms before the repeater's copy starts.

| Finding | Evidence |
|---|---|
| The LilyGO lost the repeater's copy because the radio holds a finished packet until it is read and ESPHome's loop reads it up to 16 ms late | Repeater copies 17 of 47 with the normal loop, 100 % with the loop running freely in fsk mode |
| With the fast loop and the driver's receive setting, the weaker bridge command was lost instead | 11 of 36 and 17 of 48 with register 0x0D = 0x1E or 0x0E; 100 of 100 with 0x08 (gain free-running, no frequency correction). 0x18 and the level-triggered settings were in between |
| A fixed 30-byte capture cannot take a 5-byte reply and the packet 0.2 ms behind it | A forwarded reply payload contained the next packet's preamble |
| Final firmware | Bridge command 35 of 36, repeater copy 35 of 36, replies 0 |

Not solved: **dimmer replies**. The first firmware heard about 20 a train, at the cost of the repeater copies; the
final one hears none, and the CC1101 gateway hears almost none in either case (it does decode 5-byte packets, so
this looks like sensitivity: its filter is 203 kHz against 100 kHz). Reading the packet byte by byte and cutting a
reply at 7 bytes was built and abandoned: it never beat the simple version and the driver marked the radio failed
during runtime changes. That firmware is kept in `captures/lutron_timing/` for reference.

Caution on all of the numbers above: from about 23:20 the LilyGO's on/off-keyed bursts showed dropouts every 8.33 ms
(120 Hz, mains-locked), with the earlier firmware as well, and the SDR beside it did not see them. The source was not
found. It may have cost the weak replies and made the driver's default setting look worse than it is. While it lasts
the AcuRite station decodes only now and then through this board.

## One gateway hears commands, repeater copies and replies, 2026-12-23

Measured with the LilyGO (SX1278) against the CC1101 gateway, ten commands to one dimmer in daylight: 245 of 245
set-level packets the CC1101 heard were also heard by the LilyGO (bridge 41/41 and repeater 42/42 in the run where
they were told apart), plus 342 dimmer replies that the CC1101 did not hear.

What changed:

- The gateway takes 64 bytes after the marker instead of 30 (8.2 ms on the air). A dimmer's reply ends 0.2 ms before
  the repeater's copy starts, so a 30-byte capture begun on a reply was still running when the copy's marker went by,
  and the copy was lost. With 64 bytes the copy is inside the same capture.
- RadioHA (`fsk.py`, `lutron_messages`) looks for the marker at every bit of the capture, not only at the start, and
  returns every packet whose checksum is right. The gateway still knows nothing about Lutron.
- Gain automatic and free-running, frequency correction off (register 0x0D = 0x08), and the main loop without its
  16 ms pause in fsk, as found the night before.

The earlier conclusion that mains-locked noise at the board explained the losses was wrong for on/off keying (see
ACURITE.md) and unproven for FSK. Not yet done: the CC1101 gateway still takes 30 bytes and hears almost no replies;
the 64-byte capture has only been run in daylight.
