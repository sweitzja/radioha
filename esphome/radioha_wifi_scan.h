// Wi-Fi channel survey for a gateway that uses ESP-NOW: how busy each 2.4 GHz channel is with Wi-Fi traffic.
// The radio visits each channel for a short dwell and counts every Wi-Fi frame it overhears (promiscuous mode),
// the signal levels, and the access points seen by their beacons. It hears Wi-Fi only: Zigbee, Bluetooth and
// microwave ovens do not show. While the survey runs the gateway is off its ESP-NOW channel and misses nodes.
#pragma once

#include <esp_wifi.h>

#include <cstdio>
#include <cstring>
#include <string>

namespace radioha_wifi_scan {

constexpr uint8_t FIRST_CHANNEL = 1;
constexpr uint8_t LAST_CHANNEL = 11;
constexpr uint8_t MAX_ACCESS_POINTS = 24;

struct Row {
  uint32_t frames;
  int32_t rssi_sum;
  int8_t rssi_max;
  uint8_t access_points;
  uint8_t bssid[MAX_ACCESS_POINTS][6];
};

inline Row rows[LAST_CHANNEL + 1];
inline volatile uint8_t current = 0;   // 0 = not counting
inline uint8_t home = 1;
inline uint32_t dwell_ms = 450;
inline uint32_t next_ms = 0;
inline bool active = false;

inline void heard(void *buffer, wifi_promiscuous_pkt_type_t type) {
  const uint8_t channel = current;
  if (channel < FIRST_CHANNEL || channel > LAST_CHANNEL) return;
  const auto *packet = static_cast<const wifi_promiscuous_pkt_t *>(buffer);
  Row &row = rows[channel];
  row.frames++;
  row.rssi_sum += packet->rx_ctrl.rssi;
  if (packet->rx_ctrl.rssi > row.rssi_max) row.rssi_max = packet->rx_ctrl.rssi;
  // A beacon (management frame, subtype 8) names its access point in the third address.
  if (type == WIFI_PKT_MGMT && packet->rx_ctrl.sig_len >= 24 && packet->payload[0] == 0x80) {
    const uint8_t *bssid = packet->payload + 16;
    for (uint8_t i = 0; i < row.access_points; i++) {
      if (memcmp(row.bssid[i], bssid, 6) == 0) return;
    }
    if (row.access_points < MAX_ACCESS_POINTS) memcpy(row.bssid[row.access_points++], bssid, 6);
  }
}

inline void tune(uint8_t channel) {
  current = 0;
  esp_wifi_set_channel(channel, WIFI_SECOND_CHAN_NONE);
  current = channel;
}

// Start a survey; home_channel is where ESP-NOW listens. False when one is already running.
inline bool start(uint8_t home_channel, uint32_t now) {
  if (active) return false;
  memset(rows, 0, sizeof(rows));
  for (auto &row : rows) row.rssi_max = -128;
  home = home_channel;
  active = true;
  esp_wifi_set_promiscuous_rx_cb(&heard);
  esp_wifi_set_promiscuous(true);
  tune(FIRST_CHANNEL);
  next_ms = now + dwell_ms;
  return true;
}

// Call often. True once, when the survey has finished and `result` holds
// "channel:frames:strongest:average:access points" for each channel, separated by commas.
inline bool step(uint32_t now, std::string &result) {
  if (!active || static_cast<int32_t>(now - next_ms) < 0) return false;
  if (current < LAST_CHANNEL) {
    tune(current + 1);
    next_ms = now + dwell_ms;
    return false;
  }
  current = 0;
  esp_wifi_set_promiscuous(false);
  esp_wifi_set_promiscuous_rx_cb(nullptr);
  esp_wifi_set_promiscuous(true);          // the same way the ESP-NOW component sets its channel
  esp_wifi_set_channel(home, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_promiscuous(false);
  active = false;
  result.clear();
  for (uint8_t channel = FIRST_CHANNEL; channel <= LAST_CHANNEL; channel++) {
    const Row &row = rows[channel];
    char text[48];
    snprintf(text, sizeof(text), "%s%u:%u:%d:%d:%u", channel == FIRST_CHANNEL ? "" : ",", channel, unsigned(row.frames),
             row.frames ? row.rssi_max : 0, row.frames ? int(row.rssi_sum / int32_t(row.frames)) : 0, row.access_points);
    result += text;
  }
  return true;
}

}  // namespace radioha_wifi_scan
