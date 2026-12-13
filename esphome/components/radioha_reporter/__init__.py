"""An ESPHome node that advertises its sensors to RadioHA."""
import re

from esphome import automation
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_TRIGGER_ID, CONF_UPDATE_INTERVAL

DEPENDENCIES = ["esp32"]

ns = cg.esphome_ns.namespace("radioha_reporter")
Reporter = ns.class_("Reporter", cg.Component)
byte_vector = cg.std_vector.template(cg.uint8)
PacketTrigger = ns.class_("PacketTrigger", automation.Trigger.template(byte_vector))


def validate_key(value):
    value = cv.string_strict(value)
    if not re.fullmatch(r"[0-9A-Fa-f]{64}", value):
        raise cv.Invalid("key must contain 64 hex digits")
    return value


def time_between(minimum, maximum):
    return cv.All(cv.positive_time_period_milliseconds, cv.Range(min=cv.TimePeriod(milliseconds=minimum),
                                                                 max=cv.TimePeriod(milliseconds=maximum)))


CONFIG_SCHEMA = cv.Schema({
    cv.GenerateID(): cv.declare_id(Reporter),
    cv.Required("key"): validate_key,
    cv.Optional(CONF_UPDATE_INTERVAL, default="5min"): time_between(10000, 86400000),
    cv.Optional("setup_interval", default="1h"): time_between(60000, 86400000),
    cv.Optional("fragment_spacing", default="1500ms"): time_between(100, 1500),
    cv.Required("on_packet"): automation.validate_automation({cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(PacketTrigger)},
                                                            single=True),
}).extend(cv.COMPONENT_SCHEMA)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_key(config["key"]))
    cg.add(var.set_setup_interval(config["setup_interval"].total_milliseconds))
    cg.add(var.set_fragment_spacing(config["fragment_spacing"].total_milliseconds))
    action = config["on_packet"]
    trigger = cg.new_Pvariable(action[CONF_TRIGGER_ID])
    cg.add(var.set_packet_trigger(trigger))
    await automation.build_automation(trigger, [(byte_vector, "packet")], action)
