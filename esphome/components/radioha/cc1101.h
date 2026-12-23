#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_CC1101
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include "chip.h"

namespace esphome::radioha {

/// CC1101 (26 MHz crystal): ook and fsk. The chip is asked how many bytes it holds; no interrupt pin is used. In
/// ook its demodulated signal is on GDO0 (and GDO2).
class Cc1101 : public Chip,
               public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_4MHZ> {
 public:
  void set_rst_pin(GPIOPin *) {}

  const char *family() const override { return "cc1101"; }
  bool begin() override;
  uint8_t modes() const override { return 1 << MODE_OOK | 1 << MODE_FSK; }
  uint16_t max_bytes() const override { return 255; }
  bool quiet_when_idle() const override { return false; }
  bool listen(const Tuning &tuning) override;
  void idle() override;
  bool read(Packet &packet) override;
  float level() override;

 protected:
  void write_(uint8_t reg, uint8_t value);
  uint8_t read_(uint8_t reg);
  uint8_t status_(uint8_t reg);
  void strobe_(uint8_t command);
  void rearm_();

  Tuning tuning_;
  bool listening_{false};
  std::vector<uint8_t> partial_;      // the bytes of the packet arriving now
  float partial_rssi_{NAN};
  uint32_t partial_ms_{0}, checked_ms_{0}, calibrated_ms_{0};
};

}  // namespace esphome::radioha
#endif
