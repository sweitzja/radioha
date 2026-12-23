#pragma once

#include "esphome/components/api/custom_api_device.h"
#include "esphome/components/number/number.h"
#include "esphome/components/select/select.h"
#include "esphome/components/text/text.h"
#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/preferences.h"

#include "chip.h"

namespace esphome::radioha {

class Gateway;

class RadioSelect : public select::Select {
 public:
  void set_parent(Gateway *parent, int) { this->parent_ = parent; }

 protected:
  void control(const std::string &value) override;
  Gateway *parent_{};
};

class RadioNumber : public number::Number {
 public:
  void set_parent(Gateway *parent, int index) {
    this->parent_ = parent;
    this->index_ = index;
  }

 protected:
  void control(float value) override;
  Gateway *parent_{};
  int index_{};
};

class RadioText : public text::Text {
 public:
  void set_parent(Gateway *parent, int) { this->parent_ = parent; }

 protected:
  void control(const std::string &value) override;
  Gateway *parent_{};
};

/// One radio chip, told how to listen by RadioHA through three entities:
///   Radio Protocol   ook, fsk or lora (what the chip can do)
///   Radio Frequency  MHz
///   Radio Settings   name=value pairs, separated by spaces:
///     id=         a label RadioHA chooses; sent back with every packet so it knows which decoder the bytes are for
///     fsk:  bitrate= (bit/s)  deviation= (Hz)  bandwidth= (Hz each side)  marker= (hex, the bits to lock onto)
///           bytes= (how many to take after the marker)  invert=1 (1 and 0 swapped)
///     ook:  floor= (dBm, weaker is ignored)  bandwidth=
///     lora: sf= (6-12)  bandwidth= (Hz)  cr= (5-8, for 4/5 to 4/8)  sync= (hex)  crc=0|1  iq=1 (inverted chirps)
///           preamble= (symbols)
///     regs=       for tuning only: AAVV,AAVV writes chip registers after everything else
/// RadioHA sets Radio Settings, then Radio Protocol, then Radio Frequency; the radio is retuned once they stop
/// changing. All of them, and Crystal Correction (this board's crystal error in ppm), survive a restart.
/// What it hears goes to Home Assistant as esphome.radioha_packet events:
///   ook   four hex digits for each stretch of signal: bits 0-14 microseconds, bit 15 set while the carrier was on
///   fsk   the bytes after the marker
///   lora  the packet
/// It also measures channels on request (RadioHA's Airtime sweep): the action scan_radio_channels(start_khz, end_khz,
/// scan_id) steps through the range 50 kHz at a time with the receiver set as it is, and sends the levels as
/// esphome.radioha_spectrum events. Nothing is received while it sweeps, a few seconds.
/// And it shows one channel live (Airtime's live view): watch_radio_channel(khz, seconds, watch_id) sends the level
/// 60 times a second as esphome.radioha_watch events. khz = 0 stays on the receive frequency and keeps receiving;
/// another frequency parks the radio there until the time is up. seconds = 0 ends the watch.
class Gateway : public Component, public api::CustomAPIDevice {
 public:
  void set_chip(Chip *chip) { this->chip_ = chip; }
  void set_data_pin(InternalGPIOPin *pin) { this->data_pin_ = pin; }
  void set_range(float low, float high, float start) {
    this->low_mhz_ = low;
    this->high_mhz_ = high;
    this->saved_.mhz = start;
  }
  void set_entities(RadioSelect *protocol, RadioNumber *frequency, RadioText *settings, RadioNumber *correction) {
    this->protocol_ = protocol;
    this->frequency_ = frequency;
    this->settings_ = settings;
    this->correction_ = correction;
  }

  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::LATE; }

  void protocol_chosen(const std::string &value);
  void number_chosen(int index, float value);
  void settings_chosen(const std::string &value);

  Chip *chip() { return this->chip_; }
  /// What the radio is set to now; hz is 0 while it is not listening.
  const Tuning &tuning() const { return this->tuning_; }

 protected:
  struct Saved {
    uint8_t mode;
    float mhz;
    float ppm;
    char settings[232];
  };
  static void on_edge(Gateway *self);
  void changed_();
  void apply_();
  void poll_ook_();
  void watch_edges_(bool on);
  void on_sweep_(int32_t start_khz, int32_t end_khz, std::string scan_id);
  void sweep_step_();
  void sweep_report_(const char *status);
  void on_watch_(int32_t khz, int32_t seconds, std::string watch_id);
  void watch_step_(uint32_t now);
  void watch_report_(const char *status);
  void report_(const char *protocol, const std::string &hex, const Packet *packet);
  std::string setting_(const char *name) const;

  Chip *chip_{};
  InternalGPIOPin *data_pin_{};
  RadioSelect *protocol_{};
  RadioNumber *frequency_{};
  RadioText *settings_{};
  RadioNumber *correction_{};
  float low_mhz_{}, high_mhz_{};
  Saved saved_{};
  ESPPreferenceObject pref_;
  Tuning tuning_;
  std::string profile_;
  bool found_{false};
  uint32_t dirty_{0};           // millis() of the last change still to be applied
  uint32_t forwarded_{0};
  HighFrequencyLoopRequester fast_;
  // signal level: the strongest recent reading, because a burst is reported a few milliseconds after it ends
  float peak_{-127};
  uint32_t peak_ms_{0}, level_ms_{0};
  // ook: one entry per edge on the data pin, how long the line stayed at one level before it
  static constexpr uint32_t RING = 2048;
  ISRInternalGPIOPin isr_pin_;
  uint16_t ring_[RING];
  volatile uint32_t head_{0};
  volatile uint32_t edge_us_{0};
  uint32_t burst_{0};           // the first edge not yet reported
  // What the chip can do on this board: on/off keying needs the chip's data pin.
  uint8_t modes_() const { return this->chip_->modes() & (this->data_pin_ == nullptr ? ~(1 << MODE_OOK) : 0xFF); }
  bool capturing_{false};
  // channel sweep: the channel being measured (0 = none), the last one, and the rows not yet sent
  int32_t sweep_khz_{0}, sweep_end_khz_{0};
  int sweep_rows_{0};
  std::string sweep_id_, sweep_text_;
  Tuning sweep_tuning_;
  // live view: a bin is the strongest and the average of 4 readings 1 ms apart, one bin every 16 ms, 10 to an event
  bool watch_active_{false}, watch_stop_{false}, parked_{false};
  int32_t watch_khz_{0};
  std::string watch_id_, watch_bins_;
  int watch_count_{0}, watch_readings_{0}, watch_sum_{0}, watch_peak_{0};
  uint32_t watch_started_{0}, watch_deadline_{0}, watch_t0_{0}, watch_t1_{0}, watch_read_ms_{0}, watch_bin_ms_{0};
  HighFrequencyLoopRequester watch_fast_;
  bool gated_{false}, gate_open_{false};   // a chip with a noisy data pin: edges are timed only while a signal is there
  float level_{-127}, quiet_{-127};        // the last reading, and what the channel reads with nobody sending
  bool level_fresh_{false};
  uint8_t hot_run_{0};
  uint32_t hot_ms_{0}, hot_head_{0}, warm_ms_{0};
};

}  // namespace esphome::radioha
