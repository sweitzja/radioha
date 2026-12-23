#include "radioha.h"

#include "esphome/components/api/api_server.h"
#include "esphome/core/application.h"
#include "esphome/core/log.h"

#include <algorithm>
#include <cstring>

namespace esphome::radioha {

namespace {
constexpr char TAG[] = "radioha";
constexpr const char *const MODES[] = {"ook", "fsk", "lora"};
constexpr uint32_t SETTLE_MS = 300;       // settings arrive one entity at a time: wait until they stop changing
constexpr uint32_t OOK_IDLE_US = 12000;   // this long without an edge ends a burst
constexpr uint32_t OOK_GLITCH_US = 80;    // shorter stretches are noise on the line
constexpr size_t OOK_MIN_EDGES = 40, OOK_MAX_EDGES = 600;
}  // namespace

void RadioSelect::control(const std::string &value) { this->parent_->protocol_chosen(value); }
void RadioNumber::control(float value) { this->parent_->number_chosen(this->index_, value); }
void RadioText::control(const std::string &value) { this->parent_->settings_chosen(value); }

void IRAM_ATTR Gateway::on_edge(Gateway *self) {
  const uint32_t now = micros();
  const uint32_t lasted = std::min<uint32_t>(now - self->edge_us_, 0x7FFF);
  self->edge_us_ = now;
  // The level that just ended is the opposite of the level now.
  self->ring_[self->head_ & (RING - 1)] = (uint16_t) lasted | (self->isr_pin_.digital_read() ? 0 : 0x8000);
  self->head_ = self->head_ + 1;
}

void Gateway::setup() {
  this->pref_ = global_preferences->make_preference<Saved>(fnv1_hash("radioha_gateway_1"));
  Saved saved;
  if (this->pref_.load(&saved) && saved.mhz >= this->low_mhz_ && saved.mhz <= this->high_mhz_ && saved.mode <= MODE_LORA) {
    saved.settings[sizeof(saved.settings) - 1] = 0;
    this->saved_ = saved;
  } else {
    // A new gateway listens the first way its chip can.
    this->saved_.mode = MODE_OOK;
    while (this->saved_.mode < MODE_LORA && !(this->chip_->modes() & 1 << this->saved_.mode)) {
      this->saved_.mode++;
    }
  }
  if (!(this->chip_->modes() & 1 << this->saved_.mode)) {
    this->saved_.mode = this->chip_->modes() & 1 << MODE_LORA ? MODE_LORA : MODE_FSK;
  }
  this->protocol_->publish_state(MODES[this->saved_.mode]);
  this->frequency_->publish_state(this->saved_.mhz);
  this->settings_->publish_state(this->saved_.settings);
  this->correction_->publish_state(this->saved_.ppm);
  this->found_ = this->chip_->begin();
  if (!this->found_) {
    this->status_set_error("The radio chip does not answer");
    return;
  }
  if (this->data_pin_ != nullptr) {
    this->data_pin_->setup();
    this->isr_pin_ = this->data_pin_->to_isr();
  }
  this->dirty_ = millis() | 1;
}

void Gateway::dump_config() {
  ESP_LOGCONFIG(TAG, "RadioHA gateway:\n  Chip: %s%s\n  Frequency range: %.3f to %.3f MHz", this->chip_->family(),
                this->found_ ? "" : " (NOT FOUND)", this->low_mhz_, this->high_mhz_);
}

void Gateway::changed_() {
  this->pref_.save(&this->saved_);
  this->dirty_ = millis() | 1;
}

void Gateway::protocol_chosen(const std::string &value) {
  for (uint8_t mode = 0; mode <= MODE_LORA; mode++) {
    if (value == MODES[mode] && (this->chip_->modes() & 1 << mode)) {
      this->saved_.mode = mode;
      this->protocol_->publish_state(value);
      this->changed_();
    }
  }
}

void Gateway::number_chosen(int index, float value) {
  if (index == 1) {
    this->saved_.mhz = std::clamp(value, this->low_mhz_, this->high_mhz_);
    this->frequency_->publish_state(this->saved_.mhz);
  } else {
    this->saved_.ppm = std::clamp(value, -200.0f, 200.0f);
    this->correction_->publish_state(this->saved_.ppm);
  }
  this->changed_();
}

void Gateway::settings_chosen(const std::string &value) {
  strncpy(this->saved_.settings, value.c_str(), sizeof(this->saved_.settings) - 1);
  this->saved_.settings[sizeof(this->saved_.settings) - 1] = 0;
  this->settings_->publish_state(this->saved_.settings);
  this->changed_();
}

std::string Gateway::setting_(const char *name) const {
  const std::string settings = this->saved_.settings, key = std::string(name) + "=";
  size_t at = 0;
  while ((at = settings.find(key, at)) != std::string::npos) {
    if (at == 0 || settings[at - 1] == ' ') {
      const size_t from = at + key.size(), to = settings.find(' ', from);
      return settings.substr(from, to == std::string::npos ? std::string::npos : to - from);
    }
    at += key.size();
  }
  return "";
}

void Gateway::apply_() {
  auto number = [this](const char *name, uint32_t otherwise) -> uint32_t {
    const std::string text = this->setting_(name);
    return text.empty() ? otherwise : (uint32_t) strtoul(text.c_str(), nullptr, 10);
  };
  Tuning tuning;
  tuning.mode = (Mode) this->saved_.mode;
  tuning.hz = (uint32_t) lroundf(this->saved_.mhz * 10000) * 100;
  tuning.ppm = this->saved_.ppm;
  tuning.bandwidth = number("bandwidth", 0);
  tuning.bitrate = number("bitrate", 0);
  tuning.deviation = number("deviation", 0);
  tuning.bytes = number("bytes", 0);
  tuning.invert = number("invert", 0) != 0;
  const std::string floor = this->setting_("floor");
  tuning.floor_dbm = floor.empty() ? -90 : std::clamp<int>(atoi(floor.c_str()), -120, -30);
  tuning.sf = number("sf", 9);
  tuning.cr = number("cr", 5);
  tuning.sync = (uint8_t) strtoul(this->setting_("sync").c_str(), nullptr, 16);
  tuning.crc = number("crc", 1) != 0;
  tuning.iq = number("iq", 0) != 0;
  tuning.preamble = number("preamble", 8);
  tuning.regs = this->setting_("regs");
  const std::string marker = this->setting_("marker");
  for (size_t i = 0; i + 1 < marker.size() && tuning.marker.size() < 8; i += 2) {
    tuning.marker.push_back((uint8_t) strtoul(marker.substr(i, 2).c_str(), nullptr, 16));
  }
  this->profile_ = this->setting_("id");
  this->tuning_ = Tuning();
  this->capturing_ = false;
  if (this->data_pin_ != nullptr) {
    this->data_pin_->detach_interrupt();
  }
  this->fast_.stop();

  const char *problem = nullptr;
  if (tuning.mode == MODE_FSK && (tuning.bitrate < 500 || tuning.bitrate > 300000 || tuning.deviation < 600 ||
                                  tuning.deviation > 200000 || tuning.marker.empty() || tuning.bytes < 1)) {
    problem = "fsk needs bitrate, deviation, marker and bytes in Radio Settings";
  } else if (tuning.mode == MODE_FSK && tuning.bytes > this->chip_->max_bytes()) {
    problem = "this chip cannot take that many bytes after a marker";
  } else if (tuning.mode == MODE_LORA && (this->setting_("sf").empty() || this->setting_("sync").empty())) {
    problem = "lora needs sf and sync in Radio Settings";
  } else if (tuning.mode == MODE_OOK && this->data_pin_ == nullptr) {
    problem = "ook needs data_pin";
  }
  if (problem != nullptr) {
    this->chip_->idle();
    this->status_set_warning();
    ESP_LOGW(TAG, "Not listening: %s (settings: '%s')", problem, this->saved_.settings);
    return;
  }
  if (!this->chip_->listen(tuning)) {
    this->status_set_warning();
    ESP_LOGW(TAG, "Not listening: the %s refused %s at %u Hz", this->chip_->family(), MODES[tuning.mode], (unsigned) tuning.hz);
    return;
  }
  this->status_clear_warning();
  this->tuning_ = tuning;
  this->peak_ = -127;
  if (tuning.mode == MODE_OOK) {
    this->burst_ = this->head_;
    this->edge_us_ = micros();
    this->data_pin_->attach_interrupt(&Gateway::on_edge, this, gpio::INTERRUPT_ANY_EDGE);
    this->capturing_ = true;
  } else if (tuning.mode == MODE_FSK) {
    // The chip holds a finished packet until it is read and hears nothing meanwhile, and the next sender may follow
    // within milliseconds: run the main loop without its usual 16 ms pause.
    this->fast_.start();
  }
  ESP_LOGI(TAG, "Listening: %s at %u Hz%s%s (settings: '%s')", MODES[tuning.mode], (unsigned) tuning.hz,
           this->profile_.empty() ? "" : ", id ", this->profile_.c_str(), this->saved_.settings);
}

void Gateway::report_(const char *protocol, const std::string &hex, const Packet *packet) {
  this->forwarded_++;
  if (api::global_api_server == nullptr || !api::global_api_server->is_connected()) {
    return;
  }
  char number[16];
  api::HomeassistantActionRequest request;
  request.set_service(StringRef("esphome.radioha_packet"));
  request.is_event = true;
  request.data.init(9);
  auto add = [&request](const char *key, const std::string &value) {
    auto &item = request.data.emplace_back();
    item.set_key(StringRef(key));
    item.value = value;
  };
  add("gateway", App.get_name());
  add("radio", this->chip_->family());
  add("protocol", protocol);
  add("profile", this->profile_);
  snprintf(number, sizeof(number), "%u", (unsigned) this->tuning_.hz);
  add("frequency", number);
  const float rssi = packet != nullptr && !std::isnan(packet->rssi) ? packet->rssi : this->peak_;
  snprintf(number, sizeof(number), "%d", (int) lroundf(rssi));
  add("rssi", number);
  if (packet != nullptr && !std::isnan(packet->snr)) {
    snprintf(number, sizeof(number), "%.1f", packet->snr);
    add("snr", number);
  }
  if (packet != nullptr && !std::isnan(packet->offset_hz)) {
    snprintf(number, sizeof(number), "%d", (int) lroundf(packet->offset_hz));
    add("offset", number);
  }
  add("data", hex);
  api::global_api_server->send_homeassistant_action(request);
}

void Gateway::poll_ook_() {
  const uint32_t head = this->head_;
  if (head == this->burst_) {
    return;
  }
  if (head - this->burst_ < RING - 64 && micros() - this->edge_us_ < OOK_IDLE_US) {
    return;     // still arriving
  }
  uint32_t from = this->burst_;
  this->burst_ = head;
  if (head - from >= RING - 64) {
    from = head - (RING - 64);          // the oldest edges were overwritten
  }
  // Drop the quiet before the burst and stretches too short to be real, joining what they split.
  std::vector<uint16_t> edges;
  edges.reserve(head - from);
  bool join = false;
  for (uint32_t i = from; i != head; i++) {
    const uint16_t edge = this->ring_[i & (RING - 1)];
    const uint32_t lasted = edge & 0x7FFF;
    if (edges.empty()) {
      if (edge & 0x8000) {
        edges.push_back(edge);
      }
      continue;
    }
    if (lasted < OOK_GLITCH_US || join) {
      edges.back() = (edges.back() & 0x8000) | std::min<uint32_t>((edges.back() & 0x7FFF) + lasted, 0x7FFF);
      join = lasted < OOK_GLITCH_US && !join;
      continue;
    }
    edges.push_back(edge);
  }
  if (edges.size() < OOK_MIN_EDGES) {
    return;
  }
  const size_t count = std::min(edges.size(), OOK_MAX_EDGES);
  std::string hex;
  hex.reserve(count * 4);
  char part[8];
  for (size_t i = 0; i < count; i++) {
    snprintf(part, sizeof(part), "%04x", edges[i]);
    hex += part;
  }
  ESP_LOGD(TAG, "ook burst of %u edges, %d dBm", (unsigned) edges.size(), (int) lroundf(this->peak_));
  this->report_("ook", hex, nullptr);
}

void Gateway::loop() {
  if (!this->found_) {
    return;
  }
  const uint32_t now = millis();
  if (this->dirty_ && now - this->dirty_ >= SETTLE_MS) {
    this->dirty_ = 0;
    this->apply_();
    return;
  }
  if (this->tuning_.hz == 0) {
    return;
  }
  if (this->tuning_.mode != MODE_LORA && now - this->level_ms_ >= 4) {
    this->level_ms_ = now;
    const float level = this->chip_->level();
    if (level > this->peak_ || now - this->peak_ms_ > 400) {
      this->peak_ = level;
      this->peak_ms_ = now;
    }
  }
  if (this->capturing_) {
    this->poll_ook_();
    return;
  }
  Packet packet;
  for (int i = 0; i < 4 && this->chip_->read(packet); i++) {
    std::string hex;
    hex.reserve(packet.data.size() * 2);
    char part[4];
    for (const uint8_t byte : packet.data) {
      snprintf(part, sizeof(part), "%02x", byte);
      hex += part;
    }
    if (this->tuning_.mode == MODE_LORA) {
      ESP_LOGD(TAG, "lora packet of %u bytes, %.0f dBm, SNR %.1f dB", (unsigned) packet.data.size(), packet.rssi, packet.snr);
    }
    this->report_(MODES[this->tuning_.mode], hex, &packet);
    packet = Packet();
  }
}

}  // namespace esphome::radioha
