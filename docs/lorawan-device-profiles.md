# LoRaWAN device profiles

RadioHA separates the LoRaWAN session from the device’s application format. The gateway forwards the radio frame. RadioHA verifies the session, decrypts the application payload, and passes its FPort and bytes to the selected profile. The profile supplies readings and any supported configuration commands.

Select a profile in **RadioHA → Devices → device → LoRaWAN configuration**. A profile is assigned by DevEUI, so it follows the device when its session address changes. Generic LoRaWAN devices still show their radio and join status.

Open **LoRaWAN profiles** at the top of RadioHA to browse the library and search by manufacturer, model, name, description, or deployment notes. Home Assistant administrators can edit these fields. Deployment notes also appear during join approval and in the device’s LoRaWAN configuration. Profiles can include a native decoder, an imported JavaScript formatter, or a link to the vendor’s codec. To delete an assigned profile, select a different profile for its devices first.

## Import and test a formatter

1. Open a catalog entry or select **Add profile**. Paste JavaScript or use **Import formatter file**. You can also import a ChirpStack device-profile JSON export containing `payloadCodecScript` or a The Things Stack JSON export containing JavaScript formatter parameters.
2. If the vendor supplies a separate encoder script, open **Separate downlink encoder** and import it there. JavaScript up to 256 KiB per script runs in an isolated engine with resource limits. RadioHA supports the current `decodeUplink` and `encodeDownlink` entry points and the legacy ChirpStack and TTN functions.
3. Open **Test payload** and choose **Decode uplink**. Enter the FPort and paste or upload hex, Base64, a TTN or ChirpStack uplink JSON object, or a JSON object with a byte array. **Encode downlink** accepts command parameters as a JSON object and shows the FPort and encoded bytes in hex and Base64. Tests run before saving and send no radio traffic.
4. Save and assign the profile to a joined device. Imported readings appear under **Decoded uplink** in the device drawer. For profiles with an encoder, **Queue command** takes a vendor-defined FPort and JSON parameters and sends the encoded bytes in a receive window after the next eligible uplink.

[The Things Stack JavaScript formatter reference](https://www.thethingsindustries.com/docs/integrations/payload-formatters/javascript/) · [ChirpStack device profile and codec reference](https://www.chirpstack.io/docs/chirpstack/use/device-profiles.html)

## Profile-defined configuration fields

In **Edit profile**, add a downlink encoder and enter **Configuration fields (JSON)**. Use the parameter names the encoder expects. RadioHA displays the fields in the device drawer and uses `fport` as the encoder’s input port.

```json
{
  "fport": 1,
  "fields": [
    { "name": "minutes", "label": "Report interval (min)", "type": "integer", "min": 5, "max": 1440 }
  ]
}
```

Field types include `integer`, `number`, `boolean`, `text` and `select`. Fields can have a `default` and are required unless `"required": false` is set. A `select` field has `options` containing `label` and `value` pairs. Text fields can set `max_length`. The drawer shows **Queue settings** after an edit. The green check and **Last sync** record when the device acknowledges receiving the command.

Edit profile displays installed JavaScript decoders and encoders. Built-in profiles show their Python code and their fixed configuration fields. Catalog entries with a vendor link can use an imported formatter.

## Battery meters

RadioHA displays a vertical charge icon next to signal strength in the device list and details. Its fill and color show the battery level. Hover over the icon for the percentage and whether it was reported by the device or estimated from voltage. Estimates use reference voltages and can vary with temperature, battery chemistry, and load. Home Assistant exposes the estimate separately from the measured voltage.

Battery indicators appear when RadioHA receives battery telemetry. Devices with voltage only display that voltage, and selecting a battery type under **Power** can enable an estimate. Devices on external power have no charge meter.

The default references are 2.0–3.0 V for Makerfabs V3 and AAA-powered LoRaWAN models, 2.4–3.0 V for WirelessTag coin cells, 3.2–4.2 V for the Makerfabs pipe pressure sensor’s 18650 cell, 2.1–3.0 V for Dragino PB01, and 2.5–3.0 V for Dragino LHT65 and LHT65N. [Makerfabs V3 supply](https://wiki.makerfabs.com/Lora_Soil_Moisture_Sensor_V3.html) · [WirelessTag battery behavior](https://store.wirelesstag.net/pages/support) · [Makerfabs pipe pressure specifications](https://lora-alliance.org/marketplace/makerfabs/agrosense-pipe-pressure-sensor/) · [Dragino PB01](https://wiki.dragino.com/docs/LoRaWAN-End-Node/trackers-buttons-beacons/pb01/) · [Dragino LHT65N](https://wiki.dragino.com/docs/LoRaWAN-End-Node/temperature-humidity-sensors/lht65n/)

Imported LoRaWAN formatters can return `battery_pct` or `batteryPercentage` for charge, `battery_v` or `batteryVoltage` for volts, and `battery_mv` or `batteryVoltageMv` for millivolts. RadioHA retains the last battery reading when a subsequent packet carries only other measurements. The Milesight profile family also accepts the `battery` percentage field used by its stock formatters.

## Makerfabs soil moisture percentage

RadioHA keeps the raw ADC value and can publish a separate **Soil moisture** percentage. In the device drawer, open **Soil moisture calibration** and enter the raw readings for that sensor in dry and saturated reference soil. RadioHA maps the two readings to 0% and 100%, interpolates between them, and clamps values outside that span. This is a relative scale tied to the reference samples.

The raw-LoRa V3 profile starts with Makerfabs’s typical ADC readings at 3.0 V, 884 in air and 560 in soaked soil. You can replace them with readings from your own sensor. The AGLWSM01 and LOWAASR01 LoRaWAN profiles use device-specific references. For a preview, use **Optional soil ADC references** in the payload tester. [Makerfabs V3 typical readings](https://wiki.makerfabs.com/Lora_Soil_Moisture_Sensor_V3.html#5typical-output) · [AgroSense manual](https://wiki.makerfabs.com/AgroSense_LoRaWAN%C2%AE_Sensor_Instruction_Manual.html#436-agrosense-soil-moisture-sensor) · [Gen 2 manual](https://wiki.makerfabs.com/How_to_use_LoraWan_Soil_Moisture_Sensor.html#31-parsing-data)

## Makerfabs AgroSense Soil Moisture (AGLWSM01)

| Field | Encoding |
|---|---|
| Report FPort | 2 |
| Bytes 0–1 | Big-endian report sequence, observed in the live capture |
| Bytes 2–3 | Big-endian raw 12-bit soil ADC |
| Byte 4 | Battery voltage in tenths of a volt |
| Bytes 5–8 | Big-endian reporting interval in milliseconds |
| Bytes 9–12 | Optional Unix timestamp in seconds, present in 14-byte firmware reports |
| Last byte | Upload flag |

This unit reported `00 06 06 1A 1E 00 36 EE 80 00`. That decodes to soil ADC 1562, 3.0 V, and 3,600 seconds. Raw ADC counts can be calibrated against dry and wet reference readings to create a separate Home Assistant percentage sensor.

**Report interval** is configurable from 5 to 1,440 minutes. Edit the field to show **Queue interval**. RadioHA encodes the chosen interval as four big-endian bytes in seconds on FPort 1. For example, 10 minutes is `00 00 02 58`. The update goes out during a Class A receive window after the next uplink. A green check appears when the device reports the requested interval. **Last sync** is the time of the latest matching report. [Makerfabs instructions](https://wiki.makerfabs.com/AgroSense_LoRaWAN%C2%AE_Sensor_Instruction_Manual.html#6-downlink) · [Makerfabs reference decoder and encoder](https://github.com/Makerfabs/Agrosense-Decoder/blob/main/AgroSense_Soil%20Moisture_Sensor_LoRaWAN/TTN.js)

## Makerfabs AgroSense Pipe Pressure Sensor (AGLWPP01)

The 18- and 22-byte formats contain battery voltage in tenths of a volt in byte 2, sensor voltage in millivolts in bytes 3–4, and reporting interval in milliseconds in bytes 13–16. The longer format carries a four-byte Unix timestamp at bytes 17–20. Multibyte fields are big-endian. The documented 3.300 V example decodes to 1,126.8 kPa using Makerfabs’s current stock conversion `(voltage − 0.483) × 400`. RadioHA exposes the raw sensor voltage as a separate diagnostic because a replacement transducer may use a different calibration. The Makerfabs report-interval command uses FPort 1. [Makerfabs product specs](https://www.makerfabs.com/agrosense-pipe-pressure-sensor-lorawanr.html) · [Manufacturer codec](https://github.com/Makerfabs/Agrosense-Decoder/blob/main/AgroSense_Pipe%20Pressure%20Sensor/TTN.js)

## Makerfabs AgroSense Light Intensity Sensor (AGLWL01)

The 12-, 13-, and 16-byte formats contain battery voltage in tenths of a volt in byte 2, illuminance in hundredths of a lux in bytes 3–6, and reporting interval in milliseconds in bytes 7–10. The 16-byte format carries a four-byte Unix timestamp at bytes 11–14. Multibyte fields are big-endian. The published sample decodes to 89.16 lx, 2.9 V, and 3,600 seconds. A 13-byte FPort 2 report captured from the device, `00 04 1F 00 00 1C F8 00 04 93 E0 00 00`, decodes to 74.16 lx, 3.1 V, and 300 seconds. The Makerfabs report-interval command uses FPort 1. [Makerfabs product specs](https://www.makerfabs.com/agrosense-light-intensity-sensor-lorawan.html) · [Documented report](https://wiki.makerfabs.com/AgroSense_LoRaWAN%C2%AE_Sensor_Instruction_Manual.html#432-agrosense-light-intensity-sensor)

The light sensor reports battery voltage. RadioHA estimates charge for the specified two 1.5 V AAA batteries using 2.0 V as empty and 3.0 V as full. The icon's tooltip identifies it as an estimate, and the device details show the reported voltage. Home Assistant exposes both readings as separate entities. [Makerfabs power specifications](https://www.makerfabs.com/agrosense-light-intensity-sensor-lorawan.html)

## Qingping Temp & RH Monitor Pro S (CGP22LH)

Set this deployment to **DR2 (SF8, 125 kHz)** on **US915 sub-band 2**, channels **8–15 and 65**. Firmware 1.3.4 sent setup messages at DR0 and started sending temperature, humidity, and battery reports after switching to DR2. The capture included buffered reports of 42 bytes. US915 DR0 allows up to 11 application bytes. [LoRaWAN US915 payload limits](https://lora-alliance.org/wp-content/uploads/2021/05/RP-2-1.0.3.pdf#page=34)

For OTAA pairing, open **Qingping IoT → More → Advanced Options → Configure LoRa Product**. Hold the sensor’s top button for about two seconds to enable Bluetooth connection. In **LoRa Settings**, copy the 32-character **Application Key** into RadioHA. **Device EUI** and **Application EUI** identify the device and join server, respectively. [RAKwireless LoRa settings screens](https://downloads.rakwireless.com/IoT-Marketplace/Qingping/Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution/Qingping%20Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution%20User%20Manual.pdf#page=12)

The LoRaWAN profile decodes real-time and buffered reports under command `0x41`. Both use six-byte readings with two packed 12-bit temperature and humidity values and a battery percentage. Temperature uses `(value − 500) ÷ 10` in °C and humidity uses `value ÷ 10` in %RH. The profile publishes the newest reading from a buffered report and preserves a more recent reading already received. The manual’s sample decodes to 26.4 °C, 66.6% RH, and 78% battery. In Qingping IoT, **Interval of Recording** controls how often a sample is taken and **Interval of Uploading** controls how often those reports are sent. For a quick commissioning test, set recording to 1 minute and uploading to 10 minutes, then tap **Finish**. For the current RadioHA gateway, select US915 channels 8–15 and 65 for sub-band 2. [RAKwireless product and setup](https://store.rakwireless.com/products/advanced-greenhouse-temperature-humidity-sensor-with-display) · [RAKwireless protocol manual](https://downloads.rakwireless.com/IoT-Marketplace/Qingping/Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution/Qingping%20Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution%20User%20Manual.pdf#page=16)

After joining, the Qingping may send network link checks and time requests before its measurement uplinks. RadioHA answers these in the device’s Class A receive window. Home Assistant creates the measurement entities when RadioHA decodes the first report containing readings. [LoRaWAN 1.0.3 time exchange](https://lora-alliance.org/wp-content/uploads/2020/11/lorawan1.0.3.pdf#page=32)

To set the intervals over LoRaWAN, edit the recording and upload values in the device drawer, then select **Queue settings**. RadioHA keeps the submitted values visible and sends the command on FPort 10 after an eligible application uplink. The green check and **Last sync** show when the device acknowledged delivery. [Qingping configuration downlink](https://downloads.rakwireless.com/IoT-Marketplace/Qingping/Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution/Qingping%20Indoor%20Temperature%20and%20Humidity%20Monitoring%20Solution%20User%20Manual.pdf#page=21)

## Makerfabs Gen 2 Temperature, Humidity & Soil Moisture Sensor (LOWAASR01)

The nine-byte report packs the message count in bytes 0–1, soil ADC in bytes 2–3, battery voltage in tenths of a volt in byte 4, humidity in tenths of a percent in bytes 5–6, and signed temperature in tenths of a degree Celsius in bytes 7–8. Multibyte fields are big-endian. The documented `00 08 05 C7 1E 02 A1 01 0A` sample decodes to soil ADC 1479, 3.0 V, 67.3% RH, and 26.6 °C. [Makerfabs Gen 2 manual](https://wiki.makerfabs.com/How_to_use_LoraWan_Soil_Moisture_Sensor.html#31-parsing-data) · [Product and model number](https://www.makerfabs.com/lorawan-new-temperature-humidity-soil-moisture-sensor-gen2.html)

## Dragino end devices

The bundled catalog contains 102 model entries from Dragino’s payload reference and The Things Network registry. In **LoRaWAN profiles**, search by model and open **Vendor codec** to find the upstream formatter. The RadioHA decoder label identifies models with native decoding. LHT65, LHT65N, and PB01 cover their FPort 2 temperature, humidity, and battery reports. [Pinned Dragino payload reference](https://github.com/dragino/dragino-end-node-decoder/blob/10bf1cd8254edc0450b4fd96525312f4479b4819/PAYLOAD_STRUCTURE.md) · [The Things Network Dragino registry](https://www.thethingsnetwork.org/device-repository/devices/dragino/)

## Milesight end devices

The catalog includes 150 Milesight LoRaWAN entries. This includes 141 published codec variants and nine additional models from the Milesight listing in The Things Network device repository. Search for a model such as AM102, EM300-TH, EM500-SMTC, UC300, WS202, or WTS305. Select **Vendor codec** to open that model’s published files. Import the decoder as its formatter and, where provided, the encoder as its separate downlink encoder. Match the profile and regional variant to the device label. RadioHA uses uplink-triggered Class A windows for queued commands. [Pinned Milesight codec repository](https://github.com/Milesight-IoT/SensorDecoders/tree/8b167cbdbd7b68afe2351d843bf35fdad130ab24) · [Milesight device repository](https://www.thethingsnetwork.org/device-repository/devices/milesight-iot/)

## Seeed SenseCAP end devices

RadioHA includes 25 SenseCAP profiles covering the S210x sensors, S2100 logger, S2120 weather station, A1101 and A1102 vision sensors, T1000 and T2000 trackers, and first-generation environmental sensors. The Wio-E5 and WM1110 entries are for programmable hardware. Use the formatter that matches its firmware. [Seeed decoder repository](https://github.com/Seeed-Solution/SenseCAP-Decoder/tree/d0a234205fb9574dd03abd49561b60c243c0d1e3) · [SenseCAP device repository](https://www.thethingsnetwork.org/device-repository/devices/sensecap/)

RadioHA natively decodes regular FPort 2 measurements and periodic battery and interval reports for S2101 through S2106 and S2108. It retains the last battery reading between status reports. Test these profiles using Seeed’s documented payloads. For the other stock firmware profiles, open **Vendor codec** and import the linked JavaScript. [Seeed S210x payload guide](https://files.seeedstudio.com/products/SenseCAP/S210X/SenseCAP%20S210X%20LoRaWAN%20Sensor%20User%20Guide.pdf#page=36)

## Match a profile during pairing

In **LoRaWAN joins**, open a pending request and compare its DevEUI with the device label. When the prefix is `2CF7F1`, RadioHA suggests Seeed SenseCAP and filters the picker to those profiles. Replace the search with the model shown on the label or in SenseCAP Mate. A unique exact model or known SKU selects its profile. The profile follows the approved DevEUI across re-joins. You can change it from the device drawer. [Seeed OUI guidance](https://wiki.seeedstudio.com/traffic_saving_config/) · [SenseCAP Mate device information](https://files.seeedstudio.com/products/SenseCAP/S210X/How%20to%20Connect%20SenseCAP%20S210X%20to%20The%20Things%20Network.pdf#page=5)

A join request identifies the device and join server by DevEUI and JoinEUI. An exact model match needs a device label, a vendor-provided lookup or a standardized onboarding QR code with a ProfileID and a corresponding registry entry. Payload fields can help narrow down a family after joining. Several models and programmable devices can send the same fields. [The Things Network join request reference](https://www.thethingsnetwork.org/docs/lorawan/end-device-activation/) · [LoRa Alliance QR identification](https://lora-alliance.org/resource_hub/tr005-lorawan-device-identification-qr-codes/)

## Add another profile

1. Record the vendor, precise model and hardware or firmware variants, LoRaWAN region and version, and vendor sources here.
2. Record each uplink FPort, field length, scaling, byte order, units, and one or more verified example payloads. For configuration record the downlink FPort, ranges, encoding, and how the device confirms a change.
3. Add a `DeviceProfile` entry in `custom_components/radioha/lorawan_profiles.py` with a stable ID and a decoder that rejects incompatible frames. Add setting encoders for documented commands.
4. Verify the examples and out-of-range values in tests. Validate an authenticated live report before relying on the profile for automations.

## Automatic data rate (ADR)

RadioHA raises a device's data rate when its signal has room to spare, which shortens each transmission and saves battery. It acts only for devices that set the ADR flag in their uplinks. A device at DR0 can send only 11 bytes, often too few for its readings, so there RadioHA acts after 2 reports and uses the weaker of them. Otherwise, after 10 reports it takes the best signal-to-noise ratio of the last 20, subtracts what the current data rate needs and a 10 dB margin, and moves the device up one data rate per 3 dB left over, to DR3 (SF7, 125 kHz) at most. The request also restates the gateway's sub-band channels. The device drawer shows the state under **LoRaWAN configuration**: measuring, requested, raised, or declined. A device that declines, or ignores three requests, is left alone for the rest of its session.

Transmit power is not changed. Data rates are only raised; a device lowers its own rate if it stops hearing answers, and RadioHA now answers a device that asks whether it is still heard (ADRACKReq), which previously went unanswered. [LoRaWAN 1.0.3 LinkADRReq](https://lora-alliance.org/wp-content/uploads/2020/11/lorawan1.0.3.pdf#page=25)

## More than one gateway

List each gateway under `radioha: lorawan: gateways:`. When several hear the same transmission, RadioHA counts it once, waits 0.2 seconds for the copies to arrive, and then uses the copy with the best signal-to-noise ratio (signal strength breaks a tie). That gateway sends the join accept, acknowledgement, queued command or data-rate request, and its reading is the one data-rate control measures. If it cannot transmit, RadioHA tries the next-best gateway while a receive window is still open. A join request can be approved from any gateway that heard it. With a single gateway there is no wait.

Data-rate control across gateways: each uplink contributes one reading, the best signal-to-noise ratio any gateway reported for it. The channel list sent at join and with a data-rate request covers the sub-bands of every configured gateway, so a device is never restricted to channels that only the answering gateway listens to. If the gateways' sub-bands need more than three commands to describe, or any gateway listens to all channels, every channel is left on. A link check reports the number of gateways that heard the uplink. The same bytes from a different gateway within 1.5 seconds are treated as one transmission; later than that, as the device sending again.

## Device status, command retries, removal and transmit power

- **Device status.** Once a day RadioHA asks each device for its battery level and link margin (DevStatusReq). The answer is shown under **LoRaWAN configuration** and passed to Home Assistant's LoRaWAN hub. The level comes from the device's radio stack and may differ from a battery reading in its own reports; some devices answer "unknown".
- **Command retries.** A command that needs the device's acknowledgement is sent again if the next uplink does not acknowledge it, three sends in all, and is then marked **Not acknowledged**. While waiting, the drawer shows which send it is on.
- **Removal.** **Remove device** at the end of a device's LoRaWAN configuration deletes its key, session and Home Assistant entities. Deleting it from its Home Assistant device page does the same; after that route, reload the RadioHA panel to clear its row. The device must be approved again before it can rejoin.
- **Transmit power.** **Change reply power** on a LoRaWAN gateway's card sets the power RadioHA asks that gateway to transmit with, 0 to 27 dBm, default 14. The value is saved and replaces `tx_power` under the gateway in `radioha: lorawan: gateways:`. The gateway's own configuration decides which powers it can produce.

## Not supported

Class B and Class C devices, regions other than US915, devices activated with fixed keys (ABP), LoRaWAN 1.1, lowering a device's transmit power or data rate from the server, more than one queued command per device, and commands sent from Home Assistant's LoRaWAN hub.
