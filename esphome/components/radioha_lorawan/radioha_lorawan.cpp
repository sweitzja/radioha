#include "radioha_lorawan.h"

#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

#ifdef USE_SENSOR
#include "esphome/components/sensor/sensor.h"
#endif
#ifdef USE_BINARY_SENSOR
#include "esphome/components/binary_sensor/binary_sensor.h"
#endif
#ifdef USE_TEXT_SENSOR
#include "esphome/components/text_sensor/text_sensor.h"
#endif
#include "lora_radio.h"

#include <span>

#include <esp_random.h>
#include <aes/esp_aes.h>
#include <mbedtls/ecdh.h>
#include <mbedtls/ecp.h>
#include <mbedtls/md.h>
#include <esp_attr.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_system.h>
#include <nvs.h>
#ifdef USE_ESPNOW
#include <esp_now.h>
#include <esp_wifi.h>
#endif

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <ctime>
#include <string_view>
#include <tuple>

namespace esphome::radioha_lorawan {
namespace {
constexpr char TAG[] = "radioha_lorawan";
constexpr uint8_t CATALOG_PORT = 201;
constexpr uint8_t REPORT_PORT = 202;
// Key exchange for a node on the open key: it sends 0x01 and its X25519 public key, RadioHA answers 0x02, its own
// public key and a 4-byte check. Both then hold the same key, which was never sent.
constexpr uint8_t KEY_PORT = 203;
// Firmware update (port 204). RadioHA: 01 offer (size, piece size, spreading factor, SHA-256), 02 piece (number, bytes),
// 04 stop. Node: 81 status (state, pieces held, pieces in all, then missing runs as start + count), 82 what is running
// (first 8 bytes of the image's hash, then 0 normal, 1 new and on trial, 2 went back to the old firmware).
constexpr uint8_t UPDATE_PORT = 204;
constexpr uint8_t TROUBLE_PORT = 205;   // what went wrong, told once RadioHA answers again
constexpr uint8_t UPDATE_RECEIVING = 1, UPDATE_DONE = 2, UPDATE_FAILED = 3;
constexpr uint32_t UPDATE_BURST_HZ = 923300000;   // the node listens here without pause while pieces arrive
constexpr uint32_t UPDATE_QUIET = 4000;           // no piece for this long: tell RadioHA what is missing
constexpr uint32_t UPDATE_GIVE_UP = 600000;
constexpr uint32_t TRIAL_LENGTH = 300000;         // a new firmware must hear from RadioHA within this, or goes back
constexpr uint8_t TRIAL_STARTS = 4;
constexpr char KEY_LABEL[] = "radioha-key-v1";
constexpr size_t MAX_CHANNELS = 64;
constexpr uint8_t LINK_MISSES = 2;      // unanswered link checks before joining again
constexpr uint32_t COUNTER_BLOCK = 32;  // the uplink counter is saved to flash once per this many uplinks
constexpr uint32_t BACK_OFF_GAP = 30000;  // an unanswered link check is given this long before the node sends more robustly
constexpr uint32_t ANSWER_WAIT = 2000;  // how long an answer from RadioHA is waited for before sleeping
constexpr uint32_t VALUE_WAIT = 5000;   // how long the first report waits for every sensor to have a value

// The session, so a restart or a wake from deep sleep carries on without joining again. Kept exactly in memory that
// survives deep sleep and resets, and in flash for after a power loss. In flash the uplink counter is stored ahead
// (a counter may skip forward, never repeat), which keeps flash writes rare.
struct Saved {
  uint32_t magic;
  uint8_t address[4], network_key[16], application_key[16], key_tag[4], schema[4];
  uint32_t up;
  int64_t down;
  uint16_t since_catalog, since_check;
  uint8_t link_missed, link_waiting;
  uint8_t rate, power_index;
  uint32_t sum;
};
constexpr uint32_t SAVED_MAGIC = 0x52484C32;   // "RHL2"
RTC_NOINIT_ATTR Saved kept;

uint32_t saved_sum(const Saved &saved) {
  uint32_t sum = 2166136261u;
  const auto *bytes = reinterpret_cast<const uint8_t *>(&saved);
  for (size_t i = 0; i < offsetof(Saved, sum); i++) {
    sum = (sum ^ bytes[i]) * 16777619u;
  }
  return sum;
}

// What went wrong since RadioHA last answered, for the message sent once it answers again. Kept apart from the
// session (which is dropped when the node joins again), in memory that survives deep sleep and resets.
struct Trouble {
  uint32_t magic;
  uint32_t last_answer;     // seconds on the node's clock, which runs on through sleep; 0 = not known
  uint32_t check_counter;   // uplink counter of the link check asked last
  uint32_t since;           // uplink counter of the first link check that went unanswered
  uint16_t sent;            // uplinks from that one on that were sent without an answer
  uint16_t joins;           // join requests sent
  uint8_t missed;           // link checks that went unanswered
  uint8_t from_rate;        // data rate before the first of them
  uint8_t rejoin;           // 0 = kept its session, 1 = joined again: no answers, 2 = joined again: its key was dropped
  uint8_t restart;          // esp_reset_reason() of a start that was not a wake from sleep, else 0
  uint32_t sum;
};
constexpr uint32_t TROUBLE_MAGIC = 0x52485431;   // "RHT1"
RTC_NOINIT_ATTR Trouble trouble;

uint32_t trouble_sum() {
  uint32_t sum = 2166136261u;
  const auto *bytes = reinterpret_cast<const uint8_t *>(&trouble);
  for (size_t i = 0; i < offsetof(Trouble, sum); i++) {
    sum = (sum ^ bytes[i]) * 16777619u;
  }
  return sum;
}

void trouble_seal() {
  trouble.magic = TROUBLE_MAGIC;
  trouble.sum = trouble_sum();
}

void append_u32(std::vector<uint8_t> &output, uint32_t value) {
  for (int shift = 24; shift >= 0; shift -= 8) {
    output.push_back(static_cast<uint8_t>(value >> shift));
  }
}

void append_string(std::vector<uint8_t> &output, std::string_view value, size_t limit) {
  size_t end = std::min(value.size(), limit);
  if (end < value.size()) {
    while (end && (static_cast<uint8_t>(value[end]) & 0xC0) == 0x80) {
      --end;
    }
  }
  output.push_back(static_cast<uint8_t>(end));
  if (end) {
    output.insert(output.end(), value.begin(), value.begin() + end);
  }
}

bool due(uint32_t now, uint32_t deadline) { return static_cast<int32_t>(now - deadline) >= 0; }

uint8_t nibble(char value) { return value <= '9' ? value - '0' : (value | 0x20) - 'a' + 10; }

void aes(const uint8_t *key, const uint8_t *input, uint8_t *output) {
  // The ESP32's own AES driver (hardware where the chip has it).
  esp_aes_context context;
  esp_aes_init(&context);
  esp_aes_setkey(&context, key, 128);
  esp_aes_crypt_ecb(&context, ESP_AES_ENCRYPT, input, output);
  esp_aes_free(&context);
}

void double_block(const uint8_t *input, uint8_t *output) {
  const uint8_t carry = input[0] & 0x80;
  for (int i = 0; i < 15; i++) {
    output[i] = static_cast<uint8_t>((input[i] << 1) | (input[i + 1] >> 7));
  }
  output[15] = static_cast<uint8_t>((input[15] << 1) ^ (carry ? 0x87 : 0));
}

// AES-CMAC (RFC 4493); LoRaWAN uses its first four bytes as the message check code.
void cmac(const uint8_t *key, const uint8_t *message, size_t size, uint8_t *mic) {
  uint8_t zero[16] = {}, l[16], k1[16], k2[16], x[16] = {}, last[16] = {};
  aes(key, zero, l);
  double_block(l, k1);
  double_block(k1, k2);
  const size_t blocks = size ? (size + 15) / 16 : 1;
  const bool complete = size && size % 16 == 0;
  for (size_t block = 0; block + 1 < blocks; block++) {
    for (int i = 0; i < 16; i++) {
      x[i] ^= message[16 * block + i];
    }
    aes(key, x, x);
  }
  const size_t tail = size - 16 * (blocks - 1);
  if (tail) {
    memcpy(last, message + 16 * (blocks - 1), tail);
  }
  if (!complete) {
    last[tail] = 0x80;
  }
  for (int i = 0; i < 16; i++) {
    x[i] ^= last[i] ^ (complete ? k1[i] : k2[i]);
  }
  uint8_t full[16];
  aes(key, x, full);
  memcpy(mic, full, 4);
}

void data_mic(const uint8_t *key, const uint8_t *address, uint32_t counter, uint8_t direction, const uint8_t *message,
              size_t size, uint8_t *mic) {
  std::vector<uint8_t> block{0x49, 0, 0, 0, 0, direction, address[0], address[1], address[2], address[3],
                             uint8_t(counter), uint8_t(counter >> 8), uint8_t(counter >> 16), uint8_t(counter >> 24),
                             0, uint8_t(size)};
  block.insert(block.end(), message, message + size);
  cmac(key, block.data(), block.size(), mic);
}

void crypt(const uint8_t *key, const uint8_t *address, uint32_t counter, uint8_t direction, uint8_t *data, size_t size) {
  uint8_t block[16] = {0x01, 0, 0, 0, 0, direction, address[0], address[1], address[2], address[3],
                       uint8_t(counter), uint8_t(counter >> 8), uint8_t(counter >> 16), uint8_t(counter >> 24), 0, 0};
  uint8_t stream[16];
  for (size_t offset = 0; offset < size; offset += 16) {
    block[15] = static_cast<uint8_t>(offset / 16 + 1);
    aes(key, block, stream);
    for (size_t i = 0; i < 16 && offset + i < size; i++) {
      data[offset + i] ^= stream[i];
    }
  }
}

int random_bytes(void *, unsigned char *output, size_t size) {
  esp_fill_random(output, size);
  return 0;
}

// X25519 (RFC 7748). Without a peer, makes a new private key and its public key; with one, the shared secret.
bool x25519(uint8_t *private_key, uint8_t *public_key, const uint8_t *peer, uint8_t *shared) {
  mbedtls_ecp_group group;
  mbedtls_ecp_point point;
  mbedtls_mpi secret, result;
  mbedtls_ecp_group_init(&group);
  mbedtls_ecp_point_init(&point);
  mbedtls_mpi_init(&secret);
  mbedtls_mpi_init(&result);
  size_t written = 0;
  bool ok = mbedtls_ecp_group_load(&group, MBEDTLS_ECP_DP_CURVE25519) == 0;
  if (ok && peer == nullptr) {
    ok = mbedtls_ecdh_gen_public(&group, &secret, &point, random_bytes, nullptr) == 0 &&
         mbedtls_mpi_write_binary_le(&secret, private_key, 32) == 0 &&
         mbedtls_ecp_point_write_binary(&group, &point, MBEDTLS_ECP_PF_UNCOMPRESSED, &written, public_key, 32) == 0 &&
         written == 32;
  } else if (ok) {
    ok = mbedtls_mpi_read_binary_le(&secret, private_key, 32) == 0 &&
         mbedtls_ecp_point_read_binary(&group, &point, peer, 32) == 0 &&
         mbedtls_ecdh_compute_shared(&group, &result, &point, &secret, random_bytes, nullptr) == 0 &&
         mbedtls_mpi_write_binary_le(&result, shared, 32) == 0;
  }
  mbedtls_mpi_free(&result);
  mbedtls_mpi_free(&secret);
  mbedtls_ecp_point_free(&point);
  mbedtls_ecp_group_free(&group);
  return ok;
}

#ifdef USE_RADIOHA_LORA
// US915: eight 125 kHz uplink channels in each sub-band; the answer comes on one of eight 500 kHz channels.
constexpr uint32_t UPLINK_BASE_HZ = 902300000, UPLINK_STEP_HZ = 200000;
constexpr uint32_t WIDE_BASE_HZ = 903000000, WIDE_STEP_HZ = 1600000;   // the one 500 kHz uplink channel of each sub-band
constexpr uint8_t WIDE_RATE = 4;                                       // DR4: SF8 at 500 kHz, half the time on air of SF7
constexpr uint8_t RETRIED = 0x80;   // in link_missed_: this unanswered check has had its one try again as it was
// The spreading factor a data rate sends at.
constexpr uint8_t rate_sf(uint8_t rate) { return rate == WIDE_RATE ? 8 : 10 - rate; }
constexpr uint32_t DOWNLINK_BASE_HZ = 923300000, DOWNLINK_STEP_HZ = 600000;
constexpr uint8_t RX2_SPREADING_FACTOR = 12;
constexpr uint32_t JOIN_DELAY = 5000, DATA_DELAY = 1000;   // from the end of a message to the first receive window
constexpr uint32_t RX1_LENGTH = 750;                       // then the second window, which opens a second after the first
constexpr uint32_t RX2_END = 2000;                         // after the first window opens
#endif

// ESPHome changed how an entity gives its device class; both ways are handled.
template<typename C, size_t N> constexpr size_t span_size(const char *(C::*)(std::span<char, N>) const) { return N; }
template<typename T> std::string device_class_of(T *entity) {
  if constexpr (requires { entity->get_device_class_ref(); }) {
    return entity->get_device_class_ref().str();
  } else {
    std::array<char, span_size(&T::get_device_class_to)> buffer{};
    return entity->get_device_class_to(buffer);
  }
}

// A firmware received over the radio is on trial until it has heard from RadioHA. Kept in flash: "trial" (1 on
// trial, 2 went back and not yet reported), where the new and the old firmware are, and how often it has started.
uint8_t trial_state(uint32_t *trial_at = nullptr, uint32_t *previous_at = nullptr) {
  uint8_t state = 0;
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READONLY, &nvs) == ESP_OK) {
    nvs_get_u8(nvs, "trial", &state);
    if (trial_at != nullptr) nvs_get_u32(nvs, "trial_at", trial_at);
    if (previous_at != nullptr) nvs_get_u32(nvs, "prev_at", previous_at);
    nvs_close(nvs);
  }
  return state;
}

void set_trial(uint8_t state, uint8_t starts = 0) {
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_set_u8(nvs, "trial", state);
    nvs_set_u8(nvs, "boots", starts);
    nvs_commit(nvs);
    nvs_close(nvs);
  }
}

void previous_firmware(const char *reason) {
  uint32_t trial_at = 0, previous_at = 0;
  trial_state(&trial_at, &previous_at);
  ESP_LOGE(TAG, "Going back to the previous firmware: %s", reason);
  auto found = esp_partition_find(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_ANY, nullptr);
  for (; found != nullptr; found = esp_partition_next(found)) {
    const auto *partition = esp_partition_get(found);
    if (partition->address == previous_at && esp_ota_set_boot_partition(partition) == ESP_OK) {
      set_trial(2);
      esp_restart();
    }
  }
  set_trial(0);   // nothing to go back to
}

template<typename T> void parse_reversed(const char *hex, T &output) {
  const size_t size = output.size();
  for (size_t i = 0; i < size; i++) {
    output[size - 1 - i] = (nibble(hex[2 * i]) << 4) | nibble(hex[2 * i + 1]);
  }
}
}  // namespace

void Node::set_app_key(const char *hex) {
  for (size_t i = 0; i < this->app_key_.size(); i++) {
    this->app_key_[i] = (nibble(hex[2 * i]) << 4) | nibble(hex[2 * i + 1]);
    this->configured_key_[i] = this->app_key_[i];
  }
}

void Node::set_join_eui(const char *hex) { parse_reversed(hex, this->join_eui_); }

void Node::add_channel_(Kind kind, EntityBase *entity, std::string unit, std::string device_class) {
  if (entity->is_internal()) {
    return;
  }
  uint32_t device_id = 0;
#ifdef USE_DEVICES
  device_id = entity->get_device_id();
#endif
  this->channels_.push_back({kind, device_id, entity->get_object_id_hash(), entity, std::move(unit), std::move(device_class)});
}

bool Node::build_catalog_() {
  auto key = [](const Channel &channel) { return std::tie(channel.kind, channel.device, channel.object); };
  std::sort(this->channels_.begin(), this->channels_.end(), [&](const Channel &a, const Channel &b) {
    return key(a) < key(b);
  });
  if (this->channels_.empty() || this->channels_.size() > MAX_CHANNELS ||
      std::adjacent_find(this->channels_.begin(), this->channels_.end(), [&](const Channel &a, const Channel &b) {
        return key(a) == key(b);
      }) != this->channels_.end()) {
    return false;
  }
  append_u32(this->catalog_, std::max(this->report_interval_, this->longest_interval_) / 1000);
  const auto &friendly_name = App.get_friendly_name();
  const auto &node_name = friendly_name.empty() ? App.get_name() : friendly_name;
  append_string(this->catalog_, {node_name.c_str(), node_name.size()}, 120);
  this->catalog_.push_back(static_cast<uint8_t>(this->channels_.size()));
  for (const auto &channel : this->channels_) {
    auto *entity = channel.entity;
    this->catalog_.push_back(channel.kind);
    append_u32(this->catalog_, channel.device);
    append_u32(this->catalog_, channel.object);
    uint8_t decimals = 0;
    uint8_t state_class = 0;
#ifdef USE_SENSOR
    if (channel.kind == NUMERIC) {
      auto *sensor = static_cast<sensor::Sensor *>(entity);
      decimals = std::clamp<int>(sensor->get_accuracy_decimals(), 0, 16);
      state_class = sensor->get_state_class();
    }
#endif
    this->catalog_.insert(this->catalog_.end(), {decimals, state_class, entity->get_entity_category()});
    const auto &name = entity->get_name();
    std::string_view label = name.empty() ? std::string_view{node_name.c_str(), node_name.size()}
                                          : std::string_view{name.c_str(), name.size()};
    append_string(this->catalog_, label, 120);
    append_string(this->catalog_, channel.unit, 47);
    append_string(this->catalog_, channel.device_class, 47);
  }
  std::array<uint8_t, 32> hash;
  if (mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), this->catalog_.data(), this->catalog_.size(), hash.data()) != 0) {
    return false;
  }
  std::copy_n(hash.begin(), this->schema_.size(), this->schema_.begin());
  return true;
}

void UpdateGuard::setup() {
  uint32_t trial_at = 0;
  if (trial_state(&trial_at) != 1) {
    return;
  }
  if (esp_ota_get_running_partition()->address != trial_at) {
    set_trial(2);   // the bootloader already went back
    return;
  }
  uint8_t starts = 0;
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READONLY, &nvs) == ESP_OK) {
    nvs_get_u8(nvs, "boots", &starts);
    nvs_close(nvs);
  }
  if (++starts >= TRIAL_STARTS) {
    previous_firmware("it kept restarting");
  }
  set_trial(1, starts);
}

void Node::setup() {
#ifdef USE_SENSOR
  for (auto *entity : App.get_sensors()) {
    this->add_channel_(NUMERIC, entity, entity->get_unit_of_measurement_ref().str(), device_class_of(entity));
  }
#endif
#ifdef USE_BINARY_SENSOR
  for (auto *entity : App.get_binary_sensors()) {
    this->add_channel_(BINARY, entity, "", device_class_of(entity));
  }
#endif
#ifdef USE_TEXT_SENSOR
  for (auto *entity : App.get_text_sensors()) {
    this->add_channel_(TEXT, entity, "", device_class_of(entity));
  }
#endif
  if (!this->build_catalog_()) {
    ESP_LOGE(TAG, "Could not prepare the sensor catalog (1 to %u exposed sensors are needed)", unsigned(MAX_CHANNELS));
    this->mark_failed();
    return;
  }
  // DevEUI from the MAC address with FF FE in the middle (EUI-64), sent least significant byte first.
  uint8_t mac[6];
  get_mac_address_raw(mac);
  const uint8_t eui[8] = {mac[0], mac[1], mac[2], 0xFF, 0xFE, mac[3], mac[4], mac[5]};
  for (int i = 0; i < 8; i++) {
    this->dev_eui_[7 - i] = eui[i];
  }
  // A join nonce may be used once, so the counter survives restarts.
  nvs_handle_t nvs;
  uint32_t stored = esp_random();
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_get_u32(nvs, "nonce", &stored);
    // A key agreed with RadioHA earlier replaces the open key. A key set in the configuration always wins.
    size_t length = this->app_key_.size();
    std::array<uint8_t, 16> agreed;
    if (this->open_key_() && this->key_exchange_ && nvs_get_blob(nvs, "key", agreed.data(), &length) == ESP_OK &&
        length == agreed.size()) {
      this->app_key_ = agreed;
      this->agreed_key_ = true;
    }
    nvs_close(nvs);
  }
  this->dev_nonce_ = static_cast<uint16_t>(stored);
  this->started_ = millis();
  if (trouble.magic != TROUBLE_MAGIC || trouble.sum != trouble_sum()) {
    trouble = Trouble{};          // power was lost: nothing is known from before
  }
  if (esp_reset_reason() != ESP_RST_DEEPSLEEP) {
    trouble.restart = static_cast<uint8_t>(esp_reset_reason());
  }
  trouble_seal();
  // After power-on or a restart (not a wake from sleep), tell RadioHA which firmware is running.
  const uint8_t trial = trial_state();
  this->probation_ = trial == 1;
  this->info_state_ = trial;
  this->info_pending_ = trial != 0 || esp_reset_reason() != ESP_RST_DEEPSLEEP;
  if (this->probation_) {
    ESP_LOGW(TAG, "New firmware on trial: it is kept once RadioHA answers");
  }
#ifdef USE_RADIOHA_LORA
  if (this->radio_ != nullptr && !this->radio_->begin()) {
    ESP_LOGE(TAG, "The LoRa radio does not answer. Check its pins and power.");
    this->mark_failed();
    return;
  }
#endif
  if (this->radio_ != nullptr) {
#ifdef USE_RADIOHA_LORA
    this->max_power_ = this->radio_->tx_power();
#endif
    if (this->adaptive_) {
      this->use_rate_(1, 0);   // join at the rate that reaches furthest; RadioHA raises it when the signal has room
    }
  } else {
    this->adaptive_ = false;   // nothing to adapt on an ESP-NOW link
  }
  if (!this->restore_()) {
    this->next_join_ = millis() + 500 + esp_random() % 1000;
  } else if (trouble.restart != 0 || trouble.missed != 0) {
    this->next_link_check_ = millis();   // something to tell: ask for an answer with the first message
  }
}

void Node::note_missed_() {
  if (trouble.missed == 0 && trouble.rejoin == 0) {
    trouble.since = trouble.check_counter;
    trouble.from_rate = this->data_rate_;
  }
  if (trouble.missed < 255) {
    trouble.missed++;
  }
  trouble_seal();
}

void Node::contact_() {
  // A genuine message from RadioHA. If something went wrong before it, RadioHA is told now, while it hears the node.
  const uint32_t now_s = static_cast<uint32_t>(time(nullptr));
  const bool something = trouble.missed != 0 || trouble.rejoin != 0 || trouble.restart != 0;
  if (something && !this->trouble_due_) {
    this->trouble_gap_ = trouble.last_answer != 0 && now_s >= trouble.last_answer ? now_s - trouble.last_answer : UINT32_MAX;
    if (trouble.rejoin == 0 && trouble.missed != 0) {
      trouble.sent = this->up_counter_ > trouble.since
          ? static_cast<uint16_t>(std::min<uint32_t>(65535, this->up_counter_ - 1 - trouble.since)) : 0;
    }
    this->trouble_due_ = true;
  } else if (!something) {
    trouble.joins = 0;
  }
  trouble.last_answer = std::max<uint32_t>(1, now_s);
  trouble_seal();
}

int Node::power_dbm_(uint8_t power_index) const {
  return std::max(2, std::min<int>(this->max_power_, 30 - 2 * power_index));
}

const char *Node::radio_chip() const {
#ifdef USE_RADIOHA_LORA
  return this->radio_ != nullptr ? this->radio_->describe() : "";
#else
  return "";
#endif
}

void Node::use_rate_(uint8_t rate, uint8_t power_index) {
  if (rate != this->data_rate_) {
    this->set_data_rate(rate);
    if (!this->body_.empty()) {
      this->fragment_ = 0;     // pieces change size with the rate: what was part-sent starts again
    }
  }
  this->power_index_ = power_index;
#ifdef USE_RADIOHA_LORA
  if (this->radio_ != nullptr) {
    this->radio_->set_tx_power(this->power_dbm_(power_index));
  }
#endif
}

void Node::adr_request_(uint8_t count, uint8_t rate, uint8_t power_index) {
  // LinkADRReq. The channel mask is acknowledged and not used: this node keeps to its sub-band, which RadioHA leaves on.
  const bool rate_ok = this->adaptive_ && (rate == 15 || (rate >= 1 && rate <= WIDE_RATE));
  const bool power_ok = this->adaptive_ && (power_index == 15 || power_index <= 14);
  const uint8_t status = 0x01 | (rate_ok ? 0x02 : 0) | (power_ok ? 0x04 : 0);
  if (status == 0x07) {
    const uint8_t new_rate = rate == 15 ? this->data_rate_ : rate;
    const uint8_t new_power = power_index == 15 ? this->power_index_ : power_index;
    ESP_LOGI(TAG, "RadioHA set the data rate: SF%u%s (was SF%u), transmit power %d dBm", rate_sf(new_rate),
             new_rate == WIDE_RATE ? " at 500 kHz" : "", rate_sf(this->data_rate_),
             this->power_dbm_(new_power));
    this->use_rate_(new_rate, new_power);
  } else {
    ESP_LOGW(TAG, "RadioHA asked for data rate %u, power step %u: not possible here", rate, power_index);
  }
  for (uint8_t i = 0; i < count; i++) {
    this->answers_.insert(this->answers_.end(), {0x03, status});
  }
}

void Node::back_off_(uint32_t now) {
  // A link check went unanswered. The first time it is only asked again with the next message: one lost answer (Home
  // Assistant restarting, say) is no reason to spend more power. After that, before counting it towards joining again,
  // send more robustly and ask once more: first at full power, then one data rate slower each time.
  if (!this->adaptive_ || !this->joined_ || !this->link_waiting_ || this->update_active_ || this->test_waiting_ ||
      this->radio_state_ != RADIO_IDLE || (this->power_index_ == 0 && this->data_rate_ <= 1) ||
      !due(now, this->link_asked_ + BACK_OFF_GAP)) {
    return;
  }
  this->note_missed_();
  if ((this->link_missed_ & RETRIED) == 0) {
    this->link_missed_ |= RETRIED;
    ESP_LOGW(TAG, "No answer from RadioHA: asking once more before sending stronger");
  } else {
    if (this->power_index_ != 0) {
      this->use_rate_(this->data_rate_, 0);
    } else {
      this->use_rate_(this->data_rate_ - 1, 0);
    }
    ESP_LOGW(TAG, "No answer from RadioHA: sending at SF%u and full power now", rate_sf(this->data_rate_));
  }
  this->link_waiting_ = false;
  this->next_link_check_ = now;   // asked again with the next message
  this->store_(false);
}

void Node::dump_config() {
  ESP_LOGCONFIG(TAG, "RadioHA LoRaWAN node:\n  DevEUI: %02X%02X%02X%02X%02X%02X%02X%02X\n  Sensors: %u\n  Joined: %s",
                this->dev_eui_[7], this->dev_eui_[6], this->dev_eui_[5], this->dev_eui_[4], this->dev_eui_[3],
                this->dev_eui_[2], this->dev_eui_[1], this->dev_eui_[0], unsigned(this->channels_.size()),
                YESNO(this->joined_));
  if (this->radio_ != nullptr) {
#ifdef USE_RADIOHA_LORA
    ESP_LOGCONFIG(TAG, "  Chip: %s, up to %d dBm", this->radio_->describe(), this->max_power_);
#endif
    ESP_LOGCONFIG(TAG, "  Radio: LoRa, US915 sub-band %u, SF%u at 125 kHz, pieces of %u bytes\n  Data rate: %s", this->sub_band_,
                  rate_sf(this->data_rate_), unsigned(this->chunk_size_),
                  this->adaptive_ ? "adaptive, set by RadioHA" : "fixed");
  }
  ESP_LOGCONFIG(TAG, "  Key: %s", this->agreed_key_ ? "private, agreed with RadioHA over the air"
                                  : this->open_key_() ? "open key (readings are not private)" : "from the configuration");
}

void Node::key_tag_(uint8_t *tag) const {
  const uint8_t label[] = {'R', 'H', 'S'};
  cmac(this->app_key_.data(), label, sizeof(label), tag);
}

void Node::store_(bool flash) {
  Saved saved{};
  saved.magic = SAVED_MAGIC;
  std::copy(this->dev_addr_.begin(), this->dev_addr_.end(), saved.address);
  std::copy(this->nwk_s_key_.begin(), this->nwk_s_key_.end(), saved.network_key);
  std::copy(this->app_s_key_.begin(), this->app_s_key_.end(), saved.application_key);
  std::copy(this->schema_.begin(), this->schema_.end(), saved.schema);
  this->key_tag_(saved.key_tag);
  saved.up = this->up_counter_;
  saved.down = this->down_counter_;
  saved.since_catalog = this->since_catalog_;
  saved.since_check = this->since_check_;
  saved.link_missed = this->link_missed_;
  saved.link_waiting = this->link_waiting_;
  saved.rate = this->data_rate_;
  saved.power_index = this->power_index_;
  saved.sum = saved_sum(saved);
  kept = saved;
  if (!flash) {
    return;
  }
  saved.up = this->up_ceiling_;
  saved.sum = saved_sum(saved);
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_set_blob(nvs, "session", &saved, sizeof(saved));
    nvs_commit(nvs);
    nvs_close(nvs);
  }
}

bool Node::restore_() {
  uint8_t tag[4];
  this->key_tag_(tag);
  auto valid = [&](const Saved &saved) {
    return saved.magic == SAVED_MAGIC && saved.sum == saved_sum(saved) && memcmp(saved.key_tag, tag, 4) == 0;
  };
  Saved saved = kept;
  bool exact = valid(saved);
  if (!exact) {
    size_t length = sizeof(saved);
    nvs_handle_t nvs;
    if (nvs_open("radioha_lw", NVS_READONLY, &nvs) != ESP_OK) {
      return false;
    }
    const bool read = nvs_get_blob(nvs, "session", &saved, &length) == ESP_OK && length == sizeof(saved);
    nvs_close(nvs);
    if (!read || !valid(saved)) {
      return false;
    }
  }
  std::copy_n(saved.address, 4, this->dev_addr_.begin());
  std::copy_n(saved.network_key, 16, this->nwk_s_key_.begin());
  std::copy_n(saved.application_key, 16, this->app_s_key_.begin());
  this->up_counter_ = saved.up;
  this->down_counter_ = saved.down;
  this->since_catalog_ = saved.since_catalog;
  this->since_check_ = saved.since_check;
  this->link_missed_ = saved.link_missed;
  this->link_waiting_ = saved.link_waiting;
  if (this->adaptive_ && saved.rate >= 1 && saved.rate <= WIDE_RATE && saved.power_index <= 14) {
    this->use_rate_(saved.rate, saved.power_index);
  }
  this->joined_ = true;
  // From flash the counter is already the one stored ahead; either way the next block is reserved now.
  this->up_ceiling_ = (this->up_counter_ / COUNTER_BLOCK + 1) * COUNTER_BLOCK;
  const uint32_t now = millis();
  const uint32_t catalog_every = std::max<uint32_t>(1, this->setup_interval_ / this->report_interval_);
  const bool catalog = !exact || memcmp(saved.schema, this->schema_.data(), 4) != 0 || this->since_catalog_ >= catalog_every;
  this->next_setup_ = catalog ? now : now + this->setup_interval_;
  this->next_report_ = this->next_send_ = now;
  this->next_link_check_ = now + this->link_check_interval_;
  this->link_asked_ = now - BACK_OFF_GAP;   // a check still unanswered from before the sleep has had its time
  // After a sleep the copy in flash already reserves this block of counters; writing it on every wake would wear the flash.
  this->store_(!exact);
  ESP_LOGI(TAG, "Carrying on the saved session (%s). DevAddr %02X%02X%02X%02X, uplink %u",
           exact ? "exact" : "from flash", this->dev_addr_[3], this->dev_addr_[2], this->dev_addr_[1], this->dev_addr_[0],
           unsigned(this->up_counter_));
  return true;
}

void Node::forget_session_() {
  kept.magic = 0;
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_erase_key(nvs, "session");
    nvs_commit(nvs);
    nvs_close(nvs);
  }
}

bool Node::has_value_(const Channel &channel) const {
  switch (channel.kind) {
#ifdef USE_SENSOR
    case NUMERIC:
      return channel.entity->has_state() && std::isfinite(static_cast<sensor::Sensor *>(channel.entity)->get_state());
#endif
#ifdef USE_BINARY_SENSOR
    case BINARY:   // keeps its own "has a value" flag; the one on the entity is never set for it
      return static_cast<binary_sensor::BinarySensor *>(channel.entity)->has_state();
#endif
#ifdef USE_TEXT_SENSOR
    case TEXT:
      return channel.entity->has_state();
#endif
    default:
      return false;
  }
}

bool Node::can_sleep() const {
  const uint32_t now = millis();
  if (this->radio_state_ != RADIO_IDLE || this->update_active_ || this->restart_at_ != 0 || this->probation_ ||
      this->info_pending_ || this->trouble_due_) {
    return false;                                 // a receive window is open, or a firmware update is under way
  }
  if (!this->joined_) {
    return this->join_asked_ && due(now, this->join_sent_ + ANSWER_WAIT);   // not approved yet: try again next wake
  }
  if (!this->reported_ || !this->body_.empty() || this->ack_pending_ || !this->answers_.empty()) {
    return false;
  }
  if (this->key_exchange_ && this->open_key_() && !due(now, this->started_ + 60000)) {
    return false;                                                           // the private key comes first
  }
  if (this->test_check_ || (this->link_waiting_ && !due(now, this->link_asked_ + ANSWER_WAIT))) {
    return false;
  }
  return due(now, this->last_sent_ + 500);                                  // time for a command to come back
}

bool Node::open_key_() const {
  return std::all_of(this->app_key_.begin(), this->app_key_.end(), [](uint8_t value) { return value == 0; });
}

void Node::forget_key() {
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_erase_key(nvs, "key");
    nvs_commit(nvs);
    nvs_close(nvs);
  }
  this->app_key_ = this->configured_key_;
  this->agreed_key_ = false;
  this->rejoin_("the agreed key was dropped", 2);
}

void Node::request_key_() {
  if (!this->exchange_ready_) {
    if (!x25519(this->exchange_private_.data(), this->exchange_public_.data(), nullptr, nullptr)) {
      ESP_LOGE(TAG, "Could not make a key pair; staying on the open key");
      this->key_exchange_ = false;
      return;
    }
    this->exchange_ready_ = true;
  }
  uint8_t request[33] = {0x01};
  memcpy(request + 1, this->exchange_public_.data(), 32);
  ESP_LOGI(TAG, "Asking RadioHA for a private key");
  this->send_uplink_(true, KEY_PORT, request, sizeof(request));
}

void Node::accept_key_(const uint8_t *data, size_t size) {
  if (size != 37 || data[0] != 0x02 || !this->exchange_ready_ || !this->open_key_()) {
    return;
  }
  // key = SHA-256(shared secret, both public keys, label), first 16 bytes; the check proves both sides got the same.
  uint8_t material[32 + 32 + 32 + sizeof(KEY_LABEL) - 1], digest[32], check[4];
  if (!x25519(this->exchange_private_.data(), nullptr, data + 1, material)) {
    return;
  }
  memcpy(material + 32, this->exchange_public_.data(), 32);
  memcpy(material + 64, data + 1, 32);
  memcpy(material + 96, KEY_LABEL, sizeof(KEY_LABEL) - 1);
  if (mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), material, sizeof(material), digest) != 0) {
    return;
  }
  uint8_t proof[3 + 64] = {'R', 'H', 'K'};
  memcpy(proof + 3, material + 32, 64);
  cmac(digest, proof, sizeof(proof), check);
  if (memcmp(check, data + 33, 4) != 0) {
    ESP_LOGW(TAG, "The key answer did not check out; ignored");
    return;
  }
  // Saved before it is used: RadioHA accepts either key until it sees a join with the new one.
  nvs_handle_t nvs;
  bool saved = false;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    saved = nvs_set_blob(nvs, "key", digest, 16) == ESP_OK && nvs_commit(nvs) == ESP_OK;
    nvs_close(nvs);
  }
  if (!saved) {
    ESP_LOGE(TAG, "Could not save the private key; staying on the open key");
    return;
  }
  std::copy_n(digest, 16, this->app_key_.begin());
  this->agreed_key_ = true;
  this->exchange_ready_ = false;
  this->exchange_private_.fill(0);
  this->rejoin_("a private key was agreed with RadioHA", 0);
}

void Node::rejoin_(const char *reason, uint8_t code) {
  ESP_LOGW(TAG, "Joining again: %s", reason);
  if (code != 0) {
    if (trouble.missed == 0 && trouble.rejoin == 0) {
      trouble.since = this->up_counter_;
      trouble.from_rate = this->data_rate_;
    }
    trouble.sent = static_cast<uint16_t>(std::min<uint32_t>(65535, this->up_counter_ - trouble.since));
    trouble.rejoin = code;
    trouble.joins = 0;
    trouble_seal();
  }
  this->joined_ = false;
  this->join_asked_ = false;   // no sleeping before the new join and the report after it
  this->reported_ = false;
  this->join_tries_ = 0;
  this->body_.clear();
  this->answers_.clear();
  if (this->adaptive_) {
    this->use_rate_(1, 0);
  }
  this->next_join_ = millis() + 1000;
  this->forget_session_();
}

void Node::send_join_() {
  this->dev_nonce_++;
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_set_u32(nvs, "nonce", this->dev_nonce_);
    nvs_commit(nvs);
    nvs_close(nvs);
  }
  std::vector<uint8_t> packet{0x00};
  packet.insert(packet.end(), this->join_eui_.begin(), this->join_eui_.end());
  packet.insert(packet.end(), this->dev_eui_.begin(), this->dev_eui_.end());
  packet.push_back(static_cast<uint8_t>(this->dev_nonce_));
  packet.push_back(static_cast<uint8_t>(this->dev_nonce_ >> 8));
  uint8_t mic[4];
  cmac(this->app_key_.data(), packet.data(), packet.size(), mic);
  packet.insert(packet.end(), mic, mic + 4);
  ESP_LOGI(TAG, "Join request %u for DevEUI %02X%02X%02X%02X%02X%02X%02X%02X. Approve it in RadioHA if this is the first.",
           unsigned(this->dev_nonce_), this->dev_eui_[7], this->dev_eui_[6], this->dev_eui_[5], this->dev_eui_[4],
           this->dev_eui_[3], this->dev_eui_[2], this->dev_eui_[1], this->dev_eui_[0]);
  this->join_asked_ = true;
  this->join_sent_ = millis();
  if (trouble.joins < 65535) {
    trouble.joins++;
    trouble_seal();
  }
  this->transmit_(std::move(packet), true);
}

void Node::transmit_(std::vector<uint8_t> packet, bool join) {
#ifdef USE_RADIOHA_LORA
  if (this->radio_ != nullptr) {
    // DR4 has one channel in each sub-band, 500 kHz wide; its answer comes on the downlink channel of the same number.
    const bool wide = this->data_rate_ == WIDE_RATE;
    this->radio_channel_ = wide ? (this->sub_band_ - 1) % 8 : esp_random() % 8;
    const uint32_t frequency = wide ? WIDE_BASE_HZ + WIDE_STEP_HZ * (this->sub_band_ - 1)
                                    : UPLINK_BASE_HZ + UPLINK_STEP_HZ * (8 * (this->sub_band_ - 1) + this->radio_channel_);
    const uint8_t spreading_factor = rate_sf(this->data_rate_);
    const uint32_t started = millis();
    const bool sent = this->radio_->send(packet.data(), packet.size(), frequency, spreading_factor, wide);
    this->radio_sent_ = millis();
    this->last_frequency_ = frequency;
    this->last_airtime_ = this->radio_sent_ - started;
    this->last_size_ = packet.size();
    this->frames_sent_++;
    if (!sent) {
      this->send_failures_++;
    }
    ESP_LOGD(TAG, "%s %u bytes on %.1f MHz at SF%u%s in %u ms", sent ? "Sent" : "Could not send", unsigned(packet.size()),
             frequency / 1e6, spreading_factor, wide ? " (500 kHz)" : "", unsigned(this->radio_sent_ - started));
    if (this->update_active_) {
      // During a firmware update RadioHA sends pieces back to back; the usual two windows do not apply.
      this->radio_listen_(UPDATE_BURST_HZ, this->update_sf_);
      this->radio_state_ = RADIO_BURST;
      return;
    }
    this->radio_delay_ = join ? JOIN_DELAY : DATA_DELAY;
    // First window: the downlink channel paired with the one just used, at the matching 500 kHz rate.
    this->radio_listen_(DOWNLINK_BASE_HZ + DOWNLINK_STEP_HZ * this->radio_channel_, std::max<uint8_t>(7, 10 - this->data_rate_));
    this->radio_state_ = RADIO_RX1;
    return;
  }
#endif
  if (this->packet_trigger_ != nullptr) {
    this->packet_trigger_->trigger(std::move(packet));
  }
}

void Node::radio_listen_(uint32_t frequency, uint8_t spreading_factor) {
#ifdef USE_RADIOHA_LORA
  this->radio_->listen(frequency, spreading_factor);
#endif
}

void Node::radio_close_() {
#ifdef USE_RADIOHA_LORA
  if (this->radio_ != nullptr && this->radio_state_ != RADIO_IDLE) {
    this->radio_->sleep();
  }
#endif
  this->radio_state_ = RADIO_IDLE;
}

void Node::radio_loop_(uint32_t now) {
#ifdef USE_RADIOHA_LORA
  std::vector<uint8_t> packet;
  float rssi, snr;
  if (this->radio_->read(packet, rssi, snr)) {
    this->heard(packet.data(), packet.size(), rssi, snr);
    if (this->radio_state_ == RADIO_IDLE) {
      return;
    }
  }
#endif
  const uint32_t first = this->radio_sent_ + this->radio_delay_;
  if (this->radio_state_ == RADIO_RX1 && due(now, first + RX1_LENGTH)) {
#ifdef USE_RADIOHA_LORA
    this->radio_listen_(DOWNLINK_BASE_HZ, RX2_SPREADING_FACTOR);
#endif
    this->radio_state_ = RADIO_RX2;
  } else if (this->radio_state_ == RADIO_RX2 && due(now, first + RX2_END)) {
    this->radio_close_();
  }
}

void Node::heard(const uint8_t *data, size_t size, float rssi, float snr) {
  const bool was_joined = this->joined_;
  const int64_t counter = this->down_counter_;
  this->receive(data, size);
  if (this->joined_ != was_joined || this->down_counter_ != counter) {
    // Meant for this node and genuine: nothing else is coming in this pair of windows.
    this->last_rssi_ = rssi;
    this->last_snr_ = snr;
    this->last_heard_ = millis();
    this->frames_heard_++;
    if (this->radio_state_ == RADIO_BURST) {
      return;                              // more pieces of the firmware follow
    }
    ESP_LOGD(TAG, "Heard %u bytes from a gateway at %.0f dBm, SNR %.1f dB", unsigned(size), rssi, snr);
    this->radio_close_();
  }
}

void Node::accept_join_(const uint8_t *data, size_t size) {
  if (this->joined_ || (size != 17 && size != 33)) {
    return;
  }
  // The server "decrypts" the accept so that a device only ever needs AES encryption.
  uint8_t plain[33] = {0x20};
  for (size_t offset = 1; offset < size; offset += 16) {
    aes(this->app_key_.data(), data + offset, plain + offset);
  }
  uint8_t mic[4];
  cmac(this->app_key_.data(), plain, size - 4, mic);
  if (memcmp(mic, plain + size - 4, 4) != 0) {
    return;   // for another device, or not from our server
  }
  uint8_t seed[16] = {0x01, plain[1], plain[2], plain[3], plain[4], plain[5], plain[6],
                      uint8_t(this->dev_nonce_), uint8_t(this->dev_nonce_ >> 8)};
  aes(this->app_key_.data(), seed, this->nwk_s_key_.data());
  seed[0] = 0x02;
  aes(this->app_key_.data(), seed, this->app_s_key_.data());
  std::copy_n(plain + 7, 4, this->dev_addr_.begin());
  this->up_counter_ = 0;
  this->down_counter_ = -1;
  this->joined_ = true;
  this->ack_pending_ = this->link_waiting_ = false;
  this->link_missed_ = 0;
  this->answers_.clear();
  this->body_.clear();
  const uint32_t now = millis();
  this->next_setup_ = this->next_report_ = this->next_send_ = now + 300;
  this->next_link_check_ = now + this->link_check_interval_;
  this->next_key_ = now + 3000;
  this->started_ = now;
  this->since_catalog_ = this->since_check_ = 0;
  this->up_ceiling_ = COUNTER_BLOCK;
  this->store_(true);
  this->contact_();
  ESP_LOGI(TAG, "Joined. DevAddr %02X%02X%02X%02X", this->dev_addr_[3], this->dev_addr_[2], this->dev_addr_[1],
           this->dev_addr_[0]);
}

void Node::accept_downlink_(const uint8_t *data, size_t size) {
  if (!this->joined_ || size < 12 || memcmp(data + 1, this->dev_addr_.data(), 4) != 0) {
    return;
  }
  const size_t options = data[5] & 0x0F;
  if (8 + options > size - 4) {
    return;
  }
  // The frame carries 16 bits of the counter; the rest follows from the last one accepted.
  const uint16_t low = static_cast<uint16_t>(data[6] | (data[7] << 8));
  int64_t counter = this->down_counter_ < 0 ? low : ((this->down_counter_ & ~int64_t(0xFFFF)) | low);
  if (counter <= this->down_counter_) {
    counter += 0x10000;
  }
  if (this->down_counter_ >= 0 && counter - this->down_counter_ > 16384) {
    return;   // an old frame played back
  }
  uint8_t mic[4];
  data_mic(this->nwk_s_key_.data(), this->dev_addr_.data(), static_cast<uint32_t>(counter), 1, data, size - 4, mic);
  if (memcmp(mic, data + size - 4, 4) != 0) {
    return;
  }
  this->down_counter_ = counter;
  this->contact_();
  if (this->probation_) {
    this->update_confirm_();
  }
  if (data[0] == 0xA0) {
    this->ack_pending_ = true;
  }
  uint8_t adr_count = 0, adr_rate = 15, adr_power = 15;
  for (size_t offset = 8; offset < 8 + options;) {
    const uint8_t command = data[offset];
    if (command == 0x02 && offset + 3 <= 8 + options) {          // LinkCheckAns: margin, gateway count
      ESP_LOGD(TAG, "Link check answered: margin %u dB, %u gateway(s)", data[offset + 1], data[offset + 2]);
      this->link_waiting_ = false;
      this->link_missed_ = 0;
      if (this->test_waiting_) {
        this->test_waiting_ = false;
        this->test_result_ = LINK_ANSWERED;
        this->test_margin_ = data[offset + 1];
        this->test_gateways_ = data[offset + 2];
      }
      offset += 3;
    } else if (command == 0x06) {                                // DevStatusReq: external power, margin unknown
      this->answers_.insert(this->answers_.end(), {0x06, 0x00, 0x00});
      offset += 1;
    } else if (command == 0x03 && offset + 5 <= 8 + options) {   // LinkADRReq: the last of a block decides
      adr_rate = data[offset + 1] >> 4;
      adr_power = data[offset + 1] & 0x0F;
      adr_count++;
      offset += 5;
    } else {
      break;                                                      // other radio settings do not apply to this link
    }
  }
  if (adr_count != 0) {
    this->adr_request_(adr_count, adr_rate, adr_power);
  }
  this->store_(!this->update_active_);   // pieces of a firmware arrive by the thousand: not one flash write each
  size_t start = 8 + options;
  if (start < size - 4 && data[start] != 0) {
    const uint8_t port = data[start];
    std::vector<uint8_t> payload(data + start + 1, data + size - 4);
    crypt(this->app_s_key_.data(), this->dev_addr_.data(), static_cast<uint32_t>(counter), 1, payload.data(), payload.size());
    if (port == UPDATE_PORT) {
      this->update_message_(payload.data(), payload.size());
      return;
    }
    ESP_LOGI(TAG, "Message on port %u, %u bytes", port, unsigned(payload.size()));
    if (port == KEY_PORT) {
      this->accept_key_(payload.data(), payload.size());
      return;
    }
    if (port == CATALOG_PORT) {
      // RadioHA does not hold the catalog the last report belongs to, so it could not use that report: send both.
      ESP_LOGI(TAG, "RadioHA asked for the sensor list");
      this->next_setup_ = this->next_report_ = millis();
      this->reported_ = false;                                    // no sleep before they are out
      return;
    }
    if (this->message_trigger_ != nullptr) {
      this->message_trigger_->trigger(port, std::move(payload));
    }
  }
  if (this->ack_pending_ || !this->answers_.empty()) {
    this->next_send_ = std::min<uint32_t>(this->next_send_, millis() + this->fragment_spacing_);
  }
}

void Node::receive(const uint8_t *data, size_t size) {
  if (this->deaf_ || size < 12 || size > 250) {
    return;
  }
  if (data[0] == 0x20) {
    this->accept_join_(data, size);
  } else if (data[0] == 0x60 || data[0] == 0xA0) {
    this->accept_downlink_(data, size);
  }
}

void Node::send_uplink_(bool has_port, uint8_t port, const uint8_t *payload, size_t size) {
  const uint32_t now = millis();
  // A link check is due by the clock, or for a node that sleeps, by the number of reports since the last one.
  const uint32_t check_every = std::max<uint32_t>(1, this->link_check_interval_ / this->report_interval_);
  if (this->test_check_) {
    // A link test asked for by hand: no answer is a result to show, not a reason to rejoin.
    this->test_check_ = false;
    this->test_waiting_ = true;
    this->test_result_ = LINK_WAITING;
    this->link_waiting_ = true;
    this->link_asked_ = now;
    this->since_check_ = 0;
    this->answers_.push_back(0x02);
    this->next_link_check_ = now + this->link_check_interval_;
    trouble.check_counter = this->up_counter_;
    trouble_seal();
  } else if (!this->update_active_ &&
             (this->probation_ || due(now, this->next_link_check_) || this->since_check_ >= check_every)) {
    if (this->link_waiting_) {
      if (due(now, this->link_asked_ + BACK_OFF_GAP)) {
        this->note_missed_();   // a check asked seconds ago (a firmware on trial asks every time) is not a miss yet
      }
      if ((++this->link_missed_ & ~RETRIED) >= LINK_MISSES) {
        this->rejoin_("RadioHA stopped answering", 1);
        return;
      }
    }
    this->link_waiting_ = true;
    this->link_asked_ = now;
    this->since_check_ = 0;
    this->answers_.push_back(0x02);
    this->next_link_check_ = now + this->link_check_interval_;
    trouble.check_counter = this->up_counter_;
    trouble_seal();
  }
  if (this->answers_.size() > 15) {
    this->answers_.resize(15);
  }
  std::vector<uint8_t> packet{0x40};
  packet.insert(packet.end(), this->dev_addr_.begin(), this->dev_addr_.end());
  packet.push_back(static_cast<uint8_t>((this->adaptive_ ? 0x80 : 0) | (this->ack_pending_ ? 0x20 : 0) | this->answers_.size()));
  packet.push_back(static_cast<uint8_t>(this->up_counter_));
  packet.push_back(static_cast<uint8_t>(this->up_counter_ >> 8));
  packet.insert(packet.end(), this->answers_.begin(), this->answers_.end());
  if (has_port) {
    packet.push_back(port);
    const size_t start = packet.size();
    packet.insert(packet.end(), payload, payload + size);
    crypt(this->app_s_key_.data(), this->dev_addr_.data(), this->up_counter_, 0, packet.data() + start, size);
  }
  uint8_t mic[4];
  data_mic(this->nwk_s_key_.data(), this->dev_addr_.data(), this->up_counter_, 0, packet.data(), packet.size(), mic);
  packet.insert(packet.end(), mic, mic + 4);
  this->up_counter_++;
  this->ack_pending_ = false;
  this->answers_.clear();
  this->last_sent_ = now;
  const bool block = this->up_counter_ >= this->up_ceiling_;
  if (block) {
    this->up_ceiling_ += COUNTER_BLOCK;
  }
  this->store_(block);
  this->transmit_(std::move(packet), false);
}

void Node::queue_report_() {
  // Catalog revision, validity bitmap, then the values in catalog order.
  this->body_.assign(this->schema_.begin(), this->schema_.end());
  const size_t mask = this->body_.size();
  this->body_.resize(mask + (this->channels_.size() + 7) / 8, 0);
  for (size_t i = 0; i < this->channels_.size(); i++) {
    const auto &channel = this->channels_[i];
    if (!this->has_value_(channel)) {
      continue;
    }
    switch (channel.kind) {
#ifdef USE_SENSOR
      case NUMERIC: {
        const float value = static_cast<sensor::Sensor *>(channel.entity)->get_state();
        if (!std::isfinite(value)) {
          continue;
        }
        append_u32(this->body_, std::bit_cast<uint32_t>(value));
        break;
      }
#endif
#ifdef USE_BINARY_SENSOR
      case BINARY:
        this->body_.push_back(static_cast<binary_sensor::BinarySensor *>(channel.entity)->state);
        break;
#endif
#ifdef USE_TEXT_SENSOR
      case TEXT:
        append_string(this->body_, static_cast<text_sensor::TextSensor *>(channel.entity)->state, 255);
        break;
#endif
      default:
        continue;
    }
    this->body_[mask + i / 8] |= 1U << (i % 8);
  }
}

void Node::send_fragment_() {
  const size_t chunk = this->chunk_size_;
  const size_t offset = this->fragment_ * chunk;
  const size_t end = std::min(offset + chunk, this->body_.size());
  std::vector<uint8_t> payload{this->fragment_++, static_cast<uint8_t>((this->body_.size() + chunk - 1) / chunk)};
  payload.insert(payload.end(), this->body_.begin() + offset, this->body_.begin() + end);
  if (end == this->body_.size()) {
    this->body_.clear();
    this->reported_ = this->reported_ || this->port_ == REPORT_PORT;
  }
  this->send_uplink_(true, this->port_, payload.data(), payload.size());
}

void Node::loop() {
  const uint32_t now = millis();
#ifdef USE_ESPNOW
  if (!this->listening_) {
    // With deep_sleep in the configuration, ESPHome's espnow component listens for only 50 ms in every 100 ms, so
    // about half of RadioHA's answers (single broadcasts, never repeated) were lost. Listen the whole time awake.
    this->listening_ = true;
    esp_now_set_wake_window(UINT16_MAX);
    esp_wifi_connectionless_module_set_wake_interval(ESP_WIFI_CONNECTIONLESS_INTERVAL_DEFAULT_MODE);
  }
#endif
  if (this->restart_at_ != 0 && due(now, this->restart_at_)) {
    App.safe_reboot();
    return;
  }
  if (this->probation_ && now > TRIAL_LENGTH) {
    previous_firmware("RadioHA was not reached");
    this->probation_ = false;
  }
  if (this->update_active_) {
    if (this->radio_state_ == RADIO_BURST) {
      this->radio_loop_(now);
    }
    this->update_loop_(now);
    if (this->update_active_ && (this->radio_state_ == RADIO_BURST || this->radio_ == nullptr)) {
      return;                               // reports wait until the update is over
    }
  }
  if (this->radio_state_ != RADIO_IDLE) {
    this->radio_loop_(now);
    if (this->radio_state_ != RADIO_IDLE) {
      return;                               // nothing is sent while a receive window is open
    }
  }
  if (this->test_waiting_ && due(now, this->link_asked_ + ANSWER_WAIT)) {
    ESP_LOGD(TAG, "Link test: no answer");
    this->test_waiting_ = false;
    this->test_result_ = LINK_NO_ANSWER;
    this->link_waiting_ = false;
    this->store_(false);
  }
  this->back_off_(now);
  if (!this->joined_) {
    if (due(now, this->next_join_)) {
      // Quick tries first, so an approval in the panel is picked up soon; then once a minute.
      this->next_join_ = now + (this->join_tries_ < 30 ? 10000 : 60000) + esp_random() % 2000;
      if (this->join_tries_ < 255) {
        this->join_tries_++;
      }
      this->send_join_();
    }
    return;
  }
  if (!due(now, this->next_send_)) {
    return;
  }
  if (this->body_.empty() && this->info_pending_) {
    uint8_t info[10] = {0x82};
    uint8_t hash[32] = {};
    esp_partition_get_sha256(esp_ota_get_running_partition(), hash);
    std::copy_n(hash, 8, info + 1);
    info[9] = this->info_state_;
    this->info_pending_ = false;
    if (this->info_state_ == 2) {
      set_trial(0);
    }
    this->next_send_ = now + this->fragment_spacing_;
    this->send_uplink_(true, UPDATE_PORT, info, sizeof(info));
    return;
  }
  if (this->body_.empty() && this->trouble_due_) {
    const auto whole = [](float value) -> uint8_t {
      return static_cast<uint8_t>(std::isfinite(value) ? static_cast<int8_t>(std::clamp(std::lround(value), -127L, 127L)) : int8_t(-128));
    };
    const uint32_t gap = this->trouble_gap_;
    // The last byte is the power step in use now, so RadioHA knows whether the node went back to full power.
    const uint8_t told[21] = {
        0x01, static_cast<uint8_t>(this->radio_ != nullptr ? 1 : 0), trouble.restart, trouble.missed, trouble.from_rate,
        this->data_rate_, static_cast<uint8_t>(std::min<uint16_t>(255, trouble.joins)),
        static_cast<uint8_t>(trouble.sent), static_cast<uint8_t>(trouble.sent >> 8),
        static_cast<uint8_t>(trouble.since), static_cast<uint8_t>(trouble.since >> 8),
        static_cast<uint8_t>(trouble.since >> 16), static_cast<uint8_t>(trouble.since >> 24),
        static_cast<uint8_t>(gap), static_cast<uint8_t>(gap >> 8), static_cast<uint8_t>(gap >> 16), static_cast<uint8_t>(gap >> 24),
        whole(this->last_rssi_), whole(this->last_snr_), trouble.rejoin, this->power_index_};
    ESP_LOGW(TAG, "Telling RadioHA what happened: %u unanswered check(s), %u message(s) sent meanwhile, %s, restart reason %u",
             trouble.missed, trouble.sent, trouble.rejoin != 0 ? "joined again" : "kept the session", trouble.restart);
    trouble.missed = trouble.rejoin = trouble.restart = 0;
    trouble.sent = trouble.joins = 0;
    trouble_seal();
    this->trouble_due_ = false;
    this->next_send_ = now + this->fragment_spacing_;
    this->send_uplink_(true, TROUBLE_PORT, told, sizeof(told));
    return;
  }
  if (this->body_.empty()) {
    if (due(now, this->next_setup_)) {
      this->port_ = CATALOG_PORT;
      this->body_ = this->catalog_;
      this->next_setup_ = now + this->setup_interval_;
      this->since_catalog_ = 0;
    } else if (due(now, this->next_report_)) {
      // Right after a start, wait briefly so the first report carries every sensor.
      if (!due(now, this->started_ + VALUE_WAIT) &&
          !std::all_of(this->channels_.begin(), this->channels_.end(), [this](const Channel &c) { return this->has_value_(c); })) {
        this->next_send_ = now + 50;
        return;
      }
      this->since_catalog_++;
      this->since_check_++;
      this->port_ = REPORT_PORT;
      this->queue_report_();
      this->next_report_ = now + this->report_interval_;
    } else if (this->key_exchange_ && this->open_key_() && due(now, this->next_key_)) {
      this->next_send_ = now + this->fragment_spacing_;
      this->next_key_ = now + 20000;
      this->request_key_();
      return;
    } else if (this->ack_pending_ || !this->answers_.empty() || this->test_check_) {
      this->next_send_ = now + this->fragment_spacing_;
      this->send_uplink_(false, 0, nullptr, 0);
      return;
    } else {
      return;
    }
    this->fragment_ = 0;
  }
  this->next_send_ = now + this->fragment_spacing_;
  this->send_fragment_();
}

void Node::update_confirm_() {
  this->probation_ = false;
  this->info_state_ = 0;
  set_trial(0);
  this->info_pending_ = true;   // tell RadioHA the trial is over
  ESP_LOGI(TAG, "RadioHA answered: the new firmware is kept");
}

void Node::update_message_(const uint8_t *data, size_t size) {
  const uint32_t now = millis();
  if (size >= 40 && data[0] == 0x01) {
    if (this->update_active_ && memcmp(data + 8, this->update_hash_.data(), 32) == 0) {
      // The same firmware again: RadioHA missed the answer, or goes on slower because too much was lost.
      const uint8_t sf = std::clamp<uint8_t>(data[7], 7, 12);
      if (sf != this->update_sf_) {
        ESP_LOGI(TAG, "Firmware update goes on at SF%u (was SF%u)", sf, this->update_sf_);
        this->update_sf_ = sf;
        this->update_last_data_ = now;
      } else if (!due(now, this->update_last_status_ + 1500)) {
        return;   // one of several copies: already answered
      }
      this->update_status_(UPDATE_RECEIVING);
      return;
    }
    const uint32_t image = data[1] | (data[2] << 8) | (data[3] << 16) | (uint32_t(data[4]) << 24);
    const uint16_t chunk = data[5] | (data[6] << 8);
    const auto *partition = esp_ota_get_next_update_partition(nullptr);
    if (partition == nullptr || image == 0 || image > partition->size || chunk == 0 || chunk > 240 ||
        (image + chunk - 1) / chunk > 0xFFFF) {
      ESP_LOGE(TAG, "Firmware update refused: %u bytes do not fit", unsigned(image));
      this->update_status_(UPDATE_FAILED);
      return;
    }
    ESP_LOGI(TAG, "Firmware update offered: %u bytes in pieces of %u at SF%u. Clearing the spare half of the flash",
             unsigned(image), chunk, std::clamp<uint8_t>(data[7], 7, 12));
    const uint32_t span = (image + 4095) & ~uint32_t(4095);
    for (uint32_t offset = 0; offset < span; offset += 65536) {
      if (esp_partition_erase_range(partition, offset, std::min<uint32_t>(65536, span - offset)) != ESP_OK) {
        this->update_status_(UPDATE_FAILED);
        return;
      }
      App.feed_wdt();
    }
    this->update_partition_ = partition;
    this->update_size_ = image;
    this->update_chunk_ = chunk;
    this->update_sf_ = std::clamp<uint8_t>(data[7], 7, 12);
    std::copy_n(data + 8, 32, this->update_hash_.begin());
    this->update_have_.assign((image + chunk - 1) / chunk, false);
    this->update_count_ = 0;
    this->update_last_data_ = millis();
    this->update_active_ = true;
    this->body_.clear();
    this->update_status_(UPDATE_RECEIVING);
  } else if (size >= 4 && data[0] == 0x02 && this->update_active_) {
    const size_t index = data[1] | (data[2] << 8);
    const size_t length = size - 3;
    const uint32_t offset = index * this->update_chunk_;
    this->update_last_data_ = now;
    if (index >= this->update_have_.size() || this->update_have_[index] || offset + length > this->update_size_ ||
        (length != this->update_chunk_ && offset + length != this->update_size_)) {
      return;
    }
    if (esp_partition_write(static_cast<const esp_partition_t *>(this->update_partition_), offset, data + 3, length) != ESP_OK) {
      return;
    }
    this->update_have_[index] = true;
    if (++this->update_count_ % 100 == 0) {
      ESP_LOGI(TAG, "Firmware update: %u of %u pieces", unsigned(this->update_count_), unsigned(this->update_have_.size()));
    }
    if (this->update_count_ == this->update_have_.size()) {
      this->update_finish_();
    }
  } else if (size >= 1 && data[0] == 0x04 && this->update_active_) {
    ESP_LOGW(TAG, "Firmware update stopped by RadioHA");
    this->update_active_ = false;
    this->update_have_.clear();
    this->radio_close_();
  }
}

void Node::update_status_(uint8_t state) {
  const size_t total = this->update_have_.size();
  std::vector<uint8_t> status{0x81, state, uint8_t(this->update_count_), uint8_t(this->update_count_ >> 8), uint8_t(total),
                              uint8_t(total >> 8)};
  // Runs of missing pieces, as many as fit in one message. RadioHA sends those and asks again.
  const size_t room = std::min<size_t>(this->chunk_size_, 200) - 1;
  for (size_t index = 0; state == UPDATE_RECEIVING && index < total && status.size() + 4 <= room;) {
    if (this->update_have_[index]) {
      index++;
      continue;
    }
    size_t end = index;
    while (end < total && !this->update_have_[end]) {
      end++;
    }
    status.insert(status.end(), {uint8_t(index), uint8_t(index >> 8), uint8_t(end - index), uint8_t((end - index) >> 8)});
    index = end;
  }
  status.push_back(this->update_sf_);   // the speed this node listens at, so RadioHA never sends at another
  this->update_last_status_ = millis();
  this->send_uplink_(true, UPDATE_PORT, status.data(), status.size());
}

void Node::update_loop_(uint32_t now) {
  if (due(now, this->update_last_data_ + UPDATE_GIVE_UP)) {
    ESP_LOGE(TAG, "Firmware update given up: nothing arrived for %u minutes", unsigned(UPDATE_GIVE_UP / 60000));
    this->update_active_ = false;
    this->update_have_.clear();
    this->radio_close_();
    return;
  }
  if (due(now, this->update_last_data_ + UPDATE_QUIET) && due(now, this->update_last_status_ + UPDATE_QUIET * 2)) {
    this->update_status_(UPDATE_RECEIVING);
  }
}

void Node::update_finish_() {
  const auto *partition = static_cast<const esp_partition_t *>(this->update_partition_);
  // Read back what is in the flash, so the check covers the writing too.
  uint8_t hash[32];
  mbedtls_md_context_t context;
  mbedtls_md_init(&context);
  bool good = mbedtls_md_setup(&context, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 0) == 0 &&
              mbedtls_md_starts(&context) == 0;
  uint8_t block[1024];
  for (uint32_t offset = 0; good && offset < this->update_size_; offset += sizeof(block)) {
    const size_t length = std::min<uint32_t>(sizeof(block), this->update_size_ - offset);
    good = esp_partition_read(partition, offset, block, length) == ESP_OK && mbedtls_md_update(&context, block, length) == 0;
    App.feed_wdt();
  }
  good = good && mbedtls_md_finish(&context, hash) == 0 && memcmp(hash, this->update_hash_.data(), 32) == 0;
  mbedtls_md_free(&context);
  this->update_active_ = false;
  this->update_have_.clear();
  this->radio_close_();
  const uint32_t previous = esp_ota_get_running_partition()->address;
  if (!good || esp_ota_set_boot_partition(partition) != ESP_OK) {
    ESP_LOGE(TAG, "Firmware update failed: %s", good ? "the image is not a valid firmware" : "the check of the whole image");
    this->update_status_(UPDATE_FAILED);
    return;
  }
  nvs_handle_t nvs;
  if (nvs_open("radioha_lw", NVS_READWRITE, &nvs) == ESP_OK) {
    nvs_set_u32(nvs, "trial_at", partition->address);
    nvs_set_u32(nvs, "prev_at", previous);
    nvs_set_u8(nvs, "boots", 0);
    nvs_set_u8(nvs, "trial", 1);
    nvs_commit(nvs);
    nvs_close(nvs);
  }
  ESP_LOGI(TAG, "Firmware update complete and checked. Restarting into it");
  this->update_status_(UPDATE_DONE);
  this->store_(true);
  this->restart_at_ = millis() + 4000;
}

}  // namespace esphome::radioha_lorawan
