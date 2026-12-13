#include "radioha_reporter.h"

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

#include <esp_random.h>
#include <mbedtls/md.h>
#include <nvs.h>

#include <algorithm>
#include <bit>
#include <cmath>
#include <string_view>
#include <tuple>

namespace esphome::radioha_reporter {
namespace {
constexpr char TAG[] = "radioha_reporter";
constexpr uint8_t SETUP = 0x11;
constexpr uint8_t REPORT = 0x12;
constexpr size_t CHUNK_SIZE = 80;
constexpr size_t TAG_SIZE = 12;
constexpr size_t MAX_CHANNELS = 64;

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

uint8_t nibble(char value) {
  return value <= '9' ? value - '0' : (value | 0x20) - 'a' + 10;
}
}  // namespace

void Reporter::set_key(const char *hex) {
  for (size_t i = 0; i < this->key_.size(); i++) {
    this->key_[i] = (nibble(hex[2 * i]) << 4) | nibble(hex[2 * i + 1]);
  }
}

bool Reporter::advance_boot_counter_() {
  nvs_handle_t nvs;
  if (nvs_open("radioha_report", NVS_READWRITE, &nvs) != ESP_OK) {
    return false;
  }
  esp_err_t result = nvs_get_u32(nvs, "boot", &this->boot_);
  bool ok = (result == ESP_OK || result == ESP_ERR_NVS_NOT_FOUND) && this->boot_ != UINT32_MAX &&
            nvs_set_u32(nvs, "boot", ++this->boot_) == ESP_OK && nvs_commit(nvs) == ESP_OK;
  nvs_close(nvs);
  return ok;
}

void Reporter::add_channel_(Kind kind, EntityBase *entity) {
  if (entity->is_internal()) {
    return;
  }
  uint32_t device_id = 0;
#ifdef USE_DEVICES
  device_id = entity->get_device_id();
#endif
  this->channels_.push_back({kind, device_id, entity->get_object_id_hash(), entity});
}

bool Reporter::build_catalog_() {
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
  append_u32(this->catalog_, this->report_interval_ / 1000);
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
    char name_buffer[ENTITY_NAME_BUF_SIZE];
    const auto &name = entity->get_name_to(name_buffer);
    const auto &label = name.empty() ? node_name : name;
    append_string(this->catalog_, {label.c_str(), label.size()}, 120);
    const auto unit = entity->get_unit_of_measurement_ref();
    append_string(this->catalog_, unit.empty() ? std::string_view{} : std::string_view{unit.c_str(), unit.size()}, 47);
    char class_buffer[MAX_DEVICE_CLASS_LENGTH];
    append_string(this->catalog_, entity->get_device_class_to(class_buffer), 47);
  }
  std::array<uint8_t, 32> hash;
  if (mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), this->catalog_.data(), this->catalog_.size(), hash.data()) != 0) {
    return false;
  }
  std::copy_n(hash.begin(), this->schema_.size(), this->schema_.begin());
  return true;
}

void Reporter::setup() {
#ifdef USE_SENSOR
  for (auto *entity : App.get_sensors()) {
    this->add_channel_(NUMERIC, entity);
  }
#endif
#ifdef USE_BINARY_SENSOR
  for (auto *entity : App.get_binary_sensors()) {
    this->add_channel_(BINARY, entity);
  }
#endif
#ifdef USE_TEXT_SENSOR
  for (auto *entity : App.get_text_sensors()) {
    this->add_channel_(TEXT, entity);
  }
#endif
  if (!this->build_catalog_() || !this->advance_boot_counter_()) {
    ESP_LOGE(TAG, "Could not prepare the sensor catalog or persistent boot counter");
    this->mark_failed();
    return;
  }
  get_mac_address_raw(this->mac_.data());
  char mac_hex[MAC_ADDRESS_BUFFER_SIZE];
  ESP_LOGI(TAG, "RadioHA node %s has %u sensors", format_hex_to(mac_hex, this->mac_), unsigned(this->channels_.size()));
  this->next_setup_ = this->next_report_ = this->next_send_ = millis() + 1000 + esp_random() % 3000;
}

void Reporter::queue_report_() {
  this->body_.assign((this->channels_.size() + 7) / 8, 0);
  for (size_t i = 0; i < this->channels_.size(); i++) {
    const auto &channel = this->channels_[i];
    if (!channel.entity->has_state()) {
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
    this->body_[i / 8] |= 1U << (i % 8);
  }
}

void Reporter::send_fragment_() {
  const size_t offset = this->fragment_ * CHUNK_SIZE;
  const size_t end = std::min(offset + CHUNK_SIZE, this->body_.size());
  std::vector<uint8_t> packet{'R', 'H', this->message_type_};
  packet.insert(packet.end(), this->mac_.begin(), this->mac_.end());
  append_u32(packet, this->boot_);
  append_u32(packet, this->sequence_);
  packet.insert(packet.end(), this->schema_.begin(), this->schema_.end());
  packet.push_back(this->fragment_++);
  packet.push_back(static_cast<uint8_t>((this->body_.size() + CHUNK_SIZE - 1) / CHUNK_SIZE));
  packet.insert(packet.end(), this->body_.begin() + offset, this->body_.begin() + end);
  std::array<uint8_t, 32> hash;
  if (mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), this->key_.data(), this->key_.size(), packet.data(),
                      packet.size(), hash.data()) == 0) {
    packet.insert(packet.end(), hash.begin(), hash.begin() + TAG_SIZE);
    this->packet_trigger_->trigger(std::move(packet));
  }
  if (end == this->body_.size()) {
    this->body_.clear();
  }
}

void Reporter::loop() {
  const uint32_t now = millis();
  if (!due(now, this->next_send_)) {
    return;
  }
  if (this->body_.empty()) {
    if (due(now, this->next_setup_)) {
      this->message_type_ = SETUP;
      this->body_ = this->catalog_;
      this->next_setup_ = now + this->setup_interval_;
    } else if (due(now, this->next_report_)) {
      this->message_type_ = REPORT;
      this->queue_report_();
      this->next_report_ = now + this->report_interval_;
    } else {
      return;
    }
    if (++this->sequence_ == 0) {
      this->mark_failed();
      return;
    }
    this->fragment_ = 0;
  }
  this->next_send_ = now + this->fragment_spacing_;
  this->send_fragment_();
}

}  // namespace esphome::radioha_reporter
