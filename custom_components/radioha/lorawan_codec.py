"""Bounded, host-free JavaScript contexts for LoRaWAN payload formatters."""
from __future__ import annotations

import base64
import binascii
import json
import re

MAX_SOURCE = 256 * 1024
MAX_TEXT = 16384
MAX_UPLINK = 255
MAX_DOWNLINK = 53  # Fits the default US915 RX2 data rate.

_UPLINK = ("decodeUplink", "Decode", "Decoder")
_DOWNLINK = ("encodeDownlink", "Encode", "Encoder")

# ChirpStack formatters commonly use Buffer for byte conversion and integer fields.
# Provide these operations without exposing the Node runtime or any host callbacks.
_JS_HELPERS = r"""
globalThis.console = Object.freeze({log(){}, info(){}, warn(){}, error(){}, debug(){}});
(() => {
class Buffer extends Uint8Array {
  static from(input, encoding) {
    if (typeof input === 'string' && encoding === 'hex') {
      if (!/^(?:[0-9a-f]{2})*$/i.test(input)) throw new TypeError('Invalid Buffer hex');
      return new Buffer(input.match(/../g)?.map(x => parseInt(x,16)) || []);
    }
    if (typeof input === 'string') throw new TypeError('Use bytes or hex with Buffer.from');
    return new Buffer(input);
  }
  static alloc(n) { return new Buffer(n); }
  toString(encoding) {
    if (encoding !== 'hex') throw new TypeError('Only Buffer hex output is supported');
    return Array.from(this, x => x.toString(16).padStart(2, '0')).join('');
  }
}
for (const [suffix, kind, size] of [['UInt8','Uint8',1],['Int8','Int8',1],
  ['UInt16BE','Uint16',2],['UInt16LE','Uint16',2],['Int16BE','Int16',2],['Int16LE','Int16',2],
  ['UInt32BE','Uint32',4],['UInt32LE','Uint32',4],['Int32BE','Int32',4],['Int32LE','Int32',4],
  ['FloatBE','Float32',4],['FloatLE','Float32',4]]) {
  const view = buffer => new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
  Buffer.prototype['read' + suffix] = function (offset = 0) { return view(this)['get' + kind](offset, suffix.endsWith('LE')); };
  Buffer.prototype['write' + suffix] = function (value, offset = 0) {
    view(this)['set' + kind](offset, value, suffix.endsWith('LE')); return offset + size;
  };
}
globalThis.Buffer = Buffer;
})();
"""


def _load_json(text: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as err:
        raise ValueError("Enter valid JSON.") from err


def _port(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 223:
        raise ValueError("Enter an application FPort from 1 to 223.")
    return value


def formatter_sources(text: str) -> tuple[str, str]:
    text = text.removeprefix("\ufeff")
    if not text.lstrip().startswith("{"):
        if len(text.encode("utf-8")) > MAX_SOURCE:
            raise ValueError("Each JavaScript formatter must fit within 256 KiB.")
        return text, text
    if len(text.encode("utf-8")) > 3 * MAX_SOURCE:
        raise ValueError("The formatter export is too large.")
    data = _load_json(text)
    if not isinstance(data, dict):
        raise ValueError("Provide a formatter export as a JSON object.")
    for key in ("deviceProfile", "device_profile", "formatters", "default_formatters", "radioha_formatters"):
        if isinstance(data.get(key), dict):
            data = data[key]
            break
    shared = data.get("payloadCodecScript", data.get("payload_codec_script"))
    up = data.get("up_formatter_parameter", shared or "")
    down = data.get("down_formatter_parameter", shared or "")
    if not isinstance(up, str) or not isinstance(down, str) or not (up or down):
        raise ValueError("The JSON must contain a ChirpStack codec or The Things Stack JavaScript formatter.")
    if any(len(source.encode("utf-8")) > MAX_SOURCE for source in (up, down)):
        raise ValueError("Each JavaScript formatter must fit within 256 KiB.")
    return up, down


def _context(source: str):
    import quickjs

    context = quickjs.Context()
    context.set_memory_limit(8 * 1024 * 1024)
    context.set_max_stack_size(256 * 1024)
    context.set_time_limit(0.045)
    try:
        context.eval(_JS_HELPERS)
        context.eval(source)
    except quickjs.JSException as err:
        raise ValueError(f"Formatter JavaScript error: {str(err).splitlines()[0][:180]}") from err
    return context


def _has(context, names: tuple[str, ...]) -> bool:
    return any(context.eval(f"typeof {name} === 'function'") for name in names)


def inspect_formatter(source: str) -> dict:
    up, down = formatter_sources(source)
    context = _context(up or down)
    flags = {"decoder": bool(up) and _has(context, _UPLINK),
             "encoder": bool(down) and _has(context if not up or down == up else _context(down), _DOWNLINK)}
    if not any(flags.values()):
        raise ValueError("The formatter must define an uplink decoder or a downlink encoder.")
    return flags


def _run(source: str, direction: str, argument: dict):
    import quickjs

    up, down = formatter_sources(source)
    context = _context(up if direction == "decode" else down)
    options = _UPLINK if direction == "decode" else _DOWNLINK
    name = next((name for name in options if _has(context, (name,))), None)
    if name is None:
        raise ValueError(f"The profile has no {'uplink decoder' if direction == 'decode' else 'downlink encoder'}.")
    expressions = {"Decode": "i.fPort,i.bytes,i.variables", "Decoder": "i.bytes,i.fPort",
                   "Encode": "i.fPort,i.data,i.variables", "Encoder": "i.data,i.fPort"}
    params = expressions.get(name, "i")
    encoded = json.dumps(argument, allow_nan=False)
    try:
        result = context.eval(f"(() => {{ const i = {encoded}; i.recvTime = new Date(); return JSON.stringify({name}({params})); }})()")
    except quickjs.JSException as err:
        raise ValueError(f"Formatter JavaScript error: {str(err).splitlines()[0][:180]}") from err
    if not isinstance(result, str) or len(result) > MAX_TEXT:
        raise ValueError("The formatter must return JSON within the output size limit.")
    output = _load_json(result)
    if isinstance(output, dict) and output.get("errors"):
        raise ValueError(f"Formatter reported: {str(output['errors'])[:180]}")
    return output


def decode(source: str, fport: int, payload: bytes) -> dict:
    output = _run(source, "decode", {"bytes": list(payload), "fPort": _port(fport), "variables": {}})
    if isinstance(output, dict):
        data = output.get("data", output)
        if isinstance(data, dict):
            return data
    raise ValueError("The uplink decoder must return an object.")


def encode(source: str, fport: int, data: dict) -> tuple[int, bytes]:
    output = _run(source, "encode", {"data": data, "fPort": _port(fport), "variables": {}})
    if isinstance(output, dict):
        fport, output = _port(output.get("fPort", fport)), output.get("bytes")
    return fport, _byte_array(output, MAX_DOWNLINK)


def _byte_array(values, maximum: int) -> bytes:
    if (not isinstance(values, list) or not 1 <= len(values) <= maximum
            or any(type(value) is not int or not 0 <= value <= 255 for value in values)):
        raise ValueError(f"Provide 1 to {maximum} bytes with values from 0 to 255.")
    return bytes(values)


def test_uplink(text: str, fport: int, encoding: str) -> tuple[int, bytes]:
    if len(text) > MAX_TEXT:
        raise ValueError("The test payload is too large.")
    text = text.strip()
    if encoding == "json" or encoding == "auto" and text.startswith("{"):
        packet = _load_json(text)
        if not isinstance(packet, dict):
            raise ValueError("Provide a TTN or ChirpStack uplink object.")
        packet = packet.get("uplink_message", packet)
        if not isinstance(packet, dict):
            raise ValueError("The uplink data must be a JSON object.")
        fport = packet.get("f_port", packet.get("fPort", fport))
        if "bytes" in packet:
            return _port(fport), _byte_array(packet["bytes"], MAX_UPLINK)
        text = packet.get("frm_payload", packet.get("data"))
        if not isinstance(text, str):
            raise ValueError("The JSON must include Base64 payload data or a byte array.")
        encoding = "base64"
    try:
        candidate = re.sub(r"[\s:_-]", "", re.sub(r"0x", "", text, flags=re.IGNORECASE))
        if encoding == "hex" or encoding == "auto" and re.fullmatch(r"(?:[0-9a-fA-F]{2})+", candidate):
            payload = bytes.fromhex(candidate)
        else:
            compact = "".join(text.split())
            payload = base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True)
    except (ValueError, binascii.Error) as err:
        raise ValueError("Enter valid hex or Base64, and choose its encoding if the payload is ambiguous.") from err
    if not 1 <= len(payload) <= MAX_UPLINK:
        raise ValueError(f"The uplink must contain 1 to {MAX_UPLINK} bytes.")
    return _port(fport), payload


def test_downlink_data(text: str) -> dict:
    if len(text) > MAX_TEXT:
        raise ValueError("The test payload is too large.")
    packet = _load_json(text)
    if not isinstance(packet, dict):
        raise ValueError("Provide a JSON object for the encoder.")
    return packet
