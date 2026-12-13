"""Replay the WirelessTag SDR live-trial log through the decoder and tracker, comparing with the SDR tool's own values.
Run: py -3.11 tests/test_wirelesstag.py <trial.jsonl>"""
import collections, json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); import loader
from radioha.tracker import Tracker
from radioha import wirelesstag

tr = Tracker(); kinds = collections.Counter(); events = collections.Counter(); caps = []
tr.on_new_device = lambda d: caps.append((d["key"], d["kind"], sorted(k for k in d["state"] if k not in ("retry", "at", "record"))))
tr.on_device_event = lambda d, p: events.update([d["key"]])
n = mism = 0
for line in open(sys.argv[1]):
    r = json.loads(line) if line.strip() else {}
    if r.get("kind") in (None, "bad_crc", "hub_ack_short") or "hex" not in r: continue
    info = wirelesstag.decode(bytes.fromhex(r["hex"])); n += 1; kinds[info["kind"]] += 1
    if r["kind"] == "tag" and "temp_c" in r:
        v = info.get("values", {})
        if abs(v.get("temperature", 999) - r["temp_c"]) > 0.011 or abs(v.get("humidity", 999) - r["rh"]) > 0.011 or abs(v.get("battery_v", 0) - r["battery_v"]) > 0.011:
            mism += 1; print("MISMATCH", r["hex"], v, r["temp_c"], r["rh"], r["battery_v"])
    net = "2ad1" if r.get("net") == "West" else "5297"
    tr.handle(r["t"], "radioha-gateway", r["hex"], -100 + int(r["level"] / 4), protocol="wirelesstag", network=net, frequency=431012500)
print(n, "frames:", dict(kinds), "| value mismatches vs SDR tool:", mism)
for d in tr.devices.values():
    print(f"  {d['key']:24} {d['kind']:11} pkts {d['packets']:4} events {d['events']:4} {({k: v for k, v in d['state'].items() if k not in ('at',)})}")
print("capability callbacks:", caps)
