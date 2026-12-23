#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace esphome::radioha {

/// How a radio listens. A gateway knows no device: these are the only things it is ever told.
enum Mode : uint8_t {
  MODE_OOK = 0,   // on/off keying: the chip puts its demodulated signal on a pin, the gateway times the edges
  MODE_FSK = 1,   // frequency-shift keying: lock onto a marker, take a fixed number of bytes after it
  MODE_LORA = 2,  // LoRa packets
};

/// Everything RadioHA can ask of a radio, from the Radio Frequency, Radio Protocol and Radio Settings entities.
struct Tuning {
  Mode mode{MODE_OOK};
  uint32_t hz{0};
  float ppm{0};                   // this board's crystal error; positive = tune higher
  uint32_t bandwidth{0};          // receive filter in Hz (fsk, ook: each side; lora: the channel). 0 = the mode's usual
  // fsk
  uint32_t bitrate{0};            // bits per second
  uint32_t deviation{0};          // Hz
  std::vector<uint8_t> marker;    // the bits to lock onto, 1 to 8 bytes (cc1101: the last 2 are used)
  uint16_t bytes{0};              // how many bytes to take after the marker
  bool invert{false};             // 1 and 0 swapped on the air
  bool afc{false};                // follow the sender's frequency: for signals narrower than the crystals' error
  // ook
  int floor_dbm{-90};             // weaker than this is not demodulated
  // lora
  uint8_t sf{9};                  // spreading factor 6 to 12
  uint8_t cr{5};                  // coding rate 4/5 to 4/8
  uint8_t sync{0x12};             // sync word
  bool crc{true};                 // packets carry a checksum; ones that fail it are dropped
  bool iq{false};                 // inverted chirps (what LoRaWAN gateways send)
  uint16_t preamble{8};           // symbols
  std::string regs;               // for tuning: chip register writes after everything else, "AAVV,AAVV" in hex
};

struct Packet {
  std::vector<uint8_t> data;
  float rssi{NAN};
  float snr{NAN};                 // lora only
  float offset_hz{NAN};           // how far off this gateway's frequency the sender was, where the chip measures it
};

/// What the gateway needs from a radio chip. One class per chip family; nothing in here knows a device protocol.
class Chip {
 public:
  virtual ~Chip() = default;
  /// The label sent with every packet ("sx127x", "sx126x", "cc1101").
  virtual const char *family() const = 0;
  /// Reset the chip and check that it answers.
  virtual bool begin() = 0;
  /// Which of ook, fsk and lora it can do, one bit each (1 << Mode).
  virtual uint8_t modes() const = 0;
  /// The most bytes it can take after a marker in fsk.
  virtual uint16_t max_bytes() const { return 64; }
  /// Set everything and start listening. False when the chip refused or the settings do not fit it.
  virtual bool listen(const Tuning &tuning) = 0;
  /// Stop listening.
  virtual void idle() = 0;
  /// A packet that has arrived since the last call (fsk, lora). Called from the main loop.
  virtual bool read(Packet &packet) = 0;
  /// In ook, whether the data pin stays still while nothing is on the air. A chip whose pin chatters with noise
  /// (cc1101) is only listened to while the signal level is above the floor.
  virtual bool quiet_when_idle() const { return true; }
  /// The signal level on the channel now, in dBm.
  virtual float level() = 0;
  /// Send bytes with the settings last given to listen(), then listen again. Built in so sending is not a rewrite
  /// later; nothing in the gateway calls it yet.
  virtual bool send(const uint8_t *data, size_t size) { return false; }
};

}  // namespace esphome::radioha
