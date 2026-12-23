# Airtime: live view of one channel

> **2026-12-23:** the gateway side of the live view now lives in the `radioha` component (`esphome/components/radioha/radioha.cpp`, action `watch_radio_channel`) for every chip. The firmware files named below are in the repository history. Reject events and pulse capture during a watch are not in the component.

Added 2026-12-07 (panel 0.4.34, shared-use rules in 0.4.35). Flow in the panel: **Airtime** tab → run a sweep → click a bar to pin a channel →
**Watch <frequency> live**. There is also a **Watch receive channel live** button that needs no sweep.

## What it shows

- A scrolling 60-second trace of signal level. Green is the strongest level in each slice, the grey line is the average.
- **Airtime busy**: share of the last 60 s in which the level was 8 dB or more above the noise floor.
- **Noise floor**: the 10th percentile of the average level over the last 60 s.
- **Bursts / min** and a **Recent bursts** list: time, strongest level, size in bytes, length in ms, source.

## Two modes, chosen automatically

| Channel picked | What the radio does | Bursts list |
|---|---|---|
| Within 25 kHz of the gateway's receive frequency | Nothing is retuned. Packets keep being decoded. | Decoded packets name their burst: bytes, device, summary. Anything else is "Unknown signal". |
| Any other frequency | Parks there. **Packet reception is paused** until Stop, Back, leaving the tab, or the 60 s timeout. | Energy only: every burst is "Unknown signal" with its length. |

The panel renews the watch every ~35 s while the view is open and visible. If the browser goes away, the gateway
returns to normal receive on its own when the time runs out (at most 120 s).

## Pieces

| Piece | File |
|---|---|
| Bin decoding, burst detection, statistics, packet matching (pure Python, tested) | `custom_components/radioha/airtime.py`, `tests/test_airtime.py` |
| Watch sessions, `esphome.radioha_watch` listener, packet hook | `custom_components/radioha/hub.py` ("live view of one channel") |
| WebSocket command `radioha/gateway/watch` (`action`: start / stop / read, `mhz`, `seconds`) | `custom_components/radioha/__init__.py` |
| Panel view (`_airWatch*`, `_airLiveHtml`, `_airLiveDraw`) | `custom_components/radioha/frontend/radioha-panel.js` |
| CC1101 firmware: action `watch_radio_channel`, script `report_watch` | `esphome/radioha-gateway.yaml` |
| SX127x firmware: class `Sx127xWatch`, same action and script | `esphome/sx127x_spectrum.h`, `esphome/radioha-makerfabs.yaml` |

### Firmware contract

ESPHome action `<gateway>_watch_radio_channel(khz, seconds, watch_id)`:

- `khz = 0`: the receive channel. `khz > 0`: park on that frequency (CC1101 387–464 MHz, SX127x 902–928 MHz).
- `seconds` 1–120. `seconds = 0` stops. The same `watch_id` again extends the time. A new `watch_id` replaces the watch.
- `watch_id` is 32 characters.

Event `esphome.radioha_watch`: `gateway`, `radio`, `watch`, `khz`, `t0`, `t1`, `bins`, `status`.

- `bins`: four hex digits per bin: strongest level, then average level, each in half-dBm above −160 dBm
  (`dBm = value / 2 − 160`). CC1101: one bin ≈ 10 ms (about five readings), 20 bins per event. SX127x: one bin per
  20 ms tick (four readings), 10 bins per event.
- `t0`, `t1`: start times of the first and last bin, in ms since the watch began.
- `status`: `running`, `ended`, `cancelled` (settings changed, ACK armed, or replaced), `radio_error`.

The gateway view gains `watch_supported` and `watch` (`id`, `status`, `mhz`, `listening`, `radio`, `expires`).
Updates reach the panel on the existing subscription as `{"watch": {key, ...status, points, bursts, stats}}`.

### Limits to know

- The LilyGO (SX1302) has no watch or sweep: its concentrator has no signal-level register to read this way.
- On the receive channel the CC1101 uses the protocol's own filter (203 kHz for Caseta, 58 kHz for WirelessTag).
  Parked, it uses the sweep's 58 kHz filter. The SX127x always measures in its 125 kHz LoRa bandwidth.
- CC1101 signal level freezes for the rest of a frame once a sync word is found, so a decoded frame shows as one
  flat level, not its true envelope.
- Bursts shorter than a bin can be missed: a single Caseta packet lasts about 4 ms, though they are sent in groups.
- Packet-to-burst matching is by arrival time in Home Assistant, not by a radio timestamp. Each decoded packet goes to the one finished burst whose end is nearest (from 0.15 s before to 0.3 s after the burst's end). A burst is listed 0.45 s after it ends, so its packet has time to arrive. A burst with no packet is drawn red: energy RadioHA saw but did not decode.

## Ideas: towards a "Wireshark lite" for these bands

Ordered by value for the effort. Items marked *research* are not confirmed to work on this hardware.

1. **Foreign LoRaWAN traffic from the LilyGO, no firmware work.** The SX1302 already hears all eight sub-band 2
   channels and the packet forwarder reports every frame with frequency, data rate, signal level and SNR. Listing
   frames that are not from joined devices (DevAddr, NetID, frame counter are not encrypted) and computing time on air
   from spreading factor and length gives a per-channel LoRaWAN airtime chart for 903.9–905.3 MHz.
2. **Burst fingerprints for "Unknown signal".** From data already collected: length, level, and how regularly a
   burst repeats ("every 34 s, 40 ms long"). A small table of known patterns can then suggest "weather sensor",
   "TPMS", "smart meter hop".
3. **rtl_433 as another gateway.** The RTL-SDR that is on order can run rtl_433, which already decodes hundreds of
   433.92 MHz devices (weather stations, TPMS, doorbells, remotes) and reports them as JSON. Feeding that in turns
   "Unknown signal near 433.92" into named devices.
4. **LoRa detection on any channel (SX127x channel activity detection).** While parked, the SX127x can test for a
   LoRa preamble at a chosen spreading factor. Bursts could be labelled "LoRa SF7…SF12" or "not LoRa" (Z-Wave, HaLow,
   FSK) even when the network is not yours.
5. **Wideband occupants in the sweep.** HaLow cannot be decoded by these radios, but it fills 1–2 MHz at once. Flag
   runs of 20 or more adjacent busy 50 kHz steps as "wideband (HaLow-like)" in the sweep chart.
6. **Capture and export.** A "Record" button that saves bursts and decoded packets as JSON lines, and LoRa frames as
   a pcap file with the LoRaTap link type so real Wireshark can open them.
7. **Filters in Live packets.** Protocol, device, gateway, minimum level, and free text over the decoded summary.
8. **Z-Wave sniffing on the SX127x** (*research*). In FSK mode the chip can in principle receive Z-Wave at 908.42 MHz
   (40 kbps) and 916 MHz (100 kbps). Headers carry the home ID and node IDs in the clear, enough to tell your network
   from a neighbour's and to count traffic. Payloads are encrypted with S2.
9. **Raw capture on the CC1101** (*research*). Carrier-sense instead of a sync word, then dump the raw bits of the
   burst for offline decoding of unknown 433 MHz FSK or OOK devices.
10. **Same burst, several gateways.** With two gateways on one band, comparing burst level per gateway says whether
    a signal is inside the house or coming from outside.

## Shared use and interruption warnings (panel 0.4.35)

- **Reception warning.** Watching a channel other than the receive channel first shows a confirmation box
  ("This interrupts reception…") and the live view keeps an orange notice while the radio is parked. The sweep controls
  carry an orange line with the estimated seconds of interruption. The receive channel needs no confirmation.
- **Viewers.** Each panel sends a `client` id with `radioha/gateway/watch`. The hub keeps `viewers` per watch
  (`{client: {user, expires}}`). Stop removes only that panel; the gateway is told to stop when the last viewer leaves
  or expires. Status carries `started_by`, `viewers` (names) and `replaced_by`.
- **Another channel while someone is watching.** The start is refused with error code `watch_in_use` and their name.
  The panel then offers *Join their view*, *End theirs and watch …* (`takeover: true`), or *Cancel*. A view that was
  taken over ends with status `replaced`.
- **Sweeps.** A sweep is refused while anyone is watching live, and a second sweep is refused with the name of who
  started the first (`started_by` in the sweep status). The Run sweep button is disabled meanwhile.
- **Listening markers on the sweep.** `_airListening()` reads every gateway's settings and the chart shades the band
  each radio receives (Caseta 203 kHz, WirelessTag 58 kHz, LoRa 125 kHz, LoRaWAN US915 sub-band channels), with a
  centre line and a name flag. Solid = the gateway being swept, dashed = other gateways. A line under the legend lists
  them all, including any outside the swept range.

## Frames that did not decode, and capture export (panel 0.4.38)

**Failed frames.** While the receive channel is watched live, the CC1101 gateway reports every frame that matched the sync word but was not accepted, as event `esphome.radioha_reject`: `gateway, radio, protocol, reason, data, rssi`. `data` is the bytes as received (hex, no spaces, up to 96 bytes). Reasons: `checksum`, `framing` (Caséta start/stop bits broken), `pairing` (Caséta 53-byte packet, not decoded by this listener), `cut_short` and `timeout` (WirelessTag). At most 25 a second. Nothing is sent when no live view is running or when the radio is parked on another channel. The hub (`_handle_reject`) passes them to `Watch.note_reject`; they are matched to bursts like decoded packets. A reject with no burst near it is treated as noise and not listed. Burst rows carry `failed` (count) and `reason`. The panel draws these bursts amber and labels them "<format> format, not decoded". The Makerfabs (SX127x) gateway does not report failed frames.

**Export.** WebSocket `radioha/gateway/watch` with `action: "export"` returns `{"export": {"name", "zip" (base64), "packets", "bursts"}}`. The live view's "Export capture" button downloads it. The zip holds:

- `capture.pcapng`: one record per frame the gateway reported (decoded or not), link type "user 0" (147). Each record starts with a 12-byte header: `"RH"`, version 1, protocol id (1 Caséta, 2 WirelessTag, 3 Makerfabs), flags (1 = checksum good, 2 = matched to a burst), signal in dBm (signed byte), frequency in kHz (4 bytes), burst length in ms (2 bytes, `ffff` = not known), big-endian. The frame follows. The time is the start of the burst the frame was matched to, or the arrival time in Home Assistant.
- `radioha.lua`: Wireshark dissector for that header and the Caséta and WirelessTag fields (source: `custom_components/radioha/radioha.lua`). Written against the Wireshark Lua API but not yet run in Wireshark.
- `packets.csv`, `bursts.csv`, `signal.csv`: the frames, every burst (including unknown ones) and the signal level (last 5 minutes, `HISTORY_S`).

Limits: up to 2000 frames and 2000 bursts per live view (`CAPTURE_MAX`). There is no raw radio signal in the export: a burst with no frame has no content. For those, record IQ with an SDR (see `rtl_433 -A`).
