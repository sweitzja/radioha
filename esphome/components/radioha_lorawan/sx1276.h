#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_SX127X
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include <vector>

namespace esphome::radioha_lorawan {

/// The little of an SX1276/RFM95 that a LoRaWAN Class A device needs: send one frame on a 125 kHz channel, then
/// listen on a 500 kHz channel for the gateway's answer (sent with inverted chirps and no checksum). No interrupt
/// pin is used; the node asks the chip whether a frame has arrived.
class Sx1276 : public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_8MHZ> {
 public:
  void set_rst_pin(GPIOPin *pin) { this->rst_pin_ = pin; }
  void set_power_pin(GPIOPin *pin) { this->power_pin_ = pin; }
  void set_tx_power(uint8_t dbm) { this->tx_power_ = dbm; }
  uint8_t tx_power() const { return this->tx_power_; }

  /// Power up, reset and check that the chip answers.
  bool begin();
  /// Send one frame and wait until it is on the air. False when the chip did not report the end of the frame.
  bool send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor);
  /// Listen for a gateway until sleep() or the next send().
  void listen(uint32_t frequency, uint8_t spreading_factor);
  /// A frame that has arrived since the last call, if any.
  bool read(std::vector<uint8_t> &packet, float &rssi, float &snr);
  void sleep();

 protected:
  void write_(uint8_t reg, uint8_t value);
  uint8_t read_(uint8_t reg);
  void tune_(uint32_t frequency, uint8_t spreading_factor, bool wide, bool gateway);

  GPIOPin *rst_pin_{};
  GPIOPin *power_pin_{};
  uint8_t tx_power_{17};
};

}  // namespace esphome::radioha_lorawan
#endif
