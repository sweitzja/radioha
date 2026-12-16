"""An ESPHome node that joins RadioHA with LoRaWAN messages: over a LoRa radio (SX1276/RFM95 or SX1262), or any packet radio."""
import re

from esphome import automation, pins
import esphome.codegen as cg
from esphome.components import spi
from esphome.components.esp32 import add_idf_sdkconfig_option
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_TRIGGER_ID, CONF_UPDATE_INTERVAL

DEPENDENCIES = ["esp32"]

ns = cg.esphome_ns.namespace("radioha_lorawan")
Node = ns.class_("Node", cg.Component)
Sx1276 = ns.class_("Sx1276", spi.SPIDevice)
Sx1262 = ns.class_("Sx1262", spi.SPIDevice)
FrontEnd = ns.enum("FrontEnd", is_class=True)
UpdateGuard = ns.class_("UpdateGuard", cg.Component)
byte_vector = cg.std_vector.template(cg.uint8)
PacketTrigger = ns.class_("PacketTrigger", automation.Trigger.template(byte_vector))
MessageTrigger = ns.class_("MessageTrigger", automation.Trigger.template(cg.uint8, byte_vector))


def hex_key(digits):
    def validate(value):
        value = cv.string_strict(value)
        if not re.fullmatch(rf"[0-9A-Fa-f]{{{digits}}}", value):
            raise cv.Invalid(f"must contain {digits} hex digits")
        return value
    return validate


def time_between(minimum, maximum):
    return cv.All(cv.positive_time_period_milliseconds, cv.Range(min=cv.TimePeriod(milliseconds=minimum),
                                                                 max=cv.TimePeriod(milliseconds=maximum)))


# What DIO3 of an SX1262 feeds the board's temperature-compensated oscillator; "none" for a plain crystal.
TCXO_VOLTAGES = {"none": 0xFF, "1.6V": 0, "1.7V": 1, "1.8V": 2, "2.2V": 3, "2.4V": 4, "2.7V": 5, "3.0V": 6, "3.3V": 7}
FRONT_ENDS = {"none": FrontEnd.NONE, "heltec_v4": FrontEnd.HELTEC_V4}

SX1276_SCHEMA = spi.spi_device_schema(cs_pin_required=True).extend({
    cv.GenerateID(): cv.declare_id(Sx1276),
    cv.Required("rst_pin"): pins.gpio_output_pin_schema,
    cv.Optional("power_pin"): pins.gpio_output_pin_schema,   # switches the radio's supply; high is on
    cv.Optional("tx_power", default=17): cv.int_range(min=2, max=17),
})


def _sx1262_power(config):
    if config["tx_power"] > 22 and config["front_end"] == "none":
        raise cv.Invalid("An SX1262 without a front end sends at most 22 dBm", path=["tx_power"])
    return config


# The power is in dBm at the antenna connector, a front end's gain included.
SX1262_SCHEMA = cv.All(spi.spi_device_schema(cs_pin_required=True).extend({
    cv.GenerateID(): cv.declare_id(Sx1262),
    cv.Required("rst_pin"): pins.gpio_output_pin_schema,
    cv.Required("busy_pin"): pins.gpio_input_pin_schema,
    cv.Optional("power_pin"): pins.gpio_output_pin_schema,
    cv.Optional("tcxo_voltage", default="none"): cv.one_of(*TCXO_VOLTAGES, string=True),
    cv.Optional("front_end", default="none"): cv.one_of(*FRONT_ENDS, lower=True),
    cv.Optional("tx_power", default=17): cv.int_range(min=2, max=28),
}), _sx1262_power)

CONFIG_SCHEMA = cv.Schema({
    cv.GenerateID(): cv.declare_id(Node),
    cv.GenerateID("guard_id"): cv.declare_id(UpdateGuard),
    # Left out, the node uses the open key (all zeros): RadioHA approves it with one click and no key to type,
    # and anyone in radio range could read or fake its readings. Set a key for anything that matters.
    cv.Optional("app_key", default="00000000000000000000000000000000"): hex_key(32),
    # A node on the open key agrees a private key with RadioHA after its first join, keeps it in flash and uses it
    # from then on. Turn this off to stay on the open key.
    cv.Optional("key_exchange", default=True): cv.boolean,
    cv.Optional("join_eui", default="0000000000000000"): hex_key(16),
    cv.Optional(CONF_UPDATE_INTERVAL, default="60s"): time_between(10000, 86400000),
    # For a node that changes how often it reports (set_update_interval): the longest it will ever wait. RadioHA
    # is told this one, so readings are not marked stale while the node is reporting slowly.
    cv.Optional("longest_interval"): time_between(10000, 86400000),
    # The sensor list goes out at a start and after a change, and when RadioHA asks for it; this repeat is a backstop.
    cv.Optional("setup_interval", default="24h"): time_between(60000, 86400000),
    cv.Optional("link_check_interval", default="10min"): time_between(30000, 86400000),
    cv.Optional("fragment_spacing", default="200ms"): time_between(50, 5000),
    # A LoRa chip on the SPI bus (type sx1276, the default, or sx1262): the node then uses the US915 LoRaWAN channels
    # and listens in both receive windows after each message, so any LoRaWAN gateway that forwards to RadioHA carries
    # it. Leave on_packet out. The node drives the chip itself; do not also add an sx127x: or sx126x: block for it.
    cv.Optional("lora"): cv.typed_schema({"sx1276": SX1276_SCHEMA, "sx1262": SX1262_SCHEMA}, default_type="sx1276",
                                         lower=True),
    # 1 = SF9, 2 = SF8, 3 = SF7 (125 kHz). Lower reaches further and sends smaller pieces, so it stays awake longer.
    cv.Optional("data_rate", default=3): cv.int_range(min=1, max=3),
    cv.Optional("adaptive_data_rate", default=True): cv.boolean,
    cv.Optional("sub_band", default=2): cv.int_range(min=1, max=8),
    cv.Optional("on_packet"): automation.validate_automation({cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(PacketTrigger)},
                                                            single=True),
    cv.Optional("on_message"): automation.validate_automation({cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(MessageTrigger)},
                                                              single=True),
}).extend(cv.COMPONENT_SCHEMA)


def _one_radio(config):
    if ("lora" in config) == ("on_packet" in config):
        raise cv.Invalid("Give either lora (a LoRa chip) or on_packet (another packet radio), not both.")
    return config


CONFIG_SCHEMA = cv.All(CONFIG_SCHEMA, _one_radio)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    # The key exchange needs curve25519. Newer ESPHome leaves the elliptic curve code out unless asked.
    for option in ("CONFIG_MBEDTLS_ECP_C", "CONFIG_MBEDTLS_ECDH_C", "CONFIG_MBEDTLS_ECP_DP_CURVE25519_ENABLED"):
        add_idf_sdkconfig_option(option, True)
    # Firmware updates over the radio: the bootloader goes back to the old firmware if a new one cannot start.
    add_idf_sdkconfig_option("CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE", True)
    guard = cg.new_Pvariable(config["guard_id"])
    await cg.register_component(guard, {})
    cg.add(var.set_app_key(config["app_key"]))
    cg.add(var.set_join_eui(config["join_eui"]))
    cg.add(var.set_key_exchange(config["key_exchange"]))
    cg.add(var.set_update_interval(config[CONF_UPDATE_INTERVAL].total_milliseconds))
    if "longest_interval" in config:
        cg.add(var.set_longest_interval(config["longest_interval"].total_milliseconds))
    cg.add(var.set_setup_interval(config["setup_interval"].total_milliseconds))
    cg.add(var.set_link_check_interval(config["link_check_interval"].total_milliseconds))
    cg.add(var.set_fragment_spacing(config["fragment_spacing"].total_milliseconds))
    if lora := config.get("lora"):
        cg.add_define("USE_RADIOHA_LORA")
        cg.add_define("USE_RADIOHA_SX126X" if lora["type"] == "sx1262" else "USE_RADIOHA_SX127X")
        radio = cg.new_Pvariable(lora[CONF_ID])
        await spi.register_spi_device(radio, lora)
        cg.add(radio.set_rst_pin(await cg.gpio_pin_expression(lora["rst_pin"])))
        if "power_pin" in lora:
            cg.add(radio.set_power_pin(await cg.gpio_pin_expression(lora["power_pin"])))
        if lora["type"] == "sx1262":
            cg.add(radio.set_busy_pin(await cg.gpio_pin_expression(lora["busy_pin"])))
            cg.add(radio.set_tcxo(TCXO_VOLTAGES[lora["tcxo_voltage"]]))
            cg.add(radio.set_front_end(FRONT_ENDS[lora["front_end"]]))
        cg.add(radio.set_tx_power(lora["tx_power"]))
        cg.add(var.set_radio(radio))
        cg.add(var.set_data_rate(config["data_rate"]))
        cg.add(var.set_adaptive(config["adaptive_data_rate"]))
        cg.add(var.set_sub_band(config["sub_band"]))
    if action := config.get("on_packet"):
        trigger = cg.new_Pvariable(action[CONF_TRIGGER_ID])
        cg.add(var.set_packet_trigger(trigger))
        await automation.build_automation(trigger, [(byte_vector, "packet")], action)
    if action := config.get("on_message"):
        trigger = cg.new_Pvariable(action[CONF_TRIGGER_ID])
        cg.add(var.set_message_trigger(trigger))
        await automation.build_automation(trigger, [(cg.uint8, "port"), (byte_vector, "data")], action)
