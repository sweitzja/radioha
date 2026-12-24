// RadioHA LoRaWAN test node for a Heltec CubeCell.
//
// Joins the way RadioHA's ESPHome nodes do: it starts on the well-known open key (all zeros), so approving it in
// RadioHA is one click with no key to type. Right after that first join it asks RadioHA for a private key (port 203:
// 0x01 + its X25519 public key; the answer is 0x02 + RadioHA's public key + a 4-byte check). Both sides derive the same
// key, which is never sent; the node saves it in flash and joins again with it. From then on RadioHA refuses the open
// key from this device. Hold the USER button while it starts to forget the private key (after "Remove device").
//
// The test uplink (port 2, every 60 s): counter (2 bytes, big endian), battery millivolts (2 bytes, big endian).
#include "Arduino.h"
#include "LoRaWan_APP.h"
#include <EEPROM.h>
#include <Curve25519.h>
#include <SHA256.h>
extern "C" {
#include "cmac.h"
}

// --- LoRaWAN settings the CubeCell library reads --------------------------------------------------------------------
uint8_t devEui[8] = {0};                                   // filled from the chip's own ID
uint8_t appEui[8] = {'R', 'a', 'd', 'i', 'o', 'H', 'A', 0};
uint8_t appKey[16] = {0};                                  // the open key, until a private one has been agreed
uint8_t nwkSKey[16] = {0}, appSKey[16] = {0};
uint32_t devAddr = 0;
uint16_t userChannelsMask[6] = {0xFF00, 0x0000, 0x0000, 0x0000, 0x0002, 0x0000};   // sub-band 2: 903.9 to 905.3 MHz
LoRaMacRegion_t loraWanRegion = ACTIVE_REGION;
DeviceClass_t loraWanClass = LORAWAN_CLASS;
uint32_t appTxDutyCycle = 60000;
bool overTheAirActivation = LORAWAN_NETMODE;
bool loraWanAdr = LORAWAN_ADR;
bool keepNet = LORAWAN_NET_RESERVE;
bool isTxConfirmed = LORAWAN_UPLINKMODE;
uint8_t appPort = 2;
uint8_t confirmedNbTrials = 4;

// --- the private key agreed with RadioHA ----------------------------------------------------------------------------
constexpr uint8_t KEY_PORT = 203;
constexpr char KEY_LABEL[] = "radioha-key-v1";
constexpr uint32_t KEY_MAGIC = 0x52484B31;                 // "RHK1"
struct SavedKey {
  uint32_t magic;
  uint8_t key[16];
};
static bool agreed_key = false;      // appKey is a private key from flash
static bool exchange_ready = false;  // a key pair has been made for this start
static bool key_asked = false;       // the last uplink was the key request
static uint8_t exchange_private[32], exchange_public[32];
static uint16_t counter = 0;

// AES-CMAC (RFC 4493), first four bytes: the same check LoRaWAN uses for its messages, from the LoRaWAN stack itself.
static void cmac4(const uint8_t *key, const uint8_t *data, size_t size, uint8_t *out) {
  AES_CMAC_CTX context;
  uint8_t full[16];
  AES_CMAC_Init(&context);
  AES_CMAC_SetKey(&context, key);
  AES_CMAC_Update(&context, data, size);
  AES_CMAC_Final(full, &context);
  memcpy(out, full, 4);
}

static void load_key() {
  SavedKey saved;
  EEPROM.begin(64);
  EEPROM.get(0, saved);
  pinMode(USER_KEY, INPUT);
  if (saved.magic == KEY_MAGIC && digitalRead(USER_KEY) == LOW) {
    Serial.println("USER button held: forgetting the private key");
    saved.magic = 0;
    EEPROM.put(0, saved);
    EEPROM.commit();
  }
  if (saved.magic == KEY_MAGIC) {
    memcpy(appKey, saved.key, 16);
    agreed_key = true;
  }
  Serial.println(agreed_key ? "Key: private (agreed with RadioHA)" : "Key: open (approve this device in RadioHA)");
}

static void make_key_pair() {
  // Curve25519::dh1 draws from the library's random source; stir in the radio's noise first.
  uint8_t noise[32];
  for (uint8_t i = 0; i < 32; i += 4) {
    const uint32_t value = Radio.Random();
    memcpy(noise + i, &value, 4);
  }
  for (uint8_t i = 0; i < 32; i++) {
    exchange_private[i] = noise[i] ^ (uint8_t) (micros() >> (i % 3)) ^ (uint8_t) getID();
  }
  // Clamp as X25519 asks, then the public key is private * base point.
  exchange_private[0] &= 0xF8;
  exchange_private[31] = (exchange_private[31] & 0x7F) | 0x40;
  Curve25519::eval(exchange_public, exchange_private, nullptr);
  exchange_ready = true;
}

static void accept_key(const uint8_t *data, size_t size) {
  if (size != 37 || data[0] != 0x02 || !exchange_ready || agreed_key) {
    return;
  }
  // key = SHA-256(shared secret, node public key, RadioHA public key, label), first 16 bytes.
  uint8_t shared[32], digest[32], check[4], proof[3 + 64] = {'R', 'H', 'K'};
  if (!Curve25519::eval(shared, exchange_private, data + 1)) {
    return;
  }
  SHA256 hash;
  hash.update(shared, 32);
  hash.update(exchange_public, 32);
  hash.update(data + 1, 32);
  hash.update(KEY_LABEL, sizeof(KEY_LABEL) - 1);
  hash.finalize(digest, 32);
  memcpy(proof + 3, exchange_public, 32);
  memcpy(proof + 35, data + 1, 32);
  cmac4(digest, proof, sizeof(proof), check);
  if (memcmp(check, data + 33, 4) != 0) {
    Serial.println("The key answer did not check out; ignored");
    return;
  }
  SavedKey saved;
  saved.magic = KEY_MAGIC;
  memcpy(saved.key, digest, 16);
  EEPROM.put(0, saved);
  if (!EEPROM.commit()) {
    Serial.println("Could not save the private key; staying on the open key");
    return;
  }
  Serial.println("A private key was agreed with RadioHA; restarting to join with it");
  delay(100);
  HW_Reset(0);
}

static void prepareTxFrame(uint8_t port) {
  (void) port;
  if (!agreed_key) {
    // Still on the open key: every message asks for a private one until RadioHA answers.
    if (!exchange_ready) {
      make_key_pair();
    }
    appPort = KEY_PORT;
    appDataSize = 33;
    appData[0] = 0x01;
    memcpy(appData + 1, exchange_public, 32);
    key_asked = true;
    Serial.println("Asking RadioHA for a private key");
    return;
  }
  const uint16_t millivolts = getBatteryVoltage();
  counter++;
  appPort = 2;
  appDataSize = 4;
  appData[0] = counter >> 8;
  appData[1] = counter;
  appData[2] = millivolts >> 8;
  appData[3] = millivolts;
  Serial.printf("Uplink %u, battery %u mV\r\n", counter, millivolts);
}

void downLinkDataHandle(McpsIndication_t *indication) {
  Serial.printf("Downlink: port %u, %u bytes, RSSI %d, SNR %d\r\n", indication->Port, indication->BufferSize,
                indication->Rssi, indication->Snr);
  if (indication->Port == KEY_PORT) {
    accept_key(indication->Buffer, indication->BufferSize);
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\r\nRadioHA CubeCell LoRaWAN test node");
  load_key();
  deviceState = DEVICE_STATE_INIT;
  LoRaWAN.ifskipjoin();
}

void loop() {
  switch (deviceState) {
    case DEVICE_STATE_INIT: {
      LoRaWAN.generateDeveuiByChipID();
      printDevParam();
      LoRaWAN.init(loraWanClass, loraWanRegion);
      deviceState = DEVICE_STATE_JOIN;
      break;
    }
    case DEVICE_STATE_JOIN: {
      LoRaWAN.join();
      break;
    }
    case DEVICE_STATE_SEND: {
      prepareTxFrame(appPort);
      LoRaWAN.send();
      deviceState = DEVICE_STATE_CYCLE;
      break;
    }
    case DEVICE_STATE_CYCLE: {
      // On the open key the request is repeated quickly; afterwards one report a minute.
      txDutyCycleTime = (agreed_key ? appTxDutyCycle : 15000) + randr(0, APP_TX_DUTYCYCLE_RND);
      LoRaWAN.cycle(txDutyCycleTime);
      deviceState = DEVICE_STATE_SLEEP;
      break;
    }
    case DEVICE_STATE_SLEEP: {
      LoRaWAN.sleep();
      break;
    }
    default: {
      deviceState = DEVICE_STATE_INIT;
      break;
    }
  }
}
