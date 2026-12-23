# Raw LoRa gateway

The LoRa gateway uses a Seeed XIAO ESP32-S3 with an Adafruit RFM95W breakout (product 3072). Its first system profile, **Makerfabs**, receives stock soil-sensor broadcasts at 915 MHz. The gateway forwards raw packet bytes, frequency, RSSI, and SNR over the encrypted ESPHome API. RadioHA decodes the payload for the selected system and preserves unrecognized packets in **Live packets**.

The gateway runs the [`radioha` component](GATEWAY_COMPONENT.md): RadioHA sends it the LoRa channel settings of the chosen profile and decodes the packets it sends back. The gateway profile and payload decoder are separate from the radio driver. Additional raw LoRa profiles can share the packet transport. See [ESPHome sensor reporting](ESPHOME_RADIO.md) for automatic sensor discovery and scheduled reports over raw LoRa or ESP-NOW. LoRaWAN has a separate gateway and network-server path.

## Receiver wiring

| RFM95W | XIAO ESP32-S3 GPIO |
| --- | --- |
| SCK | 7 |
| MISO | 8 |
| MOSI | 9 |
| CS / NSS | 1 |
| RST | 2 |
| G0 / DIO0 | 3 |

The Makerfabs profile uses 125 kHz bandwidth, spreading factor 9, coding rate 4/7, a preamble of eight symbols, explicit headers, and sync word `0x12`. This receive-only build allows tuning from 902 to 928 MHz. **Gateways** shows the system, tuned frequency, and radio readiness before the first sensor packet.

The **ESPHome sensors** profile on the RFM95 uses SF9, 125 kHz, coding rate 4/5, and public sync word `0x34` to receive RadioHA packets from senders such as a factory Wio-E5 in raw test mode. One RFM95 listens to one profile at a time. Changing the profile or frequency saves the setting and retunes the radio at once. Select **Makerfabs** for the stock soil probes.

## Build and install

Use [radioha-makerfabs.yaml](../esphome/radioha-makerfabs.yaml) in ESPHome Device Builder. It references four scoped `radioha_makerfabs_*` ESPHome secrets for Wi-Fi, the native API, and OTA. On a first install, flash by USB and enroll the node in Home Assistant's ESPHome integration. Use **Reconfigure** on the existing ESPHome entry when reusing the same XIAO. After the first install, update the gateway over ESPHome OTA.

In **Airtime**, the Makerfabs gateway can sweep 902–928 MHz in 50 kHz steps over a window up to 8 MHz wide. The chart reports samples from the 125 kHz receive filter, so neighboring points overlap. The gateway receives nothing while it sweeps (a few seconds) and then listens again as before. RadioHA retains the latest measurements and aggregates successive sweeps. The Z-Wave markers are US reference frequencies for comparison with the measured energy. [Silicon Labs Z-Wave channel guide](https://pages.silabs.com/rs/634-SLU-379/images/Z-Wave-Selector-Guide-SiliconLabs.pdf#page=8)

The LilyGO gateway runs a separate SX1302 packet forwarder. The Semtech-supported energy scan uses an additional SX1261 receiver. The current LilyGO firmware has that scan path disabled. The Makerfabs scanner measures the same 915 MHz band independently of the LoRaWAN gateway. [Semtech spectral scan utility](https://github.com/Lora-net/sx1302_hal/blob/master/util_spectral_scan/readme.md)

In **Add device**, selecting Makerfabs lists the compatible gateways. Sensors are registered by their transmitted IDs, so a second gateway receiving the same device adds another signal observation. RadioHA exposes the batteries as voltage sensors and considers Makerfabs readings stale after three hours.

## Multiple LoRa radios

The current ESPHome build has one configurable receiver. The [multi-radio gateway design](GATEWAY_DESIGN.md#multi-radio-gateways-user-requirement-one-gateway-several-frequencies) calls for each physical radio to have a stable ID and independent settings. For LoRa, save the system profile, frequency, spreading factor, bandwidth, coding rate, sync word, and framing per radio. Report receptions under the gateway ID **and** radio ID so RadioHA can retain RSSI and SNR for each path while counting one sensor transmission as one report.

Keep a receiver on the stock profile while another tests a new profile. A receiver dedicated to the current sensor channel preserves coverage while another samples candidate channels. Compare actual packet delivery across channels and test nearby radios for interference if a later gateway firmware adds transmit capability.

For a migration, show the old and new profiles in Gateway Manager and record the first valid packet heard on the new profile before retiring the old one. If updated sensors later support configuration downlinks, give one radio authority to send them and track a confirmed sensor profile separately from the requested profile. See the [Makerfabs sensor documentation](../../Makefabs%20Soil%20Moisture/MAKERFABS_LORA.md#firmware-changes-to-consider-after-radioha-supports-multiple-lora-radios) for the transmitter-side proposals.

## Proposed binary RadioHA protocol

Use two fixed receive profiles on each dual-radio gateway. Give every gateway in the same RadioHA network the same bootstrap profile so all of them can hear enrollment and recovery. Keep the other radio assigned to data while devices register. Start with a shared faster profile so any gateway that hears the device can receive its reports. Add different faster profiles by area when measured coverage or channel load justifies them. Keep the existing Makerfabs receiver on its stock profile during the trial.

| Radio | Role | Initial bench profile |
| --- | --- | --- |
| Bootstrap | Long-range registration, key establishment, reassignment, recovery, and telemetry that needs the more robust link | SF9, 125 kHz, CR 4/5, on the site’s bootstrap channel |
| Data | Faster telemetry and scheduled control for nodes that pass the link test | SF7, 125 kHz, CR 4/5, on a separate site data channel |

Treat these spreading factors as bench starting points. Choose the actual frequency and transmit parameters from the site survey, hardware, and regional operating rules. A profile includes center frequency, spreading factor, bandwidth, coding rate, sync word, and framing. A discrete RFM95W/SX127x monitors one such profile at a time. During a gateway transmission, account for its own receive gap and measure whether it also degrades the other radio. [Semtech SX1276 datasheet](https://cdn.sparkfun.com/assets/7/7/3/2/2/SX1276_Datasheet.pdf), [US Part 15.247](https://www.ecfr.gov/current/title-47/chapter-I/subchapter-A/part-15/subpart-C/section-15.247)

### Message encoding

Use an eight-byte binary header and fixed-point measurements for routine traffic. Use short TLVs for optional capabilities, command parameters, and diagnostics. Each TLV has a one-byte type, a one-byte length, and exactly that many value bytes. Reserve the type's high bit for fields the receiver must understand. Skip unknown optional TLVs with valid lengths. Reject unknown required TLVs, invalid lengths, and duplicates of single-value fields. BER-TLV adds a type and length to every field. Four two-byte measurements take eight bytes in a fixed layout and sixteen bytes as short TLVs. Deterministic CBOR remains an option for richer, infrequent messages. [ITU-T X.690 BER](https://www.itu.int/rec/T-REC-X.690/en), [CBOR RFC 8949](https://www.rfc-editor.org/rfc/rfc8949.html)

### Enrolled packet format

The proposed version 1 frame is `header | body | 16-byte authentication tag`. The LoRa explicit header supplies the RF payload length, and the RadioHA message type determines the application body layout. All multibyte scalar integers use little-endian order, with two’s complement for signed measurements. UUIDs use their standard 16-octet representation. Encode and decode explicit offsets to avoid compiler struct padding. [UUID format, RFC 9562](https://www.rfc-editor.org/rfc/rfc9562.html#section-4)

| Offset | Size | Header field |
| ---: | ---: | --- |
| 0 | 1 | Wire version in the high nibble and message type in the low nibble. |
| 1 | 1 | Assignment generation. It stays the same through a radio fallback and changes when an assignment is committed. Refresh the session before reusing a generation value. |
| 2 | 2 | Network-scoped short device ID. The field identifies the node on both uplink and downlink. |
| 4 | 4 | Monotonic frame counter for this session and direction. |

Use the network associated with the receiving profile and the short device ID to look up the active session. Authenticate the header and body before applying the message or updating replay state. The authentication-only suite uses the full AES-CMAC over `header || body` under the negotiated directional key. The encrypted suite keeps the header clear and authenticated, and replaces the body with ciphertext of the same length. The PHY CRC checks radio corruption. The authentication tag verifies the sender and frame contents. [AES-CMAC RFC 4493](https://www.rfc-editor.org/info/rfc4493/), [AES-CCM RFC 3610](https://www.rfc-editor.org/info/rfc3610/)

#### Soil report example

| Packet offset | Size | Field and encoding |
| ---: | ---: | --- |
| 8 | 1 | Validity bits 0–3 for temperature, humidity, soil ADC, and battery in that order. Reserved high bits are zero. |
| 9 | 2 | Air temperature as signed hundredths of °C. |
| 11 | 2 | Air humidity as unsigned hundredths of %. |
| 13 | 2 | Unsigned raw soil ADC, 0–1023 for the Makerfabs-class probe. |
| 15 | 2 | Unsigned battery voltage in mV. |
| 17 | 16 | Authentication tag. Total frame length is **33 bytes**. |

Use zero for an unavailable measurement and clear its validity bit. A reading of zero with the bit set remains valid. For a different sensor model, define a fixed report type with explicit units and negotiate supported report types and stable sensor channels during enrollment.

Example with version 1, soil report type `0x2`, assignment generation 3, short ID `0x1234`, and frame counter 42. The body represents 24.68 °C, 62.81% RH, soil ADC 876, and 2,926 mV. The CMAC uses public test key `2b7e151628aed2a6abf7158809cf4f3c`.

```text
12 03 34 12 2a 00 00 00                           header
0f a4 09 89 18 6c 03 6e 0b                        soil report
ba 44 1b 78 38 2f 9d f4 0b 9b 01 ab a1 9e 35 a9  authentication tag
```

### Message types and registration packets

| Type | Message | Proposed version 1 body |
| --- | --- | --- |
| `0x0` | `ANNOUNCE` | Public bootstrap packet. The version/type byte is followed by factory UUID (16 bytes), product code (2), firmware major/minor/patch (3), attempt ID (4), capability flags (1), and security flags (1). Total **28 bytes**. The attempt ID correlates discovery and key exchange. |
| `0x1` | `KEY_EXCHANGE` | Bootstrap packet. After the version/type byte, use factory UUID (16), attempt ID (4), exchange step (1), suite ID (1), and the suite’s handshake data. Only a confirmed exchange establishes a trusted session. |
| `0x2` | `SOIL_REPORT` | Fixed nine-byte body shown above. |
| `0x3` / `0x4` | `HEALTH_CHECK` / `ACK` | Four-byte transaction ID. ACK adds one status byte. |
| `0x5` / `0x6` | `ASSIGN` / `ASSIGN_CONFIRM` | Four-byte transaction ID and target generation (1). ASSIGN adds phase (1), profile ID (1), and optional timing TLVs. Confirmation adds phase (1), status (1), and optional link measurements. An ASSIGN_CONFIRM in the probe phase sent on the candidate profile proves the uplink path. |
| `0x7` | `RESUME` | Four-byte transaction ID and an optional latest-reading TLV. The header carries the last committed generation. |
| `0x8` / `0x9` | `COMMAND` / `COMMAND_RESULT` | Four-byte transaction ID, one-byte operation or status, and optional TLVs. |
| `0xA` | `CAPABILITIES` | TLVs for supported report types, stable sensor channels, radio profiles, and receive-window timing. |

Reserve `0xB`–`0xF` for later versions of the message catalog. The first two types always use their own bootstrap layouts. Authenticate negotiation details in the handshake transcript, including the factory identity, controller identity, selected capabilities, and security suite. A public announcement can create a pending device. A completed exchange is required before accepting device state or committing a radio assignment.

### Device identification

| Identifier | Lifetime and purpose |
| --- | --- |
| Factory UUID | A random 128-bit UUIDv4 written once at provisioning and kept through ordinary reflashes. Store it separately from writable network settings. Print or encode it in the device label and advertise it during discovery. Older microcontrollers can be provisioned with a UUID generated on the provisioning computer. |
| Enrollment credential | A separate per-device random secret or pinned public key. Use it to prove ownership of the advertised identity. The public factory UUID is a lookup value. |
| Radio short ID | Unsigned 16-bit address allocated by Home Assistant for the network. Reserve `0x0000` and `0xFFFF`. Keep the short ID across gateway changes, channel changes, and fallback. For the first build, configure one RadioHA network per receiver profile and look up a single active authenticated session per network and short ID. |
| Home Assistant device identity | A stable identifier stored on adoption. Entity unique IDs combine it with the stable sensor channel. The registry keeps those unique IDs through renames, radio changes, and key rotation. To replace a physical node, an explicit replacement flow transfers the Home Assistant mapping to a freshly enrolled factory UUID. |
| RF reception identity | Gateway ID, radio ID, current profile, RSSI, SNR, and receive timestamp. The gateway adds these observations. Several radios may hear the same device transmission. |

Keep imported stock Makerfabs IDs such as `012025` as legacy identifiers. When a sensor is reflashed for RadioHA binary, explicitly link its authenticated factory UUID to the existing Home Assistant device if its history should follow it. A matching label alone never claims an existing device. For an enrolled frame, deduplicate by authenticated session, direction, and frame counter. Use the application transaction ID for retries of a logical command that span multiple frames.

### Airtime

These are calculated transmit times at BW125 kHz, CR 4/5, eight preamble symbols, explicit headers, and PHY CRC. The ASCII size comes from a 61-byte stock Makerfabs report. At the deployed stock SF9 and CR 4/7, that report takes about **484 ms** using the same framing assumptions. Airtime drops both when the frame shrinks and when a device qualifies for the faster profile. Budget join exchanges, ACKs, and retries separately. [Semtech time-on-air formula](https://cdn.sparkfun.com/assets/7/7/3/2/2/SX1276_Datasheet.pdf#page=31)

| LoRa payload | SF7 | SF9 | SF11 |
| --- | ---: | ---: | ---: |
| 61-byte stock-sized ASCII frame | 112.9 ms | 369.7 ms | 1,478.7 ms |
| 33-byte authenticated binary report | 71.9 ms | 246.8 ms | 987.1 ms |

### Registration and profile assignment

1. **Discover.** A new node sends a jittered `ANNOUNCE` on bootstrap with its factory identity, firmware version, and supported profiles and security suites. Each gateway forwards a reception stamped with its gateway ID, radio ID, profile, RSSI, SNR, and receive time. Home Assistant merges those observations into a pending device. The user starts enrollment from **Add device**.
2. **Establish keys.** Complete the authenticated exchange below on bootstrap. Assign the short ID and include the selected security suite and network in the exchange. One gateway sends each downlink, selected by the controller. Other gateways keep listening.
3. **Test the faster profile.** Use bootstrap readings to rank gateways for the initial reply. Offer one or more candidate data profiles that live gateways already monitor. Give the node a bounded test window for each offered profile. The node sends an authenticated probe and reports the SNR of the radio’s reply. Measure uplink delivery and SNR independently at the gateway. A strong bootstrap reading can prioritize a test, while the actual two-way measurements determine the assignment.
4. **Bind.** Prefer the fastest profile that meets the reliability and link-margin target and has airtime capacity. As an initial experiment, require three successful probe-and-reply exchanges and at least 6 dB above the measured marginal-link threshold in both directions. Use measurements from the candidate profile and adjust the threshold with field data. After proof of the new link, send an authenticated commit with the assignment generation. The controller marks the assignment active after the node confirms it or sends an authenticated report with that generation on the candidate profile. The same transaction ID allows safe retries if confirmation is lost. Keep the previous profile available during the trial. All compatible gateways can receive the assigned device, and the controller chooses a downlink gateway per exchange.
5. **Recover.** Request a health ACK on a configurable cadence. Ordinary telemetry can remain unacknowledged. After two missed *requested* health checks, try bootstrap with an authenticated `RESUME` carrying the current assignment generation and latest reading. Space recovery retries with jitter. Continue reporting on bootstrap, at a rate the bootstrap channel can support, until the controller proposes and proves a new data assignment. Use a hold-down before promotion to avoid cycling between profiles. Preserve the device’s identity and Home Assistant entities through fallback.

Prestage time-sensitive replies at the elected gateway. Schedule their transmit time from the gateway’s receive-complete timestamp and the node’s advertised receive window. Keep control and recovery airtime available during busy periods. Display the assigned profile, last profile heard, margin in each direction, and reason for fallback in Gateway Manager.

### Key establishment and packet protection

- **Enrollment credential.** Give each device a unique secret or a pinned public key, transferred by QR code, USB, or factory provisioning. Approving a pending device authorizes an exchange using that credential. Bind identity, network, fresh challenges, negotiated capabilities, and the selected security suite into both parties’ proofs. The initial announcement can be public. Keep working keys at the device and Home Assistant. Gateways forward bytes and RF observations.
- **Constrained-node session.** For the first Makerfabs-class prototype, use a per-device high-entropy enrollment secret with an authenticated challenge-response and HKDF-derived session keys. Have both peers confirm key possession before the first assignment. Derive separate keys for each direction and purpose. For hardware with the resources, add an authenticated ephemeral key-agreement suite using a reviewed implementation such as Noise. Measure its enrollment airtime and memory separately from the routine data path. [HKDF RFC 5869](https://www.rfc-editor.org/info/rfc5869/), [Noise Protocol Framework](https://noiseprotocol.org/noise.html)
- **Selectable protection.** Start with authenticated plaintext using AES-CMAC. Offer authenticated encryption using AES-CCM as a negotiated option and authenticate the clear routing header. Add Ed25519 digital signatures as a future option for records that need verification with a public key. Carry and prove possession of the signing key’s public half during enrollment. A signature adds 64 bytes, so reserve it for commissioning, configuration receipts, or selected telemetry when public-key verification is needed. Authenticate all assignment and command traffic, and require a new authenticated negotiation to change the security suite. [AES-CMAC RFC 4493](https://www.rfc-editor.org/info/rfc4493/), [AES-CCM RFC 3610](https://www.rfc-editor.org/info/rfc3610/), [Ed25519 RFC 8032](https://www.rfc-editor.org/info/rfc8032/)

### Message IDs and replay protection

| Control | Recommendation |
| --- | --- |
| Frame ID | Always include the authenticated 32-bit monotonic counter in the compact header. Scope it to the device session and direction. Rekey before it wraps. For encrypted frames, derive a unique nonce from session state and the direction’s counter. |
| Receiving window | Track the highest accepted authenticated counter and a bounded set immediately behind it. Start with a 64-frame sliding window if valid packets can arrive out of order. A stricter high-water-only policy fits an ordered link. Apply state changes only once and discard counters outside the permitted window. |
| Command or event ID | Add an optional application ID for events that need end-to-end deduplication. Require a transaction ID for commands and assignments. Keep the ID across retries even if they use a new frame counter. A duplicate authenticated command can return its recorded result without executing again. |
| Multiple receptions | RadioHA can add each gateway’s observation for the same authenticated frame. The frame updates Home Assistant entities once. A retransmission that reuses a counter must resend the identical protected frame. |
| Reset and recovery | Persist counter reservations, replay watermarks, and pending command results as needed. If either peer cannot recover trusted session state, require a fresh authenticated session on bootstrap before using counters again. Reject superseded sessions and require an authenticated generation change for reassignment. |

Use protocol test vectors and bench tests for simultaneous enrollment, duplicate receptions, asymmetric links, lost assignment confirmations, malformed frames, downgrade attempts, stale commands, counter rollover, and power loss during state persistence. Then pilot several sensors through data-channel interference and verify that fallback restores reporting without manual re-enrollment.

- [Adafruit RFM95W breakout](https://www.adafruit.com/product/3072)
- [ESPHome SX127x driver](https://esphome.io/components/sx127x/)

## Network server tools

RadioHA is the LoRaWAN network server for the gateways above. Besides joins, adaptive data rate, multi-gateway
de-duplication and codecs, an administrator has these tools in the panel:

- **Frames and commands** (device drawer). A log of the device's recent frames, newest first: uplinks with counter,
  port, bytes, MAC commands and every gateway that heard them; downlinks with the gateway used and its result; join
  requests and accepts. Kept in memory, up to 200 frames per device, until Home Assistant restarts.
- **Command queue**. Port and hexadecimal bytes, confirmed or not. One command goes out per uplink; up to 20 wait.
  A confirmed command is resent up to three times and then marked not acknowledged. A waiting command can be
  cancelled. The last 20 finished commands are kept.
- **Always listening (Class C)**. For a mains-powered device configured for it: a queued command is sent at once on
  923.3 MHz SF12BW500 through the gateway that last heard the device (or at once over ESP-NOW for a link node).
- **Reset counters**. Accepts the device's next uplink whatever its counter, for a device that was reset or reflashed
  and kept its session keys. Without it an old counter is treated as a replay and dropped.
- **Add a device from its label** (LoRaWAN joins dialog). DevEUI, AppKey, optional JoinEUI and a profile, entered
  before the device has been heard. It joins the first time it asks.
- **Gateway statistics** (gateway card). From the packet forwarder's own reports: packets received, passed on and
  sent over the last 24 hours, an hourly chart, and how many of its datagrams RadioHA acknowledged.

- **LoRaWAN traffic** (its own tab, administrators). Everything every gateway heard and sent in one place:
  uplinks and downlinks over 1, 6 or 24 hours as bars coloured by spreading factor, counted in packets or airtime;
  the busiest devices and the load on each channel; and a packet log whose rows open to show the radio details, each
  gateway's signal, the frame taken apart (addresses, counter, flags, MAC commands by name, port, payload) and the
  raw bytes. Devices on other networks are included. The log can be filtered, paused and downloaded as CSV. Kept in
  memory: the newest 1,000 packets and 24 hours of per-minute totals (`radioha/lorawan/traffic`).

- **Link margin.** Each LoRa and ESP-NOW device has a diagnostic "Link margin" sensor in dB: how far its latest
  report was from being lost, at the gateway with the most to spare. For LoRa it is the signal-to-noise ratio above
  the floor for the data rate in use (-7.5 dB at SF7, 2.5 dB lower for each step to -20 dB at SF12); for ESP-NOW,
  which reports no signal-to-noise ratio, it is the signal above -95 dBm. Under 5 dB the device is about to drop
  out; under 10 dB it has little to spare. The panel shows the margin beside each device's signal and in its drawer,
  the signal-to-noise ratio wherever a signal is listed (device table, drawer, live packets), and two histograms on
  the LoRaWAN traffic tab: signal-to-noise ratio and signal strength of every LoRa reception.

Websocket commands: `radioha/lorawan/device/frames`, `radioha/lorawan/device/downlink` (actions `queue`, `cancel`,
`class`, `reset_counters`) and `radioha/lorawan/device/register`. All require an administrator.
