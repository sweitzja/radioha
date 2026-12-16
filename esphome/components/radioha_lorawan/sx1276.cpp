#include "sx1276.h"

#ifdef USE_RADIOHA_SX127X
#include "esphome/core/application.h"

#include <algorithm>

namespace esphome::radioha_lorawan {

namespace {
constexpr uint8_t REG_FIFO = 0x00, REG_OP_MODE = 0x01, REG_FRF_MSB = 0x06, REG_PA_CONFIG = 0x09, REG_OCP = 0x0B,
                  REG_LNA = 0x0C, REG_FIFO_ADDR = 0x0D, REG_FIFO_TX_BASE = 0x0E, REG_FIFO_RX_BASE = 0x0F,
                  REG_FIFO_RX_CURRENT = 0x10, REG_IRQ_FLAGS = 0x12, REG_RX_BYTES = 0x13, REG_PKT_SNR = 0x19,
                  REG_PKT_RSSI = 0x1A, REG_MODEM_CONFIG_1 = 0x1D, REG_MODEM_CONFIG_2 = 0x1E, REG_PREAMBLE_MSB = 0x20,
                  REG_PREAMBLE_LSB = 0x21, REG_PAYLOAD_LENGTH = 0x22, REG_MODEM_CONFIG_3 = 0x26,
                  REG_DETECT_OPTIMIZE = 0x31, REG_INVERT_IQ = 0x33, REG_HIGH_BW_OPTIMIZE_1 = 0x36,
                  REG_DETECTION_THRESHOLD = 0x37, REG_SYNC_WORD = 0x39, REG_HIGH_BW_OPTIMIZE_2 = 0x3A,
                  REG_INVERT_IQ_2 = 0x3B, REG_VERSION = 0x42, REG_PA_DAC = 0x4D;
constexpr uint8_t LORA_SLEEP = 0x80, LORA_STANDBY = 0x81, LORA_TX = 0x83, LORA_RX = 0x85;
constexpr uint8_t IRQ_TX_DONE = 0x08, IRQ_CRC_ERROR = 0x20, IRQ_RX_DONE = 0x40;
}  // namespace

void Sx1276::write_(uint8_t reg, uint8_t value) {
  this->enable();
  this->write_byte(reg | 0x80);
  this->write_byte(value);
  this->disable();
}

uint8_t Sx1276::read_(uint8_t reg) {
  this->enable();
  this->write_byte(reg & 0x7F);
  const uint8_t value = this->read_byte();
  this->disable();
  return value;
}

bool Sx1276::begin() {
  this->spi_setup();
  if (this->power_pin_ != nullptr) {
    this->power_pin_->setup();
    this->power_pin_->digital_write(true);
    delay(10);
  }
  if (this->rst_pin_ != nullptr) {
    this->rst_pin_->setup();
    this->rst_pin_->digital_write(false);
    delay(2);
    this->rst_pin_->digital_write(true);
    delay(10);
  }
  if (this->read_(REG_VERSION) != 0x12) {
    return false;
  }
  this->write_(REG_OP_MODE, 0x00);         // the LoRa bit can only be changed while asleep
  this->write_(REG_OP_MODE, LORA_SLEEP);
  return true;
}

void Sx1276::sleep() { this->write_(REG_OP_MODE, LORA_SLEEP); }

void Sx1276::tune_(uint32_t frequency, uint8_t spreading_factor, bool wide, bool gateway) {
  this->write_(REG_OP_MODE, LORA_STANDBY);
  const uint32_t steps = (uint64_t(frequency) << 19) / 32000000;
  this->write_(REG_FRF_MSB, steps >> 16);
  this->write_(REG_FRF_MSB + 1, steps >> 8);
  this->write_(REG_FRF_MSB + 2, steps);
  this->write_(REG_MODEM_CONFIG_1, (wide ? 0x90 : 0x70) | 0x02);                 // coding rate 4/5, with a header
  this->write_(REG_MODEM_CONFIG_2, (spreading_factor << 4) | (gateway ? 0x00 : 0x04));   // checksum on what we send
  // Long symbols (over 16 ms) need the low data rate setting. The gain is left to the chip.
  const bool slow = (1u << spreading_factor) > (wide ? 8000u : 2000u);
  this->write_(REG_MODEM_CONFIG_3, (slow ? 0x08 : 0x00) | 0x04);
  this->write_(REG_PREAMBLE_MSB, 0);
  this->write_(REG_PREAMBLE_LSB, 8);
  this->write_(REG_SYNC_WORD, 0x34);       // LoRaWAN's public network
  this->write_(REG_DETECT_OPTIMIZE, 0xC3);
  this->write_(REG_DETECTION_THRESHOLD, 0x0A);
  this->write_(REG_INVERT_IQ, gateway ? 0x67 : 0x27);      // gateways send with inverted chirps
  this->write_(REG_INVERT_IQ_2, gateway ? 0x19 : 0x1D);
  // The chip maker's corrections for 500 kHz above 862 MHz.
  this->write_(REG_HIGH_BW_OPTIMIZE_1, wide ? 0x02 : 0x03);
  if (wide) {
    this->write_(REG_HIGH_BW_OPTIMIZE_2, 0x64);
  }
  this->write_(REG_LNA, 0x23);             // most gain, with the boost
  this->write_(REG_FIFO_TX_BASE, 0);
  this->write_(REG_FIFO_RX_BASE, 0);
  this->write_(REG_FIFO_ADDR, 0);
  this->write_(REG_IRQ_FLAGS, 0xFF);
}

bool Sx1276::send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor, bool wide) {
  if (size == 0 || size > 255) {
    return false;
  }
  this->tune_(frequency, spreading_factor, wide, false);
  this->write_(REG_PA_CONFIG, 0x80 | (std::clamp<int>(this->tx_power_, 2, 17) - 2));   // the PA_BOOST pin
  this->write_(REG_PA_DAC, 0x84);
  this->write_(REG_OCP, 0x2F);             // up to 120 mA
  this->enable();
  this->write_byte(REG_FIFO | 0x80);
  for (size_t i = 0; i < size; i++) {
    this->write_byte(data[i]);
  }
  this->disable();
  this->write_(REG_PAYLOAD_LENGTH, size);
  this->write_(REG_OP_MODE, LORA_TX);
  const uint32_t started = millis();
  while ((this->read_(REG_IRQ_FLAGS) & IRQ_TX_DONE) == 0) {
    if (millis() - started > 3000) {
      this->sleep();
      return false;
    }
    App.feed_wdt();
    delay(1);
  }
  this->write_(REG_IRQ_FLAGS, 0xFF);
  return true;
}

void Sx1276::listen(uint32_t frequency, uint8_t spreading_factor) {
  this->tune_(frequency, spreading_factor, true, true);
  this->write_(REG_OP_MODE, LORA_RX);
}

bool Sx1276::read(std::vector<uint8_t> &packet, float &rssi, float &snr) {
  const uint8_t flags = this->read_(REG_IRQ_FLAGS);
  if ((flags & IRQ_RX_DONE) == 0) {
    return false;
  }
  const uint8_t size = this->read_(REG_RX_BYTES);
  this->write_(REG_FIFO_ADDR, this->read_(REG_FIFO_RX_CURRENT));
  packet.resize(size);
  this->enable();
  this->write_byte(REG_FIFO);
  for (auto &value : packet) {
    value = this->read_byte();
  }
  this->disable();
  snr = static_cast<int8_t>(this->read_(REG_PKT_SNR)) / 4.0f;
  rssi = -157.0f + this->read_(REG_PKT_RSSI) + std::min(snr, 0.0f);
  this->write_(REG_IRQ_FLAGS, 0xFF);
  return (flags & IRQ_CRC_ERROR) == 0 && size > 0;
}

}  // namespace esphome::radioha_lorawan
#endif
