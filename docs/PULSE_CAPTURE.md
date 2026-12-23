# Pulse capture on a parked channel (experimental, panel 0.4.39)

> **2026-12-23:** capture on a parked channel was part of the CC1101 firmware before the `radioha` component and is not in the current gateway firmware (`radioha_pulses.h` and the old `radioha-gateway.yaml` are in the repository history). A gateway in `ook` mode now forwards every burst; RadioHA keeps the ones it cannot decode as raw packets.

Goal: get something out of the CC1101 gateway that rtl_433 can try its decoders on, for bursts RadioHA cannot decode.

Status: built, unit-tested and compiled on 2026-12-07. Edges do arrive from the radio (about 45,000 a second on noise in FSK mode, measured). **No real signal has been captured and decoded yet.** The register values for on/off keying come from memory of TI's recommended settings, not from a test on this board.

## What it does

The CC1101 never exposes raw radio samples. In asynchronous serial mode it puts its demodulated, sliced data on GDO0 (wired to GPIO12, unused until now). While the live view is parked on a channel and pulse capture is on:

1. `radioha_pulses.h` timestamps every edge of GPIO12 in an interrupt into a rolling buffer of 4096 edges (microseconds, capped at 32767, plus the level).
2. The main loop already samples signal strength every 2 ms. It keeps its own noise floor. Two samples in a row 10 dB above the floor start a capture, which takes the edges from 8 ms before the trigger. 30 ms of quiet ends it (also 3000 edges or 1.5 s).
3. Each capture is sent as `esphome.radioha_pulses` events, 96 edges per event, one event every 20 ms: `gateway, radio, watch, seq, t` (ms since the watch started), `offset, total, modulation` (`ook` or `fsk`), `data` (four hex digits per edge: bits 0-14 microseconds, bit 15 level).
4. The hub (`_handle_pulses`) passes the pieces to `airtime.Watch.note_pulses`, which rebuilds the capture, turns it into pulse/gap pairs and marks the matching burst (`pulses` on the burst row).
5. Export adds `pulses.ook` (all captures) and `pulses/NNN-HHMMSS-<modulation>-<count>.ook` (one each), in rtl_433's pulse-data text format.

Switching it on: action `<gateway>_capture_radio_pulses(mode)` with 0 = off, 1 = on/off keying, 2 = frequency-shift keying. The hub calls it from `radioha/gateway/watch` `start` when the request has `capture: "off" | "ook" | "fsk"`. The panel shows the choice under the live view header, only for a parked channel.

Radio settings while capturing (restored when the watch ends, together with the sweep's registers):

| Register | Value | Meaning |
|---|---|---|
| MDMCFG4/3 (0x10, 0x11) | 0x8A, 0x83 | 203 kHz filter, 38.4 kBaud (edge resolution about 3 µs) |
| MDMCFG2 (0x12) | 0x30 or 0x00 | on/off keying, or 2-FSK; no sync word |
| DEVIATN (0x15) | 0x47 for FSK | 47.6 kHz deviation |
| IOCFG0, IOCFG2 (0x02, 0x00) | 0x0D | both GDO pins = raw data out. With only IOCFG0 set, GPIO12 stayed silent (measured), so the board's GDO0/GDO2 wiring note may be swapped |
| FIFOTHR, AGCCTRL2/1/0, FREND1 | 0x47, 0x04, 0x00, 0x92, 0xB6 | on/off keying only |

## Using the files

```
rtl_433 -r pulses.ook          # run the known decoders
rtl_433 -A -r pulses.ook       # describe pulse widths, gaps and a guess at the coding
```

## Limits (checked in rtl_433's source, `src/rtl_433.c` and `src/pulse_data.c`, master on 2026-12-07)

- From a pulse file rtl_433 runs **only its on/off-keying decoders**. `pulse_data_load` never marks a package as FSK, so the FSK decoders are not tried. An FSK capture is still useful with `-A`.
- Pulses and gaps longer than 100 ms are skipped by rtl_433. Captured gaps are capped at 32.767 ms.
- The chip slices the signal with one fixed filter and, for FSK, one assumed deviation. A wrong choice gives noise.
- In FSK mode the output toggles on noise all the time (tens of thousands of interrupts a second). Not measured: the load this puts on the ESP32.
- The trace's noise floor rises while capturing, because the filter is wider (203 kHz instead of 58 kHz).
- Only while parked. Normal Caséta and WirelessTag reception is paused, as for any parked live view.
- Two panels watching the same channel share one capture setting: the last request wins.
- rtl_433 is not run by Home Assistant. Run it on a PC. Automatic decoding is a later step, only if captures decode.
