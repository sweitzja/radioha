# AcuRite 5-in-1 weather station (Iris)

Status, 2026-12-22: RadioHA has the decoder, device and entities (`acurite.py`, protocol `acurite`). **No gateway can
deliver these messages yet.** The decoder was checked against an RTL-SDR capture, not against a RadioHA gateway.

## What was captured

RTL-SDR on the Windows PC, rtl_433 25.12, 433.92 MHz, about three minutes, station indoors (cups and vane still).
rtl_433 ran its own AcuRite decoder and a generic pulse-width slicer side by side, so each transmission has both the
raw bits and rtl_433's readings. Files are in `captures/acurite/` (not in git).

- Station ID `0dae` (3502), channel A, battery OK.
- One transmission about every 18.5 s, alternating two message types. Each transmission is the same message three
  times; the copies differ only in a repeat counter (0, 1, 2) and the checksum.
- The decoder gives the same readings as rtl_433 on all 29 captured messages.

## Radio

| | |
|---|---|
| Frequency | 433.92 MHz (seen at 433.932 to 433.935) |
| Keying | on/off |
| Coding | pulse width: long pulse = 1, short pulse = 0, after four sync pulses |
| Slicer settings that decoded it | short 220 µs, long 408 µs, sync 620 µs, end of message after 4 ms of silence |

The timing numbers are the slicer settings used, not measurements of this station's pulses.

rtl_433's generic slicer reports a short pulse as 1, so its rows are the inverse of the bytes below
(`acurite.invert`).

## Message: 8 bytes

| Byte | Bits | Meaning |
|---|---|---|
| 0 | 7-6 | channel: `11` A, `10` B, `00` C |
| 0 | 5-4 | repeat counter 0-2 |
| 0 | 3-0 | station ID, high 4 bits |
| 1 | 7-0 | station ID, low 8 bits |
| 2 | 7 | parity |
| 2 | 6 | battery OK |
| 2 | 5-0 | message type: `31` wind and rain, `38` wind, temperature and humidity |
| 3 | 7 | parity |
| 3 | 4-0 | wind speed count, high 5 bits |
| 4 | 7 | parity |
| 4 | 6-4 | wind speed count, low 3 bits |
| 4 | 3-0 | type `31`: wind vane position. Type `38`: temperature, high 4 bits |
| 5 | 7 | parity |
| 5 | 6-0 | type `31`: rain counter, high 7 bits. Type `38`: temperature, low 7 bits |
| 6 | 7 | parity |
| 6 | 6-0 | type `31`: rain counter, low 7 bits. Type `38`: humidity in % |
| 7 | 7-0 | checksum: sum of bytes 0-6, low 8 bits |

Bytes 2 to 6 have even parity over all 8 bits. The decoder rejects a message whose checksum or parity is wrong.

Conversions:

- Wind speed: 0 for count 0, else count × 0.8278 + 1.0 km/h.
- Temperature: (value − 400) / 10 °F.
- Rain: a running counter, 0.01 inch (0.254 mm) per count. It is a total since the station started, not a rate.
- Wind vane position 0-15 maps to degrees through a table (`acurite.DIRECTIONS`).

Example, type `38`: `cd ae 78 00 09 84 af 2f` → channel A, repeat 0, ID `dae`, battery OK, wind 0, temperature
(9 × 128 + 4 − 400) / 10 = 75.6 °F, humidity 47 %, checksum `2f`.

Example, type `31`: `cd ae 71 00 03 00 06 f5` → wind 0, vane position 3 = 270°, rain counter 6 = 0.06 in.

## How sure each part is

| Part | Basis |
|---|---|
| Channel, ID, repeat counter, type, checksum, parity | confirmed on every captured message |
| Temperature, humidity | confirmed (75.6 and 75.7 °F, 45-48 %) |
| Rain counter | confirmed for one value only (6 counts) |
| Wind direction | confirmed for position 3 (270°) only; the other 15 table entries are from the published layout |
| Wind speed formula | matches the three non-zero speeds rtl_433 printed earlier the same evening (1.828, 4.311, 5.139 km/h for counts 1, 4, 5); no raw bytes were saved for those |
| Battery-low bit, channels B and C | from the published layout, not seen |
| Whether the ID survives a battery change | not known |

## In RadioHA

- Device key `acurite:<id>`, kind `acurite_5n1`, shown as system "AcuRite".
- State: `temperature` (°C), `humidity`, `wind_speed_ms`, `wind_direction_deg`, `rain_accumulation_mm`, `battery_low`,
  `channel`. Sensors come from the existing reading table; `battery_low` is a battery binary sensor.
- The three copies of a transmission count as one report (the repeat counter and checksum are left out of the event
  key). The same bytes from a second gateway within 0.5 s merge into one packet, as for every protocol.

## Gateway: generic on/off-keyed receiver, 2026-12-22

The gateway knows nothing about AcuRite. [`esphome/radioha-lilygo-433.yaml`](../esphome/radioha-lilygo-433.yaml) runs
a LilyGO T3 V1.6.1 (ESP32-PICO-D4, SX1278) in continuous on/off-keyed mode at 433.92 MHz. The radio puts its
demodulated data on DIO2 (GPIO32); ESPHome's `remote_receiver` times the edges. Each burst of 40 edges or more is sent
as one `esphome.radioha_packet` event with protocol `ook`:

- `data`: four hex digits per stretch of signal, bits 0-14 = microseconds, bit 15 = carrier on (the format the CC1101
  gateway's pulse capture uses).
- `rssi`: the strongest level read from the radio (register 0x11) in the 400 ms before the burst ended.

In RadioHA, [`ook.py`](../custom_components/radioha/ook.py) holds the radio profiles (`PROFILES`: short, long and sync
pulse lengths, sync count, message length). The hub slices each train with every profile and hands each message to
that profile's decoder as ordinary bytes, so the packet list, signal per gateway and the merging of duplicates from
several gateways work as for every other protocol. A train no profile matches is kept as a raw packet, at most one
every 5 s for each gateway. Adding a sensor family means a profile and a decoder in RadioHA; the gateway firmware
does not change.

Measured on the bench, gateway and SDR side by side:

| | |
|---|---|
| Burst | 410 edges: three copies of 4 sync pulses and 64 bits |
| Level at the gateway | -66 to -67 dBm |
| Bursts with no decoder match | none in 4 minutes at `rx_floor` -90 dBm |
| Values against rtl_433 on the SDR | same transmissions to the second; 74.7 °F, 47 %, 0 wind, 270°, 0.06 in on both |

Two things found on the way:

- The frequency number reports its restored value before the radio's SPI bus is set up. Tuning then marked the radio
  failed ("Set mode failure"). The firmware now tunes only after start-up has finished.
- `remote_receiver` holds 192 symbols (384 edges) by default, which cut off the third copy. It is set to 320.

Not yet tried: range through walls, a second gateway hearing the same station.

Other signals on 433.92 MHz do reach RadioHA: bursts of 46 to 72 edges at -46 to -53 dBm were forwarded on
2026-12-22 and matched no profile, so they were kept as raw packets.

Those bursts are not on/off keyed. Recorded with the SDR (`captures/unknown_433/`, not in the repository): 2-FSK
centred on 433.898 MHz, deviation about 80 kHz, about 20.3 kbit/s. One 3.79 ms packet of 77 bits (preamble `1010...`,
then `d3 d4 25 44 16 02 06` as read with no inversion) is repeated 196 times, one every 12.09 ms, for 2.4 s. The
train comes back about every 2 min 17 s. No rtl_433 decoder recognises it. What sends it is not known. The
on/off-keyed receiver only sees fragments of each packet, which is why it forwarded 46 to 72 edges.

The same board also receives Lutron Caseta: its Radio Protocol has the two signal types `ook` and `fsk`, and RadioHA
sends the FSK settings when Caseta is assigned to it; see [LUTRON_CASETA.md](LUTRON_CASETA.md). The radio's SPI clock
is set to 1 MHz for that.

## Choosing what a gateway listens for

On the Protocols tab, open what you want to hear (AcuRite, Lutron Caseta) and press "Listen on" for a gateway.
RadioHA sets the signal type, the frequency and, for FSK, the radio settings. A gateway that would stop hearing a
protocol you have devices for says so first and asks; one with nothing to lose is marked free.

## Dropouts inside bursts on the SX1278, 2026-12-23

Overnight the LilyGO decoded the Iris well from 10 to 11 pm, a few times an hour from midnight to 6 am, and well
again from 8 am, on the same firmware. Failed bursts had 1 to 3 ms holes, alternating about 8.0 and 8.7 ms apart
(16.6 ms a pair: mains). The SDR beside it decoded every burst.

Cause: the radio's on/off detector, as the ESPHome driver sets it. It compares the signal with a level 6 dB under the
strongest it has seen and lets that level fall only 0.5 dB every 1.7 ms (register 0x16 = 0x70 at 4800 bit/s), so a
brief spike, or a dip of the signal, leaves it deaf for milliseconds. Failed bursts also read about 8 dB weaker, which
points at the signal dipping at twice the mains frequency rather than at added noise; what in the house causes it is
not known.

Fix in `radioha-lilygo-433.yaml`: register 0x16 = 0xF0 (the level falls 16 times per bit period). Whole bursts in
2.5-minute runs the same morning: driver setting 9 of 17, 0xF0 8 of 8, fixed threshold (0x14 = 0x00) 8 of 8, gain
fixed 6 of 8. After flashing, 22 of 22 over 7 minutes. Still to check: a full night, when it was worst.
