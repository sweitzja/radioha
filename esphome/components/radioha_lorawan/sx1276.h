#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_SX127X
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include "lora_radio.h"

namespace esphome::radioha_lorawan {

/// SX1276/RFM95. No interrupt pin is used; the node asks the chip whether a frame has arrived.
class Sx1276 : public LoraRadio,
               public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_8MHZ> {
 public:
  void set_rst_pin(GPIOPin *pin) { this->rst_pin_ = pin; }
  void set_power_pin(GPIOPin *pin) { this->power_pin_ = pin; }

  const char *describe() const override { return "SX1276"; }
  bool begin() override;
  bool send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor, bool wide) override;
  void listen(uint32_t frequency, uint8_t spreading_factor) override;
  bool read(std::vector<uint8_t> &packet, float &rssi, float &snr) override;
  void sleep() override;

 protected:
  void write_(uint8_t reg, uint8_t value);
  uint8_t read_(uint8_t reg);
  void tune_(uint32_t frequency, uint8_t spreading_factor, bool wide, bool gateway);

  GPIOPin *rst_pin_{};
  GPIOPin *power_pin_{};
};

}  // namespace esphome::radioha_lorawan
#endif
