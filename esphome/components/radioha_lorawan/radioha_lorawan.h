#pragma once

#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/entity_base.h"

#include <array>
#include <cmath>
#include <string>
#include <vector>

namespace esphome::radioha_lorawan {

class LoraRadio;

/// Runs before everything else: a firmware received over the radio that keeps restarting without ever reaching
/// RadioHA is given up after a few starts, and the firmware before it is started again.
class UpdateGuard : public Component {
 public:
  void setup() override;
  float get_setup_priority() const override { return 1500.0f; }
};

class PacketTrigger : public Trigger<std::vector<uint8_t>> {};
class MessageTrigger : public Trigger<uint8_t, std::vector<uint8_t>> {};

/// LoRaWAN 1.0.x device (OTAA, unconfirmed uplinks, downlinks answered). With set_radio() it drives a LoRa
/// chip itself on the US915 channels with both Class A receive windows. Without, the radio is left to the YAML:
/// on_packet hands over each frame to send, receive() takes each frame heard.
class Node : public Component {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::LATE; }
  void set_app_key(const char *hex);
  void set_join_eui(const char *hex);
  void set_key_exchange(bool enabled) { this->key_exchange_ = enabled; }
  /// Drop the key agreed over the air and go back to the configured one (for a node removed from RadioHA).
  void forget_key();
  void set_update_interval(uint32_t ms) { this->report_interval_ = ms; }
  void set_longest_interval(uint32_t ms) { this->longest_interval_ = ms; }
  void set_setup_interval(uint32_t ms) { this->setup_interval_ = ms; }
  void set_link_check_interval(uint32_t ms) { this->link_check_interval_ = ms; }
  void set_fragment_spacing(uint32_t ms) { this->fragment_spacing_ = ms; }
  void set_packet_trigger(PacketTrigger *trigger) { this->packet_trigger_ = trigger; }
  void set_radio(LoraRadio *radio) { this->radio_ = radio; }
  /// US915 uplink data rate 1 to 3 (SF9 to SF7 at 125 kHz), and the size of the pieces that fit in it.
  void set_data_rate(uint8_t rate) {
    this->data_rate_ = rate;
    this->chunk_size_ = rate >= 3 ? 180 : rate == 2 ? 100 : 36;
  }
  void set_sub_band(uint8_t band) { this->sub_band_ = band; }
  /// Let RadioHA choose the data rate and transmit power, and fall back by itself when answers stop.
  void set_adaptive(bool adaptive) { this->adaptive_ = adaptive; }
  uint8_t data_rate() const { return this->data_rate_; }
  /// Signal of the last frame heard from a gateway over the LoRa radio.
  float last_rssi() const { return this->last_rssi_; }
  float last_snr() const { return this->last_snr_; }
  /// For a screen: what the radio is and has been doing. Times are millis(), 0 = not yet.
  const char *radio_chip() const;
  bool radio_listening() const { return this->radio_state_ != RADIO_IDLE; }
  int transmit_power() const { return this->power_dbm_(this->power_index_); }
  uint32_t last_frequency() const { return this->last_frequency_; }
  uint32_t last_airtime() const { return this->last_airtime_; }
  uint16_t last_size() const { return this->last_size_; }
  uint32_t last_transmit_at() const { return this->radio_sent_; }
  uint32_t last_heard_at() const { return this->last_heard_; }
  uint32_t frames_sent() const { return this->frames_sent_; }
  uint32_t frames_heard() const { return this->frames_heard_; }
  uint32_t send_failures() const { return this->send_failures_; }
  uint32_t up_counter() const { return this->up_counter_; }
  int64_t down_counter() const { return this->down_counter_; }
  void heard(const uint8_t *data, size_t size, float rssi, float snr);
  void set_message_trigger(MessageTrigger *trigger) { this->message_trigger_ = trigger; }
  void receive(const uint8_t *data, size_t size);
  bool is_joined() const { return this->joined_; }
  /// For bench tests: hear nothing, as if every gateway were out of reach.
  void set_deaf(bool deaf) { this->deaf_ = deaf; }
  /// A firmware update is being received over the radio.
  bool is_updating() const { return this->update_active_; }
  /// Pieces of the new firmware received so far, in percent.
  uint8_t update_percent() const {
    return this->update_have_.empty() ? 0 : uint8_t(100u * this->update_count_ / this->update_have_.size());
  }
  /// True once this wake's work is done: the report is out and nothing is waiting for an answer (or, before the
  /// first approval, a join request went unanswered). For deep sleep: `if (id(node).can_sleep()) ...`.
  bool can_sleep() const;
  /// Ask RadioHA for a link check with the next message, sent at once. Read the outcome with link_test().
  void check_link() { this->test_check_ = true; this->test_result_ = LINK_WAITING; }
  enum LinkTest : uint8_t { LINK_NONE, LINK_WAITING, LINK_ANSWERED, LINK_NO_ANSWER };
  LinkTest link_test() const { return this->test_result_; }
  /// Of the last answered test: signal above the gateway's limit in dB, and how many gateways heard the node.
  uint8_t link_margin() const { return this->test_margin_; }
  uint8_t link_gateways() const { return this->test_gateways_; }

 protected:
  enum Kind : uint8_t { NUMERIC, BINARY, TEXT };
  struct Channel {
    Kind kind;
    uint32_t device;
    uint32_t object;
    EntityBase *entity;
    std::string unit;
    std::string device_class;
  };

  void add_channel_(Kind kind, EntityBase *entity, std::string unit, std::string device_class);
  bool build_catalog_();
  void queue_report_();
  void send_join_();
  void update_message_(const uint8_t *data, size_t size);
  void update_status_(uint8_t state);
  void update_loop_(uint32_t now);
  void update_finish_();
  void update_confirm_();
  void transmit_(std::vector<uint8_t> packet, bool join);
  void radio_listen_(uint32_t frequency, uint8_t spreading_factor);
  void radio_loop_(uint32_t now);
  void radio_close_();
  void send_uplink_(bool has_port, uint8_t port, const uint8_t *payload, size_t size);
  void send_fragment_();
  void accept_join_(const uint8_t *data, size_t size);
  void accept_downlink_(const uint8_t *data, size_t size);
  void rejoin_(const char *reason, uint8_t code);
  void note_missed_();
  void contact_();
  bool open_key_() const;
  bool has_value_(const Channel &channel) const;
  void key_tag_(uint8_t *tag) const;
  void store_(bool flash);
  bool restore_();
  void forget_session_();
  void request_key_();
  void accept_key_(const uint8_t *data, size_t size);

  enum RadioState : uint8_t { RADIO_IDLE, RADIO_RX1, RADIO_RX2, RADIO_BURST };
  PacketTrigger *packet_trigger_{};
  LoraRadio *radio_{};
  uint32_t radio_sent_{};
  uint32_t radio_delay_{};
  size_t chunk_size_{180};              // fits one ESP-NOW frame with the LoRaWAN header and MAC answers
  float last_rssi_{NAN};
  float last_snr_{NAN};
  RadioState radio_state_{RADIO_IDLE};
  uint8_t radio_channel_{};
  uint8_t data_rate_{3};
  bool adaptive_{false};
  uint8_t power_index_{};               // LoRaWAN TXPower: each step is 2 dB below the 30 dBm ceiling
  int8_t max_power_{17};                // dBm, as configured
  uint32_t last_frequency_{};
  uint32_t last_airtime_{};
  uint32_t last_heard_{};
  uint32_t frames_sent_{};
  uint32_t frames_heard_{};
  uint32_t send_failures_{};
  uint16_t last_size_{};
  int power_dbm_(uint8_t power_index) const;
  void use_rate_(uint8_t rate, uint8_t power_index);
  void adr_request_(uint8_t count, uint8_t rate, uint8_t power_index);
  void back_off_(uint32_t now);
  uint8_t sub_band_{2};
  MessageTrigger *message_trigger_{};
  std::array<uint8_t, 16> app_key_{};
  std::array<uint8_t, 16> configured_key_{};
  std::array<uint8_t, 32> exchange_private_{};
  std::array<uint8_t, 32> exchange_public_{};
  std::array<uint8_t, 16> nwk_s_key_{};
  std::array<uint8_t, 16> app_s_key_{};
  std::array<uint8_t, 8> join_eui_{};   // as sent: least significant byte first
  std::array<uint8_t, 8> dev_eui_{};    // as sent: least significant byte first
  std::array<uint8_t, 4> dev_addr_{};   // as sent
  std::array<uint8_t, 4> schema_{};
  std::vector<Channel> channels_;
  std::vector<uint8_t> catalog_;
  std::vector<uint8_t> body_;
  std::vector<uint8_t> answers_;        // MAC answers for the next uplink
  uint32_t report_interval_{};
  uint32_t setup_interval_{};
  uint32_t longest_interval_{};
  uint32_t link_check_interval_{};
  uint32_t fragment_spacing_{};
  uint32_t next_join_{};
  uint32_t next_send_{};
  uint32_t next_setup_{};
  uint32_t next_report_{};
  uint32_t next_link_check_{};
  uint32_t next_key_{};
  uint32_t started_{};
  uint32_t last_sent_{};
  uint32_t link_asked_{};
  uint32_t join_sent_{};
  uint32_t up_ceiling_{};
  uint16_t since_catalog_{};
  uint16_t since_check_{};
  uint32_t up_counter_{};
  int64_t down_counter_{-1};
  uint16_t dev_nonce_{};
  uint8_t join_tries_{};
  uint8_t fragment_{};
  uint8_t port_{};
  uint8_t link_missed_{};
  bool joined_{};
  bool ack_pending_{};
  bool link_waiting_{};
  bool listening_{};
  bool test_check_{};
  bool test_waiting_{};
  LinkTest test_result_{LINK_NONE};
  uint8_t test_margin_{};
  uint8_t test_gateways_{};
  bool key_exchange_{true};
  bool exchange_ready_{};
  bool agreed_key_{};
  bool reported_{};
  // A firmware update over the radio
  const void *update_partition_{};
  std::vector<bool> update_have_;
  std::array<uint8_t, 32> update_hash_{};
  uint32_t update_size_{};
  uint32_t update_count_{};
  uint32_t update_last_data_{};
  uint32_t update_last_status_{};
  uint32_t restart_at_{};
  uint16_t update_chunk_{};
  uint8_t update_sf_{7};
  uint8_t info_state_{};
  bool update_active_{};
  bool info_pending_{};
  bool probation_{};
  bool join_asked_{};
  bool deaf_{};
  bool trouble_due_{};                  // RadioHA answers again after something went wrong: tell it what
  uint32_t trouble_gap_{};              // seconds without an answer, UINT32_MAX when not known
};

}  // namespace esphome::radioha_lorawan
