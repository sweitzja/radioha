# Device library

285 device decoders RadioHA could offer: 2 it decodes itself today and 283 from rtl_433 25.12. Built by `tools/build_device_library.py`; the same data is in `library/devices.json`.

- **173 are on/off keyed (OOK).** The CC1101 gateway's pulse capture can record these and rtl_433 can decode the recording. Today that is a manual step (export, then run rtl_433 on `pulses.ook`).
- **110 are FSK.** rtl_433 cannot read FSK from a pulse file, so these need the RTL-SDR or a decoder written for the gateway, as was done for Caseta and WirelessTag.
- **Frequencies are only known for 89 devices.** They come from the comments in each decoder; the rest say nothing. Most unstated ones are 433.92 MHz (Europe) or 315/433.92/915 MHz (North America), which is a general rule, not a fact about each device.
- **None of this has been tested against a real device here.** The table says what a decoder exists for.

## Frequencies to watch

| Band MHz | Decoders | OOK | FSK | Radios fitted for it | Mostly |
|---|---|---|---|---|---|
| 315 | 6 | 4 | 2 | CC1101, RTL-SDR | security and safety 3, tyre pressure 2, remotes and switches 1 |
| 345 | 1 | 1 | 0 | CC1101, RTL-SDR | security and safety 1 |
| 390 | 2 | 2 | 0 | CC1101, RTL-SDR | security and safety 2 |
| 426-430 (Japan) | 1 | 0 | 1 | CC1101, RTL-SDR | weather and climate 1 |
| 433.92 | 49 | 33 | 16 | CC1101, RTL-SDR | weather and climate 16, weather station 8, security and safety 8 |
| 868 | 17 | 2 | 15 | CC1101, SX127x, RTL-SDR | meters and tanks 6, weather station 5, other 3 |
| 915 | 19 | 3 | 16 | CC1101, SX127x, RTL-SDR | weather station 8, weather and climate 5, meters and tanks 4 |
| not stated | 196 | 132 | 64 |  | weather and climate 73, weather station 28, remotes and switches 27 |

A device listed on several frequencies is counted in each band.

## Radio types

| Radio | On | Can tune MHz | Fitted for MHz | Keying | Notes |
|---|---|---|---|---|---|
| CC1101 | RadioHA Gateway | 300-348, 387-464, 779-928 | 300-348, 387-464, 779-928 | OOK, FSK | OOK and 2-FSK/GFSK/MSK up to 600 kBaud; raw pulse output for unknown OOK. Matches 285 decoders. |
| SX127x | RadioHA Makerfabs | 137-1020 | 863-928 | OOK, FSK | OOK, FSK and LoRa; the Makerfabs board is built for 915 MHz, so lower bands are weak. Matches 284 decoders. |
| SX1302 | LilyGO LoRaWAN gateway (8-channel concentrator) | 863-928 | 863-928 | LoRa | LoRa only, eight channels at once; carries LoRaWAN, whose device profiles live in RadioHA's LoRaWAN profile library, not here. Matches 0 decoders. |
| RTL-SDR | USB stick on a PC, with rtl_433 | 24-1766 | 24-1766 | OOK, FSK | receives everything rtl_433 decodes; needs a computer, not a gateway. Matches 285 decoders. |

In the device tables, "Radio types" lists the chips whose tuning range and keying fit the device. Where the frequency is not stated, only the keying was checked. A match means the chip can receive the signal, not that RadioHA decodes it yet.

## Weather station (47)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Acurite 592TXR temp/humidity, 592TX temp, 5n1, 3n1, Atlas weather station, 515 fridge/freezer, 6045 lightning, 899 rain, 1190/1192 leak | not stated | OOK | pulse length | 220 us | CC1101, SX127x, RTL-SDR | message_type, channel, sequence_num, battery_ok, leak_detected, temperature_C, temperature_F, humidity | 40 |
| Acurite 896 Rain Gauge | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | rain_mm | 10 |
| AlectoV1 Weather Sensor (Alecto WS3500 WS4500 Ventus W155/W044 Oregon) | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, rain_mm, wind_avg_m_s, wind_max_m_s, wind_dir_deg | 16 |
| Ambient Weather WH31E Thermo-Hygrometer Sensor, EcoWitt WH40 rain gauge, WS68 weather station | 915 | FSK | plain bits (NRZ) | 56 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, battery_V, temperature_C, humidity, rain_mm, uvi, light_lux | 113 |
| Ambient Weather WH31L (FineOffset WH57) Lightning-Strike sensor | 915 | FSK | plain bits (NRZ) | 56 us | CC1101, SX127x, RTL-SDR | battery_ok, state, flags, storm_dist_km, strike_count | 190 |
| AOK Weather Station rebrand Holman Industries iWeather WS5029, Conrad AOK-5056, Optex 990018 | 917 | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity, battery_ok, rain_mm, wind_avg_km_h, wind_dir_deg, uvi, light_lux | 134 |
| Auriol 4-LD5661/4-LD5972/4-LD6313 temperature/rain sensors | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, rain_mm, rain | 200 (off by default) |
| Baldr / RainPoint rain gauge. | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | flags, rain_in | 242 (off by default) |
| Bresser lightning | not stated | FSK | plain bits (NRZ) | 124 us | CC1101, SX127x, RTL-SDR | startup, battery_ok, storm_dist_km, strike_count, unknown1, unknown2 | 249 |
| Bresser Weather Center 5-in-1 | 868.3 | FSK | plain bits (NRZ) | 124 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, wind_max_m_s, wind_avg_m_s, wind_dir_deg, rain_mm | 119 |
| Bresser Weather Center 6-in-1, 7-in-1 indoor, soil, new 5-in-1, 3-in-1 wind gauge, Froggit WH6000, Ventus C8488A | 868 | FSK | plain bits (NRZ) | 124 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, sensor_type, moisture, wind_max_m_s, wind_avg_m_s | 172 |
| Bresser Weather Center 7-in-1, Air Quality PM2.5/PM10 7009970, CO2 7009977, HCHO/VOC 7009978 sensors | not stated | FSK | plain bits (NRZ) | 124 us | CC1101, SX127x, RTL-SDR | channel, startup, temperature_C, humidity, wind_max_m_s, wind_avg_m_s, wind_dir_deg, rain_mm | 173 |
| Cotech 36-7959, SwitchDocLabs FT020T wireless weather station with USB | 433 | OOK | Manchester | 500 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, temperature_F, humidity, rain_mm, wind_dir_deg, wind_avg_m_s, wind_max_m_s | 153 |
| ELV WS 2000 | not stated | OOK | pulse length | 366 us | CC1101, SX127x, RTL-SDR | subtype, temperature_C, humidity, pressure_hPa, wind_avg_km_h, rain_count, rain_mm, is_raining | 7 (off by default) |
| Emax W6, rebrand Altronics x7063/4, Optex 990040/50/51, Orium 13093/13123, Infactory FWS-1200, Newentor Q9, Otio 810025, Protmex PT3390A, Jula Marquant 014331/32, TechniSat IMETEO X6 76-4924-00, Weather Station or temperature/humidity sensor | not stated | FSK | plain bits (NRZ) | 90 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_F, humidity, wind_avg_km_h, wind_max_km_h, rain_mm, wind_dir_deg | 215 |
| EMOS E6016 rain gauge | 433.92 | OOK | pulse length | 300 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, rain_mm | 217 |
| EMOS E6016 weatherstation with DCF77 | 433.92 | OOK | pulse length | 280 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, wind_avg_m_s, wind_dir_deg, radio_clock | 214 |
| Fine Offset Electronics WH1080/WH3080 Weather Station | 868.3, 915 | OOK | pulse length | 544 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, temperature_C, humidity, wind_dir_deg, wind_avg_km_h, wind_max_km_h, rain_mm | 32 |
| Fine Offset Electronics WH1080/WH3080 Weather Station (FSK) | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, temperature_C, humidity, wind_dir_deg, wind_avg_km_h, wind_max_km_h, rain_mm | 155 |
| Fine Offset Electronics WS80 weather station | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, temperature_C, humidity, wind_dir_deg, wind_avg_m_s, wind_max_m_s, uvi | 213 |
| Fine Offset Electronics WS85 weather station | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_pct, battery_mV, wind_dir_deg, wind_avg_m_s, wind_max_m_s, flags, unknown | 287 |
| Fine Offset Electronics WS90 weather station | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, temperature_C, humidity, wind_dir_deg, wind_avg_m_s, wind_max_m_s, uvi | 244 |
| Fine Offset Electronics, WH0530 Temperature/Rain Sensor | not stated | OOK | pulse length | 504 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, rain_mm, radio_clock | 79 |
| Fine Offset Electronics, WH25, WH32, WH32B, WN32B, WH24, WH65B, HP1000, Misol WS2320 Temperature/Humidity/Pressure Sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, pressure_hPa, wind_dir_deg, wind_avg_m_s, wind_max_m_s, rain_mm | 78 |
| Fine Offset WH1050 Weather Station | not stated | OOK | pulse length | 544 us | CC1101, SX127x, RTL-SDR | msg_type, battery_ok, temperature_C, humidity, wind_avg_km_h, wind_max_km_h, rain_mm, radio_clock | 69 |
| HIDEKI TS04 Temperature, Humidity, Wind and Rain Sensor | not stated | OOK | differential Manchester | 520 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, wind_avg_mi_h, wind_max_mi_h, wind_approach, wind_dir_deg | 42 |
| Holman Industries iWeather WS5029 weather station (older PWM) | not stated | FSK | pulse length | 488 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity, battery_ok, rain_mm, wind_avg_km_h, wind_dir_deg, uvi, light_lux | 143 |
| Homelead HG9901 (Geevon, Dr.Meter, Royal Gardineer) soil moisture/temp/light level sensor | 433.92 | OOK | pulse length | 432 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_pct, temperature_C, moisture, light_lvl, light_lux, sequence | 280 |
| Inovalley kw9015b, TFA Dostmann 30.3161 (Rain and temperature sensor) | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, rain, rain_mm | 37 (off by default) |
| LaCrosse Technology View LTV-R1, LTV-R3 Rainfall Gauge, LTV-W1/W2 Wind Sensor | 868, 915 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | battery_ok, startup, seq, flags, rain_mm, rain2_mm, wind_avg_km_h | 175 |
| LaCrosse Technology View LTV-WR1 Multi Sensor | 915 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | seq, flags, wind_avg_km_h, wind_dir_deg, rain1, rain2 | 170 |
| LaCrosse Technology View LTV-WSDTH01 Breeze Pro Wind Sensor | 914.938 | FSK | plain bits (NRZ) | 107 us | CC1101, SX127x, RTL-SDR | seq, flags, temperature_C, humidity, wind_avg_km_h, wind_dir_deg | 166 |
| LaCrosse TX141-Bv2, TX141TH-Bv2, TX141-Bv3, TX141W, TX145wsdth, (TFA, ORIA) sensor | 433.92 | OOK | pulse length | 208 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, wind_avg_km_h, wind_dir_deg, test | 73 |
| LaCrosse TX31U-IT, The Weather Channel WS-1910TWC-IT | 915 | FSK | plain bits (NRZ) | 116 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, wind_avg_km_h, wind_max_km_h, wind_dir_deg | 240 |
| LaCrosse TX34-IT rain gauge | 868.3 | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, newbattery, rain_mm, rain_raw | 206 |
| LaCrosse WS-2310 / WS-3600 Weather Station | 433 | OOK | pulse length | 368 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity, rain_mm, wind_avg_m_s, wind_max_m_s, wind_dir_deg | 34 |
| LaCrosse/ELV/Conrad WS7000/WS2500 weather sensors | not stated | OOK | pulse length | 400 us | CC1101, SX127x, RTL-SDR | channel, rain_mm, wind_avg_km_h, wind_dir_deg, wind_dev_deg, temperature_C, humidity, pressure_hPa | 124 |
| Missil ML0757 weather station | not stated | OOK | gap length | 975 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, wind_avg_km_h, rain_mm | 157 |
| Oregon Scientific Weather Sensor | not stated | OOK | Manchester | 440 us | CC1101, SX127x, RTL-SDR | channel, button, battery_ok, temperature_C, humidity, rain_rate_mm_h, rain_rate_in_h, rain_mm | 12 |
| RainPoint HCS012ARF Rain Gauge sensor | 433.92 | OOK | plain bits (NRZ) | 320 us | CC1101, SX127x, RTL-SDR | flags1, flags2, battery_ok, rain_mm | 276 |
| Schou 72543 Day Rain Gauge, Motonet MTX Rain, MarQuant Rain Gauge, TFA Dostmann 30.3252.01/47.3006.01 Rain Gauge and Thermometer, ADE WS1907 | not stated | OOK | pulse length | 972 us | CC1101, SX127x, RTL-SDR | temperature_F, rain_mm, battery_ok, msg_counter, msg_repeat | 250 |
| Telldus weather station FT0385R sensors | 433 | OOK | Manchester | 500 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_F, humidity, temperature_2_F, humidity_2, pressure_hPa, rain_rate_mm_h, rain_mm | 205 |
| TFA 30.3151 Weather Station | not stated | FSK | plain bits (NRZ) | 60 us | CC1101, SX127x, RTL-SDR | msg_type, battery_ok, temperature_C, humidity, wind_avg_km_h, wind_max_km_h, rain_mm, radio_clock | 246 |
| TFA Drop Rain Gauge 30.3233.01 | not stated | OOK | pulse length | 255 us | CC1101, SX127x, RTL-SDR | battery_ok, rain_mm | 147 |
| Thermor DG950 weather station | not stated | OOK | pulse length | 680 us | CC1101, SX127x, RTL-SDR | temperature_C, wind_avg_km_h, rain_rate_mm_h, wind_dir_deg, wind_ratio, wind_coef, pairing | 254 |
| Vevor Wireless Weather Station 7-in-1 | not stated | FSK | plain bits (NRZ) | 87 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, wind_avg_km_h, wind_max_km_h, rain_mm, wind_dir_deg | 263 |
| WS2032 weather station | not stated | OOK | pulse length | 500 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, wind_dir_deg, wind_avg_km_h, wind_max_km_h, rain, flags | 145 |

## Weather and climate (94)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Acurite 00275rm,00276rm Temp/Humidity with optional probe | not stated | OOK | pulse length | 232 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, temperature_C, humidity, water, temperature_1_C, humidity_1 | 74 |
| Acurite 590TX Temperature with optional Humidity | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity | 163 |
| Acurite 606TX / Technoline TX960 Temperature Sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_C | 55 |
| Acurite 609TXC Temperature and Humidity Sensor | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, status | 11 |
| Acurite 986 Refrigerator / Freezer Thermometer | not stated | OOK | gap length | 520 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_F, status | 41 |
| Amazon Basics Meat Thermometer | not stated | OOK | plain bits (NRZ) | 550 us | CC1101, SX127x, RTL-SDR | temperature_C | 181 |
| Ambient Weather F007TH, TFA 30.3208.02, SwitchDocLabs F016TH temperature sensor | not stated | OOK | Manchester | 500 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_F, humidity | 20 |
| Ambient Weather TX-8300 Temperature/Humidity Sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery, temperature_C, humidity | 112 |
| Arexx Multilogger IP-HA90, IP-TH78EXT, TSN-70E | not stated | FSK | Manchester | 208 us | CC1101, SX127x, RTL-SDR | temperature_C, temperature_alert, humidity, sensor_raw | 264 |
| Atech-WS308 temperature sensor | not stated | OOK | return to zero | 1600 us | CC1101, SX127x, RTL-SDR | temperature_C | 196 |
| Auriol AFT 77 B2 temperature sensor | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | temperature_C | 184 |
| Auriol AFW2A1 temperature/humidity sensor | 433 | OOK | gap length | 576 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_C, humidity | 146 |
| Auriol AHFL temperature/humidity sensor | not stated | OOK | gap length | 2100 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_C, humidity | 183 |
| Auriol HG02832, HG05124A-DCF, Rubicson 48957 temperature/humidity sensor | not stated | OOK | pulse length | 252 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, button | 141 |
| Baldr E0666TH Thermo-Hygrometer | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, startup | 284 |
| bm5-v2 12V Battery Monitor | 433.92 | OOK | pulse length | 225 us | CC1101, SX127x, RTL-SDR | health_pct, cranking_error, charge_pct, charging_error, temperature_C, battery_V, starting_V | 285 |
| Bresser Thermo-/Hygro-Sensor 3CH | not stated | OOK | pulse length | 250 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_F, humidity | 52 |
| Bresser Thermo-/Hygro-Sensor Explore Scientific ST1005H | not stated | OOK | gap length | 2500 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_C, humidity | 268 |
| Burnhard BBQ thermometer | not stated | OOK | pulse length | 240 us | CC1101, SX127x, RTL-SDR | channel, temperature_C, setpoint_C, temperature_alarm, timer, timer_active, timer_alarm, meat | 177 |
| Calibeur RF-104 Sensor | not stated | OOK | pulse length | 760 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity | 21 |
| Companion WTR001 Temperature Sensor | not stated | OOK | pulse length | 732 us | CC1101, SX127x, RTL-SDR | temperature_C | 126 |
| Conrad S3318P, FreeTec NC-5849-913 temperature humidity sensor, ORIA WA50 ST389 temperature sensor | not stated | OOK | gap length | 1900 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_F, humidity | 47 |
| Danfoss CFR Thermostat | not stated | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | temperature_C, setpoint_C, switch | 26 |
| Digitech XC-0324 / AmbientWeather FT005TH temp/hum sensor | not stated | OOK | gap length | 520 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity, message_num | 120 |
| Ecowitt Wireless Outdoor Thermometer WH53/WH0280/WH0281A | not stated | OOK | pulse length | 500 us | CC1101, SX127x, RTL-SDR | channel, temperature_C | 127 |
| Emos TTX201 Temperature Sensor | 433.92 | OOK | Manchester | 510 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, radio_clock | 111 |
| Esperanza EWS | 433.92 | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_F, humidity | 35 |
| Eurochron EFTH-800 temperature and humidity sensor | not stated | OOK | pulse length | 250 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, radio_clock | 152 |
| Eurochron temperature and humidity sensor | not stated | OOK | gap length | 1016 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, button | 129 (off by default) |
| Fine Offset Electronics WH43 air quality sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_pct, ext_power, pm2_5_ug_m3, estimated_pm10_0_ug_m3 | 283 |
| Fine Offset Electronics WH45 air quality sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, pm2_5_ug_m3, pm10_0_ug_m3, co2_ppm, ext_power | 219 |
| Fine Offset Electronics WH46 air quality sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_pct, temperature_C, humidity, pm1_ug_m3, pm2_5_ug_m3, pm4_ug_m3, pm10_ug_m3 | 262 |
| Fine Offset Electronics WN34S/L/D and Froggit DP150/D35 temperature sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, temperature_C | 221 |
| Fine Offset Electronics, WH2, WH5, Telldus Temperature/Humidity/Rain Sensor | 433, 915 | OOK | pulse length | 500 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity | 18 |
| Fine Offset Electronics/ECOWITT WH51, SwitchDoc Labs SM23 Soil Moisture Sensor | not stated | FSK | plain bits (NRZ) | 58 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, moisture, boost, ad_raw | 142 |
| FT-004-B Temperature Sensor | not stated | OOK | gap length | 1956 us | CC1101, SX127x, RTL-SDR | temperature_C | 92 |
| Gasmate BA1008 meat thermometer | not stated | OOK | gap length | 536 us | CC1101, SX127x, RTL-SDR | temperature_C, unknown_1 | 236 |
| Geevon TX16-3 outdoor sensor | not stated | OOK | pulse length | 250 us | CC1101, SX127x, RTL-SDR | battery, channel, temperature_C, humidity | 261 |
| Generic temperature sensor 1 | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C | 38 |
| Globaltronics GT-WT-02 Sensor | 433.92 | OOK | gap length | 2500 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, button | 25 |
| Globaltronics GT-WT-03 Sensor | 433.92 | OOK | pulse length | 256 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, button | 138 |
| Globaltronics QUIGG GT-TMBBQ-05 | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | temperature_F | 137 |
| Hyundai WS SENZOR Remote Temperature Sensor | 433.92 | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, button | 108 |
| inFactory, nor-tec, FreeTec NC-3982-913 temperature humidity sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_F, humidity | 91 |
| Inkbird ITH-20R temperature humidity sensor | 433.92 | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | battery_ok, sensor_num, temperature_C, temperature_2_C, humidity | 194 |
| Kedsum Temperature & Humidity Sensor, Pearl NC-7415 | 433.71 | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, flags, temperature_F, humidity | 57 |
| Klimalogg | not stated | OOK | NRZ-S | 26 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, sequence_nr | 150 (off by default) |
| LaCrosse Technology View LTV-TH Thermo/Hygro Sensor | 915 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | seq, flags, temperature_C, humidity | 171 |
| LaCrosse TX Temperature / Humidity Sensor | 433, 915 | OOK | pulse length | 550 us | CC1101, SX127x, RTL-SDR | temperature_C, humidity | 8 |
| LaCrosse TX29IT, TFA Dostmann 30.3159.IT Temperature sensor | 915 | FSK | plain bits (NRZ) | 55 us | CC1101, SX127x, RTL-SDR | battery_ok, newbattery, temperature_C, humidity | 76 |
| LaCrosse TX35DTH-IT, TFA Dostmann 30.3155 Temperature/Humidity sensor | not stated | FSK | plain bits (NRZ) | 105 us | CC1101, SX127x, RTL-SDR | battery_ok, newbattery, temperature_C, humidity | 75 |
| Maverick ET-732/733 BBQ Sensor | 433.92 | OOK | Manchester | 230 us | CC1101, SX127x, RTL-SDR | status, temperature_1_C, temperature_2_C | 71 |
| Maverick ET73 | not stated | OOK | gap length | 1050 us | CC1101, SX127x, RTL-SDR | temperature_1_C, temperature_2_C | 114 |
| Maverick XR-30 BBQ Sensor | 433.92 | FSK | plain bits (NRZ) | 360 us | CC1101, SX127x, RTL-SDR | status, temperature_1_C, temperature_2_C | 220 |
| Maverick XR-50 BBQ Sensor | not stated | FSK | plain bits (NRZ) | 107 us | CC1101, SX127x, RTL-SDR | probe_1_flags, temperature_1_C, setpoint_high_1_C, setpoint_low_1_C, probe_2_flags, temperature_2_C, setpoint_high_2_C, setpoint_low_2_C | 281 |
| Mebus 433 | not stated | OOK | gap length | 800 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, unknown1, unknown2, temperature_C, humidity | 13 (off by default) |
| Nexus, CRX, Prego sauna temperature sensor | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, test | 279 |
| Nexus, FreeTec NC-7345, NX-3980, Solight TE82S, TFA 30.3209 temperature/humidity sensor | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, test | 19 |
| Opus/Imagintronix XT300 Soil Moisture | not stated | OOK | pulse length | 544 us | CC1101, SX127x, RTL-SDR | channel, temperature_C, moisture | 121 |
| Oregon Scientific SL109H Remote Thermal Hygro Sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, status, temperature_C, humidity | 54 |
| OSv1 Temperature Sensor | not stated | OOK | PWM_OSV1 | 1465 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 50 |
| Philips outdoor temperature sensor (type AJ3650) | not stated | OOK | pulse length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 94 |
| Philips outdoor temperature sensor (type AJ7010) | not stated | OOK | pulse length | 2000 us | CC1101, SX127x, RTL-SDR | time, channel, temperature_C | 135 |
| Prologue, FreeTec NC-7104, NC-7159-675 temperature sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | subtype, channel, battery_ok, temperature_C, humidity, button | 3 |
| RainPoint soil temperature and moisture sensor | 433.9 | OOK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | channel, sync, flags, status, battery_ok, temperature_C, moisture | 195 |
| RF-tech | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, button | 72 (off by default) |
| Rosstech Digital Control Unit DCU-706/Sundance/Jacuzzi | not stated | OOK | plain bits (NRZ) | 200 us | CC1101, SX127x, RTL-SDR | msg_type, temperature_F | 265 |
| Rubicson 48659 Thermometer | not stated | OOK | gap length | 940 us | CC1101, SX127x, RTL-SDR | temperature_F | 133 |
| Rubicson Pool Thermometer 48942 | not stated | OOK | pulse length | 280 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 222 |
| Rubicson, TFA 30.3197 or InFactory PT-310 Temperature Sensor | not stated | OOK | gap length | 1000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 2 |
| Sharp SPC775 weather station | 917.2 | FSK | pulse length | 225 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity | 158 |
| Solight TE44/TE66, EMOS E0107T, NX-6876-917 | not stated | OOK | gap length | 972 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 85 |
| Springfield Temperature and Soil Moisture | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, transmit, temperature_C, moisture, button | 53 |
| TBH weather sensor | 433.93 | FSK | plain bits (NRZ) | 212 us | CC1101, SX127x, RTL-SDR | battery_ok, temperature_C, humidity, power_idx, power_max, timestamp | 144 |
| TFA Dostmann 14.1504.V2 Radio-controlled grill and meat thermometer | not stated | FSK | plain bits (NRZ) | 360 us | CC1101, SX127x, RTL-SDR | battery_ok, probe_fail, temperature_C | 232 |
| TFA Dostmann 30.3196 T/H outdoor sensor | not stated | FSK | Manchester | 245 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity | 132 |
| TFA Dostmann 30.3221.02 T/H Outdoor Sensor (also 30.3249.02) | not stated | OOK | pulse length | 235 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, sendmode | 165 |
| TFA Marbella Pool Thermometer | 868 | FSK | plain bits (NRZ) | 105 us | CC1101, SX127x, RTL-SDR | counter, temperature_C | 182 |
| TFA pool temperature sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C | 56 |
| TFA-Twin-Plus-30.3049, Conrad KW9010, Ea2 BL999 | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity | 31 |
| ThermoPro Meat Thermometers, TP828B 2 probes with Temp, BBQ Target LO and HI | not stated | FSK | plain bits (NRZ) | 102 us | CC1101, SX127x, RTL-SDR | display_u, temperature_1_C, temperature_1_LO_C, temperature_1_HI_C, temperature_2_C, temperature_2_LO_C, temperature_2_HI_C, flags | 267 |
| ThermoPro Meat Thermometers, TP829B 4 probes with temp only | not stated | FSK | plain bits (NRZ) | 102 us | CC1101, SX127x, RTL-SDR | display_u, temperature_1_C, temperature_2_C, temperature_3_C, temperature_4_C, flags | 259 |
| ThermoPro TP08/TP12/TP20 thermometer | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | temperature_1_C, temperature_2_C | 97 |
| Thermopro TP11 Thermometer | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | temperature_C | 84 |
| ThermoPro TP28b Super Long Range Wireless Meat Thermometer for Smoker BBQ Grill | not stated | FSK | plain bits (NRZ) | 105 us | CC1101, SX127x, RTL-SDR | temperature_1_C, alarm_high_1_C, alarm_low_1_C, temperature_2_C, alarm_high_2_C, alarm_low_2_C, flags | 256 |
| ThermoPro TX-2C Thermometer and Humidity sensor | not stated | OOK | gap length | 1958 us | CC1101, SX127x, RTL-SDR | subtype, channel, battery_ok, temperature_C, humidity, button | 245 (off by default) |
| ThermoPro TX-7B Outdoor Thermometer Hygrometer | not stated | FSK | plain bits (NRZ) | 108 us | CC1101, SX127x, RTL-SDR | battery_ok, button, channel, flags, temperature_C, humidity | 278 |
| ThermoPro-TX2 temperature sensor | not stated | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | subtype, channel, battery_ok, temperature_C, humidity, button | 162 (off by default) |
| Vauno EN8822C | 433.92 | OOK | gap length | 2000 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity | 230 |
| WEC-2103 temperature/humidity sensor | not stated | OOK | gap length | 1900 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, button, temperature_F, humidity, flags | 229 |
| WG-PB12V1 Temperature Sensor | not stated | OOK | pulse length | 564 us | CC1101, SX127x, RTL-SDR | temperature_C | 39 |
| WirelessTag sensor tags | 431.012, 437.092 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | temperature, humidity, battery, motion |  |
| WT0124 Pool Thermometer | not stated | OOK | pulse length | 680 us | CC1101, SX127x, RTL-SDR | channel, temperature_C | 109 |
| WT450, WT260H, WT405H | not stated | OOK | differential Manchester | 976 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_C, humidity, seq | 33 |

## Tyre pressure (25)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Abarth 124 Spider TPMS | 433.92 | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C, status, code | 156 |
| AVE TPMS | not stated | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | type, battery_ok, battery_pct, mode, pressure_kPa, temperature_C, flags | 208 |
| BMW Gen2 and Gen3 TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, uid, battery_ok, pressure_kPa, flags1, flags2, flags3, msg | 257 |
| BMW Gen4-Gen5 TPMS and Audi TPMS Pressure Alert, multi-brand HUF/Beru, Continental, Schrader/Sensata, Audi | not stated | FSK | plain bits (NRZ) | 25 us | CC1101, SX127x, RTL-SDR | type, alert, brand, battery_ok, pressure_kPa, flags1, flags2, flags3 | 252 |
| Citroen TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, state, flags, repeat, pressure_kPa, temperature_C, maybe_battery, code | 82 |
| EezTire E618, Carchet TPMS, TST-507 TPMS | 433.92 | OOK | Manchester | 50 us | CC1101, SX127x, RTL-SDR | type, battery_ok, pressure_kPa, temperature_C, flags, fast_leak, inflate | 241 |
| Elantra2012 TPMS | not stated | FSK | plain bits (NRZ) | 49 us | CC1101, SX127x, RTL-SDR | type, pressure_kPa, temperature_C, battery_ok, triggered, storage, flags | 140 |
| Ford TPMS | 315, 433.92 | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_PSI, temperature_C, moving, learn, code, unknown | 89 |
| GM-Aftermarket TPMS | not stated | OOK | Manchester | 120 us | CC1101, SX127x, RTL-SDR | type, flags, learn_mode, battery_ok, pressure_kPa, temperature_C | 275 |
| Hyundai TPMS (VDO) | 433.92 | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, state, flags, repeat, pressure_kPa, temperature_C, maybe_battery | 186 |
| Jansite TPMS Model Solar | not stated | FSK | plain bits (NRZ) | 51 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C, code | 180 |
| Jansite TPMS Model TY02S | 433.92 | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C, code | 123 (off by default) |
| Kia TPMS (-s 1000k) | not stated | FSK | plain bits (NRZ) | 50 us | CC1101, SX127x, RTL-SDR | type, unknown1, unknown2, pressure_PSI, temperature_C, raw | 226 |
| Nissan TPMS | not stated | FSK | plain bits (NRZ) | 120 us | CC1101, SX127x, RTL-SDR | type, mode, pressure_PSI, unknown | 248 (off by default) |
| PMV-107J (Toyota) TPMS | 315 | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | type, status, battery_ok, counter, rapid_change, failed, pressure_kPa, temperature_C | 110 |
| Porsche Boxster/Cayman TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, pressure, temperature_C, flags | 203 |
| Renault 0435R TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C, centrifugal_acc, has_tick, tick | 212 |
| Renault TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C | 90 |
| Schrader TPMS | not stated | OOK | Manchester | 120 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C | 60 |
| Schrader TPMS EG53MA4, Saab, Opel, Vauxhall, Chevrolet | not stated | OOK | Manchester | 123 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_F | 95 |
| Schrader TPMS SMD3MA4 (Subaru) 3039 (Infiniti, Nissan, Renault) | not stated | OOK | plain bits (NRZ) | 120 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_PSI | 168 |
| Steelmate TPMS | not stated | FSK | Manchester | 50 us | CC1101, SX127x, RTL-SDR | type, pressure_kPa, temperature_C, battery_mV, alarm | 59 |
| Toyota TPMS | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, status, pressure_PSI, temperature_C | 88 |
| TyreGuard 400 TPMS | 434.1 | OOK | Manchester | 100 us | CC1101, SX127x, RTL-SDR | type, flags, pressure_kPa, temperature_C, peering_request, leaking, ack_leaking, add256 | 225 |
| Unbranded SolarTPMS for trucks | 433 | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | type, wheel, pressure_kPa, temperature_C, state, flags | 201 |

## Meters and tanks (40)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Apator Metra E-RM 30 | not stated | FSK | plain bits (NRZ) | 25 us | CC1101, SX127x, RTL-SDR | len, volume_m3, date | 277 |
| Arad/Master Meter Dialog3G water utility meter | not stated | FSK | Manchester | 8.4 us | CC1101, SX127x, RTL-SDR | waterread | 260 (off by default) |
| Badger ORION water meter, 100kbps (-f 916.45M -s 1200k) | 916.45 | FSK | plain bits (NRZ) | 10 us | CC1101, SX127x, RTL-SDR | flags_1, volume_gal, flags_2 | 223 |
| BlueLine Innovations Power Cost Monitor | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | flags, gap, impulses, battery_ok, temperature_C | 176 |
| Clipsal CMR113 Cent-a-meter power meter | not stated | OOK | pulse and gap length | 480 us | CC1101, SX127x, RTL-SDR | current_1_A, current_2_A, current_3_A | 193 |
| CurrentCost Current Sensor | not stated | FSK | plain bits (NRZ) | 250 us | CC1101, SX127x, RTL-SDR | subtype, power0_W, power1_W, power2_W, power0 | 44 |
| EcoDHOME Smart Socket and MCEE Solar monitor | not stated | FSK | plain bits (NRZ) | 250 us | CC1101, SX127x, RTL-SDR | message_type, message_subtype, power_W, raw | 174 |
| Efergy e2 classic | 433.55 | FSK | pulse length | 64 us | CC1101, SX127x, RTL-SDR | battery_ok, current, interval, learn | 36 |
| Efergy Optical | 433.55 | FSK | pulse length | 64 us | CC1101, SX127x, RTL-SDR | pulses, pulsecount, energy_kWh | 63 |
| emonTx OpenEnergyMonitor | not stated | FSK | plain bits (NRZ) | 2e+06 us | CC1101, SX127x, RTL-SDR | node, ct1, ct2, ct3, ct4, batt_Vrms, temp1_C, temp2_C | 45 |
| ERT Interval Data Message (IDM) | not stated | OOK | Manchester | 30 us | CC1101, SX127x, RTL-SDR | PacketTypeID, PacketLength, HammingCode, ApplicationVersion, ERTType, ERTSerialNumber, ConsumptionIntervalCount, ModuleProgrammingState | 160 |
| ERT Interval Data Message (IDM) for Net Meters | not stated | OOK | Manchester | 30 us | CC1101, SX127x, RTL-SDR | PacketTypeID, PacketLength, HammingCode, ApplicationVersion, ERTType, ERTSerialNumber, ConsumptionIntervalCount, ModuleProgrammingState | 161 |
| ERT Standard Consumption Message (SCM) | not stated | OOK | Manchester | 30 us | CC1101, SX127x, RTL-SDR | physical_tamper, ert_type, encoder_tamper, consumption_data | 149 |
| ESA1000 / ESA2000 Energy Monitor | not stated | OOK | Manchester | 260 us | CC1101, SX127x, RTL-SDR | impulses, impulses_total, impulse_constant, total_kWh, impulse_kWh, sequence_id, is_retry | 117 (off by default) |
| ESIC EMT7110 power meter | 868.28 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | power_W, current_A, voltage_V, energy_kWh, pairing, connected | 136 |
| Flowis flow meters | not stated | FSK | plain bits (NRZ) | 10 us | CC1101, SX127x, RTL-SDR | type, volume_m3, device_time, alarm, backflow | 237 |
| GEO minim+ energy monitor | 868.29 | FSK | plain bits (NRZ) | 24 us | CC1101, SX127x, RTL-SDR | power_VA, flags4, uptime_s, power_W, energy_kWh, clock, flags5, flags15 | 224 |
| IKEA Sparsnas Energy Meter Monitor | not stated | FSK | plain bits (NRZ) | 27 us | CC1101, SX127x, RTL-SDR | sequence, battery_ok, pulses_per_kwh, cumulative_kWh, effect, pulses, mode | 130 |
| Landis & Gyr Gridstream Power Meters 19.2k | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | networkID, location, provider, subtype, wanaddress, destaddress, uptime, srclocation | 272 |
| Landis & Gyr Gridstream Power Meters 38.4k | not stated | FSK | plain bits (NRZ) | 22 us | CC1101, SX127x, RTL-SDR | networkID, location, provider, subtype, wanaddress, destaddress, uptime, srclocation | 273 |
| Landis & Gyr Gridstream Power Meters 9.6k | 915, 928 | FSK | plain bits (NRZ) | 104 us | CC1101, SX127x, RTL-SDR | networkID, location, provider, subtype, wanaddress, destaddress, uptime, srclocation | 271 |
| Mueller Hot Rod water meter | not stated | FSK | plain bits (NRZ) | 26 us | CC1101, SX127x, RTL-SDR | volume_gal, flag | 255 |
| Neptune R900 flow meters | not stated | OOK | plain bits (NRZ) | 30 us | CC1101, SX127x, RTL-SDR | unkn1, unkn2, nouse, backflow, consumption, unkn3, leak, leaknow | 228 |
| Oil Ultrasonic SMART FSK | not stated | FSK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | depth_cm, unknown_1, unknown_2 | 235 |
| Oil Ultrasonic STANDARD ASK | not stated | OOK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | flags, alarm, binding_countdown, depth_cm | 83 |
| Oil Ultrasonic STANDARD FSK | 915 | FSK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | flags, alarm, binding_countdown, depth_cm | 81 |
| Orion Endpoint from Badger Meter, GIF2014W-OSE, water meter, hopping from 904.4 Mhz to 924.6Mhz (-s 1600k) | 904.45, 904.56, 923.675, 924.56, 928 | FSK | plain bits (NRZ) | 10 us | CC1101, SX127x, RTL-SDR | endpoint_model, leaking, reading, daily_reading, flags_1, flags_2 | 282 |
| Orion Endpoint from Badger Meter, GIF2020OCECNA, water meter, hopping from 904.4 Mhz to 924.6Mhz (-s 1600k) | not stated | FSK | plain bits (NRZ) | 5 us | CC1101, SX127x, RTL-SDR | endpoint_model, leaking, reading, daily_reading, flags_1, flags_2 | 290 |
| Revolt NC-5642 Energy Meter | 433.92 | OOK | pulse length | 200 us | CC1101, SX127x, RTL-SDR | voltage_V, current_A, frequency_Hz, power_W, power_factor_VA, energy_kWh, button | 239 |
| Revolt ZX-7717 power meter | 433 | OOK | Manchester | 310 us | CC1101, SX127x, RTL-SDR | version, current_A, voltage_V, power_W, energy_kWh, apparentpower_VA, powerfactor | 274 |
| TS-FT002 Wireless Ultrasonic Tank Liquid Level Meter With Temperature Sensor | not stated | OOK | gap length | 464 us | CC1101, SX127x, RTL-SDR | depth_cm, temperature_C, transmit_s, battery_ok, flags | 125 |
| Voltcraft EnergyCount 3000 (ec3k) | 868.336 | FSK | plain bits (NRZ) | 50 us | CC1101, SX127x, RTL-SDR | power, energy, energy2, time_total, time_on, power_max, reset_counter, flags | 289 |
| Watchman Sonic / Apollo Ultrasonic / Beckett Rocket oil tank monitor | not stated | FSK | plain bits (NRZ) | 1000 us | CC1101, SX127x, RTL-SDR | flags, maybetemp, temperature_C, binding_countdown, depth_cm | 43 |
| Watchman Sonic Advanced / Plus, Tekelek | not stated | FSK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | temperature_C, depth_cm | 234 |
| Watts WFHT-RF Thermostat | not stated | OOK | pulse length | 260 us | CC1101, SX127x, RTL-SDR | pairing, temperature_C, setpoint_C, flags | 253 |
| Wireless M-Bus, Mode C&T, 100kbps (-f 868.95M -s 1200k) | 868.95 | FSK | plain bits (NRZ) | 10 us | CC1101, SX127x, RTL-SDR | mode, version, type, type_string, CI, AC, ST, CW | 104 |
| Wireless M-Bus, Mode F, 2.4kbps | 433.82 | FSK | plain bits (NRZ) | 1000 us | CC1101, SX127x, RTL-SDR |  | 107 (off by default) |
| Wireless M-Bus, Mode R, 4.8kbps (-f 868.33M) | 868.33, 869.525 | FSK | Manchester |  | CC1101, SX127x, RTL-SDR |  | 106 (off by default) |
| Wireless M-Bus, Mode S, 32.768kbps (-f 868.3M -s 1000k) | 868.3 | FSK | plain bits (NRZ) |  | CC1101, SX127x, RTL-SDR | mode, version, type, type_string, CI, AC, ST, CW | 105 |
| Wireless M-Bus, Mode T, 32.768kbps (-f 868.3M -s 1000k) | not stated | FSK | plain bits (NRZ) |  | CC1101, SX127x, RTL-SDR | mode, version, type, type_string, CI, AC, ST, CW | 238 |

## Security and safety (29)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Bresser water leakage | not stated | FSK | plain bits (NRZ) | 124 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, alarm, startup | 247 |
| Cavius smoke, heat and water detector | 869.67 | FSK | plain bits (NRZ) | 206 us | CC1101, SX127x, RTL-SDR | battery_ok, net_id, message, text | 179 |
| Chamberlain CWPIRC PIR Sensor | not stated | FSK | plain bits (NRZ) | 25 us | CC1101, SX127x, RTL-SDR | msg_0, msg_1 | 258 |
| Chuango Security Technology | not stated | OOK | pulse length | 568 us | CC1101, SX127x, RTL-SDR | cmd, cmd_id | 29 |
| DirecTV RC66RX Remote Control | 433.92 | FSK | plain bits (NRZ) | 600 us | CC1101, SX127x, RTL-SDR | button_id, button_name, event | 128 |
| DSC Security Contact | 433 | OOK | return to zero | 250 us | CC1101, SX127x, RTL-SDR | closed, event, tamper, status, battery_ok, esn, exception, status_hex | 23 |
| DSC Security Contact (WS4945) | not stated | OOK | return to zero | 536 us | CC1101, SX127x, RTL-SDR | closed, event, tamper, status, battery_ok, esn, exception, status_hex | 148 |
| Elro DB286A Doorbell | not stated | OOK | pulse length | 456 us | CC1101, SX127x, RTL-SDR |  | 62 (off by default) |
| Fine Offset / Ecowitt WH55 water leak sensor | not stated | FSK | plain bits (NRZ) | 60 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, raw_value, sensitivity, alarm | 251 |
| Generic wireless motion sensor | 433.3 | OOK | pulse length | 888 us | CC1101, SX127x, RTL-SDR | code | 87 |
| Govee Water Leak Detector H5054 | not stated | OOK | pulse length | 440 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, detect_wet, event, code | 231 |
| Govee Water Leak Detector H5054, Door Contact Sensor B5023 | not stated | OOK | pulse length | 440 us | CC1101, SX127x, RTL-SDR | battery_ok, battery_mV, detect_wet, event, code | 192 |
| Honeywell ActivLink, Wireless Doorbell | not stated | OOK | pulse length | 175 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, alert, secret_knock, relay | 115 |
| Honeywell ActivLink, Wireless Doorbell (FSK) | not stated | FSK | pulse length | 160 us | CC1101, SX127x, RTL-SDR | subtype, battery_ok, alert, secret_knock, relay | 116 |
| Honeywell CM921 Wireless Programmable Room Thermostat | 868 | FSK | plain bits (NRZ) | 26 us | CC1101, SX127x, RTL-SDR | ids, Packet, Header, Command, Payload, Unparsed, CRC, # man errors | 185 |
| Honeywell Door/Window Sensor, 2Gig DW10/DW11, RE208 repeater | 345 | OOK | Manchester | 156 us | CC1101, SX127x, RTL-SDR | channel, event, state, contact_open, reed_open, alarm, tamper, battery_ok | 70 |
| Interlogix GE UTC Security Devices | 319.5 | OOK | gap length | 122 us | CC1101, SX127x, RTL-SDR | subtype, raw_message, battery_ok, switch1, switch2, switch3, switch4, switch5 | 100 |
| Jasco/GE Choice Alert Security Devices | 318.01 | OOK | plain bits (NRZ) | 250 us | CC1101, SX127x, RTL-SDR | status | 204 |
| Kerui PIR / Contact Sensor | 433 | OOK | pulse length | 420 us | CC1101, SX127x, RTL-SDR | cmd, motion, opened, tamper, water, battery_ok, state | 68 |
| Markisol, E-Motion, BOFU, Rollerhouse, BF-30x, BF-415 curtain remote | not stated | OOK | pulse length | 368 us | CC1101, SX127x, RTL-SDR | control, channel, zone | 191 |
| Risco 2 Way Agility protocol, Risco PIR/PET Sensor RWX95P | 433.92 | OOK | plain bits (NRZ) | 175 us | CC1101, SX127x, RTL-SDR | counter, tamper, motion, battery_ok | 266 |
| Security+ (Keyfob) | 390 | OOK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | id0, id1, switch_id, pad_id, pin, remote_id, button_id, fixed | 178 |
| Security+ 2.0 (Keyfob) | 390 | OOK | plain bits (NRZ) | 250 us | CC1101, SX127x, RTL-SDR | rolling, fixed, button_id, remote_id | 164 |
| SimpliSafe Gen 3 Home Security System | 433.9 | FSK | plain bits (NRZ) | 208 us | CC1101, SX127x, RTL-SDR | msg_type, ctr, cmac, encr | 209 |
| SimpliSafe Home Security System (May require disabling automatic gain for KeyPad decodes) | not stated | OOK | pulse and gap length | 500 us | CC1101, SX127x, RTL-SDR | seq, state, extradata | 102 |
| Visonic powercode | not stated | OOK | pulse length | 400 us | CC1101, SX127x, RTL-SDR | tamper, alarm, battery_ok, else, restore, supervised, spidernet, repeater | 151 |
| Wireless Smoke and Heat Detector GS 558 | 433.674, 433.885 | OOK | pulse length | 436 us | CC1101, SX127x, RTL-SDR | unit, learn, code | 86 (off by default) |
| X10 Security | 310, 433 | OOK | gap length | 562 us | CC1101, SX127x, RTL-SDR | code, event, delay, battery_ok, tamper | 99 |
| Yale HSA (Home Security Alarm), YES-Alarmkit | not stated | OOK | pulse length | 850 us | CC1101, SX127x, RTL-SDR | stype, state, event | 210 |

## Remotes and switches (33)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Acurite Grill/Meat Thermometer 01185M | not stated | OOK | pulse length | 840 us | CC1101, SX127x, RTL-SDR | channel, battery_ok, temperature_1_F, temperature_2_F | 197 |
| Akhan 100F14 remote keyless entry | not stated | OOK | pulse length | 316 us | CC1101, SX127x, RTL-SDR | data | 48 (off by default) |
| ANT and ANT+ devices | not stated | FSK | plain bits (NRZ) | 1 us | CC1101, SX127x, RTL-SDR | network, channel, device_type, tx_type, payload | 216 (off by default) |
| Brennenstuhl RCS 2044 | 433.92 | OOK | pulse length | 320 us | CC1101, SX127x, RTL-SDR | key, state | 24 (off by default) |
| Dish remote 6.3 | not stated | OOK | gap length | 1692 us | CC1101, SX127x, RTL-SDR | button | 101 (off by default) |
| Ford Car Key | not stated | OOK | differential Manchester | 250 us | CC1101, SX127x, RTL-SDR | code | 93 |
| FS20 / FHT | not stated | OOK | pulse length | 400 us | CC1101, SX127x, RTL-SDR | housecode, address, command, flags, ext | 122 |
| Funkbus / Instafunk (Berker, Gira, Jung) | 433.42 | OOK | differential Manchester | 500 us | CC1101, SX127x, RTL-SDR | battery_ok, command, group, action, repeat, longpress | 202 |
| GE Color Effects | not stated | FSK | plain bits (NRZ) | 52 us | CC1101, SX127x, RTL-SDR | command | 98 |
| Generic Remote SC226x EV1527 | not stated | OOK | pulse length | 464 us | CC1101, SX127x, RTL-SDR | cmd, tristate | 30 |
| Honda Car Key | not stated | FSK | pulse length | 250 us | CC1101, SX127x, RTL-SDR | code | 64 (off by default) |
| HT680 Remote control | not stated | OOK | pulse length | 200 us | CC1101, SX127x, RTL-SDR | button1, button2, button3, button4, tristate | 46 |
| IBIS beacon | not stated | OOK | Manchester | 30 us | CC1101, SX127x, RTL-SDR | counter, code | 80 |
| Insteon | 915 | FSK | plain bits (NRZ) | 110 us | CC1101, SX127x, RTL-SDR | data, from_id, to_id, msg_type, msg_type_str, command, extended, hops_max | 159 |
| Intertechno 433 | not stated | OOK | gap length | 330 us | CC1101, SX127x, RTL-SDR | slave, master, command | 14 (off by default) |
| KlikAanKlikUit Wireless Switch | not stated | OOK | gap length | 300 us | CC1101, SX127x, RTL-SDR | unit, group_call, command, dim, dim_value | 15 |
| LightwaveRF | not stated | OOK | gap length | 250 us | CC1101, SX127x, RTL-SDR | subunit, command, parameter | 61 (off by default) |
| Linear Megacode Garage/Gate Remotes | not stated | OOK | plain bits (NRZ) | 1000 us | CC1101, SX127x, RTL-SDR | raw, facility, button | 199 |
| Microchip HCS200/HCS300 KeeLoq Hopping Encoder based remotes | not stated | OOK | pulse length | 370 us | CC1101, SX127x, RTL-SDR | battery_ok, button, learn, repeat, encrypted | 131 |
| Microchip HCS200/HCS300 KeeLoq Hopping Encoder based remotes (FSK) | not stated | FSK | pulse length | 370 us | CC1101, SX127x, RTL-SDR | battery_ok, button, learn, repeat, encrypted | 218 |
| Nexa | not stated | OOK | gap length | 270 us | CC1101, SX127x, RTL-SDR | channel, state, unit, group | 96 |
| Nice Flor-s remote control for gates | not stated | OOK | pulse length | 500 us | CC1101, SX127x, RTL-SDR | button, serial, code, count | 169 (off by default) |
| Norgo NGE101 | not stated | OOK | differential Manchester | 486 us | CC1101, SX127x, RTL-SDR | channel, gap, impulses, battery_ok | 139 |
| Oria WA150KM freezer and fridge thermometer | not stated | OOK | plain bits (NRZ) | 490 us | CC1101, SX127x, RTL-SDR | channel, temperature | 288 |
| Proove / Nexa / KlikAanKlikUit Wireless Switch | not stated | OOK | gap length | 270 us | CC1101, SX127x, RTL-SDR | channel, state, unit, group | 51 |
| Regency Ceiling Fan Remote (-f 303.75M to 303.96M) | not stated | OOK | pulse length | 580 us | CC1101, SX127x, RTL-SDR | type, channel, command, value | 211 |
| RojaFlex shutter and remote devices | 433.92 | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | channel, token, cmd_id, cmd_name, cmd_value | 187 |
| Silvercrest Remote Control | not stated | OOK | pulse length | 264 us | CC1101, SX127x, RTL-SDR | button | 1 |
| SmartFire Proflame 2 remote control | not stated | OOK | plain bits (NRZ) | 417 us | CC1101, SX127x, RTL-SDR | pilot, light, thermostat, power, front, fan, aux, flame | 207 |
| SRSmith Pool Light Remote Control SRS-2C-TX (-f 915M) | 915 | FSK | plain bits (NRZ) | 100 us | CC1101, SX127x, RTL-SDR | button_press, button_press_name, unknown | 227 |
| Universal (Reverseable) 24V Fan Controller | not stated | OOK | pulse length | 256 us | CC1101, SX127x, RTL-SDR | button, button_code, counter | 286 |
| Waveman Switch Transmitter | not stated | OOK | pulse length | 357 us | CC1101, SX127x, RTL-SDR | channel, button, state | 4 |
| X10 RF | 310 | OOK | gap length | 562 us | CC1101, SX127x, RTL-SDR | channel, state, data | 22 |

## Lighting (1)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Lutron Caseta / Clear Connect Type A | 433.603 | FSK | plain bits (NRZ) | 16 us | CC1101, RTL-SDR | button, level, device id |  |

## Other (16)

| Device | Frequency MHz | Keying | Coding | Shortest pulse | Radio types | Reports | rtl_433 no. |
|---|---|---|---|---|---|---|---|
| Blyss DC5-UK-WH | not stated | OOK | pulse length | 500 us | CC1101, SX127x, RTL-SDR |  | 58 |
| Cardin S466-TX2 | not stated | OOK | pulse length | 730 us | CC1101, SX127x, RTL-SDR | dipswitch, rbutton | 17 |
| CED7000 Shot Timer | not stated | FSK | plain bits (NRZ) | 1300 us | CC1101, SX127x, RTL-SDR | count, final, split | 233 (off by default) |
| Celsia CZC1 Thermostat | not stated | OOK | plain bits (NRZ) | 1220 us | CC1101, SX127x, RTL-SDR | heat | 243 |
| DeltaDore X3D devices | 868.95 | FSK | plain bits (NRZ) | 25 us | CC1101, SX127x, RTL-SDR |  | 269 |
| ELV EM 1000 | not stated | OOK | gap length | 500 us | CC1101, SX127x, RTL-SDR | seq, total, current, peak | 6 (off by default) |
| EnOcean ERP1 | 868.3 | OOK | plain bits (NRZ) | 8 us | CC1101, SX127x, RTL-SDR | telegram | 198 (off by default) |
| Marlec Solar iBoost+ sensors | 868.3 | FSK | plain bits (NRZ) | 20 us | CC1101, SX127x, RTL-SDR | boost_time, solar_off, tank_hot, battery_low, heating, import_val, saved_today, saved_yesterday | 188 |
| Quhwa | not stated | OOK | pulse length | 360 us | CC1101, SX127x, RTL-SDR |  | 49 |
| Quinetic | 433.3 | FSK | plain bits (NRZ) | 10 us | CC1101, SX127x, RTL-SDR | channnel | 270 (off by default) |
| Radiohead ASK | not stated | OOK | plain bits (NRZ) | 500 us | CC1101, SX127x, RTL-SDR | len, to, from, flags, payload | 67 |
| Sensible Living Mini-Plant Moisture Sensor | not stated | OOK | plain bits (NRZ) | 1000 us | CC1101, SX127x, RTL-SDR | house_id, module_id, sensor_type, sensor_count, alarms, sensor_value, battery_mV | 103 |
| Somfy io-homecontrol | not stated | FSK | plain bits (NRZ) | 26 us | CC1101, SX127x, RTL-SDR | dst_id, msg_type, msg, mode, version, counter, mac, flag_end | 189 |
| Somfy RTS | not stated | OOK | plain bits (NRZ) | 604 us | CC1101, SX127x, RTL-SDR | control, counter, retransmission | 167 |
| Standard Consumption Message Plus (SCMplus) | not stated | OOK | Manchester | 30 us | CC1101, SX127x, RTL-SDR | ProtocolID, EndpointType, EndpointID, Consumption, Tamper, PacketCRC, MeterType | 154 |
| Vaillant calorMatic VRT340f Central Heating Control | not stated | OOK | differential Manchester | 836 us | CC1101, SX127x, RTL-SDR | heating, heating_temp, water, battery_ok | 77 |

Categories are guessed from each decoder's name and the values it reports, so some are misfiled.
