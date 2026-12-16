# Heltec WiFi LoRa 32 V4

ESPHome configurations that make this board a LoRaWAN node for RadioHA. Wi-Fi is used only for logs and updates; the
readings travel over LoRa.

**Never let it send without the LoRa antenna attached.** The board has a power amplifier behind the radio chip.

| File | What it is |
|---|---|
| [`radioha-heltec-v4.yaml`](radioha-heltec-v4.yaml) | The full node, with a three-page debugging screen and button functions |
| [`radioha-heltec-v4-basic.yaml`](radioha-heltec-v4-basic.yaml) | A short one without the screen, to add your own sensors to |
| [`secrets.example.yaml`](secrets.example.yaml) | The secrets both of them need |

## Getting started

You need RadioHA in Home Assistant and a LoRaWAN gateway that forwards to it (US915, sub-band 2 unless you change
`sub_band`).

1. Attach the LoRa antenna, then connect the board by USB.
2. In ESPHome Device Builder make a new device and replace its YAML with one of the files above. The radio component is
   fetched from this repository.
3. Add the lines of `secrets.example.yaml` to your secrets and fill them in.
4. Install over USB the first time. Later updates can go over Wi-Fi.
5. The node asks to join. Approve it in RadioHA with one click; its sensors follow by themselves.

Without `app_key` it starts on RadioHA's open key and is given a private one over the air; see
[`docs/ESPHOME_RADIO.md`](../../docs/ESPHOME_RADIO.md).

## The board

| Part | Detail |
|---|---|
| Processor | ESP32-S3R2: Wi-Fi, Bluetooth LE, 2 MB PSRAM (quad), 16 MB flash. An R8 version with 8 MB PSRAM also exists |
| Radio | SX1262, 863 to 928 MHz, with an amplifier: up to 28 dBm at the connector |
| Screen | 128x64 OLED, SSD1306-compatible |
| USB | The ESP32-S3's own USB (no serial chip) |
| Connectors | Battery, solar input, 8-pin GNSS socket, LoRa and 2.4 GHz antennas |

| Use | GPIO |
|---|---|
| Radio SPI | SCK 9, MOSI 10, MISO 11, CS 8 |
| Radio control | RST 12, BUSY 13, DIO1 14 (not used here); 1.8 V oscillator on DIO3, send/receive switch on DIO2 |
| Amplifier | supply 7, enable 2; V4.2 full power 46; V4.3 send path 5 |
| Screen | SDA 17, SCL 18, RST 21 |
| "Vext" supply (screen, header) | 36, low is on |
| Battery | measured on 1 (x 5.12), connected by 37 high |
| LED, PRG button | 35, 0 |
| GNSS socket | supply 34 (low is on), to the module 38, from the module 39, standby 40, PPS 41, reset 42 |

## Two amplifiers

Boards to V4.2 have a GC1109, V4.3 has a KCT8103L, wired to different pins. `front_end: heltec_v4` tells them apart at
start: with the amplifier powered, GPIO2 reads high on a V4.3 and low on the older boards. The log and the BOARD page
name the one found. `tx_power` (2 to 28) is the power at the connector; the driver subtracts the amplifier's gain, using
the gains in Meshtastic's firmware. Reported signal levels have the receive amplifier's nominal gain (21 or 17 dB) taken
off. These are nominal figures, not measurements.

## The screen (full version)

Click PRG for the next page. Hold it 1 to 3 seconds for a link test. Hold it 8 seconds to drop the key agreed with
RadioHA. The screen goes dark after `screen_minutes` and a click wakes it.

1. **Radio**: joined or not, data rate and power; frames sent, the last channel, its age, size, airtime and failures;
   frames heard, with signal level and SNR; the last link test (margin, gateways that heard it).
2. **Network**: Wi-Fi, address, signal, whether an API client is connected, MAC, uplink counter.
3. **Board**: time since start, chips found, battery, temperature, free memory, why it last restarted, ESPHome version.

The ESPHome action `log_screen` (page 1 to 3, or 0) writes the screen's pixels to the log, to see it from afar.

## Things to know

- The screen's supply must be on before the I2C bus starts, or the unpowered screen holds the bus down. The YAML
  switches it on directly at the very start.
- With no battery attached the battery reading shows the charger's output, about 4.35 V.
- Sending at 28 dBm draws far more current than at 17. Check your region's limits before raising `tx_power`.
