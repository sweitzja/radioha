#include "sx126x.h"

#ifdef USE_RADIOHA_SX126X
#include "esphome/core/log.h"

#include <driver/gpio.h>

#include <algorithm>
#include <cmath>
#include <cstring>

namespace esphome::radioha {

namespace {
constexpr char TAG[] = "radioha.sx126x";
constexpr uint8_t SET_STANDBY = 0x80, SET_RX = 0x82, SET_REGULATOR = 0x96, CALIBRATE = 0x89, CALIBRATE_IMAGE = 0x98,
                  SET_IRQ = 0x08, GET_IRQ = 0x12, CLEAR_IRQ = 0x02, SET_DIO2_SWITCH = 0x9D, SET_DIO3_TCXO = 0x97,
                  SET_FREQUENCY = 0x86, SET_PACKET_TYPE = 0x8A, SET_MODULATION = 0x8B, SET_PACKET = 0x8C,
                  SET_BUFFER_BASE = 0x8F, GET_RX_BUFFER = 0x13, GET_PACKET_STATUS = 0x14, GET_RSSI = 0x15,
                  CLEAR_ERRORS = 0x07, GET_ERRORS = 0x17, WRITE_REGISTER = 0x0D, READ_REGISTER = 0x1D,
                  READ_BUFFER = 0x1E;
constexpr uint16_t REG_VERSION = 0x0320, REG_INVERT_IQ = 0x0736, REG_SYNC_WORD = 0x0740, REG_RX_GAIN = 0x08AC;
constexpr uint16_t IRQ_RX_DONE = 0x0002, IRQ_HEADER_ERROR = 0x0020, IRQ_CRC_ERROR = 0x0040;
constexpr uint32_t BUSY_TIMEOUT = 50;

// Heltec V4: the amplifier's supply, its enable pin, and the pin that picks its path on each board revision.
constexpr gpio_num_t FEM_POWER = GPIO_NUM_7, FEM_ENABLE = GPIO_NUM_2, GC1109_FULL_POWER = GPIO_NUM_46,
                     KCT8103L_SEND = GPIO_NUM_5;
constexpr float GC1109_LNA = 17, KCT8103L_LNA = 21;   // dB added on the way in

// LoRa channel widths with the chip's code for each, narrowest first.
struct Width {
  uint32_t hz;
  uint8_t code;
};
constexpr Width WIDTHS[] = {{7800, 0x00},  {10400, 0x08}, {15600, 0x01},  {20800, 0x09},  {31250, 0x02},
                            {41700, 0x0A}, {62500, 0x03}, {125000, 0x04}, {250000, 0x05}, {500000, 0x06}};

void drive(gpio_num_t pin, int level) {
  gpio_set_direction(pin, GPIO_MODE_OUTPUT);
  gpio_set_level(pin, level);
}
}  // namespace

bool Sx126x::wait_() {
  const uint32_t started = millis();
  while (this->busy_pin_->digital_read()) {
    if (millis() - started > BUSY_TIMEOUT) {
      ESP_LOGW(TAG, "The radio stays busy");
      return false;
    }
  }
  return true;
}

void Sx126x::command_(uint8_t opcode, const uint8_t *data, size_t size) {
  this->wait_();
  this->enable();
  this->transfer_byte(opcode);
  for (size_t i = 0; i < size; i++) {
    this->transfer_byte(data[i]);
  }
  this->disable();
  delayMicroseconds(1);       // busy rises up to 600 ns after the select line
}

void Sx126x::query_(uint8_t opcode, uint8_t *data, size_t size) {
  this->wait_();
  this->enable();
  this->transfer_byte(opcode);
  this->transfer_byte(0);     // status
  for (size_t i = 0; i < size; i++) {
    data[i] = this->transfer_byte(0);
  }
  this->disable();
}

void Sx126x::write_register_(uint16_t reg, uint8_t value) {
  const uint8_t data[] = {uint8_t(reg >> 8), uint8_t(reg), value};
  this->command_(WRITE_REGISTER, data, sizeof(data));
}

uint8_t Sx126x::read_register_(uint16_t reg) {
  this->wait_();
  this->enable();
  this->transfer_byte(READ_REGISTER);
  this->transfer_byte(reg >> 8);
  this->transfer_byte(reg);
  this->transfer_byte(0);     // status
  const uint8_t value = this->transfer_byte(0);
  this->disable();
  return value;
}

void Sx126x::front_end_begin_() {
  if (this->front_end_ != FrontEnd::HELTEC_V4) {
    return;
  }
  drive(FEM_POWER, 1);
  delay(2);
  // The KCT8103L board pulls the enable line up, the GC1109 board leaves it low.
  gpio_set_direction(FEM_ENABLE, GPIO_MODE_INPUT);
  gpio_set_pull_mode(FEM_ENABLE, GPIO_FLOATING);
  delay(2);
  this->front_end_ = gpio_get_level(FEM_ENABLE) ? FrontEnd::KCT8103L : FrontEnd::GC1109;
}

void Sx126x::front_end_receive_() {
  if (this->front_end_ != FrontEnd::GC1109 && this->front_end_ != FrontEnd::KCT8103L) {
    return;
  }
  drive(FEM_POWER, 1);
  delay(2);
  drive(this->front_end_ == FrontEnd::KCT8103L ? KCT8103L_SEND : GC1109_FULL_POWER, 0);
  drive(FEM_ENABLE, 1);
  delayMicroseconds(100);
}

float Sx126x::front_end_gain_() const {
  return this->front_end_ == FrontEnd::GC1109 ? GC1109_LNA : this->front_end_ == FrontEnd::KCT8103L ? KCT8103L_LNA : 0;
}

bool Sx126x::begin() {
  this->spi_setup();
  this->busy_pin_->setup();
  this->front_end_begin_();
  this->rst_pin_->setup();
  this->rst_pin_->digital_write(false);
  delay(2);
  this->rst_pin_->digital_write(true);
  delay(10);
  if (!this->wait_()) {
    return false;
  }
  const uint8_t standby = 0x00;
  this->command_(SET_STANDBY, &standby, 1);
  char version[7]{};
  for (int i = 0; i < 6; i++) {
    version[i] = this->read_register_(REG_VERSION + i);
  }
  // An SX1262 also calls itself SX1261 here.
  if (strncmp(version, "SX126", 5) != 0 && strncmp(version, "LLCC68", 6) != 0) {
    ESP_LOGE(TAG, "No SX126x answers (version reads '%s')", version);
    return false;
  }
  if (this->tcxo_ != 0xFF) {
    const uint8_t tcxo[] = {this->tcxo_, 0x00, 0x01, 0x40};   // 5 ms to settle
    this->command_(SET_DIO3_TCXO, tcxo, sizeof(tcxo));
  }
  const uint8_t none[] = {0, 0}, all = 0x7F, dcdc = 0x01, dio2 = 0x01;
  this->command_(CLEAR_ERRORS, none, sizeof(none));           // the oscillator could not start before it had power
  this->command_(CALIBRATE, &all, 1);
  delay(5);
  this->command_(SET_REGULATOR, &dcdc, 1);
  this->command_(SET_DIO2_SWITCH, &dio2, 1);
  return true;
}

void Sx126x::idle() {
  this->listening_ = false;
  const uint8_t standby = 0x00;
  this->command_(SET_STANDBY, &standby, 1);
}

bool Sx126x::listen(const Tuning &tuning) {
  this->listening_ = false;
  if (tuning.mode != MODE_LORA) {
    return false;
  }
  const uint8_t standby = 0x00, lora = 0x01;
  this->command_(SET_STANDBY, &standby, 1);
  // The chip maker's calibration values for each band.
  const uint32_t mhz = tuning.hz / 1000000;
  const uint8_t image[2] = {uint8_t(mhz > 900 ? 0xE1 : mhz > 850 ? 0xD7 : mhz > 770 ? 0xC1 : mhz > 460 ? 0x75 : 0x6B),
                            uint8_t(mhz > 900 ? 0xE9 : mhz > 850 ? 0xDB : mhz > 770 ? 0xC5 : mhz > 460 ? 0x81 : 0x6F)};
  this->command_(CALIBRATE_IMAGE, image, sizeof(image));
  uint8_t errors[2]{};
  this->query_(GET_ERRORS, errors, sizeof(errors));
  if (errors[0] != 0 || errors[1] != 0) {
    ESP_LOGE(TAG, "The radio reports errors 0x%02X%02X after calibration", errors[0], errors[1]);
    return false;
  }
  this->command_(SET_PACKET_TYPE, &lora, 1);
  const double hz = tuning.hz * (1.0 + tuning.ppm / 1e6);
  const uint32_t steps = (uint32_t) llround(hz * 33554432.0 / 32000000.0);
  const uint8_t frequency[] = {uint8_t(steps >> 24), uint8_t(steps >> 16), uint8_t(steps >> 8), uint8_t(steps)};
  this->command_(SET_FREQUENCY, frequency, sizeof(frequency));
  const uint32_t wanted = tuning.bandwidth ? tuning.bandwidth : 125000;
  Width width = WIDTHS[9];
  for (const auto &candidate : WIDTHS) {
    if (candidate.hz >= wanted) {
      width = candidate;
      break;
    }
  }
  const uint8_t sf = std::clamp<uint8_t>(tuning.sf, 5, 12), cr = std::clamp<uint8_t>(tuning.cr, 5, 8);
  // Long symbols (over 16 ms) need the low data rate setting.
  const bool slow = 1000.0f * (1u << sf) / width.hz > 16.0f;
  const uint8_t modulation[] = {sf, width.code, uint8_t(cr - 4), uint8_t(slow)};
  this->command_(SET_MODULATION, modulation, sizeof(modulation));
  const uint8_t packet[] = {uint8_t(tuning.preamble >> 8), uint8_t(tuning.preamble), 0, 255, uint8_t(tuning.crc),
                            uint8_t(tuning.iq)};          // with a header, any length
  this->command_(SET_PACKET, packet, sizeof(packet));
  // The chip maker's correction for inverted chirps.
  const uint8_t invert = this->read_register_(REG_INVERT_IQ);
  this->write_register_(REG_INVERT_IQ, tuning.iq ? invert & ~0x04 : invert | 0x04);
  // A sync word XY goes in as X4 Y4.
  this->write_register_(REG_SYNC_WORD, (tuning.sync & 0xF0) | 0x04);
  this->write_register_(REG_SYNC_WORD + 1, (tuning.sync & 0x0F) << 4 | 0x04);
  const uint8_t zeros[] = {0, 0}, seen[] = {0xFF, 0xFF};
  this->command_(SET_BUFFER_BASE, zeros, sizeof(zeros));
  this->command_(CLEAR_IRQ, seen, sizeof(seen));
  constexpr uint16_t WANTED = IRQ_RX_DONE | IRQ_HEADER_ERROR | IRQ_CRC_ERROR;
  const uint8_t irq[] = {uint8_t(WANTED >> 8), uint8_t(WANTED), 0, 0, 0, 0, 0, 0};   // asked for, no pin used
  this->command_(SET_IRQ, irq, sizeof(irq));
  this->write_register_(REG_RX_GAIN, 0x96);                   // the more sensitive setting
  this->front_end_receive_();
  const uint8_t without_end[] = {0xFF, 0xFF, 0xFF};
  this->command_(SET_RX, without_end, sizeof(without_end));
  this->listening_ = true;
  return true;
}

bool Sx126x::read(Packet &packet) {
  if (!this->listening_) {
    return false;
  }
  uint8_t flags[2]{};
  this->query_(GET_IRQ, flags, sizeof(flags));
  if ((flags[1] & (IRQ_RX_DONE | IRQ_HEADER_ERROR | IRQ_CRC_ERROR)) == 0) {
    return false;
  }
  const uint8_t seen[] = {0xFF, 0xFF};
  if ((flags[1] & IRQ_RX_DONE) == 0) {
    this->command_(CLEAR_IRQ, seen, sizeof(seen));
    return false;
  }
  uint8_t where[2]{}, level[3]{};
  this->query_(GET_RX_BUFFER, where, sizeof(where));
  this->query_(GET_PACKET_STATUS, level, sizeof(level));
  packet.data.resize(where[0]);
  this->wait_();
  this->enable();
  this->transfer_byte(READ_BUFFER);
  this->transfer_byte(where[1]);
  this->transfer_byte(0);     // status
  for (auto &value : packet.data) {
    value = this->transfer_byte(0);
  }
  this->disable();
  this->command_(CLEAR_IRQ, seen, sizeof(seen));
  packet.snr = static_cast<int8_t>(level[1]) / 4.0f;
  packet.rssi = level[0] / -2.0f + std::min(packet.snr, 0.0f) - this->front_end_gain_();
  return (flags[1] & (IRQ_CRC_ERROR | IRQ_HEADER_ERROR)) == 0 && !packet.data.empty();
}

float Sx126x::level() {
  uint8_t level = 0;
  this->query_(GET_RSSI, &level, 1);
  return level / -2.0f - this->front_end_gain_();
}

}  // namespace esphome::radioha
#endif
