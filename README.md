# RadioHA

RadioHA puts sub-GHz and LoRa radio devices into Home Assistant without a cloud and without a separate server.
Cheap ESP32 boards with a radio chip act as gateways. A Home Assistant integration decodes what they hear, creates
the devices and entities, and gives you one panel to see every device, every gateway and the radio traffic itself.

It is also a complete LoRaWAN network server that runs inside Home Assistant, and it registers itself with Home
Assistant's own LoRaWAN hub (2026.11 and later) as a connection, beside ChirpStack and The Things Stack.

![The RadioHA panel, filtered to LoRaWAN devices](docs/images/devices.png)

> **Status: one person's working system, shared as it is.** Everything described here runs in one house on US915.
> It has not been packaged for HACS, has no releases, and other regions are not done. Each section says what was
> tested on real hardware and what was not.

## Contents

- [What it does](#what-it-does)
- [How it fits together](#how-it-fits-together)
- [Use cases](#use-cases)
- [A tour of the panel](#a-tour-of-the-panel)
- [LoRaWAN inside Home Assistant](#lorawan-inside-home-assistant)
- [More than one gateway](#more-than-one-gateway)
- [ESPHome nodes with no Wi-Fi](#esphome-nodes-with-no-wi-fi)
- [Firmware updates over the radio](#firmware-updates-over-the-radio)
- [History: what happened to a device, and why](#history-what-happened-to-a-device-and-why)
- [Hardware](#hardware)
- [Install](#install)
- [Repository layout](#repository-layout)
- [Tests](#tests)
- [Limits and what is not done](#limits-and-what-is-not-done)
- [Credits](#credits)
- [License](#license)

## What it does

| Area | What you get |
|---|---|
| **LoRaWAN network server** | Joins (OTAA, LoRaWAN 1.0.3), session keys, frame counters and replay checks, several gateways hearing one device counted once, adaptive data rate, a downlink queue, Class C, link checks, device profiles with payload decoders. All inside the integration. |
| **Home Assistant's LoRaWAN hub** | RadioHA registers as a connection, so its devices appear under **Settings → Connectivity → LoRaWAN** with their last uplink and the gateways that heard it. |
| **ESPHome nodes over radio** | An ESP32 with no Wi-Fi reports every sensor in its YAML over LoRa or ESP-NOW. Home Assistant creates the device and entities from a catalog the node sends. No per-sensor setup. |
| **Firmware over the radio** | Send a new ESPHome build to a LoRa or ESP-NOW node from the panel. Checked by SHA-256, run on trial, rolled back by itself if it cannot reach RadioHA. |
| **Device history** | A plain-language record per device: joins, data-rate changes, messages that were not heard, restarts, update steps, and the node's own report of what went wrong. |
| **433 MHz receive** | Lutron Caseta / Clear Connect Type A (remotes, dimmers, motion sensors, shades: state only, receive only) and WirelessTag tags, on a CC1101. |
| **433 MHz weather sensors** | AcuRite 5-in-1 (Iris) weather station on an SX1278 or CC1101 gateway. The gateway forwards raw pulse lengths; RadioHA slices and decodes them. Receive only. |
| **Raw LoRa** | Makerfabs soil-moisture sensors that broadcast plain LoRa packets. |
| **Radio tools** | Per-gateway signal for every device, link margin, an airtime sweep of the band, a live view of one channel, a LoRaWAN traffic view with a packet log, a Wi-Fi channel scan for ESP-NOW, and a library of 285 known device protocols. |

## How it fits together

```
  radio devices                gateways (ESP32 + radio)              Home Assistant
 ─────────────────            ─────────────────────────           ─────────────────────────
  LoRaWAN sensors   ─ LoRa ─▶  SX1302 concentrator        ─ UDP ─▶┐
  ESPHome LoRa node ◀──────▶   (Semtech packet forwarder)         │
                                                                  │  RadioHA integration
  ESPHome ESP-NOW   ─ 2.4 ──▶  any RadioHA gateway        ─ API ─▶│   · network server
  node              ◀──────▶   (spare Wi-Fi radio)                │   · decoders and profiles
                                                                  │   · devices and entities
  Makerfabs soil    ─ LoRa ─▶  SX127x on an ESP32         ─ API ─▶│   · sidebar panel
                                                                  │   · registers with the
  Caseta, tags      ─ 433 ──▶  CC1101 on an ESP32         ─ API ─▶┘     LoRaWAN hub
```

- **Gateways are dumb.** They tune a radio and forward raw bytes with frequency, signal strength and
  signal-to-noise ratio. ESP32 gateways run ESPHome and use its encrypted native API; the LoRaWAN concentrator
  speaks the standard Semtech UDP packet-forwarder protocol.
- **All decoding is in Home Assistant**, in Python, so a new device type never needs a gateway reflash.
- **Nothing leaves the house.** No account, no cloud, no MQTT broker, no ChirpStack.

## Use cases

Everything below runs today on the hardware listed under [Hardware](#hardware). Each one names the radio it needs.

<img src="docs/images/add-device.png" width="494" alt="The Add device dialog lists the supported systems">

### 1. Lutron Caseta: see what the bridge does not tell you (CC1101, 433 MHz)

A CC1101 gateway listens to Clear Connect Type A, the radio that Caseta remotes, dimmers, switches, shades and
motion sensors use. It only listens. Lutron's own bridge keeps doing the controlling, and RadioHA matches each radio
id to the device Home Assistant's Lutron Caseta integration already knows, so names, models and rooms fill in by
themselves.

![Caseta devices in one room, with a WirelessTag tag](docs/images/caseta-devices.png)

What that gives you that the bridge alone does not:

- **Pico button presses as Home Assistant events**, straight off the air, including press and release.
- **Motion sensors**: occupied and vacant as they are sent, plus the regular check-in, so a sensor with a dying
  battery shows up as one that stopped checking in.
- **Signal strength for every device**, so a remote or sensor at the edge of range is visible before it fails.
- **Which Pico controls what.** RadioHA works out the groups from the bridge's own broadcasts: which shades or
  lights a remote drives and what each button is set to do.
- **Radio state next to bridge state** for shades and dimmers: what the bridge reports and what was last heard on
  the air.
- **Devices the bridge does not know**, such as a remote that was never paired, still appear.

<img src="docs/images/caseta-motion.png" width="353" alt="A Caseta motion sensor"> <img src="docs/images/caseta-shade.png" width="353" alt="A Caseta shade with its Pico group">

<img src="docs/images/caseta-pico.png" width="353" alt="A Pico remote"> <img src="docs/images/caseta-dimmer.png" width="353" alt="A Caseta dimmer">

What was learned about the protocol by listening is in [docs/LUTRON_CASETA.md](docs/LUTRON_CASETA.md).

### 2. WirelessTag tags without the cloud (CC1101 or SX1278, 433 MHz)

A 433 MHz gateway set to the WirelessTag system hears Cao Gadgets tags directly: temperature and humidity
tags, motion (PIR) tags, water-leak tags, and the Tag Manager hubs themselves. Readings and battery voltage become
Home Assistant entities with no cloud account in the path.

<img src="docs/images/wirelesstag-tag.png" width="353" alt="A WirelessTag temperature and humidity tag">

A radio listens to one system at a time, so one gateway serves Caseta *or* WirelessTag. Use two gateways for both.
RadioHA only listens: acknowledging a tag or waking one, which the earlier CC1101 firmware could do, is not in the
current gateway firmware.

### 3. One gateway, retuned from Home Assistant (any ESP32 gateway)

The system, the frequency and the crystal trim of a gateway's radio are settings, not firmware. Change them on the
gateway's card and the gateway keeps them in flash. For WirelessTag, whose signal is narrow, RadioHA also keeps the
crystal trim right by itself from the frequency offset the gateway reports with each frame.

<img src="docs/images/gateway-reconfigure.png" width="370" alt="Reconfiguring the CC1101 from the gateway card">

### 4. Find out what is on the air (CC1101 or SX127x)

Tools for the question "what is that signal, and is my channel clean?":

- **Channel interference scan.** The gateway steps its radio across a band and records the level in each slice,
  and keeps the history so you can compare days.
- **Airtime sweep.** The same measurement as a chart, with the channels RadioHA listens on marked.
- **Live view of one channel.** Park on a frequency and watch 60 seconds of signal level. Every burst is listed
  with its strength and length. Bursts RadioHA decoded are named; a frame in a known format that failed its
  checksum is marked; anything else is shown as an unknown signal.
- **Export a capture** of what was seen for analysis elsewhere.

<img src="docs/images/gateway-channel-scan.png" width="370" alt="Channel interference scan on the CC1101">

![Live view of the Caseta channel, with decoded bursts named](docs/images/airtime-live.png)

### 5. Record devices RadioHA cannot decode yet (CC1101)

*Not in the current gateway firmware: capture on a parked channel was part of the CC1101 firmware before the
`radioha` component. A gateway set to on/off keying now forwards every burst it hears, and RadioHA keeps the ones
it cannot decode as raw packets in Live packets.*

The CC1101 gateway could capture the raw pulses of a burst while it is parked on a channel. The export includes them
in rtl_433's pulse format, so rtl_433's decoders can be tried on a device RadioHA has no decoder for. The Protocols
tab lists 167 device types this applies to (weather stations, thermometers, remotes, tyre sensors and more).

![Protocols a gateway can record](docs/images/protocols-record-only.png)

This is experimental: built and unit-tested, with no real device decoded this way yet. See
[docs/PULSE_CAPTURE.md](docs/PULSE_CAPTURE.md).

### 6. Makerfabs soil-moisture sensors (SX127x, raw LoRa, 915 MHz)

Makerfabs' stock LoRa soil sensors broadcast plain LoRa packets. An ESP32 with an RFM95 hears them and RadioHA
turns them into soil moisture, temperature, humidity and battery entities, with dry and wet calibration per sensor.

![A Makerfabs soil sensor with its calibration](docs/images/makerfabs-soil.png)

### 7. Commercial LoRaWAN sensors with no network server to run (SX1302 gateway)

Any gateway running the standard packet forwarder, pointed at Home Assistant. Devices join, are decoded by a
profile and become entities. See [LoRaWAN inside Home Assistant](#lorawan-inside-home-assistant).

**YoLink sensors, decoded in the house.** YoLink devices are LoRaWAN, but they join once at the factory and then
speak only to YoLink's own hub and cloud, so an ordinary network server never sees them join and cannot read them.
RadioHA reads them anyway: a [browser tool](https://sweitzja.github.io/radioha/yolink/) pulls a sensor's own keys
over a USB-serial console, RadioHA adopts it as a LoRaWAN 1.1 device from those keys, and its reports become Home
Assistant entities with no YoLink account in the path.

### 8. Your own battery or solar sensors with ESPHome (SX1276 or SX1262 LoRa, or ESP-NOW)

Write an ordinary ESPHome YAML with sensors in it, leave Wi-Fi out, and the node reports over LoRaWAN or ESP-NOW.
See [ESPHome nodes with no Wi-Fi](#esphome-nodes-with-no-wi-fi).

### 9. Update those nodes without fetching them (LoRa or ESP-NOW)

See [Firmware updates over the radio](#firmware-updates-over-the-radio).

### 10. Work out why a device dropped off (LoRaWAN)

See [History](#history-what-happened-to-a-device-and-why).

### 11. Place gateways and nodes (all radios)

- **Signal by gateway** on every device page shows which gateways hear it and how well, and which cannot (wrong
  radio).
- **Link margin** as a Home Assistant sensor per LoRa and ESP-NOW device, so you can alert before a device drops.
- **Range test with a button** on an ESPHome node: press it, and an LED says whether RadioHA answered.
- **Wi-Fi channel scan** on each gateway, to put ESP-NOW nodes on a quiet channel.

### 12. See everything at once (all radios)

**Live packets** lists every packet from every gateway as it arrives, with the copies heard by several gateways
merged into one row. **LoRaWAN traffic** adds totals, airtime and channel load, including devices on other
people's networks.

![Live packets from three radio systems at once](docs/images/live-packets.png)

## A tour of the panel

RadioHA adds a sidebar panel. Its tabs:

### Devices

Every device RadioHA has heard, with its system, state, last activity and signal. Click a row for its page:
status, actions, signal at each gateway, recent packets, and for LoRaWAN devices the profile, history, frame log,
command queue and firmware.

<img src="docs/images/device.png" width="353" alt="A LoRaWAN device page"> <img src="docs/images/firmware-signal.png" width="353" alt="Firmware and signal by gateway">

**Link margin** says how far the last report was from being lost, at the gateway with the most to spare. Under
5 dB the device is about to drop out.

### Gateways

One card per gateway and per radio: what it is tuned to, what it last heard, packet counts, and tools to
reconfigure it from Home Assistant without reflashing. ESP-NOW radios get a Wi-Fi channel scan so nodes can be put
on a quiet channel.

![Gateways](docs/images/gateways.png)

### Protocols

Every radio protocol RadioHA knows of and what the gateways you have can do with each: decoding now, could record
only, needs another radio, or no decoder yet. The list of 285 comes from the device library (see
[Credits](#credits)).

![Protocols](docs/images/protocols.png)

### Airtime

How busy each slice of the band is, measured by a gateway's own radio, with markers for the channels RadioHA
listens on. Click a bar to pin a frequency and watch it live. Details: [docs/AIRTIME_LIVE.md](docs/AIRTIME_LIVE.md).

![Airtime sweep](docs/images/airtime.png)

### LoRaWAN traffic

Everything every LoRaWAN gateway heard and sent: uplinks and downlinks over 1, 6 or 24 hours coloured by spreading
factor, counted in packets or airtime, the busiest devices, the load on each channel, signal histograms, and a
packet log whose rows open to show the frame taken apart. Devices on other people's networks are included. The log
can be filtered, paused and downloaded as CSV.

![LoRaWAN traffic](docs/images/lorawan-traffic.png)

### Live packets

A running list of everything received, decoded or not, so an unknown device is still visible. Shown under
[use case 12](#12-see-everything-at-once-all-radios).

## LoRaWAN inside Home Assistant

RadioHA is the network server. A gateway running the Semtech UDP packet forwarder points at Home Assistant, and
RadioHA does the rest:

- **Joining.** A device that asks to join appears under **LoRaWAN joins**. Approve it with its AppKey, or add it
  ahead of time from the DevEUI and AppKey on its label.
- **Several gateways.** When more than one hears a transmission, RadioHA counts it once and answers through the
  gateway that heard it best. See [More than one gateway](#more-than-one-gateway).
- **Adaptive data rate.** After ten messages RadioHA raises a device's data rate when the signal leaves room, one
  step per 3 dB.
- **Commands.** A queue of downlinks per device (port and bytes, confirmed or not), sent one per uplink, or at once
  for a Class C device.
- **Frames and commands.** A per-device log of recent uplinks, downlinks and joins with counters, ports, MAC
  commands and which gateways heard them.
- **Profiles.** A profile turns a device's bytes into entities and can define settings that are sent as downlinks.
  Built in: Makerfabs AgroSense sensors, Qingping CGP22LH, Seeed SenseCAP S210x, and catalog entries for Dragino
  and Milesight devices that link to the vendor's own decoder. You can paste in a The Things Stack or ChirpStack
  JavaScript formatter and test it against real bytes before saving. Formatters run in a sandbox with no access to
  the host. Details: [docs/lorawan-device-profiles.md](docs/lorawan-device-profiles.md).

![The LoRaWAN profile library](docs/images/profiles.png)

### Home Assistant's own LoRaWAN hub

Home Assistant 2026.11 added a LoRaWAN hub with pluggable connections. RadioHA registers as one
([`ha_lorawan.py`](custom_components/radioha/ha_lorawan.py)), so the same devices show up in Home Assistant's own
view. On an older Home Assistant this part is skipped and everything else works.

![Home Assistant's LoRaWAN page](docs/images/ha-lorawan.png)
![RadioHA listed as the connection](docs/images/ha-connections.png)

What this shows is a third kind of connection: not a bridge to an external server, but a network server that lives
in Home Assistant, with packet-forwarder gateways as its only hardware. RadioHA still decodes and creates the
entities itself, and does not yet accept commands from the hub.

## More than one gateway

One gateway covers what one antenna can hear. RadioHA is built so that covering more ground means adding a
gateway and nothing else: no device is tied to a gateway, and no device needs to be told that a new one exists.

### How several gateways behave as one

- **One transmission, counted once.** When several gateways hear the same packet, RadioHA merges the copies into
  one report and keeps each gateway's signal reading. This holds for every system: LoRaWAN, ESP-NOW, raw LoRa,
  Caseta and WirelessTag. For LoRaWAN it waits 0.2 seconds for the copies to arrive (no wait with a single
  gateway); the same bytes from another gateway within 1.5 seconds are one transmission.
- **The best gateway answers.** A join accept, acknowledgement, queued command or data-rate request goes out
  through the gateway that heard the device best (signal-to-noise ratio first, signal strength to break a tie).
  If that gateway cannot transmit, RadioHA tries the next-best one while the device's receive window is still open.
- **Devices roam without knowing it.** A LoRaWAN device broadcasts; whichever gateways are in range pick it up. Move
  a sensor to the far end of the garden and the gateway out there simply becomes the one that answers.
- **Data rate follows the best path.** Adaptive data rate uses the best signal-to-noise ratio any gateway reported
  for each message, so a device near a new gateway is moved to a faster rate, which shortens its transmissions and
  saves battery.
- **Channels cover every gateway.** The channel list sent to a device at join covers the sub-bands of all
  configured gateways, so a device is never limited to channels only one of them listens to.
- **Any gateway can take a join.** A join request can be approved whichever gateway heard it.

### Managing them

Every gateway is on the **Gateways** tab with the same card: online or not, its radios, what each is tuned to,
packets, devices heard in the last hour and its last packet.

<img src="docs/images/lorawan-gateway-card.png" width="370" alt="A LoRaWAN gateway's card with its statistics">

- **ESP32 gateways** (CC1101, SX127x) are ESPHome devices. Their radio settings are changed from the card and
  saved on the gateway, and their firmware is updated through ESPHome as usual.
- **LoRaWAN gateways** are added from the panel with **Add a gateway**, each with a name and channel plan;
  **Rename or change plan** and **Remove** are on the card and need no restart. A gateway that sends to Home
  Assistant without having been added shows as a **pending** badge on the Gateways tab, where it can be added
  or ignored; nothing it hears is used until then. **Change reply power** sets the power RadioHA asks that gateway to answer with. The card shows the packet
  forwarder's own counts for the last 24 hours (received, passed on, sent), an hourly chart, when it last reported
  and what share of its reports RadioHA acknowledged, which tells a dead radio apart from a dead network link.
- **Different radios side by side.** A device page lists every gateway and says which ones cannot hear that device
  at all because they carry the wrong radio, so a silent gateway is not mistaken for a coverage gap.

### Monitoring coverage

- **Signal by gateway** on each device page: current and average signal at every gateway that hears it, how long
  ago, and how many copies each has delivered. A device heard by one gateway only has no fallback.

  <img src="docs/images/signal-three-gateways.png" width="353" alt="One node heard by three gateways">

- **Link margin** per device, as a Home Assistant sensor, taken at the gateway with the most to spare. Alert on it
  to catch a device before it drops out.
- **The weakest link** in the whole system is on the panel's top row.
- **Which gateway heard each packet** is in Live packets, in each device's frame log, and in the LoRaWAN traffic
  log, with each gateway's signal.
- **Hand-over in the History.** When a device comes back after an outage, RadioHA says which gateway heard it best
  before and which does now, and when the earlier gateway was last heard from. "Gateway A went down, the device
  slowed to SF9 and is now reaching gateway B" is one line.
- **Gateway outages.** An ESP32 gateway that drops off shows as unavailable in Home Assistant like any ESPHome
  device, so ordinary automations can alert on it.

### Scaling beyond one gateway's range

1. **Find the gap.** Look for devices with a low link margin, or use the range-test button on an ESPHome node and
   walk it out until RadioHA stops answering.
2. **Add a gateway there.** It needs power and a network path to Home Assistant (Wi-Fi or Ethernet), nothing else.
   For LoRaWAN, use **Add a gateway** on the Gateways tab; for an ESP32 gateway, add it to Home Assistant through ESPHome.
3. **Leave the devices alone.** They are picked up by the new gateway on their next message. Within ten messages
   adaptive data rate has re-measured them.

Things to plan for:

- **Keep LoRaWAN gateways on the same sub-band** unless you want more channels. Gateways on different sub-bands
  work, and devices are told about all of them, but a device then reaches a given gateway only on some of its
  messages.
- **ESP-NOW nodes and gateways must share a Wi-Fi channel.** A gateway on Wi-Fi follows its access point's channel,
  so gateways on access points with different channels cannot all hear the same node. Fix the access points'
  channel, or wire the gateways.
- **A CC1101 or SX127x listens to one system on one frequency.** A second gateway on the same system extends
  coverage; a second gateway on another system adds that system. One board carrying several radios is designed
  ([docs/GATEWAY_DESIGN.md](docs/GATEWAY_DESIGN.md)) but not built.
- **A gateway cannot hear while it transmits.** A firmware update keeps one gateway busy sending; with a second
  gateway in range, other devices are still heard during it.
- **Remote sites.** The packet forwarder speaks plain UDP with no authentication, so a gateway at another site
  should reach Home Assistant over a VPN, not an open port.
- **Capacity.** An SX1302 gateway listens on eight channels at once, far more than a house needs. The ceiling in
  practice is airtime: sensors that report often at a slow data rate fill a channel. The LoRaWAN traffic tab shows
  airtime per device and load per channel.
- **Home Assistant is the one network server.** More gateways add coverage, not redundancy for Home Assistant
  itself. While it restarts nothing is answered, on any gateway.

What has been tested: three gateways hearing one ESP-NOW node at once, with merging and the answering gateway
chosen by signal, runs here every day. Only one LoRaWAN concentrator is installed in this house, so merging and
fallback between several LoRaWAN concentrators, and the hand-over wording in the History, are covered by unit tests
only.

## ESPHome nodes with no Wi-Fi

Two ESPHome external components let an ESP32 report over radio instead of Wi-Fi. Both find every sensor, binary
sensor and text sensor in the YAML by themselves and describe them to RadioHA in a catalog, so the device and its
entities appear in Home Assistant with names, units and device classes and no extra setup.

- **`radioha_lorawan`** makes the node a real LoRaWAN Class A device. With a `lora:` block it drives an
  SX1276/RFM95 or SX1262 itself (US915); without one it carries the same LoRaWAN messages over ESP-NOW to any RadioHA gateway
  on the same Wi-Fi channel.
- **`radioha_reporter`** is the simpler one-way reporter over ESP-NOW or raw LoRa with a per-node key.

What `radioha_lorawan` does:

- **One-click joining with no key to type.** A node with no `app_key` starts on a well-known open key. RadioHA
  shows it for approval; once approved, the two agree a private key over the air (Curve25519) and the node keeps it
  in flash.
- **Adaptive data rate both ways.** The node joins at SF9 for reach, RadioHA raises it when the signal allows, and
  the node slows itself down when a link check goes unanswered.
- **Deep sleep.** The session survives sleep, resets and a flat battery. A wake at SF7 takes about 5 seconds.
- **Self-paced reporting.** The example node picks its report interval from its battery voltage: every minute in
  the sun, hourly when the battery is low.

Minimal node (see [`esphome/radioha-senselora-soil.yaml`](esphome/radioha-senselora-soil.yaml) for a full one):

```yaml
external_components:
  - source:
      type: local
      path: components          # the esphome/components folder of this repository
    components: [radioha_lorawan]

spi:                            # pins of the Makerfabs SenseLora board
  clk_pin: GPIO12
  mosi_pin: GPIO11
  miso_pin: GPIO13

radioha_lorawan:
  update_interval: 5min
  lora:
    cs_pin: GPIO4
    rst_pin: GPIO5
    power_pin: GPIO21           # switches the LoRa module's supply on this board

sensor:
  - platform: internal_temperature
    name: Chip temperature
```

Full reference, message formats and measurements: [docs/ESPHOME_RADIO.md](docs/ESPHOME_RADIO.md).

## Firmware updates over the radio

A node with `radioha_lorawan` can be given new firmware from its device page. Nothing is added to the YAML.

1. Compile the node in ESPHome Device Builder, then press **Get the build from Device Builder**, or choose an
   `.ota.bin` file.
2. The offer rides on RadioHA's answer to the node's next message, so a sleeping node starts at its next report.
3. The node listens without pause while RadioHA sends numbered 200-byte pieces. When nothing has arrived for
   4 seconds the node says which pieces are missing and RadioHA sends those.
4. The node reads the image back from flash and compares its SHA-256 with the offer before switching.
5. The new firmware runs **on trial**. It is kept once a genuine answer from RadioHA arrives. If none arrives in
   5 minutes, or it restarts 4 times first, the node goes back to the old firmware and says so.

| Speed | Spreading factor | Time per 100 KB | Extra reach |
|---|---|---|---|
| Fast | SF7 | about 2 min | |
| Medium | SF8 | about 4 min | 2.5 dB |
| Slow | SF9 | about 7 min | 5 dB |
| Slowest | SF10 | about 12 min | 7.5 dB |

**Automatic** picks the fastest speed the node's signal allows and slows down when pieces are lost. You can also
change speed by hand part-way through.

Measured: a 386 KB image sent to a node outdoors at about -95 dBm took 16 minutes. It started at SF7, 1,180 of
1,931 pieces arrived, RadioHA slowed to SF8 by itself, and the rest arrived over four passes. On the bench at
close range the same size took 8 min 20 s with one piece lost.

<img src="docs/images/history-update.png" width="353" alt="History entries during a firmware update">

Pieces are ordinary LoRaWAN messages, encrypted and signed with the node's session keys. A node has to be flashed
once over serial with a firmware that includes this before it can take updates by radio.

## History: what happened to a device, and why

A sleeping radio node keeps no log you can read, so RadioHA keeps one for it. Each LoRaWAN device page has a
History list (the last 100 entries, kept across restarts of Home Assistant). Problems also go to the Home Assistant
log as warnings.

RadioHA records what it can see from its side: joins and rejoins, data rate raised, a device that slowed itself,
messages that were not heard (from gaps in the uplink counter), restarts, and each step of a firmware update.

RadioHA's own nodes add their side of the story. A node keeps a small record through sleep and resets, and sends it
as one 20-byte message the moment RadioHA answers again: how many checks went unanswered, the data rate before and
now, whether it had to join again, how long it went without an answer, the signal it now hears, and why it last
restarted. RadioHA combines that with what it saw itself and writes one line, for example:

> Back in contact after 2 min without an answer. The device says: 1 check went unanswered, it slowed from SF7 to
> SF8, it now hears the gateway at -50 dBm, SNR 7 dB. RadioHA heard 0 of the 1 message it sent in that time. Home
> Assistant started 56 s ago, inside that time, and hears nothing while it is down.

<img src="docs/images/history-outage.png" width="353" alt="History entries after an outage">

The line tells apart the cases that otherwise look the same: the messages never reached a gateway, they arrived but
the answers were lost, Home Assistant was down, or the device moved from one gateway to another (with when the
earlier gateway was last heard from).

## Hardware

What this was built and run on. Other boards with the same chips should work with pin changes.

| Role | Board | Radio | Firmware in this repository |
|---|---|---|---|
| 433 MHz gateway (on/off keying, FSK) | ESP32-S3 with W5500 Ethernet | CC1101 | [`esphome/radioha-gateway.yaml`](esphome/radioha-gateway.yaml) |
| 433 MHz gateway (on/off keying, FSK, LoRa) | LilyGO T3 V1.6.1 (LoRa32, 433 MHz) | SX1278 | [`esphome/radioha-lilygo-433.yaml`](esphome/radioha-lilygo-433.yaml) |
| 915 MHz gateway (LoRa, FSK, on/off keying) | LilyGO T3 V1.6.1 (LoRa32, 868/915 MHz) | SX1276 | [`esphome/radioha-lilygo-915.yaml`](esphome/radioha-lilygo-915.yaml) |
| 915 MHz gateway (LoRa, FSK) | Seeed XIAO ESP32-S3 | RFM95W (SX1276) | [`esphome/radioha-makerfabs.yaml`](esphome/radioha-makerfabs.yaml) |
| 915 MHz gateway (LoRa). Built, not yet run on the board. | Heltec WiFi LoRa 32 V4 | SX1262 | [`esphome/heltec-v4/radioha-heltec-v4-gateway.yaml`](esphome/heltec-v4/radioha-heltec-v4-gateway.yaml) |
| LoRaWAN gateway | LilyGO T-SX1302 | SX1302, 8 channels | Not here: any gateway running the Semtech UDP packet forwarder |
| LoRaWAN node with a debugging screen | Heltec WiFi LoRa 32 V4 | SX1262 | [`esphome/heltec-v4/`](esphome/heltec-v4/) |
| Solar LoRaWAN node | Makerfabs SenseLora Soil Moisture (SLSM003) | SX1276 | [`esphome/radioha-senselora-soil.yaml`](esphome/radioha-senselora-soil.yaml) |
| ESP-NOW node | Any ESP32-S3 dev board | built-in Wi-Fi radio | [`esphome/radioha-espnow-node.yaml`](esphome/radioha-espnow-node.yaml) |

Every ESP32 gateway also listens for ESP-NOW nodes with its Wi-Fi radio. Board notes for the solar node, read from
the maker's schematic: [docs/MAKERFABS_SENSELORA_SOIL.md](docs/MAKERFABS_SENSELORA_SOIL.md).

## Install

RadioHA is not in HACS. Install it by hand.

### The integration

1. Copy `custom_components/radioha` into the `custom_components` folder of your Home Assistant configuration.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → RadioHA.** There is nothing to fill in.
4. **RadioHA** appears in the sidebar.

Built and run on Home Assistant 2026.12. The LoRaWAN hub registration needs 2026.11 or later.

### A LoRaWAN gateway

On the **Gateways** tab choose **Add a gateway** and follow the steps:

1. The wizard shows the server address and port to enter on the gateway's own settings page (Semtech UDP packet
   forwarder, port 1700 both ways).
2. RadioHA listens, and lists the gateway as soon as it sends anything. Pick it; there is no EUI to type.
3. Give it a name and choose its channel plan. It is in use at once, with no restart.

A gateway that is already sending to Home Assistant shows as a **pending** badge on the Gateways tab and can be
added or ignored from there. Only US915 has been used.

RadioHA listens on UDP port 1700 on every address. To change that, add this to `configuration.yaml` and restart:

```yaml
radioha:
  lorawan:
    bind: 192.0.2.10         # address Home Assistant listens on
    port: 1700
```

Gateways listed under `gateways:` by an older version are taken over once and can then be deleted from the file.

### An ESP32 gateway

Every ESP32 gateway runs the same ESPHome component, `radioha`. A board's YAML names its radio chip and pins and
nothing else:

```yaml
external_components:
  - source: github://sweitzja/radioha@main
    components: [radioha]

spi: {clk_pin: GPIO5, miso_pin: GPIO19, mosi_pin: GPIO27}

radioha:
  chip: sx1278        # or sx1276, sx1262, cc1101
  cs_pin: GPIO18
  rst_pin: GPIO23
  dio0_pin: GPIO26
  data_pin: GPIO32    # for on/off keying
```

Flash it with ESPHome, add the device to Home Assistant through the ESPHome integration, and allow it to perform
Home Assistant actions. RadioHA finds the gateway by itself, and **Listen for** on its card offers every system the
chip can receive. Choosing one sends the gateway its frequency, signal type and radio settings; the gateway sends
back raw pulses, bytes or packets and RadioHA decodes them. The firmware holds no device knowledge, so a new device
type is an update of the integration only. Options, the settings RadioHA sends and what comes back:
[docs/GATEWAY_COMPONENT.md](docs/GATEWAY_COMPONENT.md). Background: [docs/GATEWAY_DESIGN.md](docs/GATEWAY_DESIGN.md).

### An ESPHome node

Copy `esphome/components/` beside your node's YAML (or point `external_components` at this repository), start from
one of the example YAML files, and flash it once over USB or serial. With no `app_key` it shows up under
**LoRaWAN joins** for one-click approval. Built with ESPHome 2025.12.2 and 2026.11.3.

### Names for devices Home Assistant cannot name

Some devices carry only a number. An optional `radioha_seed.json` in the Home Assistant configuration folder gives
them names and areas. See [`radioha_seed.example.json`](radioha_seed.example.json).

## Repository layout

| Path | What is in it |
|---|---|
| `custom_components/radioha/` | The Home Assistant integration: network server, decoders, profiles, entities, and the panel (`frontend/radioha-panel.js`, one file, no build step) |
| `esphome/` | Gateway and node YAML, the `radioha_lorawan` and `radioha_reporter` components, and helper headers |
| `docs/` | Design notes and protocol references. Some are working notes written during development and say so |
| `library/`, `tools/` | The device library and the script that builds it; SDR survey and signal-identification scripts |
| `tests/` | Unit tests for the Python side |

Useful starting points in `docs/`:

- [ESPHOME_RADIO.md](docs/ESPHOME_RADIO.md): nodes, LoRaWAN over LoRa and ESP-NOW, firmware updates, history, message formats
- [lorawan-device-profiles.md](docs/lorawan-device-profiles.md): profiles and payload formatters
- [LORA_GATEWAY.md](docs/LORA_GATEWAY.md): the raw LoRa gateway and the network-server tools
- [LUTRON_CASETA.md](docs/LUTRON_CASETA.md): what was learned about Clear Connect Type A by listening
- [PACKET_DECODING.md](docs/PACKET_DECODING.md) and [DEVICE_LIBRARY.md](docs/DEVICE_LIBRARY.md): other sub-GHz protocols
- [AIRTIME_LIVE.md](docs/AIRTIME_LIVE.md), [PULSE_CAPTURE.md](docs/PULSE_CAPTURE.md): the radio tools

## Tests

```
python -m unittest discover -s tests
```

121 tests. The tests need no Home Assistant install. Six report errors in a bare checkout: four need the
`quickjs-ng` package (the formatter sandbox), and two replay radio recordings that are not in the repository.

## Limits and what is not done

- **US915 only.** Channel plans, receive windows and data rates for other regions are not written.
- **LoRaWAN 1.0.3, OTAA, Class A and C.** No 1.1, no ABP, no roaming, no multicast.
- **Not packaged.** No HACS entry, no releases, no version policy. The panel is one large JavaScript file.
- **Home Assistant is the network server.** While it restarts, nothing is heard and nothing is answered. Nodes
  ride that out (they slow down, then rejoin if they must), and the history says so afterwards.
- **433 MHz is receive only** for Lutron. RadioHA mirrors state and does not control anything. For WirelessTag the
  gateway firmware has experimental transmit actions (acknowledge and wake) that are off by default; the
  acknowledgement did not work in testing.
- **A CC1101 listens to one system at a time.** Sweeps and scans pause reception for a few seconds.
- **Commands from Home Assistant's LoRaWAN hub are refused**; use RadioHA's own command queue.
- **Tested in one house.** Gateway hand-over wording in the history and firmware updates over ESP-NOW have only
  been unit-tested. An interrupted firmware transfer starts again from the beginning.
- **Protocol notes in `docs/` are research.** They come from listening to one installation and are marked where
  something is a guess.

## Credits

- The device library ([docs/DEVICE_LIBRARY.md](docs/DEVICE_LIBRARY.md), `library/devices.json`) lists the decoders
  of [rtl_433](https://github.com/merbanan/rtl_433) (GPL-2.0): device names, frequencies and field names only, no
  code.
- Dragino, Milesight and Seeed SenseCAP catalog entries point at each vendor's published decoders, pinned to a
  revision. Their code is not copied here.
- Built on [Home Assistant](https://www.home-assistant.io/) and [ESPHome](https://esphome.io/).

## License

Copyright 2026 the RadioHA authors. Licensed under the [Apache License, Version 2.0](LICENSE).

The device library data derived from rtl_433 stays under that project's terms (see Credits).

RadioHA is not affiliated with or endorsed by Lutron, Cao Gadgets, Makerfabs, LilyGO, Semtech or the LoRa Alliance.
Names are used only to say what the software works with.
