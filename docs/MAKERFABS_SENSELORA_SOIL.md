# Makerfabs SenseLora Soil Moisture (SLSM003)

Hardware notes for the solar LoRa soil sensor, read from Makerfabs' own Eagle schematic (board V1.0) and factory
firmware. Chip behaviour comes from datasheet figures found through distributor copies, not the makers' originals, so
treat those numbers as research, not fact, until checked on a real board. Nothing here has been measured.

Sources:

- Wiki: <https://wiki.makerfabs.com/SenseLora_Soil_Moisture.html>
- Product page: <https://www.makerfabs.com/senselora-soil-moisture.html>
- Schematic, board file and firmware: <https://github.com/Makerfabs/SenseLora-Soil-Moisture>

## Summary

An ESP32-S3 with an SX1276 LoRa module, a single lithium cell, and a solar charger that tracks the panel's maximum
power point. It is sold sealed (IP68) with a 1000 mAh cell and a 6 V panel (the product page says "6W", which looks
like a typo). The power side is good for a solar node. Expansion is limited: only two GPIO reach a connector.

## Parts

| Ref | Part | Role |
|---|---|---|
| U1 | ESP32-S3-WROOM-1 | Controller, Wi-Fi and Bluetooth |
| U2 | RFM95-style module (SX1276), 868 or 915 MHz | LoRa radio |
| U5 | CN3791 | Solar charger for one lithium cell, 4.2 V |
| U6 | ME6217C33 | 3.3 V regulator for the ESP32 |
| Q6, Q7 | P-channel MOSFET with AO3400 driver | Switches 3.3 V to the LoRa module |
| Q1, D1, D2, L1 (10 µH), R16 (0.1 Ω) | Charger power stage | |
| S1 | Slide switch | Between the battery and the regulator |
| J2 | JST 2.0 mm, 2-pin | Solar panel |
| J3 | JST 2.0 mm, 2-pin | Battery |
| J6 | 3-way screw terminal | Soil probe |
| J1 | 6-pin header | Programming: power, ground, TX, RX, GPIO0, EN |
| CHRG (red), DONE (green) | LEDs on the charger | |
| STA (orange) | LED on GPIO17 | |
| WIFI, FLASH, RST | Buttons | |

There is no USB connector and no USB-serial chip. Program it through J1 with an external USB-serial adapter. The
ESP32-S3's native USB lines come out on two test pads only.

## GPIO map

| GPIO | Connected to | Notes |
|---|---|---|
| 0 | FLASH button, J1 | 10k pull-up; boot mode |
| 1 | WIFI button | 10k pull-up; low when pressed; can wake the chip from deep sleep |
| 4 | LoRa NSS (chip select) | 100k pull-up to the switched LoRa supply |
| 5 | LoRa RESET | |
| 6 | LoRa DIO0 | 100k pull-up to the switched LoRa supply |
| 7 | LoRa DIO1 | Through R19, which is **not fitted** |
| 9 | Soil probe analogue input, J6 pin 3 | 100 nF to ground (C3) |
| 11 | LoRa MOSI | |
| 12 | LoRa SCK | |
| 13 | LoRa MISO | |
| 14 | Battery voltage | Half the battery voltage; see below |
| 15 | LoRa DIO2 | Through R20, which is **not fitted** |
| 17 | STA LED | On when low |
| 18 | Nothing | Routed to an unconnected net |
| 19, 20 | USB D−, D+ | Test pads only |
| 21 | LoRa power switch | High = LoRa module powered |
| 43, 44 | Serial TX, RX | J1 |
| 48 | Soil probe drive, J6 pin 1 | See "Soil probe" |
| EN | RST button, J1 | 10k pull-up, 100 nF |

J6: pin 1 = GPIO48, pin 2 = ground, pin 3 = GPIO9.

### Programming header (J1)

Six holes in a row at 2.54 mm pitch, on the edge of the board beside the RST and FLASH buttons. The board file puts
the labels on the bottom silkscreen, in this order:

| Pad | Label | Connected to |
|---|---|---|
| 1 | VCC | Regulator input, after the slide switch (battery voltage, not 3.3 V) |
| 2 | GND | Ground |
| 3 | TXD | ESP32 TXD0 (GPIO43); connect to the adapter's RX |
| 4 | RXD | ESP32 RXD0 (GPIO44); connect to the adapter's TX |
| 5 | IO0 | GPIO0; hold low at reset for the bootloader |
| 6 | RESET | EN; pull low to reset |

Pad 1 feeds the 3.3 V regulator, so an adapter's 5 V or 3.3 V pin can power the board through it. With the slide
switch on, pad 1 is also tied to the battery, so do not feed 5 V there with a battery connected and the switch on.
The serial lines are 3.3 V logic. IO0 and RESET match the two signals an auto-reset adapter drives (DTR and RTS
through its transistor pair); with a plain adapter, hold FLASH and tap RST instead.

Other test pads: `3V3`, `GND`, `VI` (regulator input), and `D+` / `D-` (GPIO20 / GPIO19, native USB).

### Soil probe

The probe is capacitive. The schematic names the drive net `IO48_PWM`. The factory firmware starts an I2S output at
48 kHz, 16-bit stereo, with its bit clock on GPIO48 (about 1.5 MHz), and there is no audio part on the board. The
reading taken as fact here is that the bit clock is the square wave that excites the probe, and GPIO9 reads the
resulting level with a 12-bit ADC. That is an inference from the net name and the firmware, not something Makerfabs
states. The firmware's other two I2S pins (GPIO45 and GPIO47) connect to nothing.

The firmware reports the raw ADC count. It does not convert to a moisture percentage.

## Power path

```
Solar J2 ── CN3791 buck charger ──┬── Battery J3
                                  │
                                  └── S1 slide switch ── ME6217 3.3 V ──┬── ESP32-S3
                                            │                           └── Q6 (GPIO21) ── LoRa module
                                            └── 100k / 100k divider ── GPIO14
```

The charger sits on the battery side of the slide switch, so the cell charges whether the node is switched on or off.

## How charging works

Everything about charging is done by the CN3791 on its own. The ESP32 takes no part in it.

| Setting | Value | Where it comes from |
|---|---|---|
| Panel operating voltage | about 4.8 V | MPPT pin held at 1.205 V; divider R14 300k over R15 100k |
| Maximum charge current | about 1.2 A | 120 mV across R16, 0.1 Ω |
| Full-charge voltage | 4.2 V | Fixed in the chip |
| Trickle charge | below about 2.8 V, at about 0.2 A | 66.5 % of 4.2 V; 17.5 % of full current |
| Charge finished | current falls to about 0.19 A | 16 % of full current |
| Recharge starts | battery falls to about 4.0 V | 95.5 % of 4.2 V |
| Charger asleep | panel voltage near or below battery voltage | Draws about 15 µA from the battery |

How a day goes:

1. **Sun comes up.** Once the panel is a few hundred millivolts above the battery, the charger wakes.
2. **Power tracking.** The charger pulls as much current as it can while holding the panel at about 4.8 V. In weak
   light that means a small charge current rather than a collapsed panel. This is a fixed-voltage method: it suits a
   panel whose best operating point is near 5 V, such as a 6 V panel, and it does not adapt to a different panel.
3. **Constant current, then constant voltage.** Up to 1.2 A until the cell reaches 4.2 V, then the current tapers.
4. **Finished.** When the current tapers to about 0.19 A the charger stops and lights DONE. It starts again if the
   cell drops to about 4.0 V.
5. **Dark.** The charger sleeps and does not discharge the cell back into the panel, beyond the 15 µA above.

Points to watch:

- **1.2 A into a 1000 mAh cell** is a 1.2C charge rate, above the usual 0.5C to 1C guidance. In practice a small 6 V
  panel will rarely supply that much, so the panel is the real limit. A larger panel or a bench supply on J2 would
  reach it.
- **No temperature sensing.** Nothing stops charging below freezing or in a hot enclosure.
- **No battery protection on the board.** There is no over-discharge or over-current cut-off part in the schematic.
  Protection has to come from the cell's own protection circuit, if it has one.

## How the node knows the battery state

It knows one thing: the battery voltage.

- **Measurement.** GPIO14 sees half the voltage after the slide switch, through R3 and R10 (100k each) with a 100 nF
  filter. The factory firmware computes `3.3 × ADC / 4096 × 2`. That uses no ADC calibration, so expect an error of
  a tenth of a volt or so; `analogReadMilliVolts`, or ESPHome's ADC sensor with 12 dB attenuation, does better.
- **Reported as.** A `bat` field in volts in each LoRa message, for example
  `{"ID":"SoilM01","COUNT":28,"SLEEP":3600,"bat":3.13,"ADC":918.00}`.
- **Not known to the ESP32:** whether it is charging, whether charging has finished, the panel voltage, and the
  charge current. CHRG and DONE drive only their LEDs. There is no fuel gauge.
- **Not done by the factory firmware:** no percentage, no low-battery cut-off, no longer sleep when the battery is
  low. It keeps waking and transmitting until the regulator can no longer hold 3.3 V.

What can be worked out from voltage alone:

| Sign | Meaning |
|---|---|
| Voltage rising through the day | The panel is charging the cell |
| Sitting at about 4.2 V | Charged, or still charging at the top |
| About 3.7 V | Roughly half |
| Below about 3.4 V | Nearly empty; the node should sleep longer or stop |

Charge state could be added by wiring the charger's CHRG and DONE pins (open-drain, pulled up to the panel voltage
through the LEDs) to spare GPIO through a level-safe arrangement, or by adding a divider from the panel to an ADC
pin. Neither exists on the board as built.

## Idle drain

| Source | Current | Confidence |
|---|---|---|
| Battery divider, always connected | about 20 µA | From resistor values |
| CN3791 asleep | about 15 µA | Distributor copy of the datasheet |
| ME6217 regulator | about 100 µA typical | One Microne document; not confirmed |
| ESP32-S3 module in deep sleep | about 10 µA | Typical for the module |
| LoRa module | 0 when GPIO21 is low | Its supply is switched off |

That suggests somewhere around 150 µA asleep, with the regulator the largest part. Measure it before relying on it.

## Factory firmware behaviour

- **Radio:** SX1276 through RadioLib 4.6.0, 868.0 MHz in the published source, 125 kHz bandwidth, spreading factor
  12, coding rate 4/6, 20 dBm, 8-symbol preamble. Plain LoRa, not LoRaWAN.
- **Cycle:** wake, power the LoRa module, wait 5 s, read probe and battery 15 times at 2 s intervals, transmit on the
  last reading, then deep sleep on a timer. Default interval 3600 s.
- **Setup:** hold the WIFI button within 3 s of power-on to start a Wi-Fi access point with a page at 192.168.4.1
  for the sensor name and interval, stored in NVS.
- **Wake:** timer only. The button is not set as a wake source, although GPIO1 could be one.

## Use as a general solar node

- **Spare pins:** GPIO48 and GPIO9 on the screw terminal once the probe is removed. GPIO9 has 100 nF to ground,
  which is fine for an analogue input but blocks I2C or 1-Wire unless C3 is removed. GPIO19 and GPIO20 are on test
  pads. GPIO18 is free at the module but has no pad.
- **LoRaWAN:** DIO1 is not connected as built. Fit a link in place of R19 to route it to GPIO7, or use a stack that
  works from DIO0 alone.
- **Sensor power:** there is no switched supply for external sensors. Only the LoRa module is switched.
- **Programming:** J1 with a USB-serial adapter, board type "ESP32S3 Dev Module".

## RadioHA firmware

`esphome/radioha-senselora-soil.yaml` replaces the factory firmware with an ESPHome LoRaWAN node (details in
`ESPHOME_RADIO.md`, "LoRaWAN over a LoRa radio"). It wakes, reports and deep-sleeps; a wake takes about 4 s.

- **Sensors:** Soil moisture (%), Battery (%), Battery voltage (V), and as diagnostics Soil probe raw and Report
  interval (s). RadioHA adds radio signal, link margin, last seen and the longest interval the node announced.
- **Report interval:** chosen at every wake from the battery voltage: 60 s at 4.05 V or more (full, or on charge in
  the sun), 120 s from 3.90 V, 300 s from 3.75 V, 900 s from 3.55 V, 3600 s below. So it reports every minute by
  day and backs off by itself as the battery sags overnight. All nine numbers are substitutions at the top of the
  YAML. RadioHA is told the longest one (`longest_interval`), so readings are not marked stale while it is slow.
  On a 3.3 V bench supply the battery reads about 3.2 V, which is the slowest tier.
- **Soil %:** a straight line between a dry and a wet raw reading, kept in flash. Defaults are 840 (measured in air
  on this board) and 500 (a guess, not measured). To set them: press the WIFI button to wake the node (it then stays
  up 30 s), double-click with the probe dry in air (light blinks twice) or triple-click with it in water (three
  blinks).
- **Battery %:** from a rough lithium cell curve (3.30 V = 0 %, 4.15 V = 100 %). It reads high while charging.
- **Flash:** through J1 with a USB serial adapter (adapter RX to the pad marked RXD and TX to TXD on the adapter
  used here, whose labels name the target's pins). `esptool --port COMx write-flash 0x0 firmware.factory.bin`;
  add `--erase-all` to also wipe the agreed key and session.
- **Pairing:** power on, approve the join request in RadioHA (no key to type). The STA light is on until the node is
  let in. For three minutes after power-on, a reset or the WIFI button it asks every 10 s; after that once per wake.
- **WIFI button:** wakes the node from sleep; held 5 s it drops the key agreed with RadioHA (do that after
  "Remove device" in RadioHA).
- **Probe drive:** GPIO48 is driven with a 1.536 MHz square wave (LEDC) in place of the factory firmware's I2S
  clock. Bench reading in air: about 840 raw, wandering by about 10 counts.
- **Updates over the radio:** after the first serial flash, new firmware can be sent from the node's page in
  RadioHA (`ESPHOME_RADIO.md`, "Firmware updates over the radio"). About 8 minutes over LoRa.
- **Device Builder:** the YAML and `components/radioha_lorawan` are also in Home Assistant's `/config/esphome`, so
  it can be edited and compiled there. It still has to be flashed through J1; there is no Wi-Fi for updates.
- **Factory firmware backup:** `artifacts/senselora-soil-factory-48ca43369214.bin` (full 16 MB flash). Restore with
  `esptool write-flash 0x0` and that file.
