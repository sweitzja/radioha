#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_SX127X
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include "chip.h"

namespace esphome::radioha {

/// SX1276/77/78/79 and RFM95/96/98: ook, fsk and lora. The chip is asked whether a packet has arrived; DIO0, if
/// wired, only saves that question. In ook its demodulated signal is on DIO2.
/// 1 MHz: at 8 MHz the first bit of each byte read from the chip's buffer came back wrong on a LilyGO T3.
class Sx127x : public Chip,
               public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_1MHZ> {
 public:
  void set_rst_pin(GPIOPin *pin) { this->rst_pin_ = pin; }
  void set_dio0_pin(GPIOPin *pin) { this->dio0_pin_ = pin; }

  const char *family() const override { return "sx127x"; }
  bool begin() override;
  uint8_t modes() const override { return 1 << MODE_OOK | 1 << MODE_FSK | 1 << MODE_LORA; }
  bool listen(const Tuning &tuning) override;
  void idle() override;
  bool read(Packet &packet) override;
  float level() override;

 protected:
  void write_(uint8_t reg, uint8_t value);
  uint8_t read_(uint8_t reg);
  void mode_(uint8_t mode);
  void listen_fsk_ook_(const Tuning &tuning);
  void listen_lora_(const Tuning &tuning);

  GPIOPin *rst_pin_{};
  GPIOPin *dio0_pin_{};
  Tuning tuning_;
  uint8_t op_base_{0};            // the modulation and band bits of the operating mode register
  bool listening_{false};
};

}  // namespace esphome::radioha
#endif
