# YoLink, decoded locally: key extraction, session-key derivation & payload decode

Read YoLink **LoRaWAN** sensors directly in **Home Assistant** — **no YoLink hub, no cloud, no account** — by
reading a sensor's own factory keys, deriving its LoRaWAN **1.1** session keys, and decrypting its on-air
uplinks. Part of **[RadioHA](https://github.com/sweitzja/radioha)**.

- 🔑 **[Key extractor tool →](https://sweitzja.github.io/radioha/yolink/)** — reads DevEUI / AppEUI / AppKey from the device over USB-serial, entirely in your browser.
- 📦 **[RadioHA on GitHub →](https://github.com/sweitzja/radioha)** — the Home Assistant integration that adopts the device and decodes it live.

> You recover **your own** device's keys from **your own** hardware. No keys, session keys, or device
> identifiers are published here.

Three steps take a YoLink sensor from sealed-and-cloud-locked to a live local entity.

## 1 · Key extraction

YoLink's **YL09** module is an STM32L0 paired with a Semtech SX127x LoRa radio. Behind the case, a 5-pin
header exposes the module's **factory ATE console** (3.3 V USB-serial, **57600 8N1**). That console answers
read-only `ATE get` commands for the device's **DevEUI**, **AppEUI/JoinEUI**, and **AppKey** — the LoRaWAN
root key.

The **[browser key extractor](https://sweitzja.github.io/radioha/yolink/)** does this over the Web Serial
API. It runs entirely on your machine, sends only `ATE enter` / `ATE get …` (never a write or erase command),
and the keys never leave your computer.

## 2 · Session-key derivation — the factory session key

Here is the twist that makes YoLink look un-decodable on the air: **it is OTAA LoRaWAN 1.1, but it joins only
once — at the factory.** The sensor performs its OTAA join on the production line, derives its 1.1 session
keys, and **persists them** (together with its frame counters) across every battery change. By the time the
device reaches you it simply *resumes* an already-established session. You will **never** capture a
Join-Request / Join-Accept exchange, so on the air it is indistinguishable from ABP.

That **factory session key** is the whole problem. The root **AppKey** from step 1 is not enough to read
traffic — LoRaWAN 1.1 derives the four session keys from the original join's **JoinNonce + DevNonce +
JoinEUI**, and those came from a join you never witnessed.

The way through is that the factory-assigned nonces are **small counters**:

1. Brute-force the JoinNonce / DevNonce pair.
2. For each candidate, run the **standard LoRaWAN 1.1 key-derivation** over the AppKey to produce candidate
   session keys.
3. Test each candidate against a **captured uplink's MIC** — specifically the 1.1 `cmacF` half, keyed by
   **FNwkSIntKey**.

The pair that reproduces the real MIC *is* the factory join. You then hold the true session keys —
**FNwkSIntKey, SNwkSIntKey, NwkSEncKey, and AppSKey** — in a few seconds on an ordinary CPU, without ever
seeing a join packet.

## 3 · Payload decode

With the session keys in hand it becomes ordinary LoRaWAN: validate each uplink's MIC with the network keys,
track the frame counter, and decrypt the **FRMPayload** with the **AppSKey**. RadioHA does all of this in its
own LoRaWAN stack inside Home Assistant.

Inside the decrypted payload is a compact YoLink application record. For example, the **YS7804** PIR motion
sensor (FPort 1) sends `00 | TYPE | STATE | …status…`, where the **TYPE** byte separates an event
(`0x28`, Alert → motion) from a status/report frame (`0x81` / `0x83` → clear). RadioHA maps the device model
to the right decoder automatically and creates the Home Assistant entities. Each model's byte layout was
confirmed by cross-checking RadioHA's decrypted values against YoLink's own cloud readings.

## How it runs in Home Assistant

A cheap single-channel ESP32 + LoRa gateway hears the sensor; **RadioHA** adopts it as a *YoLink-compatible*
LoRaWAN 1.1 device from the extracted keys and decodes its uplinks live — beside every other radio it
supports. See the project: **[github.com/sweitzja/radioha](https://github.com/sweitzja/radioha)**.

## Related work

Credit to the broader YoLink reverse-engineering community — notably
**[dynacylabs/yolink-re](https://github.com/dynacylabs/yolink-re)** for a deep hub and sensor teardown with
firmware and crypto analysis. This project focuses on the remaining mile: recovering a device's **session
keys** and turning live on-air uplinks into Home Assistant entities, hub-free and cloud-free.

## Use your own hardware only

This is an independent interoperability tool for **devices you own**. Opening a sensor and attaching wiring
can damage it and will likely void its warranty. The keys it reveals are **secrets** — anyone who has them
can impersonate or decrypt your device, so never share them or commit them anywhere public. “YoLink” and
“YoSmart” are trademarks of YoSmart, Inc.; this project is not affiliated with, authorized, or endorsed by
YoSmart. Trademarked names are used nominatively, only to describe interoperability with hardware you own.
