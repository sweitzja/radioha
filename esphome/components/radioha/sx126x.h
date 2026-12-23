#pragma once

#include "esphome/core/defines.h"

#include <cstdint>

namespace esphome::radioha {

/// The amplifiers between an SX1262 and the antenna. Their gain is taken off the signal levels reported, so those
/// are levels at the antenna connector (nominal gains, not measured on each board).
enum class FrontEnd : uint8_t {
  NONE,
  HELTEC_V4,      // find out which of the next two the board has
  GC1109,         // Heltec V4.0 to V4.2
  KCT8103L,       // Heltec V4.3
};

}  // namespace esphome::radioha

#ifdef USE_RADIOHA_SX126X
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include "chip.h"

namespace esphome::radioha {

/// SX1261/62/68 and LLCC68: lora. DIO2 switches the antenna between sending and receiving; no interrupt pin is
/// used, the chip is asked whether a packet has arrived.
class Sx126x : public Chip,
               public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_8MHZ> {
 public:
  void set_rst_pin(GPIOPin *pin) { this->rst_pin_ = pin; }
  void set_busy_pin(GPIOPin *pin) { this->busy_pin_ = pin; }
  /// The chip's code for the voltage DIO3 gives the crystal oscillator, or 0xFF for a plain crystal.
  void set_tcxo(uint8_t code) { this->tcxo_ = code; }
  void set_front_end(FrontEnd front_end) { this->front_end_ = front_end; }

  const char *family() const override { return "sx126x"; }
  bool begin() override;
  uint8_t modes() const override { return 1 << MODE_LORA; }
  bool listen(const Tuning &tuning) override;
  void idle() override;
  bool read(Packet &packet) override;
  float level() override;

 protected:
  void command_(uint8_t opcode, const uint8_t *data, size_t size);
  void query_(uint8_t opcode, uint8_t *data, size_t size);
  void write_register_(uint16_t reg, uint8_t value);
  uint8_t read_register_(uint16_t reg);
  bool wait_();
  void front_end_begin_();
  void front_end_receive_();
  float front_end_gain_() const;

  GPIOPin *rst_pin_{};
  GPIOPin *busy_pin_{};
  uint8_t tcxo_{0xFF};
  FrontEnd front_end_{FrontEnd::NONE};
  bool listening_{false};
};

}  // namespace esphome::radioha
#endif
