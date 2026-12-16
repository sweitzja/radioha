#pragma once

#include "esphome/core/defines.h"

#ifdef USE_RADIOHA_SX126X
#include "esphome/components/spi/spi.h"
#include "esphome/core/hal.h"

#include "lora_radio.h"

namespace esphome::radioha_lorawan {

/// The amplifiers between an SX1262 and the antenna. Their gain is counted in: powers and signal levels are those at
/// the antenna connector (nominal gains, not measured on each board).
enum class FrontEnd : uint8_t {
  NONE,
  HELTEC_V4,      // find out which of the next two the board has
  GC1109,         // Heltec V4.0 to V4.2
  KCT8103L,       // Heltec V4.3
};

/// SX1262 (also SX1268 and LLCC68 modules wired the same way). DIO2 switches between sending and receiving.
class Sx1262 : public LoraRadio,
               public spi::SPIDevice<spi::BIT_ORDER_MSB_FIRST, spi::CLOCK_POLARITY_LOW, spi::CLOCK_PHASE_LEADING,
                                     spi::DATA_RATE_8MHZ> {
 public:
  void set_rst_pin(GPIOPin *pin) { this->rst_pin_ = pin; }
  void set_busy_pin(GPIOPin *pin) { this->busy_pin_ = pin; }
  void set_power_pin(GPIOPin *pin) { this->power_pin_ = pin; }
  /// The chip's code for the voltage DIO3 gives the crystal oscillator, or 0xFF for a plain crystal.
  void set_tcxo(uint8_t code) { this->tcxo_ = code; }
  void set_front_end(FrontEnd front_end) { this->front_end_ = front_end; }

  const char *describe() const override;
  bool begin() override;
  bool send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor, bool wide) override;
  void listen(uint32_t frequency, uint8_t spreading_factor) override;
  bool read(std::vector<uint8_t> &packet, float &rssi, float &snr) override;
  void sleep() override;

 protected:
  enum class Path : uint8_t { OFF, RECEIVE, TRANSMIT };
  void command_(uint8_t opcode, const uint8_t *data, size_t size);
  void query_(uint8_t opcode, uint8_t *data, size_t size);
  void write_register_(uint16_t reg, uint8_t value);
  uint8_t read_register_(uint16_t reg);
  bool wait_();
  void wake_();
  void tune_(uint32_t frequency, uint8_t spreading_factor, bool wide, bool gateway, uint8_t size);
  void front_end_begin_();
  void front_end_path_(Path path);
  int8_t chip_power_() const;

  GPIOPin *rst_pin_{};
  GPIOPin *busy_pin_{};
  GPIOPin *power_pin_{};
  uint8_t tcxo_{0xFF};
  FrontEnd front_end_{FrontEnd::NONE};
  bool asleep_{};
};

}  // namespace esphome::radioha_lorawan
#endif
