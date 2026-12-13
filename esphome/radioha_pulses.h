// RadioHA pulse capture: timestamps every edge of the CC1101's raw data output (GDO0) into a rolling buffer.
// Used only while the radio is parked on a channel for the live view. See docs/PULSE_CAPTURE.md.
#pragma once

#include <cstdint>
#include <vector>
#include "driver/gpio.h"
#include "esp_attr.h"
#include "esp_timer.h"

namespace radioha_pulses {

constexpr uint32_t RING = 4096;                  // edges kept (power of two)
constexpr uint32_t MAX_US = 32767;               // longer stretches are stored as this

// One entry per edge: how long the line stayed at one level before the edge.
// Bits 0-14: microseconds (capped). Bit 15: the level during that time (1 = carrier / upper frequency).
static uint16_t ring[RING];
static volatile uint32_t head = 0;               // edges recorded since start()
static volatile int64_t last_us = 0;             // time of the newest edge
static gpio_num_t pin = GPIO_NUM_NC;
static bool running = false;
static int err_service = 0, err_add = 0;         // results of installing the interrupt (0 = fine)

static void IRAM_ATTR on_edge(void *) {
  const int64_t t = esp_timer_get_time();
  int64_t d = t - last_us;
  last_us = t;
  if (d > (int64_t) MAX_US) d = MAX_US;
  const uint16_t was_high = gpio_get_level(pin) ? 0 : 0x8000;   // the level that just ended is the opposite of now
  ring[head & (RING - 1)] = (uint16_t) d | was_high;
  head = head + 1;
}

inline void start(int gpio) {
  if (running) return;
  pin = (gpio_num_t) gpio;
  gpio_config_t cfg = {};
  cfg.pin_bit_mask = 1ULL << gpio;
  cfg.mode = GPIO_MODE_INPUT;
  cfg.pull_up_en = GPIO_PULLUP_DISABLE;
  cfg.pull_down_en = GPIO_PULLDOWN_ENABLE;       // quiet line while the radio is not driving it
  cfg.intr_type = GPIO_INTR_ANYEDGE;
  gpio_config(&cfg);
  err_service = gpio_install_isr_service(0);     // "already installed" (259) by ESPHome is fine
  head = 0;
  last_us = esp_timer_get_time();
  err_add = gpio_isr_handler_add(pin, on_edge, nullptr);
  running = true;
}

inline void stop() {
  if (!running) return;
  gpio_isr_handler_remove(pin);
  gpio_set_intr_type(pin, GPIO_INTR_DISABLE);
  running = false;
}

// Index to start a capture from: go back from the newest edge until `micros` of signal are covered.
inline uint32_t back(uint32_t micros) {
  const uint32_t now = head;
  uint32_t at = now, covered = 0;
  while (at > 0 && now - at < RING - 64 && covered < micros) {
    at--;
    covered += ring[at & (RING - 1)] & 0x7FFF;
  }
  return at;
}

// Copy edges [from, to) out of the ring. Edges that were already overwritten are skipped.
inline void copy(uint32_t from, uint32_t to, std::vector<uint16_t> &out) {
  const uint32_t now = head;
  if (to > now) to = now;
  if (now - from > RING - 64) from = now - (RING - 64);
  for (uint32_t i = from; i < to; i++) out.push_back(ring[i & (RING - 1)]);
}

}  // namespace radioha_pulses
