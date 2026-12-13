#pragma once

#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/entity_base.h"

#include <array>
#include <vector>

namespace esphome::radioha_reporter {

class PacketTrigger : public Trigger<std::vector<uint8_t>> {};

class Reporter : public Component {
 public:
  void setup() override;
  void loop() override;
  float get_setup_priority() const override { return setup_priority::LATE; }
  void set_key(const char *key);
  void set_update_interval(uint32_t ms) { this->report_interval_ = ms; }
  void set_setup_interval(uint32_t ms) { this->setup_interval_ = ms; }
  void set_fragment_spacing(uint32_t ms) { this->fragment_spacing_ = ms; }
  void set_packet_trigger(PacketTrigger *trigger) { this->packet_trigger_ = trigger; }

 protected:
  enum Kind : uint8_t { NUMERIC, BINARY, TEXT };
  struct Channel {
    Kind kind;
    uint32_t device;
    uint32_t object;
    EntityBase *entity;
  };

  bool advance_boot_counter_();
  void add_channel_(Kind kind, EntityBase *entity);
  bool build_catalog_();
  void queue_report_();
  void send_fragment_();

  PacketTrigger *packet_trigger_{};
  std::array<uint8_t, 32> key_{};
  std::array<uint8_t, 6> mac_{};
  std::array<uint8_t, 4> schema_{};
  std::vector<Channel> channels_;
  std::vector<uint8_t> catalog_;
  std::vector<uint8_t> body_;
  uint32_t boot_{};
  uint32_t sequence_{};
  uint32_t report_interval_{};
  uint32_t setup_interval_{};
  uint32_t fragment_spacing_{};
  uint32_t next_send_{};
  uint32_t next_setup_{};
  uint32_t next_report_{};
  uint8_t fragment_{};
  uint8_t message_type_{};
};

}  // namespace esphome::radioha_reporter
