"""Constants for RadioHA."""

DOMAIN = "radioha"
EVENT_PACKET = "esphome.radioha_packet"
EVENT_SPECTRUM = "esphome.radioha_spectrum"
EVENT_WIFI_SCAN = "esphome.radioha_wifi_scan"
EVENT_WATCH = "esphome.radioha_watch"
EVENT_REJECT = "esphome.radioha_reject"
EVENT_PULSES = "esphome.radioha_pulses"
PANEL_URL_PATH = "radioha"
STATIC_URL = "/radioha_static"
STORAGE_KEY = "radioha_devices"
STORAGE_VERSION = 1
SIGNAL_NEW_DEVICE = "radioha_new_device"
SIGNAL_DEVICE_UPDATE = "radioha_device_update_{}"
SEED_FILE = "radioha_seed.json"

KIND_MOTION = "motion"
KIND_PICO = "pico"
KIND_LIGHT = "light"
KIND_SHADE = "shade"
KIND_MAKERFABS_SOIL = "makerfabs_soil"
KIND_LORAWAN = "lorawan_device"
MAKERFABS_STALE_S = 3 * 3600
