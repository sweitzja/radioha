# ESPHome sensor reporting over radio

The `radioha_reporter` component discovers every exposed numeric, binary, and text sensor on an ESP32 at startup. It sends RadioHA a catalog with the node name, report interval, and each sensor’s identity, name, type, unit, and device class. RadioHA creates one Home Assistant device and its entities as soon as it receives the complete authenticated catalog. A sensor can appear before it has its first value.

The node sends the latest published values every five minutes by default. The first snapshot follows the startup catalog. Reports use a validity bitmap and compact binary values. The node resends its catalog hourly by default, so a missed startup or a new receiver can recover. Node identity comes from the ESP32 MAC address, and sensor identity comes from ESPHome's entity key, entity type, and sub-device ID. Switching between ESP-NOW and raw LoRa preserves the Home Assistant entities. Renaming an entity in firmware can change its ESPHome key.

The minimum reporting interval is 10 seconds for bench testing.

## Install the reporter

Use ESPHome 2026.11.2 or later on an ESP32. Copy the `esphome/components/radioha_reporter` directory and the sender package into `components/` and `packages/` beside the node YAML in ESPHome Device Builder. Keep the existing sensor definitions and include one package.

```yaml
packages:
  radioha: !include packages/radioha-espnow-reporter.yaml

radioha_reporter:
  update_interval: 5min
  setup_interval: 1h
```

Put a unique random 32-byte key as 64 quoted hexadecimal characters in the node's ESPHome `secrets.yaml` under `radioha_node_key`. The serial log prints the node's 12-digit MAC when the reporter starts. Add the same key to Home Assistant's `secrets.yaml` and map it to that MAC under the existing `radioha` configuration.

```yaml
radioha:
  esphome_radio:
    "001122aabbcc": !secret porch_radioha_node_key
```

Home Assistant reads keys at startup. With RadioHA and the receiver running, open **Add device → ESPHome**, select the receiver, then start the node. RadioHA automatically registers a node whose catalog authenticates with its provisioned key.

## Choose the radio link

- **ESP-NOW.** Include `radioha-espnow-receiver.yaml` on an ESP32 gateway connected to HA over the ESPHome API. Set the `radioha_gateway_name` substitution to the gateway’s ESPHome node name. Enable **Allow the device to perform Home Assistant actions** in the gateway's ESPHome integration options. The sender and receiver use the same 2.4 GHz Wi-Fi channel. For a sender without Wi-Fi, set `espnow.channel` to the receiver’s current channel. [ESPHome ESP-NOW](https://esphome.io/components/espnow/)
- **Raw LoRa.** Include `radioha-lora-reporter.yaml` and configure the transmitting SX127x radio in the node YAML. Match the receiving gateway's frequency, bandwidth, spreading factor, coding rate, header mode, CRC, and sync word. The existing [Makerfabs raw LoRa gateway](LORA_GATEWAY.md) already forwards packet bytes, so it can serve as the receiver on its configured channel. This package uses a 1.5-second gap between fragments. Check that the configured radio profile completes transmission within that gap. [ESPHome SX127x](https://esphome.io/components/sx127x/)

## On-air messages

Both links use version 1 with `RH`, a version/type byte, six-byte node ID, four-byte boot counter, four-byte message sequence, four-byte catalog hash prefix, one-byte fragment index, and one-byte fragment count. Multibyte values are big-endian. Each frame carries up to 80 body bytes and a 12-byte HMAC-SHA256 tag. The catalog carries the reporting interval, node name, and up to 64 descriptors. The report carries a validity bitmap and values in catalog key order. Numeric values use four-byte IEEE-754 floats, binary states use one byte, and text uses a length byte followed by UTF-8.

Catalogs and reports apply only after reassembly. The device stores the boot counter in nonvolatile memory. RadioHA tracks the last accepted boot and message counter in its normal device store. A sudden HA power loss can roll back the counter to the last device-store write. This version transmits authenticated plaintext and uses repeated catalogs for recovery. The documented long-range enrollment, negotiated encryption, and automatic channel assignment remain future work. The default scheduler expects the node to stay awake.

## LoRaWAN over ESP-NOW (no key in Home Assistant's YAML, approval in the panel)

The `radioha_lorawan` component is the newer way to report without Wi-Fi. The node speaks the LoRaWAN 1.0 message
format (join request, join accept, session keys, encrypted payloads, frame counters) and the YAML hands the frames to
a radio. The first radio is ESP-NOW; it is not LoRaWAN in the standard's sense and only RadioHA understands it.

- **Node:** `esphome/radioha-espnow-node.yaml` is a complete example. It needs `espnow:` with a `channel`, the
  `radioha_lorawan:` block and one secret, `radioha_lorawan_app_key` (32 hex digits). Built with ESPHome 2025.12.2.
- **Gateway:** `radioha-gateway.yaml` listens on ESP-NOW channel 1 and has the `lorawan_link_send` action RadioHA uses
  to answer. Every gateway that should hear a node must be on the node's channel. A gateway on Wi-Fi follows its
  access point's channel, so set the node to match.
- **LilyGO gateway:** the SX1302 packet forwarder can listen on ESP-NOW channel 1 with its spare Wi-Fi radio (see the `espnow/` folder of the LilyGo Lorawan Gateway project). Its frames arrive through the Semtech UDP link marked `"modu":"ESPNOW"`, and RadioHA shows them under the same gateway. When two gateways hear a node, RadioHA answers through the one with the stronger signal.
- **Joining:** the node sends a join request every 10 seconds (once a minute after five minutes). It appears under
  LoRaWAN joins in the panel; approve it with the node's key. The next request is answered and the node sends its
  sensor catalog (port 201) and then its readings (port 202) at `update_interval`.
- **Sensor list:** the catalog goes out at a start, after a change (new firmware) and once a day
  (`setup_interval`, 24 h). RadioHA keeps it on disk. Each report carries the catalog's fingerprint; when RadioHA does
  not hold that catalog (its message was lost, the node was removed, an old backup was restored) it answers the
  report with `01` on port 201, at most once in two minutes, and the node sends the catalog and the report again
  before it sleeps. Firmware from before 2026-12-16 ignores the request and repeats the catalog hourly.
- **Open key:** leave `app_key` out and the node uses the well-known open key (all zeros). RadioHA recognises it
  and approval is one click with no key to type. Anyone in radio range could read or fake that node's readings, so use
  it for sensors only; approval is still required, so a stray node cannot add itself.
- **Private key over the air:** a node on the open key asks RadioHA for a private key right after its first join
  (port 203: `01` + its X25519 public key; the answer is `02` + RadioHA's public key + a 4-byte check). Both sides
  derive the same key (`SHA-256(shared secret, node public key, RadioHA public key, "radioha-key-v1")`, first 16
  bytes); it is never sent. The node saves it in flash and joins again with it. RadioHA keeps the open key until it
  sees that join, then refuses the open key from that device for good. Not protected: someone actively answering in
  RadioHA's place during those first seconds. `key_exchange: false` keeps a node on the open key.
- **Starting over:** after "Remove device" in RadioHA, the node still holds its private key and RadioHA no longer
  knows it. Call `forget_key()` on the node (the example holds the boot button for 5 seconds) or erase its flash, then
  approve the new join request.
- **Saved session:** the node keeps its session (address, session keys, counters) in memory that survives resets
  and deep sleep, and in flash for after a power loss, so it does not join again. In flash the uplink counter is
  stored 32 ahead and written once per 32 uplinks; after a power loss the counter skips forward, never back. A
  rejoin (RadioHA stopped answering link checks, or the key changed) discards the saved session.
- **Deep sleep:** `can_sleep()` is true once the report is out and no answer is being waited for (500 ms after the
  last uplink for commands, up to 2 s for a link check; before approval, 2 s after a join request). Link checks and
  the daily catalog are counted in reports rather than time, so they still happen on a node that sleeps. Commands
  reach a sleeping node only right after one of its reports.

With `deep_sleep:` in a configuration, ESPHome's `espnow` component listens for only 50 ms in every 100 ms, which loses about half of RadioHA's answers (single broadcasts that are not repeated); two missed link checks make the node join again. `radioha_lorawan` turns that duty cycle off, so the radio listens the whole time the node is awake.
- **Several gateways:** copies of one frame are matched by their bytes, the gateway with the strongest signal answers,
  and the next one is tried if it cannot. A link check reports how many gateways heard the node.
- **Losing the server:** the node asks for a link check every 10 minutes and joins again after two go unanswered.
- **Commands to the node:** a downlink's port and bytes arrive in the component's `on_message` automation.

Not done: channel scanning and firmware updates over the radio.

## LoRaWAN over a LoRa radio (SX1276 / RFM95 / SX1262)

With a `lora:` block in place of `on_packet`, `radioha_lorawan` drives an SX1276/RFM95 or SX1262 itself and the node is a real
LoRaWAN Class A device on US915. Any LoRaWAN gateway that forwards to RadioHA (the LilyGO packet forwarder) carries
it; joining, the open key, the private key over the air, the catalog and the reports are exactly as above.

- **Example:** `esphome/radioha-senselora-soil.yaml` (Makerfabs SenseLora Soil Moisture board, see
  `MAKERFABS_SENSELORA_SOIL.md`). It needs `spi:` and, under `radioha_lorawan:`, `lora:` with `cs_pin`, `rst_pin`,
  optionally `power_pin` (a supply switch, high is on) and `tx_power` (2 to 17 dBm, PA_BOOST pin).
  For an SX1262 add `type: sx1262` and `busy_pin`, and for most boards `tcxo_voltage` (see [the Heltec V4 folder](../esphome/heltec-v4/README.md)). No Wi-Fi and no
  secrets. Do not add ESPHome's `sx127x:` component for the same chip.
- **Own driver:** `sx1276.cpp` is about 150 lines and uses only the SPI bus, no interrupt pin (the node asks the
  chip whether a frame has arrived). ESPHome's `sx127x` component is not used: it has no inverted-chirp setting,
  and its internals changed between 2025.12 and 2026.11.
- **Uplinks:** a random channel of the sub-band (`sub_band`, default 2: 903.9 to 905.3 MHz), 125 kHz, sync word
  0x34. Data rate 3 (SF7), 2 (SF8) or 1 (SF9). Catalog and report pieces are 180, 100 or 36 bytes to fit it.
- **Adaptive data rate (`adaptive_data_rate`, on by default):** the node joins at SF9, the rate that reaches
  furthest, and sets the ADR bit. RadioHA raises it with a LinkADRReq once it has ten messages and the best
  signal-to-noise ratio leaves 10 dB over what the faster rate needs (one step per 3 dB of room, up to SF7). From
  SF7 it goes on to DR4, SF8 at 500 kHz, which halves the time on air: only when even the weakest of the last ten
  messages keeps its reserve there (DR4 costs about 4 dB), so power need not come back up for it. A RadioHA node is
  asked straight away, because it finds its own way back; any other device only once its best gateway has been
  seen to hear the 500 kHz channel. If a device refuses DR4, is still heard at the old rate three messages later,
  or falls back from it, RadioHA leaves it at SF7 for a day. The node obeys data rates 1 to 4 and the
  transmit-power step (2 dB each below 30 dBm, never above `tx_power`), acknowledges the channel mask without
  using it, and keeps rate and power through sleep. DR4 goes out on the one 500 kHz channel of its sub-band
  (903.0 MHz + 1.6 MHz for each sub-band after the first); a join is never sent there. A part-sent catalog or
  report starts again in the new piece size. Going slower is the node's job: when a link check gets no answer it
  first only asks again with its next message, as it was (one lost answer, such as Home Assistant restarting, is
  no reason to spend more power); after a second it goes to full power, then one rate slower each time; only
  unanswered checks at SF9 count towards joining again. RadioHA sees the slower rate, drops its old readings and
  measures ten messages before raising it again. The device page shows which of these is happening. With
  `adaptive_data_rate: false` the node stays at `data_rate`. Tested on the bench: raised SF9 to SF7 on the tenth
  message; one missed check (Home Assistant restarting) took it to SF8, and it was raised again ten messages later.
  Not tested at real distance. DR4 and the one free retry are unit-tested on RadioHA's side only; on the node they
  were first run on the SenseLora Soil board in the field.
- **History:** the node's own log comes out of its USB port only, and nothing is kept on it. RadioHA keeps the
  record instead: the device page has a History list (the last 100 entries, kept across restarts of Home Assistant)
  with each join and rejoin, data rate raised, node slowed by itself, count of messages that were not heard (from
  gaps in the uplink counter), private key taken up, and each step of a firmware update. The same lines go to the
  Home Assistant log: problems as warnings, the rest at info level, which Home Assistant hides unless
  `custom_components.radioha` is set to `info` under `logger:`. A RadioHA node that restarts without its memory carries on at the next multiple of 32 of its counter;
  RadioHA records that jump as a restart, not as lost messages (a real loss that happens to end on a multiple of 32
  is recorded the same way). RadioHA does not know why a node rejoined, and a
  node that is not heard at all leaves no entry until its next message arrives.
- **What went wrong (port 205):** the node keeps a small record in memory that survives sleep and resets, and
  sends it as one 20-byte message as soon as RadioHA answers again (a link check answered, or a join accepted):
  how many link checks went unanswered, the data rate before and now, whether it joined again and after how many
  requests, how many messages it sent meanwhile and from which counter, how long it went without an answer, the
  signal of the answer it just heard, and why it last restarted (power-on or reset, software, crash, watchdog,
  brownout). After a restart it asks for a link check with its first message so the reason arrives in the same
  wake. RadioHA adds what it saw itself and writes one History line: how many of those messages it heard (none:
  they never reached a gateway; all: it was the answers that were lost), whether Home Assistant was down or
  starting in that time, and which gateway heard the node best before and after, with when the earlier gateway
  was last heard from. A loss of power wipes the record, so then only the restart is told. While a firmware update is being sent and for five minutes after, RadioHA writes no lost-message or back-in-contact lines for that node: status messages are lost by design then. Bytes: version 1,
  flags (bit 0 LoRa), restart reason, checks missed, rate before, rate now, join requests, messages sent (2),
  first counter (4), seconds without an answer (4, all ones = not known), RSSI, SNR, rejoin (1 no answers, 2 key
  dropped); multi-byte numbers least significant byte first.
- **Receive windows:** after each uplink the radio listens on the paired 500 kHz downlink channel
  (923.3 MHz + 0.6 MHz x channel, same spreading factor) starting 1 s after the uplink (5 s after a join request),
  then on 923.3 MHz SF12 from 0.75 s later until 2 s after the first window opened. The radio stays in receive from
  the end of the uplink rather than waking at the exact second, which costs a little battery and needs no precise
  timing. Nothing is sent while a window is open, and the windows close as soon as a genuine answer arrives.
- **Sleep:** `can_sleep()` is false while a window is open. A wake with a saved session takes about 5 s (catalog,
  answer, report) at SF7. The session and the agreed key are kept in flash, so a reset or a flat battery does not
  mean a new join.
- **Changing interval:** a node that picks its own pace (the SenseLora example does, from battery voltage) calls
  `set_update_interval()` and sets its sleep time; `longest_interval` is what the catalog tells RadioHA to expect.
- **Not handled:** MAC commands from the network other than LinkADRReq and the link-check answer, confirmed
  uplinks, other regions.
- **Building:** tested with ESPHome 2025.12.2 on the PC (built, flashed and run) and 2026.11.3 in Home Assistant's
  Device Builder (built only). The component asks for mbedTLS's curve25519 code, which newer ESPHome leaves out by
  default. On the PC, ESPHome will not compile from a folder with a space in its path: copy the YAML and
  `components/` to a path without one first.

Measured on 12 Dec 2026 (board on the bench, LilyGO gateway): join approved with one click, private key agreed 6 s
after the join, rejoin with it 6 s later, both sensors in Home Assistant; uplinks at about -30 dBm / SNR 13 dB at
the gateway, downlinks at -45 dBm / SNR 6 dB at the node.

## Firmware updates over the radio

A node with `radioha_lorawan` (LoRa or ESP-NOW) can be given new firmware by RadioHA. Nothing is added to the YAML.

- **In the panel:** open the node, "Firmware". "Get the build from Device Builder" fetches the node's last compiled
  OTA image from the ESPHome Device Builder add-on (matched by the node's name; compile it there first), or choose an
  `.ota.bin` file. The section shows the firmware the node runs (first 8 bytes of the image's own hash), a progress
  bar with bytes and pieces, how many pieces the node has confirmed, time so far and time left.
- **Start:** the offer rides on RadioHA's answer to the node's next message, so a sleeping node starts at its next
  report (or at a press of its button).
- **Transfer:** the node clears its spare flash slot, then listens without pause: on LoRa at 923.3 MHz SF7 500 kHz,
  on ESP-NOW as always. RadioHA sends numbered pieces (200 bytes on LoRa, 180 on ESP-NOW). When nothing has arrived
  for 4 s the node reports which runs of pieces are missing and RadioHA sends those. Reports stop during the update.
- **Pace on LoRa:** one piece per three of its own time on air (about 4 a second), because the gateway cannot hear
  other sensors while it sends. A 384 KB image took 8 min 20 s on the bench, with 1 piece of 1,921 lost and resent.
- **Speed and reach on LoRa:** four speeds, all 500 kHz wide: fast (SF7, about 2 min per 100 KB), medium (SF8, 4 min,
  2.5 dB more reach), slow (SF9, 7 min, 5 dB), slowest (SF10, 12 min, 7.5 dB). "Automatic" picks the fastest with 5 dB
  to spare from the signal-to-noise ratio of the node's last message (less 6 dB, because pieces go out four times as
  wide as the node's own messages), and goes one step slower when under 70% of a round arrived (two steps under 20%).
  A chosen speed is kept. During a transfer "Slower, more reach" and "Faster" change it: RadioHA repeats the offer
  with the new speed at the speed the node still listens at, and the node's every status ends with the speed it
  listens at, so the two cannot drift apart. The node's own messages (what is missing) go at its own data rate,
  which adaptive data rate looks after. Only tested on the bench, where nothing is lost: speeds were
  changed by hand part-way (slowest, medium, fast) and every piece arrived; the automatic slow-down is unit-tested.
- **Check:** the node reads the whole image back from flash and compares its SHA-256 with the offer, and ESP-IDF
  checks that it is a valid image for the chip, before anything is switched. Pieces are ordinary LoRaWAN messages,
  encrypted and signed with the node's session keys.
- **Trial:** the new firmware starts on trial. It is kept once any genuine answer from RadioHA arrives (it asks for a
  link check with every message until then). If none arrives within 5 minutes, or it restarts 4 times first, the node
  switches back to the previous firmware and tells RadioHA so. The bootloader's own rollback covers a firmware that
  cannot start at all. A node on trial does not sleep.
- **Messages (port 204):** RadioHA `01` offer (size, piece size, spreading factor, SHA-256), `02` piece (number,
  bytes), `04` stop. Node `81` status (state, pieces held, pieces in all, missing runs as start + count), `82` what
  is running (8 bytes of the image hash, then 0 normal, 1 on trial, 2 went back). A status ends with one more byte, the spreading factor the node listens at;
  an offer for the firmware already being received only changes that.
- **First time:** a node must be flashed once over serial with a firmware that has this (its bootloader is rebuilt
  with rollback on). Firmware built before 12 Dec 2026 does not answer an offer.
- **Not done:** carrying on an interrupted transfer after a restart (it starts again), sending only the difference
  from the running firmware, a Home Assistant update entity, starting a compile from RadioHA, an update over ESP-NOW
  on real hardware (the code path is shared and unit-tested, the transfer itself was only run over LoRa).

## Range test with the button

`check_link()` on the node component sends a message at once with a LoRaWAN link check, and `link_test()` reports the
outcome (`LINK_WAITING`, `LINK_ANSWERED`, `LINK_NO_ANSWER`); `link_margin()` and `link_gateways()` give the answer's
details. A test that gets no answer is only a result: it does not count towards rejoining.

`esphome/radioha-espnow-range-test.yaml` uses it on a XIAO ESP32-S3 that sleeps: the BOOT button (GPIO0) wakes the
node, it reports and asks for a link check, and the user LED (GPIO21) is lit while it waits, then steady for two
seconds when RadioHA answered or blinking fast when nothing came back. RadioHA's frame log for the node shows which
gateways heard each press and how strongly.
