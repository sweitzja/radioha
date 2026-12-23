"""A RadioHA gateway: one radio chip that listens the way RadioHA tells it to and forwards what it hears.

The firmware knows no device. Three entities (Radio Protocol, Radio Frequency, Radio Settings) carry everything
RadioHA asks of the radio; raw pulses, bytes or LoRa packets go back as esphome.radioha_packet events.
"""
from esphome import pins
import esphome.codegen as cg
import esphome.final_validate as fv
from esphome.components import number, select, spi, text
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_MODE, CONF_NAME, ENTITY_CATEGORY_CONFIG
from esphome.core import ID

DEPENDENCIES = ["spi", "api"]
AUTO_LOAD = ["select", "number", "text"]

ns = cg.esphome_ns.namespace("radioha")
Gateway = ns.class_("Gateway", cg.Component)
RadioSelect = ns.class_("RadioSelect", select.Select)
RadioNumber = ns.class_("RadioNumber", number.Number)
RadioText = ns.class_("RadioText", text.Text)
FrontEnd = ns.enum("FrontEnd", is_class=True)

# chip: (class, define, the ways it can listen, default band)
CHIPS = {
    "sx1276": ("Sx127x", "USE_RADIOHA_SX127X", ["ook", "fsk", "lora"], 915),
    "sx1278": ("Sx127x", "USE_RADIOHA_SX127X", ["ook", "fsk", "lora"], 433),
    "sx1262": ("Sx126x", "USE_RADIOHA_SX126X", ["lora"], 915),
    "cc1101": ("Cc1101", "USE_RADIOHA_CC1101", ["ook", "fsk"], 433),
}
# band: (lowest MHz, highest MHz, where a new gateway starts)
BANDS = {433: (410.0, 525.0, 433.92), 868: (863.0, 870.0, 868.1), 915: (902.0, 928.0, 915.0)}
CC1101_433 = (387.0, 464.0, 433.92)
TCXO = {"1.6V": 0, "1.7V": 1, "1.8V": 2, "2.2V": 3, "2.4V": 4, "2.7V": 5, "3.0V": 6, "3.3V": 7}
FRONT_ENDS = {"none": FrontEnd.NONE, "heltec_v4": FrontEnd.HELTEC_V4}


def entity(schema, name, **extra):
    return cv.Optional(name.lower().replace(" ", "_"), default={CONF_NAME: name, **extra}), schema


def validate(config):
    chip = config["chip"]
    if chip == "sx1262" and "busy_pin" not in config:
        raise cv.Invalid("chip sx1262 needs busy_pin")
    if chip == "sx1262" and "rst_pin" not in config:
        raise cv.Invalid("chip sx1262 needs rst_pin")
    if chip == "cc1101" and config.get("band", 433) != 433:
        raise cv.Invalid("chip cc1101 is supported on the 433 MHz band only")
    return config


CONFIG_SCHEMA = cv.All(
    cv.Schema(dict([
        (cv.GenerateID(), cv.declare_id(Gateway)),
        (cv.Required("chip"), cv.one_of(*CHIPS, lower=True)),
        (cv.Optional("band"), cv.one_of(*BANDS, int=True)),
        (cv.Optional("rst_pin"), pins.gpio_output_pin_schema),
        (cv.Optional("dio0_pin"), pins.gpio_input_pin_schema),
        (cv.Optional("data_pin"), pins.internal_gpio_input_pin_schema),
        (cv.Optional("busy_pin"), pins.gpio_input_pin_schema),
        (cv.Optional("tcxo_voltage"), cv.one_of(*TCXO, upper=True)),
        (cv.Optional("front_end", default="none"), cv.enum(FRONT_ENDS, lower=True)),
        entity(select.select_schema(RadioSelect, entity_category=ENTITY_CATEGORY_CONFIG, icon="mdi:radio-tower"),
               "Radio Protocol"),
        entity(number.number_schema(RadioNumber, entity_category=ENTITY_CATEGORY_CONFIG, icon="mdi:sine-wave",
                                    unit_of_measurement="MHz"), "Radio Frequency", **{CONF_MODE: "BOX"}),
        entity(text.text_schema(RadioText, entity_category=ENTITY_CATEGORY_CONFIG, icon="mdi:tune", mode="TEXT"),
               "Radio Settings"),
        entity(number.number_schema(RadioNumber, entity_category=ENTITY_CATEGORY_CONFIG, icon="mdi:tune-vertical",
                                    unit_of_measurement="ppm"), "Crystal Correction", **{CONF_MODE: "BOX"}),
    ])).extend(cv.COMPONENT_SCHEMA).extend(spi.spi_device_schema(cs_pin_required=True)),
    validate,
)


def _final_validate(config):
    # The sweep and live-view actions are registered by the component itself. ESPHome only builds its action code
    # when the api: section asks for it, so ask for it here rather than make every board's YAML say so.
    api_config = fv.full_config.get().get("api")
    if api_config is not None:
        api_config["custom_services"] = True
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    class_name, define, modes, default_band = CHIPS[config["chip"]]
    band = config.get("band", default_band)
    low, high, start = CC1101_433 if config["chip"] == "cc1101" else BANDS[band]
    if "data_pin" not in config:      # on/off keying needs the chip's data pin (SX127x: DIO2, CC1101: GDO0)
        modes = [mode for mode in modes if mode != "ook"]
    cg.add_define(define)
    # The channel sweep is an action this component registers itself.
    cg.add_define("USE_API_USER_DEFINED_ACTIONS")
    cg.add_define("USE_API_CUSTOM_SERVICES")
    cg.add_define("USE_API_HOMEASSISTANT_SERVICES")

    chip = cg.new_Pvariable(ID(f"{config[CONF_ID].id}_chip", is_declaration=True, type=ns.class_(class_name)))
    await spi.register_spi_device(chip, config)
    for key in ("rst_pin", "dio0_pin", "busy_pin"):
        if key in config and (key != "dio0_pin" or class_name == "Sx127x") and (key != "busy_pin" or class_name == "Sx126x"):
            cg.add(getattr(chip, f"set_{key}")(await cg.gpio_pin_expression(config[key])))
    if class_name == "Sx126x":
        cg.add(chip.set_tcxo(TCXO.get(config.get("tcxo_voltage"), 0xFF)))
        cg.add(chip.set_front_end(config["front_end"]))

    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_chip(chip))
    cg.add(var.set_range(low, high, start))
    if "data_pin" in config:
        data_pin = await cg.gpio_pin_expression(config["data_pin"])
        cg.add(var.set_data_pin(data_pin))

    protocol = await select.new_select(config["radio_protocol"], options=modes)
    frequency = await number.new_number(config["radio_frequency"], min_value=low, max_value=high, step=0.0001)
    settings = await text.new_text(config["radio_settings"], max_length=255)
    correction = await number.new_number(config["crystal_correction"], min_value=-200, max_value=200, step=0.1)
    for index, item in enumerate((protocol, frequency, settings, correction)):
        cg.add(item.set_parent(var, index))
    cg.add(var.set_entities(protocol, frequency, settings, correction))
