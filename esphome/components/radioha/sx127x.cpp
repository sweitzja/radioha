#include "sx127x.h"

#ifdef USE_RADIOHA_SX127X
#include "esphome/core/log.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>

namespace esphome::radioha {

namespace {
constexpr char TAG[] = "radioha.sx127x";
constexpr uint32_t CRYSTAL = 32000000;
// Shared
constexpr uint8_t REG_FIFO = 0x00, REG_OP_MODE = 0x01, REG_FRF_MSB = 0x06, REG_LNA = 0x0C, REG_DIO_MAPPING_1 = 0x40,
                  REG_VERSION = 0x42;
// FSK and OOK
constexpr uint8_t REG_BITRATE_MSB = 0x02, REG_FDEV_MSB = 0x04, REG_RX_CONFIG = 0x0D, REG_RSSI_THRESH = 0x10,
                  REG_RSSI = 0x11, REG_RX_BW = 0x12, REG_AFC_BW = 0x13, REG_OOK_PEAK = 0x14, REG_OOK_FIX = 0x15,
                  REG_OOK_AVG = 0x16, REG_AFC_FEI = 0x1A, REG_PREAMBLE_DETECT = 0x1F, REG_SYNC_CONFIG = 0x27,
                  REG_SYNC_VALUE_1 = 0x28, REG_PACKET_CONFIG_1 = 0x30, REG_PACKET_CONFIG_2 = 0x31,
                  REG_PAYLOAD_LENGTH = 0x32, REG_FIFO_THRESH = 0x35, REG_IMAGE_CAL = 0x3B, REG_IRQ_FLAGS_2 = 0x3F;
// LoRa
constexpr uint8_t REG_FIFO_ADDR = 0x0D, REG_FIFO_TX_BASE = 0x0E, REG_FIFO_RX_BASE = 0x0F, REG_FIFO_RX_CURRENT = 0x10,
                  REG_LORA_IRQ_FLAGS = 0x12, REG_RX_BYTES = 0x13, REG_PKT_SNR = 0x19, REG_PKT_RSSI = 0x1A,
                  REG_LORA_RSSI = 0x1B, REG_MODEM_CONFIG_1 = 0x1D, REG_MODEM_CONFIG_2 = 0x1E, REG_PREAMBLE_MSB = 0x20,
                  REG_LORA_PAYLOAD_LENGTH = 0x22, REG_MODEM_CONFIG_3 = 0x26, REG_FEI_MSB = 0x28,
                  REG_DETECT_OPTIMIZE = 0x31, REG_INVERT_IQ = 0x33, REG_HIGH_BW_OPTIMIZE_1 = 0x36,
                  REG_DETECTION_THRESHOLD = 0x37, REG_SYNC_WORD = 0x39, REG_HIGH_BW_OPTIMIZE_2 = 0x3A,
                  REG_INVERT_IQ_2 = 0x3B;
constexpr uint8_t OP_LORA = 0x80, OP_OOK = 0x20, OP_LOW_BAND = 0x08, OP_SLEEP = 0, OP_STANDBY = 1, OP_RECEIVE = 5;
constexpr uint8_t LORA_RX_DONE = 0x40, LORA_CRC_ERROR = 0x20, FSK_PAYLOAD_READY = 0x04;

// Receive filter sizes for fsk and ook (each side), widest first, with the register value for each.
struct Filter {
  uint32_t hz;
  uint8_t reg;
};
constexpr Filter FILTERS[] = {{250000, 0x01}, {200000, 0x09}, {166700, 0x11}, {125000, 0x02}, {100000, 0x0A},
                              {83300, 0x12},  {62500, 0x03},  {50000, 0x0B},  {41700, 0x13},  {31300, 0x04},
                              {25000, 0x0C},  {20800, 0x14},  {15600, 0x05},  {12500, 0x0D},  {10400, 0x15},
                              {7800, 0x06},   {6300, 0x0E},   {5200, 0x16},   {3900, 0x07},   {3100, 0x0F},
                              {2600, 0x17}};
// LoRa channel widths, in the order of the chip's code for each.
constexpr uint32_t LORA_WIDTHS[] = {7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000};

uint8_t filter_for(uint32_t hz) {
  uint8_t reg = FILTERS[0].reg;
  for (const auto &filter : FILTERS) {      // the narrowest that is at least as wide as asked
    if (filter.hz >= hz) {
      reg = filter.reg;
    }
  }
  return reg;
}
}  // namespace

void Sx127x::write_(uint8_t reg, uint8_t value) {
  this->enable();
  this->write_byte(reg | 0x80);
  this->write_byte(value);
  this->disable();
}

uint8_t Sx127x::read_(uint8_t reg) {
  this->enable();
  this->write_byte(reg & 0x7F);
  const uint8_t value = this->read_byte();
  this->disable();
  return value;
}

void Sx127x::mode_(uint8_t mode) {
  this->write_(REG_OP_MODE, this->op_base_ | mode);
  // The chip takes up to a few milliseconds to get there. Wait for it, but never long: a missed wait only delays
  // the first packet.
  const uint32_t started = millis();
  while ((this->read_(REG_OP_MODE) & 0x07) != mode && millis() - started < 20) {
    delayMicroseconds(200);
  }
}

bool Sx127x::begin() {
  this->spi_setup();
  if (this->dio0_pin_ != nullptr) {
    this->dio0_pin_->setup();
  }
  if (this->rst_pin_ != nullptr) {
    this->rst_pin_->setup();
    this->rst_pin_->digital_write(false);
    delay(2);
    this->rst_pin_->digital_write(true);
    delay(10);
  }
  const uint8_t version = this->read_(REG_VERSION);
  if (version != 0x12) {
    ESP_LOGE(TAG, "No SX127x answers (version register reads 0x%02X, expected 0x12)", version);
    return false;
  }
  this->op_base_ = 0;
  this->write_(REG_OP_MODE, OP_SLEEP);
  return true;
}

void Sx127x::idle() {
  this->listening_ = false;
  this->mode_(OP_STANDBY);
}

bool Sx127x::listen(const Tuning &tuning) {
  this->listening_ = false;
  // Reset, so nothing is left over from the mode before.
  if (this->rst_pin_ != nullptr) {
    this->rst_pin_->digital_write(false);
    delay(2);
    this->rst_pin_->digital_write(true);
    delay(10);
  }
  if (this->read_(REG_VERSION) != 0x12) {
    return false;
  }
  const bool low_band = tuning.hz < 525000000;
  const double hz = tuning.hz * (1.0 + tuning.ppm / 1e6);
  const uint32_t steps = (uint32_t) llround(hz * 524288.0 / CRYSTAL);
  // Out of reset the chip is in fsk standby. Calibrate the receiver for this band there (the only mode that can).
  this->op_base_ = low_band ? OP_LOW_BAND : 0;
  this->mode_(OP_SLEEP);
  this->write_(REG_FRF_MSB, steps >> 16);
  this->write_(REG_FRF_MSB + 1, steps >> 8);
  this->write_(REG_FRF_MSB + 2, steps);
  this->mode_(OP_STANDBY);
  this->write_(REG_IMAGE_CAL, this->read_(REG_IMAGE_CAL) | 0x40);
  const uint32_t started = millis();
  while ((this->read_(REG_IMAGE_CAL) & 0x20) != 0 && millis() - started < 20) {
    delayMicroseconds(200);
  }
  if (tuning.mode == MODE_LORA) {
    // The LoRa bit is only taken while the chip is asleep, and it takes a moment to fall asleep: wait for that
    // (mode_ does), or the bit is ignored and the chip stays in fsk with LoRa settings written over fsk registers.
    this->mode_(OP_SLEEP);
    this->op_base_ |= OP_LORA;
    this->mode_(OP_SLEEP);
    if ((this->read_(REG_OP_MODE) & OP_LORA) == 0) {
      ESP_LOGE(TAG, "The chip did not switch to LoRa");
      return false;
    }
    this->write_(REG_FRF_MSB, steps >> 16);
    this->write_(REG_FRF_MSB + 1, steps >> 8);
    this->write_(REG_FRF_MSB + 2, steps);
    this->mode_(OP_STANDBY);
    this->listen_lora_(tuning);
  } else {
    if (tuning.mode == MODE_OOK) {
      this->op_base_ |= OP_OOK;
    }
    this->mode_(OP_STANDBY);
    this->listen_fsk_ook_(tuning);
  }
  for (size_t i = 0; i + 3 < tuning.regs.size(); i += 5) {
    const uint8_t reg = (uint8_t) strtoul(tuning.regs.substr(i, 2).c_str(), nullptr, 16);
    const uint8_t value = (uint8_t) strtoul(tuning.regs.substr(i + 2, 2).c_str(), nullptr, 16);
    this->write_(reg, value);
    ESP_LOGW(TAG, "Register 0x%02X = 0x%02X (regs= in Radio Settings)", reg, value);
  }
  this->tuning_ = tuning;
  this->mode_(OP_RECEIVE);
  this->listening_ = true;
  return true;
}

void Sx127x::listen_fsk_ook_(const Tuning &tuning) {
  const bool ook = tuning.mode == MODE_OOK;
  const uint32_t bitrate = ook ? 4800 : tuning.bitrate;
  const uint32_t divider = (CRYSTAL + bitrate / 2) / bitrate;
  this->write_(REG_BITRATE_MSB, divider >> 8);
  this->write_(REG_BITRATE_MSB + 1, divider);
  const uint32_t deviation = std::min<uint32_t>((uint64_t) tuning.deviation * 4096 / 250000, 0x3FFF);
  this->write_(REG_FDEV_MSB, deviation >> 8);
  this->write_(REG_FDEV_MSB + 1, deviation);
  const uint32_t width = tuning.bandwidth ? tuning.bandwidth : ook ? 50000 : tuning.deviation + tuning.bitrate / 2;
  const uint8_t filter = filter_for(width);
  this->write_(REG_RX_BW, filter);
  this->write_(REG_AFC_BW, filter);       // also while the frequency correction settles; the chip's default is 50 kHz
  this->write_(REG_AFC_FEI, 0x01);
  this->write_(REG_DIO_MAPPING_1, 0x00);  // DIO0: packet ready. DIO2: the demodulated signal, in ook.
  this->write_(REG_OOK_FIX, 256 + tuning.floor_dbm * 2);
  this->write_(REG_RSSI_THRESH, std::abs(tuning.floor_dbm * 2));
  if (ook) {
    this->write_(REG_RX_CONFIG, 0x09);    // automatic gain, started by signal level
    this->write_(REG_PACKET_CONFIG_2, 0x00);    // continuous: no packets, the signal goes straight to the pin
    this->write_(REG_SYNC_CONFIG, 0x80);
    this->write_(REG_PREAMBLE_DETECT, 0x00);
    this->write_(REG_OOK_PEAK, 0x08);     // compare with a level 6 dB under the strongest seen, no bit clock
    // That level falls back 16 times per 0.2 ms. At the chip's default (0.5 dB every 1.7 ms) one brief spike, or a
    // dip in the signal, blanked 1 to 3 ms of a burst; both come at twice the mains frequency in a house. Measured
    // 2026-12-23 on an AcuRite Iris at -65 dBm: 9 of 17 bursts whole at the default, 30 of 30 with this.
    this->write_(REG_OOK_AVG, 0xF0);
    return;
  }
  // Gain automatic and free-running, frequency correction off. With gain and correction set once on a preamble and
  // then held, weak packets that followed strong ones were lost (17 of 48 at -70 dBm after -54 dBm; 100 of 100 so).
  // Automatic gain always. Frequency correction only when asked for: it restarts on each preamble, which costs
  // the start of a message that follows another closely (Lutron), and a narrow signal (WirelessTag) needs it.
  this->write_(REG_RX_CONFIG, tuning.afc ? 0x1E : 0x08);
  this->write_(REG_FIFO_THRESH, 0x80);
  this->write_(REG_PAYLOAD_LENGTH, tuning.bytes);
  this->write_(REG_PACKET_CONFIG_1, 0x00);      // fixed length, no checksum, bytes as they are
  this->write_(REG_PACKET_CONFIG_2, 0x40);      // packets
  const size_t marker = std::min<size_t>(tuning.marker.size(), 8);
  this->write_(REG_SYNC_CONFIG, 0x80 | 0x10 | (marker - 1));
  for (size_t i = 0; i < marker; i++) {
    this->write_(REG_SYNC_VALUE_1 + i, tuning.invert ? ~tuning.marker[i] : tuning.marker[i]);
  }
  this->write_(REG_PREAMBLE_DETECT, 0x80 | 1 << 5 | 10);   // two bytes of preamble, up to 10 wrong chips
  this->write_(REG_OOK_PEAK, 0x28);             // bit clock recovered from the signal
  this->write_(REG_OOK_AVG, 0x70);
}

void Sx127x::listen_lora_(const Tuning &tuning) {
  const uint32_t wanted = tuning.bandwidth ? tuning.bandwidth : 125000;
  uint8_t width = 9;
  for (uint8_t i = 0; i < 10; i++) {
    if (LORA_WIDTHS[i] >= wanted) {
      width = i;
      break;
    }
  }
  const uint8_t sf = std::clamp<uint8_t>(tuning.sf, 6, 12), cr = std::clamp<uint8_t>(tuning.cr, 5, 8);
  this->write_(REG_MODEM_CONFIG_1, width << 4 | (cr - 4) << 1);           // with a header
  this->write_(REG_MODEM_CONFIG_2, sf << 4 | (tuning.crc ? 0x04 : 0x00));
  // Long symbols (over 16 ms) need the low data rate setting. The gain is left to the chip.
  const bool slow = 1000.0f * (1u << sf) / LORA_WIDTHS[width] > 16.0f;
  this->write_(REG_MODEM_CONFIG_3, (slow ? 0x08 : 0x00) | 0x04);
  this->write_(REG_PREAMBLE_MSB, tuning.preamble >> 8);
  this->write_(REG_PREAMBLE_MSB + 1, tuning.preamble);
  this->write_(REG_LORA_PAYLOAD_LENGTH, 1);
  this->write_(REG_SYNC_WORD, tuning.sync);
  // The chip maker's correction for spurious reception: automatic IF only at 500 kHz, a fixed one below.
  this->write_(REG_DETECT_OPTIMIZE, (width == 9 ? 0x80 : 0x00) | (sf == 6 ? 0x45 : 0x43));
  if (width != 9) {
    this->write_(0x2F, 0x40);
    this->write_(0x30, 0x00);
  }
  this->write_(REG_DETECTION_THRESHOLD, sf == 6 ? 0x0C : 0x0A);
  this->write_(REG_INVERT_IQ, tuning.iq ? 0x67 : 0x27);
  this->write_(REG_INVERT_IQ_2, tuning.iq ? 0x19 : 0x1D);
  if (width == 9 && tuning.hz > 862000000) {    // the chip maker's corrections for 500 kHz above 862 MHz
    this->write_(REG_HIGH_BW_OPTIMIZE_1, 0x02);
    this->write_(REG_HIGH_BW_OPTIMIZE_2, 0x64);
  }
  this->write_(REG_LNA, 0x23);                  // most gain, with the boost
  this->write_(REG_FIFO_TX_BASE, 0);
  this->write_(REG_FIFO_RX_BASE, 0);
  this->write_(REG_FIFO_ADDR, 0);
  this->write_(REG_DIO_MAPPING_1, 0x00);        // DIO0: packet received
  this->write_(REG_LORA_IRQ_FLAGS, 0xFF);
}

bool Sx127x::read(Packet &packet) {
  if (!this->listening_ || this->tuning_.mode == MODE_OOK) {
    return false;
  }
  // The packet-ready pin saves a register read in fsk. In LoRa the chip is asked directly: one read each pass of the
  // loop costs nothing, and on the XIAO and RFM95 gateway the pin never showed a received LoRa packet (2026-12-23).
  if (this->tuning_.mode != MODE_LORA && this->dio0_pin_ != nullptr && !this->dio0_pin_->digital_read()) {
    return false;
  }
  if (this->tuning_.mode == MODE_LORA) {
    const uint8_t flags = this->read_(REG_LORA_IRQ_FLAGS);
    if ((flags & LORA_RX_DONE) == 0) {
      return false;
    }
    const uint8_t size = this->read_(REG_RX_BYTES);
    this->write_(REG_FIFO_ADDR, this->read_(REG_FIFO_RX_CURRENT));
    packet.data.resize(size);
    this->enable();
    this->write_byte(REG_FIFO);
    this->read_array(packet.data.data(), size);
    this->disable();
    packet.snr = static_cast<int8_t>(this->read_(REG_PKT_SNR)) / 4.0f;
    packet.rssi = (this->tuning_.hz < 525000000 ? -164.0f : -157.0f) + this->read_(REG_PKT_RSSI) +
                  std::min(packet.snr, 0.0f);
    // How far off the sender was: a 20-bit signed count, scaled by the channel width.
    int32_t raw = (this->read_(REG_FEI_MSB) & 0x0F) << 16 | this->read_(REG_FEI_MSB + 1) << 8 |
                  this->read_(REG_FEI_MSB + 2);
    if (raw & 0x80000) {
      raw -= 0x100000;
    }
    const uint32_t width = LORA_WIDTHS[this->read_(REG_MODEM_CONFIG_1) >> 4];
    packet.offset_hz = raw * 16777216.0f / CRYSTAL * (width / 500000.0f);
    this->write_(REG_LORA_IRQ_FLAGS, 0xFF);
    return (flags & LORA_CRC_ERROR) == 0 && size > 0;
  }
  if ((this->read_(REG_IRQ_FLAGS_2) & FSK_PAYLOAD_READY) == 0) {
    return false;
  }
  // Reading the last byte lets the chip listen again.
  packet.data.resize(this->tuning_.bytes);
  this->enable();
  this->write_byte(REG_FIFO);
  this->read_array(packet.data.data(), packet.data.size());
  this->disable();
  if (this->tuning_.invert) {
    for (auto &byte : packet.data) {
      byte = ~byte;
    }
  }
  return true;
}

float Sx127x::level() {
  if (this->tuning_.mode == MODE_LORA) {
    return (this->tuning_.hz < 525000000 ? -164.0f : -157.0f) + this->read_(REG_LORA_RSSI);
  }
  return this->read_(REG_RSSI) / -2.0f;
}

}  // namespace esphome::radioha
#endif
