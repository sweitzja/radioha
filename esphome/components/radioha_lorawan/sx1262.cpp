#include "sx1262.h"

#ifdef USE_RADIOHA_SX126X
#include "esphome/core/application.h"
#include "esphome/core/log.h"

#include <driver/gpio.h>

#include <algorithm>
#include <cstring>

namespace esphome::radioha_lorawan {

namespace {
constexpr char TAG[] = "radioha_lorawan.sx1262";
constexpr uint8_t SET_SLEEP = 0x84, SET_STANDBY = 0x80, SET_TX = 0x83, SET_RX = 0x82, SET_REGULATOR = 0x96,
                  CALIBRATE = 0x89, CALIBRATE_IMAGE = 0x98, SET_PA_CONFIG = 0x95, SET_IRQ = 0x08, GET_IRQ = 0x12,
                  CLEAR_IRQ = 0x02, SET_DIO2_SWITCH = 0x9D, SET_DIO3_TCXO = 0x97, SET_FREQUENCY = 0x86,
                  SET_PACKET_TYPE = 0x8A, SET_TX_PARAMS = 0x8E, SET_MODULATION = 0x8B, SET_PACKET = 0x8C,
                  SET_BUFFER_BASE = 0x8F, GET_STATUS = 0xC0, GET_RX_BUFFER = 0x13, GET_PACKET_STATUS = 0x14,
                  CLEAR_ERRORS = 0x07, GET_ERRORS = 0x17, WRITE_REGISTER = 0x0D, READ_REGISTER = 0x1D,
                  WRITE_BUFFER = 0x0E, READ_BUFFER = 0x1E;
constexpr uint16_t REG_VERSION = 0x0320, REG_INVERT_IQ = 0x0736, REG_SYNC_WORD = 0x0740, REG_TX_MODULATION = 0x0889,
                   REG_RX_GAIN = 0x08AC, REG_TX_CLAMP = 0x08D8, REG_OCP = 0x08E7;
constexpr uint16_t IRQ_TX_DONE = 0x0001, IRQ_RX_DONE = 0x0002, IRQ_HEADER_ERROR = 0x0020, IRQ_CRC_ERROR = 0x0040;
constexpr uint32_t BUSY_TIMEOUT = 50;

// Heltec V4: the amplifier's supply, its enable pin, and the pin that picks its path on each board revision.
constexpr gpio_num_t FEM_POWER = GPIO_NUM_7, FEM_ENABLE = GPIO_NUM_2, GC1109_FULL_POWER = GPIO_NUM_46,
                     KCT8103L_SEND = GPIO_NUM_5;
// What the amplifier adds at 0 to 21 dBm from the chip, as Meshtastic's firmware has it. Below 0 the first entry holds.
constexpr uint8_t GC1109_GAIN[] = {11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 10, 10, 9, 9, 8, 7};
constexpr uint8_t KCT8103L_GAIN[] = {13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 12, 12, 11, 11, 10, 9, 8, 7};
constexpr int GC1109_LNA = 17, KCT8103L_LNA = 21;   // dB added on the way in

void drive(gpio_num_t pin, int level) {
  gpio_set_direction(pin, GPIO_MODE_OUTPUT);
  gpio_set_level(pin, level);
}
}  // namespace

const char *Sx1262::describe() const {
  switch (this->front_end_) {
    case FrontEnd::GC1109: return "SX1262+GC1109";
    case FrontEnd::KCT8103L: return "SX1262+KCT8103L";
    default: return "SX1262";
  }
}

bool Sx1262::wait_() {
  const uint32_t started = millis();
  while (this->busy_pin_->digital_read()) {
    if (millis() - started > BUSY_TIMEOUT) {
      ESP_LOGW(TAG, "The radio stays busy");
      return false;
    }
  }
  return true;
}

void Sx1262::wake_() {
  if (!this->asleep_) {
    return;
  }
  // Asleep the chip holds busy high; taking the select line low wakes it.
  this->enable();
  delayMicroseconds(200);
  this->transfer_byte(GET_STATUS);
  this->transfer_byte(0);
  this->disable();
  this->asleep_ = false;
}

void Sx1262::command_(uint8_t opcode, const uint8_t *data, size_t size) {
  this->wait_();
  this->enable();
  this->transfer_byte(opcode);
  for (size_t i = 0; i < size; i++) {
    this->transfer_byte(data[i]);
  }
  this->disable();
  delayMicroseconds(1);       // busy rises up to 600 ns after the select line
}

void Sx1262::query_(uint8_t opcode, uint8_t *data, size_t size) {
  this->wait_();
  this->enable();
  this->transfer_byte(opcode);
  this->transfer_byte(0);     // status
  for (size_t i = 0; i < size; i++) {
    data[i] = this->transfer_byte(0);
  }
  this->disable();
}

void Sx1262::write_register_(uint16_t reg, uint8_t value) {
  const uint8_t data[] = {uint8_t(reg >> 8), uint8_t(reg), value};
  this->command_(WRITE_REGISTER, data, sizeof(data));
}

uint8_t Sx1262::read_register_(uint16_t reg) {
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

void Sx1262::front_end_begin_() {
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

void Sx1262::front_end_path_(Path path) {
  if (this->front_end_ != FrontEnd::GC1109 && this->front_end_ != FrontEnd::KCT8103L) {
    return;
  }
  const bool newer = this->front_end_ == FrontEnd::KCT8103L;
  if (path == Path::OFF) {
    drive(FEM_ENABLE, 0);
    drive(newer ? KCT8103L_SEND : GC1109_FULL_POWER, 0);
    drive(FEM_POWER, 0);
    return;
  }
  if (!gpio_get_level(FEM_POWER)) {
    drive(FEM_POWER, 1);
    delay(2);
  }
  drive(newer ? KCT8103L_SEND : GC1109_FULL_POWER, path == Path::TRANSMIT);
  drive(FEM_ENABLE, 1);
  delayMicroseconds(100);
}

int8_t Sx1262::chip_power_() const {
  if (this->front_end_ != FrontEnd::GC1109 && this->front_end_ != FrontEnd::KCT8103L) {
    return std::clamp<int>(this->tx_power_, -9, 22);
  }
  const uint8_t *gain = this->front_end_ == FrontEnd::KCT8103L ? KCT8103L_GAIN : GC1109_GAIN;
  int best = -9, reached = -9 + gain[0];
  for (int dbm = -8; dbm <= 21; dbm++) {
    const int total = dbm + gain[std::max(dbm, 0)];
    if (total <= this->tx_power_ && total > reached) {
      best = dbm;
      reached = total;
    }
  }
  return best;
}

bool Sx1262::begin() {
  this->spi_setup();
  this->busy_pin_->setup();
  if (this->power_pin_ != nullptr) {
    this->power_pin_->setup();
    this->power_pin_->digital_write(true);
    delay(10);
  }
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
  const uint8_t image[] = {0xE1, 0xE9};                       // 902 to 928 MHz
  this->command_(CALIBRATE_IMAGE, image, sizeof(image));
  uint8_t errors[2]{};
  this->query_(GET_ERRORS, errors, sizeof(errors));
  if (errors[0] != 0 || errors[1] != 0) {
    ESP_LOGE(TAG, "The radio reports errors 0x%02X%02X after calibration", errors[0], errors[1]);
    return false;
  }
  this->sleep();
  return true;
}

void Sx1262::sleep() {
  if (!this->asleep_) {
    const uint8_t standby = 0x00, keep_settings = 0x04;
    this->command_(SET_STANDBY, &standby, 1);
    this->command_(SET_SLEEP, &keep_settings, 1);
    this->asleep_ = true;
  }
  this->front_end_path_(Path::OFF);
}

void Sx1262::tune_(uint32_t frequency, uint8_t spreading_factor, bool wide, bool gateway, uint8_t size) {
  this->wake_();
  const uint8_t standby = 0x00, lora = 0x01;
  this->command_(SET_STANDBY, &standby, 1);
  this->command_(SET_PACKET_TYPE, &lora, 1);
  const uint32_t steps = (uint64_t(frequency) << 25) / 32000000;
  const uint8_t tuning[] = {uint8_t(steps >> 24), uint8_t(steps >> 16), uint8_t(steps >> 8), uint8_t(steps)};
  this->command_(SET_FREQUENCY, tuning, sizeof(tuning));
  // Long symbols (over 16 ms) need the low data rate setting.
  const bool slow = (1u << spreading_factor) > (wide ? 8000u : 2000u);
  const uint8_t modulation[] = {spreading_factor, uint8_t(wide ? 0x06 : 0x04), 0x01, uint8_t(slow)};   // coding 4/5
  this->command_(SET_MODULATION, modulation, sizeof(modulation));
  // 8 symbols, with a header, a checksum on what we send; gateways send with inverted chirps
  const uint8_t packet[] = {0, 8, 0, size, uint8_t(gateway ? 0 : 1), uint8_t(gateway ? 1 : 0)};
  this->command_(SET_PACKET, packet, sizeof(packet));
  // The chip maker's corrections: for inverted chirps, and for the sending quality at 500 kHz.
  const uint8_t invert = this->read_register_(REG_INVERT_IQ);
  this->write_register_(REG_INVERT_IQ, gateway ? invert & ~0x04 : invert | 0x04);
  const uint8_t quality = this->read_register_(REG_TX_MODULATION);
  this->write_register_(REG_TX_MODULATION, wide ? quality & ~0x04 : quality | 0x04);
  this->write_register_(REG_SYNC_WORD, 0x34);                 // LoRaWAN's public network
  this->write_register_(REG_SYNC_WORD + 1, 0x44);
  const uint8_t zeros[] = {0, 0}, seen[] = {0xFF, 0xFF};
  this->command_(SET_BUFFER_BASE, zeros, sizeof(zeros));
  this->command_(CLEAR_IRQ, seen, sizeof(seen));
  constexpr uint16_t WANTED = IRQ_TX_DONE | IRQ_RX_DONE | IRQ_HEADER_ERROR | IRQ_CRC_ERROR;
  const uint8_t irq[] = {uint8_t(WANTED >> 8), uint8_t(WANTED), 0, 0, 0, 0, 0, 0};   // asked for, no pin used
  this->command_(SET_IRQ, irq, sizeof(irq));
}

bool Sx1262::send(const uint8_t *data, size_t size, uint32_t frequency, uint8_t spreading_factor, bool wide) {
  if (size == 0 || size > 255) {
    return false;
  }
  this->tune_(frequency, spreading_factor, wide, false, size);
  const uint8_t amplifier[] = {0x04, 0x07, 0x00, 0x01};       // SX1262, up to 22 dBm
  this->command_(SET_PA_CONFIG, amplifier, sizeof(amplifier));
  this->write_register_(REG_TX_CLAMP, this->read_register_(REG_TX_CLAMP) | 0x1E);   // holds up into a poor antenna
  this->write_register_(REG_OCP, 0x38);                       // up to 140 mA
  const uint8_t power[] = {uint8_t(this->chip_power_()), 0x04};   // 200 us ramp
  this->command_(SET_TX_PARAMS, power, sizeof(power));
  this->wait_();
  this->enable();
  this->transfer_byte(WRITE_BUFFER);
  this->transfer_byte(0);
  for (size_t i = 0; i < size; i++) {
    this->transfer_byte(data[i]);
  }
  this->disable();
  delayMicroseconds(1);
  this->front_end_path_(Path::TRANSMIT);
  const uint8_t no_timeout[] = {0, 0, 0};
  this->command_(SET_TX, no_timeout, sizeof(no_timeout));
  const uint32_t started = millis();
  bool sent = false;
  while (!sent && millis() - started <= 3000) {
    App.feed_wdt();
    delay(1);
    uint8_t flags[2]{};
    this->query_(GET_IRQ, flags, sizeof(flags));
    sent = (flags[1] & IRQ_TX_DONE) != 0;
  }
  this->front_end_path_(Path::RECEIVE);
  if (!sent) {
    this->sleep();
  }
  return sent;
}

void Sx1262::listen(uint32_t frequency, uint8_t spreading_factor) {
  this->tune_(frequency, spreading_factor, true, true, 255);
  this->write_register_(REG_RX_GAIN, 0x96);                   // the more sensitive setting
  this->front_end_path_(Path::RECEIVE);
  const uint8_t without_end[] = {0xFF, 0xFF, 0xFF};
  this->command_(SET_RX, without_end, sizeof(without_end));
}

bool Sx1262::read(std::vector<uint8_t> &packet, float &rssi, float &snr) {
  if (this->asleep_) {
    return false;
  }
  uint8_t flags[2]{};
  this->query_(GET_IRQ, flags, sizeof(flags));
  if ((flags[1] & IRQ_RX_DONE) == 0) {
    return false;
  }
  uint8_t where[2]{}, level[3]{};
  this->query_(GET_RX_BUFFER, where, sizeof(where));
  this->query_(GET_PACKET_STATUS, level, sizeof(level));
  packet.resize(where[0]);
  this->wait_();
  this->enable();
  this->transfer_byte(READ_BUFFER);
  this->transfer_byte(where[1]);
  this->transfer_byte(0);     // status
  for (auto &value : packet) {
    value = this->transfer_byte(0);
  }
  this->disable();
  const uint8_t seen[] = {0xFF, 0xFF};
  this->command_(CLEAR_IRQ, seen, sizeof(seen));
  snr = static_cast<int8_t>(level[1]) / 4.0f;
  rssi = level[0] / -2.0f + std::min(snr, 0.0f);
  if (this->front_end_ == FrontEnd::GC1109) {
    rssi -= GC1109_LNA;
  } else if (this->front_end_ == FrontEnd::KCT8103L) {
    rssi -= KCT8103L_LNA;
  }
  return (flags[1] & (IRQ_CRC_ERROR | IRQ_HEADER_ERROR)) == 0 && !packet.empty();
}

}  // namespace esphome::radioha_lorawan
#endif
