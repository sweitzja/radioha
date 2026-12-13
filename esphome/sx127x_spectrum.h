#pragma once

#include <cstdio>
#include <string>

#include "esphome/components/sx127x/sx127x.h"
#include "esphome/components/sx127x/sx127x_reg.h"
#include "esphome/core/hal.h"

namespace esphome::radioha {

class Sx127xSpectrum {
 public:
  bool start(int first, int last, const std::string &request, uint32_t receive_hz) {
    if (this->running() || !receive_hz || request.size() != 32 || first < 902000 || last > 928000 ||
        last < first || last - first > 8000 || first % 50 || last % 50) {
      return false;
    }
    this->scan_id = request;
    this->rows.clear();
    this->frequency_khz_ = first;
    this->end_khz_ = last;
    this->receive_hz_ = receive_hz;
    this->row_count_ = 0;
    return true;
  }

  bool running() const { return this->frequency_khz_ != 0; }

  const char *sample(sx127x::SX127x &radio) {
    this->tune_(radio, this->frequency_khz_ * 1000);
    if (radio.is_failed()) return this->finish(radio, "radio_error");

    // Instantaneous RSSI in LoRa RX mode. The HF port's nominal offset is -157 dBm.
    delayMicroseconds(1500);
    int sum = 0, peak = -314, busy = 0;
    for (int i = 0; i < 8; ++i) {
      radio.enable();
      radio.write_byte(sx127x::REG_RSSI_VALUE);
      const int rssi = 2 * (int(radio.read_byte()) - 157);
      radio.disable();
      sum += rssi;
      if (rssi > peak) peak = rssi;
      if (rssi >= -170) ++busy;
      if (i < 7) delayMicroseconds(750);
    }
    char row[48];
    std::snprintf(row, sizeof(row), "%d,8,%d,%d,%d;", this->frequency_khz_, sum, peak, busy);
    this->rows += row;
    if (this->frequency_khz_ == this->end_khz_) return this->finish(radio, "completed");
    this->frequency_khz_ += 50;
    return ++this->row_count_ % 12 == 0 ? "running" : nullptr;
  }

  const char *finish(sx127x::SX127x &radio, const char *status) {
    this->tune_(radio, this->receive_hz_);
    this->frequency_khz_ = 0;
    return radio.is_failed() ? "radio_error" : status;
  }

  std::string scan_id;
  std::string rows;

 private:
  friend class Sx127xWatch;
  static void tune_(sx127x::SX127x &radio, uint32_t hz) {
    radio.set_mode_standby();
    if (radio.is_failed()) return;
    // Only the tuning registers change. Keep the saved LoRa profile and its decoder intact.
    const uint32_t frf = (uint64_t(hz) << 19) / 32000000U;
    const uint8_t frequency[] = {uint8_t(sx127x::REG_FRF_MSB | 0x80), uint8_t(frf >> 16),
                                 uint8_t(frf >> 8), uint8_t(frf)};
    radio.enable();
    radio.write_array(frequency, sizeof(frequency));
    radio.disable();
    radio.enable();
    radio.write_byte(sx127x::REG_IRQ_FLAGS | 0x80);
    radio.write_byte(0xFF);
    radio.disable();
    radio.set_mode_rx();
  }

  int frequency_khz_{0};
  int end_khz_{0};
  int row_count_{0};
  uint32_t receive_hz_{0};
};

inline Sx127xSpectrum &sx127x_spectrum() {
  static Sx127xSpectrum scan;
  return scan;
}

// Live signal level of one channel. khz 0 stays on the receive frequency, so packets keep arriving.
// Any other frequency parks the radio there until the watch ends.
class Sx127xWatch {
 public:
  bool start(sx127x::SX127x &radio, int khz, int seconds, const std::string &request, uint32_t receive_hz) {
    if (!receive_hz || request.size() != 32 || seconds < 1 || seconds > 120 ||
        (khz != 0 && (khz < 902000 || khz > 928000))) {
      return false;
    }
    if (!this->active_ || request != this->watch_id || khz != this->khz) {
      const bool was_parked = this->active_ && this->khz != 0;
      this->watch_id = request;
      this->khz = khz;
      this->bins.clear();
      this->count_ = 0;
      this->receive_hz_ = receive_hz;
      this->started_ = millis();
      if (khz) {
        Sx127xSpectrum::tune_(radio, uint32_t(khz) * 1000U);
      } else if (was_parked) {
        Sx127xSpectrum::tune_(radio, receive_hz);
      }
      this->active_ = !radio.is_failed();
      if (!this->active_) return false;
    }
    this->stop_ = false;
    this->deadline_ = millis() + uint32_t(seconds) * 1000U;
    return true;
  }

  bool stop(const std::string &request) {
    if (!this->active_ || request != this->watch_id) return false;
    this->stop_ = true;
    return true;
  }

  bool running() const { return this->active_; }
  bool parked() const { return this->active_ && this->khz != 0; }

  // One bin per call: strongest and average of four readings. Returns a status when there is something to report.
  const char *sample(sx127x::SX127x &radio) {
    const uint32_t now = millis();
    if (this->stop_ || int32_t(now - this->deadline_) >= 0) return this->finish(radio, "ended");
    if (radio.is_failed()) return this->finish(radio, "radio_error");
    int sum = 0, peak = 0;
    for (int i = 0; i < 4; ++i) {
      radio.enable();
      radio.write_byte(sx127x::REG_RSSI_VALUE);
      const int raw = radio.read_byte();                    // dBm = raw - 157 on the HF port
      radio.disable();
      sum += raw;
      if (raw > peak) peak = raw;
      if (i < 3) delayMicroseconds(1000);
    }
    char bin[8];
    std::snprintf(bin, sizeof(bin), "%02x%02x", encode_(peak), encode_(sum / 4));
    this->bins += bin;
    this->t1 = now - this->started_;
    if (this->count_ == 0) this->t0 = this->t1;
    if (++this->count_ < 10) return nullptr;
    this->count_ = 0;
    return "running";
  }

  const char *finish(sx127x::SX127x &radio, const char *status) {
    if (this->khz) Sx127xSpectrum::tune_(radio, this->receive_hz_);
    this->active_ = this->stop_ = false;
    this->count_ = 0;
    return radio.is_failed() ? "radio_error" : status;
  }

  std::string watch_id;
  std::string bins;
  int khz{0};
  uint32_t t0{0};
  uint32_t t1{0};

 private:
  // Half-dBm above -160 dBm, the unit the integration expects: 2 * (raw - 157) + 320.
  static unsigned encode_(int raw) { return raw > 124 ? 255U : unsigned(2 * raw + 6); }

  bool active_{false};
  bool stop_{false};
  int count_{0};
  uint32_t receive_hz_{0};
  uint32_t started_{0};
  uint32_t deadline_{0};
};

inline Sx127xWatch &sx127x_watch() {
  static Sx127xWatch watch;
  return watch;
}

}  // namespace esphome::radioha
