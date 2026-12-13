-- Wireshark dissector for RadioHA capture files (capture.pcapng from the Airtime live view).
--
-- Install: copy this file to Wireshark's personal Lua plugins folder (Help > About Wireshark > Folders),
-- then restart Wireshark or press Ctrl+Shift+L.
--
-- Each record is link type "user 0" (147) and starts with a 12-byte RadioHA header, all big-endian:
--   "RH", version (1), protocol id, flags, signal in dBm (signed), frequency in kHz (4 bytes),
--   burst length in ms (2 bytes, 0xffff = not known). The frame follows.
-- Protocol ids: 1 Lutron Caseta, 2 WirelessTag, 3 Makerfabs LoRa. Flags: 1 checksum good, 2 matched to a burst.
-- A frame that failed its checksum is shown as received: its fields may be wrong.

local radioha = Proto("radioha", "RadioHA capture")

local protocols = { [0] = "Unknown", [1] = "Lutron Caseta", [2] = "WirelessTag", [3] = "Makerfabs LoRa" }
local caseta_buttons = { [0x02] = "On", [0x03] = "Favorite", [0x04] = "Off", [0x05] = "Raise", [0x06] = "Lower" }
local caseta_actions = { [0x00] = "Press", [0x01] = "Release" }

local f = {
  version   = ProtoField.uint8("radioha.version", "Header version", base.DEC),
  protocol  = ProtoField.uint8("radioha.protocol", "Protocol", base.DEC, protocols),
  flags     = ProtoField.uint8("radioha.flags", "Flags", base.HEX),
  good      = ProtoField.bool("radioha.checksum_good", "Checksum good", 8, nil, 0x01),
  matched   = ProtoField.bool("radioha.burst_matched", "Matched to a burst", 8, nil, 0x02),
  rssi      = ProtoField.int8("radioha.rssi", "Signal (dBm)", base.DEC),
  khz       = ProtoField.uint32("radioha.frequency", "Frequency (kHz)", base.DEC),
  burst_ms  = ProtoField.uint16("radioha.burst_ms", "Burst length (ms)", base.DEC),
  frame     = ProtoField.bytes("radioha.frame", "Frame"),
  -- Lutron Caseta
  c_type    = ProtoField.uint8("radioha.caseta.type", "Packet type", base.HEX),
  c_slot    = ProtoField.uint8("radioha.caseta.slot", "Sequence / slot", base.DEC),
  c_device  = ProtoField.bytes("radioha.caseta.device", "Device ID"),
  c_button  = ProtoField.uint8("radioha.caseta.button", "Button", base.HEX, caseta_buttons),
  c_action  = ProtoField.uint8("radioha.caseta.action", "Action", base.HEX, caseta_actions),
  c_flags   = ProtoField.uint8("radioha.caseta.flags", "Header flags", base.HEX),
  c_network = ProtoField.bytes("radioha.caseta.network", "Network"),
  c_addr    = ProtoField.uint8("radioha.caseta.address", "Address", base.HEX),
  c_level   = ProtoField.uint8("radioha.caseta.level", "Level (0-255)", base.DEC),
  c_body    = ProtoField.bytes("radioha.caseta.body", "Body"),
  c_crc     = ProtoField.bytes("radioha.caseta.crc", "Checksum as received"),
  -- WirelessTag
  w_retry   = ProtoField.uint8("radioha.wtag.retry", "Retry counter", base.DEC),
  w_marker  = ProtoField.uint8("radioha.wtag.marker", "Tag marker", base.HEX),
  w_rtype   = ProtoField.uint8("radioha.wtag.record", "Record type", base.HEX),
  w_length  = ProtoField.uint8("radioha.wtag.length", "Length byte", base.HEX),
  w_status  = ProtoField.uint8("radioha.wtag.status", "Battery / status byte", base.HEX),
  w_samples = ProtoField.bytes("radioha.wtag.samples", "Samples"),
  w_slot    = ProtoField.uint8("radioha.wtag.slot", "Slot", base.DEC),
  w_crc8    = ProtoField.uint8("radioha.wtag.crc8", "Inner checksum", base.HEX),
  w_cmdlen  = ProtoField.uint8("radioha.wtag.command_length", "Command length", base.DEC),
  w_opcode  = ProtoField.uint8("radioha.wtag.opcode", "Opcode", base.HEX),
  w_args    = ProtoField.bytes("radioha.wtag.args", "Arguments"),
}
radioha.fields = f

local function hex(range)
  return tostring(range:bytes()):lower()
end

-- Lutron Caseta. A decoded frame has its checksum removed: 22 bytes, or 3 for a short reply.
-- A failed frame is as received: up to 24 bytes with the checksum still on the end.
local function caseta(buf, tree, good)
  local n = buf:len()
  if n < 2 then return "short frame" end
  tree:add(f.c_type, buf(0, 1))
  tree:add(f.c_slot, buf(1, 1))
  if n <= 5 then
    if n >= 3 then tree:add(f.c_level, buf(2, 1)) end
    if n > 3 then tree:add(f.c_crc, buf(3, n - 3)) end
    return n >= 3 and string.format("reply, level %d%%", math.floor(buf(2, 1):uint() / 255 * 100 + 0.5)) or "reply"
  end
  local body_end = good and n or math.max(6, n - 2)
  local typ, info = buf(0, 1):uint(), "packet"
  if typ - typ % 4 == 0x88 and n >= 12 then
    tree:add(f.c_device, buf(2, 4))
    info = "device " .. hex(buf(2, 4))
    if buf(6, 1):uint() == 0x21 and buf(8, 1):uint() == 0x03 then
      tree:add(f.c_button, buf(10, 1))
      tree:add(f.c_action, buf(11, 1))
      info = string.format("Pico %s: %s %s", hex(buf(2, 4)),
        caseta_buttons[buf(10, 1):uint()] or string.format("button %02x", buf(10, 1):uint()),
        buf(11, 1):uint() == 0x01 and "release" or "press")
    elseif buf(6, 1):uint() == 0x21 and buf(8, 1):uint() == 0x04 and n >= 13 then
      info = string.format("motion sensor %s: %s", hex(buf(2, 4)), buf(12, 1):uint() == 0x03 and "occupied" or "vacant")
    end
  elseif typ - typ % 4 == 0x80 and n >= 6 then
    tree:add(f.c_flags, buf(2, 1))
    tree:add(f.c_network, buf(3, 2))
    tree:add(f.c_addr, buf(5, 1))
    info = string.format("network %s address %02x", hex(buf(3, 2)), buf(5, 1):uint())
  end
  if body_end > 6 then tree:add(f.c_body, buf(6, body_end - 6)) end
  if not good and n > body_end then tree:add(f.c_crc, buf(body_end, n - body_end)) end
  return info
end

-- WirelessTag. Tag reading: <retry> 54 <type> <length> <status> <samples...> <slot> <crc8>.
-- Hub command: <length> <opcode> <slot> <args...>. The outer CRC-32 is removed from decoded frames.
local function wirelesstag(buf, tree)
  local n = buf:len()
  if n >= 7 and buf(1, 1):uint() == 0x54 then
    tree:add(f.w_retry, buf(0, 1))
    tree:add(f.w_marker, buf(1, 1))
    tree:add(f.w_rtype, buf(2, 1))
    tree:add(f.w_length, buf(3, 1))
    tree:add(f.w_status, buf(4, 1))
    if n > 7 then tree:add(f.w_samples, buf(5, n - 7)) end
    tree:add(f.w_slot, buf(n - 2, 1))
    tree:add(f.w_crc8, buf(n - 1, 1))
    return string.format("tag reading, slot %d, record type %02x", buf(n - 2, 1):uint(), buf(2, 1):uint())
  elseif n == 3 and buf(0, 1):uint() == 0x13 and buf(2, 1):uint() == 0x08 then
    tree:add(f.w_slot, buf(1, 1))
    return string.format("hub ack to slot %d", buf(1, 1):uint())
  elseif n >= 3 then
    tree:add(f.w_cmdlen, buf(0, 1))
    tree:add(f.w_opcode, buf(1, 1))
    tree:add(f.w_slot, buf(2, 1))
    if n > 3 then tree:add(f.w_args, buf(3, n - 3)) end
    return string.format("hub command %02x to slot %d", buf(1, 1):uint(), buf(2, 1):uint())
  end
  return "short frame"
end

function radioha.dissector(buf, pinfo, tree)
  if buf:len() < 12 or buf(0, 2):string() ~= "RH" then return 0 end
  local protocol, flags = buf(3, 1):uint(), buf(4, 1):uint()
  local good = flags % 2 == 1
  local name = protocols[protocol] or "Unknown"
  pinfo.cols.protocol = "RadioHA"

  local root = tree:add(radioha, buf(), "RadioHA capture, " .. name)
  local header = root:add(buf(0, 12), "Capture header")
  header:add(f.version, buf(2, 1))
  header:add(f.protocol, buf(3, 1))
  local flag_tree = header:add(f.flags, buf(4, 1))
  flag_tree:add(f.good, buf(4, 1))
  flag_tree:add(f.matched, buf(4, 1))
  header:add(f.rssi, buf(5, 1))
  header:add(f.khz, buf(6, 4))
  if buf(10, 2):uint() ~= 0xFFFF then header:add(f.burst_ms, buf(10, 2)) end

  local info = "frame"
  if buf:len() > 12 then
    local frame = buf(12)
    local sub = root:add(f.frame, frame)
    if protocol == 1 then info = caseta(frame:tvb(), sub, good)
    elseif protocol == 2 then info = wirelesstag(frame:tvb(), sub) end
  else
    info = "empty frame"
  end
  pinfo.cols.info = string.format("%s%s: %s (%d dBm)", good and "" or "[not decoded] ", name, info, buf(5, 1):int())
  return buf:len()
end

DissectorTable.get("wtap_encap"):add(wtap.USER0, radioha)
