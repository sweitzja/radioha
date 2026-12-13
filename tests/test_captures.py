"""Replay the SDR captures through the decoder and tracker. Run: py -3.11 tests/test_captures.py <capture.jsonl> [...]"""
import collections, importlib.util, json, pathlib, sys, types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); import loader
from radioha.tracker import Tracker

tr = Tracker(); kinds = collections.Counter(); events = collections.Counter(); new = []
tr.on_new_device = lambda d: new.append(d["key"])
tr.on_device_event = lambda d, p: events.update([(d["kind"], p["summary"])])
n = 0
for path in sys.argv[1:]:
    for line in open(path):
        r = json.loads(line) if line.strip() else {}
        if r.get("kind") != "lutron" or r.get("crc") != "crc": continue
        rec = tr.handle(r["t"], "sdr", r["hex"], -100 + r["level"]); n += 1; kinds[rec["kind"]] += 1
        if n % 7 == 0: tr.handle(r["t"] + 0.01, "second-gw", r["hex"], -90)      # second gateway hears some packets
print(n, "packets ->", len(tr.packets), "kept;", dict(kinds))
print("devices:", collections.Counter(d["kind"] for d in tr.devices.values()))
for d in sorted(tr.devices.values(), key=lambda d: -d["packets"])[:14]:
    print(f"  {d['key']:28} {d['kind']:8} pkts {d['packets']:5} events {d['events']:4} state {d['state'].get('occupied', d['state'].get('button', d['state'].get('level_pct')))!s:9}"
          f" best {Tracker.best_signal(d)} gws {sorted(d['signal'])}")
print("logical events:", events.most_common(12))
