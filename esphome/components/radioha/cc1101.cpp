#include "cc1101.h"

#ifdef USE_RADIOHA_CC1101
#include "esphome/core/log.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>

namespace esphome::radioha {

namespace {
constexpr char TAG[] = "radioha.cc1101";
constexpr double CRYSTAL = 26000000.0;
constexpr uint8_t IOCFG2 = 0x00, IOCFG0 = 0x02, FIFOTHR = 0x03, SYNC1 = 0x04, SYNC0 = 0x05, PKTLEN = 0x06,
                  PKTCTRL1 = 0x07, PKTCTRL0 = 0x08, FREQ2 = 0x0D, MDMCFG4 = 0x10, MDMCFG3 = 0x11, MDMCFG2 = 0x12,
                  DEVIATN = 0x15, AGCCTRL2 = 0x1B, AGCCTRL1 = 0x1C, AGCCTRL0 = 0x1D, FREND1 = 0x21;
constexpr uint8_t SRES = 0x30, SRX = 0x34, SIDLE = 0x36, SFRX = 0x3A;
// status registers, read with the burst bit
constexpr uint8_t VERSION = 0xF1, FREQEST = 0xF2, RSSI = 0xF4, MARCSTATE = 0xF5, RXBYTES = 0xFB;
// What stays the same in every mode: no pin functions, stay listening after a packet, calibrate when starting to
// listen, and the chip maker's receiver values for this band.
constexpr uint8_t COMMON[][2] = {
    {0x02, 0x2E}, {0x00, 0x2E}, {0x03, 0x47}, {0x0B, 0x06}, {0x0C, 0x00}, {0x13, 0x22}, {0x14, 0xF8}, {0x17, 0x3C},
    {0x18, 0x18}, {0x19, 0x16}, {0x1A, 0x6C}, {0x1B, 0x43}, {0x1C, 0x40}, {0x1D, 0x91}, {0x20, 0xFB}, {0x21, 0x56},
    {0x22, 0x10}, {0x23, 0xE9}, {0x24, 0x2A}, {0x25, 0x00}, {0x26, 0x1F}, {0x2C, 0x81}, {0x2D, 0x35}, {0x2E, 0x09}};
}  // namespace

void Cc1101::write_(uint8_t reg, uint8_t value) {
  this->enable();
  this->write_byte(reg);
  this->write_byte(value);
  this->disable();
}

uint8_t Cc1101::read_(uint8_t reg) {
  this->enable();
  this->write_byte(reg | 0x80);
  const uint8_t value = this->read_byte();
  this->disable();
  return value;
}

// A status register can change while it is read: read until two readings agree.
uint8_t Cc1101::status_(uint8_t reg) {
  uint8_t value = this->read_(reg), previous;
  do {
    previous = value;
    value = this->read_(reg);
  } while (value != previous);
  return value;
}

void Cc1101::strobe_(uint8_t command) {
  this->enable();
  this->write_byte(command);
  this->disable();
}

void Cc1101::rearm_() {
  this->strobe_(SIDLE);
  this->strobe_(SFRX);
  this->strobe_(SRX);
  this->partial_.clear();
  this->calibrated_ms_ = millis();
}

bool Cc1101::begin() {
  this->spi_setup();
  this->strobe_(SRES);
  delay(2);
  const uint8_t version = this->read_(VERSION);
  if (version == 0x00 || version == 0xFF) {
    ESP_LOGE(TAG, "No CC1101 answers (version register reads 0x%02X)", version);
    return false;
  }
  return true;
}

void Cc1101::idle() {
  this->listening_ = false;
  this->strobe_(SIDLE);
}

bool Cc1101::listen(const Tuning &tuning) {
  this->listening_ = false;
  if (tuning.mode == MODE_LORA) {
    return false;
  }
  this->strobe_(SRES);
  delay(2);
  for (const auto &item : COMMON) {
    this->write_(item[0], item[1]);
  }
  const uint32_t frequency = (uint32_t) llround(tuning.hz * (1.0 + tuning.ppm / 1e6) * 65536.0 / CRYSTAL);
  this->write_(FREQ2, frequency >> 16);
  this->write_(FREQ2 + 1, frequency >> 8);
  this->write_(FREQ2 + 2, frequency);
  const bool ook = tuning.mode == MODE_OOK;
  // Bit rate = (256 + m) * 2^e * crystal / 2^28. In ook it only sets how fast the chip follows the signal.
  const double bitrate = ook ? 38400 : tuning.bitrate;
  int rate_e = std::clamp<int>((int) floor(log2(bitrate * 1048576.0 / CRYSTAL)), 0, 15);
  int rate_m = (int) lround(bitrate * 268435456.0 / (CRYSTAL * (1 << rate_e))) - 256;
  if (rate_m > 255) {
    rate_m = 0;
    rate_e++;
  }
  rate_m = std::clamp(rate_m, 0, 255);
  // Receive filter = crystal / (8 * (4 + m) * 2^e), both sides together: the narrowest that is wide enough.
  const double width = 2.0 * (tuning.bandwidth ? tuning.bandwidth : ook ? 100000 : tuning.deviation + tuning.bitrate / 2);
  uint8_t filter = 0x00;
  for (int e = 3; e >= 0; e--) {
    for (int m = 3; m >= 0; m--) {
      if (CRYSTAL / (8.0 * (4 + m) * (1 << e)) >= width) {
        filter = e << 6 | m << 4;
        e = -1;
        break;
      }
    }
  }
  this->write_(MDMCFG4, filter | rate_e);
  this->write_(MDMCFG3, rate_m);
  if (ook) {
    this->write_(MDMCFG2, 0x30);          // on/off keying, no marker
    this->write_(PKTCTRL0, 0x30);         // no packets: the demodulated signal goes to the pins
    // On both pins: measured 2026-12-07, the GDO0 pin only carries it when GDO2 is set too.
    this->write_(IOCFG2, 0x0D);
    this->write_(IOCFG0, 0x0D);
    this->write_(AGCCTRL2, 0x04);         // gain control suited to on/off keying (the chip maker's values)
    this->write_(AGCCTRL1, 0x00);
    this->write_(AGCCTRL0, 0x92);
    this->write_(FREND1, 0xB6);
  } else {
    // Deviation = crystal / 2^17 * (8 + m) * 2^e: the nearest.
    uint8_t deviation = 0;
    double miss = 1e9;
    for (int e = 0; e < 8; e++) {
      for (int m = 0; m < 8; m++) {
        const double hz = CRYSTAL / 131072.0 * (8 + m) * (1 << e);
        if (fabs(hz - tuning.deviation) < miss) {
          miss = fabs(hz - tuning.deviation);
          deviation = e << 4 | m;
        }
      }
    }
    this->write_(DEVIATN, deviation);
    this->write_(MDMCFG2, 0x02);          // fsk, a 16-bit marker with no wrong bits allowed
    this->write_(PKTCTRL1, 0x00);
    this->write_(PKTCTRL0, 0x00);         // a fixed number of bytes after the marker, as they are
    this->write_(PKTLEN, tuning.bytes);
    // The chip matches 16 bits: the last two bytes of the marker.
    const size_t size = tuning.marker.size();
    const uint8_t high = size >= 2 ? tuning.marker[size - 2] : 0xAA, low = tuning.marker[size - 1];
    this->write_(SYNC1, tuning.invert ? ~high : high);
    this->write_(SYNC0, tuning.invert ? ~low : low);
  }
  for (size_t i = 0; i + 3 < tuning.regs.size(); i += 5) {
    const uint8_t reg = (uint8_t) strtoul(tuning.regs.substr(i, 2).c_str(), nullptr, 16);
    const uint8_t value = (uint8_t) strtoul(tuning.regs.substr(i + 2, 2).c_str(), nullptr, 16);
    if (reg <= 0x2E) {
      this->write_(reg, value);
      ESP_LOGW(TAG, "Register 0x%02X = 0x%02X (regs= in Radio Settings)", reg, value);
    }
  }
  this->tuning_ = tuning;
  this->strobe_(SFRX);
  this->strobe_(SRX);
  this->partial_.clear();
  this->calibrated_ms_ = this->checked_ms_ = millis();
  this->listening_ = true;
  return true;
}

bool Cc1101::read(Packet &packet) {
  if (!this->listening_) {
    return false;
  }
  const uint32_t now = millis();
  if (now - this->checked_ms_ > 1000) {
    // Once a second: still listening? And every ten minutes of quiet, let the chip recalibrate.
    this->checked_ms_ = now;
    const uint8_t state = this->read_(MARCSTATE) & 0x1F;
    if (state < 0x08 || state > 0x0F) {
      ESP_LOGW(TAG, "The radio left receive (state 0x%02X): restarting", state);
      this->rearm_();
      return false;
    }
    if (this->partial_.empty() && now - this->calibrated_ms_ > 600000) {
      this->strobe_(SIDLE);
      this->strobe_(SRX);
      this->calibrated_ms_ = now;
    }
  }
  if (this->tuning_.mode != MODE_FSK) {
    return false;
  }
  const uint8_t held = this->status_(RXBYTES);
  if (held & 0x80) {                      // the buffer overflowed
    this->rearm_();
    return false;
  }
  const size_t wanted = this->tuning_.bytes;
  if (held == 0) {
    // A packet that stopped arriving: start again (at 600 bit/s the slowest packet takes 3.4 s).
    if (!this->partial_.empty() && now - this->partial_ms_ > 4000) {
      this->rearm_();
    }
    return false;
  }
  if (this->partial_.empty()) {
    const uint8_t raw = this->read_(RSSI);            // held from the moment the marker matched
    this->partial_rssi_ = (raw >= 128 ? raw - 256 : raw) / 2.0f - 74.0f;
  }
  // Never empty the buffer while a byte may still be arriving: leave one until the packet is whole.
  size_t take = this->partial_.size() + held >= wanted ? wanted - this->partial_.size() : held - 1;
  if (take > 0) {
    const size_t at = this->partial_.size();
    this->partial_.resize(at + take);
    this->enable();
    this->write_byte(0xFF);                             // the receive buffer, several bytes
    this->read_array(this->partial_.data() + at, take);
    this->disable();
    this->partial_ms_ = now;
  }
  if (this->partial_.size() < wanted) {
    return false;
  }
  packet.data.swap(this->partial_);
  this->partial_.clear();
  if (this->tuning_.invert) {
    for (auto &byte : packet.data) {
      byte = ~byte;
    }
  }
  packet.rssi = this->partial_rssi_;
  packet.offset_hz = static_cast<int8_t>(this->read_(FREQEST)) * (CRYSTAL / 16384.0);
  return true;
}

float Cc1101::level() {
  const uint8_t raw = this->read_(RSSI);
  return (raw >= 128 ? raw - 256 : raw) / 2.0f - 74.0f;
}

}  // namespace esphome::radioha
#endif
