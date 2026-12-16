#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_LORA
#include <cstddef>
#include <cstdint>
#include <vector>

namespace esphome::radioha_lorawan {

/// What a LoRaWAN Class A device needs from its radio chip: send one frame on an uplink channel, then listen on a
/// 500 kHz channel for the gateway's answer (sent with inverted chirps and no checksum). The node asks whether a
/// frame has arrived; no interrupt pin is needed.
class LoraRadio {
 public:
  /// The power used from the next frame on, in dBm at the antenna connector.
  virtual void set_tx_power(int8_t dbm) { this->tx_power_ = dbm; }
  int8_t tx_power() const { return this->tx_power_; }
  /// The chip found, for the log and a screen.
  virtual const char *describe() const = 0;

  /// Power up, reset and check that the chip answers.
  virtual bool begin() = 0;
  /// Send one frame and wait until it is on the air. False when the chip did not report the end of the frame.
  virtual bool send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor, bool wide) = 0;
  /// Listen for a gateway until sleep() or the next send().
  virtual void listen(uint32_t frequency, uint8_t spreading_factor) = 0;
  /// A frame that has arrived since the last call, if any.
  virtual bool read(std::vector<uint8_t> &packet, float &rssi, float &snr) = 0;
  virtual void sleep() = 0;

 protected:
  int8_t tx_power_{17};
};

}  // namespace esphome::radioha_lorawan
#endif
