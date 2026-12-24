# Heltec CubeCell

`radioha-cubecell-test/` is a LoRaWAN test node for a Heltec CubeCell (HTCC-AB01: ASR6501 with an SX1262, US915
sub-band 2). It is a PlatformIO project, not ESPHome: the CubeCell is not an ESP32.

It joins the way RadioHA's ESPHome nodes do. It starts on the open key, so approval in RadioHA is one click with no key
to type; right after that join it agrees a private key with RadioHA over the air (port 203, X25519), saves it in flash
and joins again with it. Then it sends a counter and its battery voltage on port 2 once a minute. Hold the USER button
while it starts to forget the private key (after "Remove device" in RadioHA).

Build and flash (the DevEUI comes from the chip and is printed on the serial port at 115200):

    pio run -t upload --upload-port COM15

If the upload stops at "Timed out waiting for Bootloader response", hold the USER button while it uploads.

Tested 2026-12-23 on one HTCC-AB01: join, key exchange, rejoin and uplinks through three gateways. Not done: the
sensor catalog and report format of the ESPHome nodes (RadioHA shows the uplinks, with no entities), deep-sleep
current measurements, and anything but sub-band 2.
