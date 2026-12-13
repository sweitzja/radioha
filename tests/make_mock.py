"""Build a mock page for the panel from an SDR capture. Run: py -3.11 tests/make_mock.py <capture.jsonl> <out_dir> [lutron_devs.json]"""
import importlib.util, json, pathlib, sys, time, types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); import loader
from radioha.tracker import Tracker

rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
rows = [r for r in rows if r.get("kind") == "lutron" and r.get("crc") == "crc"][-2500:]
shift = time.time() - rows[-1]["t"] - 4
tr = Tracker()
for i, r in enumerate(rows):
    t = r["t"] + shift
    tr.handle(t, "radioha-gateway", r["hex"], -100 + min(r["level"], 60), frequency=433602844, ha_device_id="gw1")
    if i % 3:
        tr.handle(t + 0.004, "radioha-gateway-2", r["hex"], -112 + min(r["level"], 60), frequency=433602844, ha_device_id="gw2")
names = {}
if len(sys.argv) > 3:
    for d in json.load(open(sys.argv[3])):
        for ident in d["identifiers"]:
            if ident[0] == "lutron_caseta" and isinstance(ident[1], int):
                names[f"lutron:{ident[1]:08x}"] = (d["name"], d["area"])
sensors = {"00ceb2a2": "Downstairs Hallway", "00ceb29d": "Basement Sitting Area", "00ceb47e": "Master Bathroom", "00ceb360": "Craft Room",
           "00cf5aae": "Master Closet", "00cdd557": "Office", "00cdd57d": "Kitchen", "00ceb297": "Guest Bedroom"}
label = {"motion": "Motion sensor", "pico": "Pico remote", "light": "Light / switch"}
now = time.time()
seed = json.load(open(pathlib.Path(__file__).resolve().parents[1] / "radioha_seed.json"))
models, areas = {}, {}
if len(sys.argv) > 3:
    for d in json.load(open(sys.argv[3])):
        models[(d["name"] or "").casefold()] = d["model"]; areas[(d["name"] or "").casefold()] = d["area"]
devices = []
for d in tr.devices.values():
    ident = d["key"].split(":", 1)[1]
    nm, area = names.get(d["key"], (None, None))
    if ident in sensors: nm, area = sensors[ident] + " Motion Sensor", sensors[ident]
    gw, rssi = Tracker.best_signal(d, now)
    model = None
    if d["key"] in seed and d["kind"] == "light":
        nm = seed[d["key"]]["name"]; model = models.get(nm.casefold()); area = areas.get(nm.casefold())
    sub = d["kind"]
    if d["kind"] == "light":
        sub = "dimmer" if "dimmer" in (model or "").casefold() or d["state"].get("dimmable") else "switch" if "switch" in (model or "").casefold() else "light"
    lab = {**label, "light": "Dimmer or switch", "dimmer": "Dimmer", "switch": "Switch"}
    devices.append({**d, "subtype": sub, "kind_label": lab.get(sub, sub), "system": "Caseta", "model": model,
                    "name": nm or f"{lab.get(sub, 'Device')} {ident}", "custom_name": None,
                    "area": area, "linked": d["key"] in names, "best_gateway": gw, "best_rssi": rssi,
                    "entity_id": None if sub == "light" else "binary_sensor.mock_" + ident.replace(":", "_")})
WT = {"wirelesstag:2ad1:1": ("Powder Shower Tag", "wt_climate", {"temperature": 19.46, "humidity": 39.1, "lux": 0.0, "battery_v": 2.96}),
      "wirelesstag:2ad1:5": ("Master Shower Tag", "wt_climate", {"temperature": 22.3, "humidity": 51.2, "battery_v": 3.01}),
      "wirelesstag:2ad1:7": ("PIR Tag", "wt_pir", {"motion": True, "temperature": 24.7, "humidity": 29.2, "battery_v": 2.96}),
      "wirelesstag:2ad1:8": ("Leak Sensor Tag", "wt_leak", {"wet": False, "wet_probes": 0, "temperature": 22.2, "battery_v": 2.99}),
      "wirelesstag:2ad1:hub": ("Tag Manager West", "wt_hub", {"last": "hub command 5b to slot 8"})}
WTL = {"wt_climate": "Temperature tag", "wt_pir": "Motion tag", "wt_leak": "Water leak sensor", "wt_hub": "Tag Manager"}
for n, (k, (nm, kind, st)) in enumerate(WT.items()):
    devices.append({"key": k, "kind": kind, "subtype": kind, "kind_label": WTL[kind], "system": "WirelessTag", "protocol": "wirelesstag",
                    "name": nm, "custom_name": nm, "area": None, "linked": False, "first_seen": now - 900, "last_seen": now - 40 * (n + 1),
                    "packets": 12 + n, "events": 12, "state": st, "entity_id": None if kind == "wt_hub" else "sensor.mock_wt",
                    "signal": {"radioha-gateway-2": {"rssi": -77 + 4 * n, "avg": -76.5, "last": now - 40, "count": 12, "relay_rssi": None, "relay_last": None}},
                    "best_gateway": "radioha-gateway-2", "best_rssi": -77 + 4 * n})
PROTOCOLS = {"lutron_caseta": {"label": "Lutron Caseta", "frequency": 433.6028},
             "wirelesstag": {"label": "WirelessTag", "frequency": 431.0125,
                             "networks": [{"label": "West (431.0125 MHz, sync 2a d1)", "frequency": 431.0125, "sync": "2a d1"},
                                          {"label": "Garage (437.092 MHz, sync 52 97)", "frequency": 437.092, "sync": "52 97"}]}}
CFG = {"radioha-gateway": {"configurable": True, "entities": {}, "protocol": "lutron_caseta", "frequency": "433.6028", "sync": "2a d1", "correction": "110.0", "auto": "on"},
       "radioha-gateway-2": {"configurable": True, "entities": {}, "protocol": "wirelesstag", "frequency": "431.0125", "sync": "2a d1", "correction": "0.0", "auto": "off"}}
gws = [{**g, "name": {"radioha-gateway": "RadioHA Gateway", "radioha-gateway-2": "RadioHA Gateway Basement"}[g["key"]], "devices_heard": 20, "config": CFG[g["key"]], "protocols": PROTOCOLS} for g in tr.gateways.values()]
snap = {"now": now, "devices": devices, "gateways": gws, "packets": list(tr.packets)[-200:]}
out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
(out / "mock.html").write_text(f"""<!doctype html><html><head><meta charset="utf-8"><title>RadioHA mock</title>
<style>html,body{{margin:0;height:100%;background:#111418}}</style></head><body>
<radioha-panel style="--primary-background-color:#111418;--card-background-color:#1c2128;--primary-text-color:#e6e9ee;--secondary-text-color:#9aa4b2;--divider-color:rgba(255,255,255,.12)"></radioha-panel>
<script src="radioha-panel.js"></script>
<script>
const snap = {json.dumps(snap)};
snap.now = Date.now() / 1000 - ({now} - snap.now);
const el = document.querySelector('radioha-panel');
el.hass = {{ config: {{unit_system: {{temperature: '°F'}}}}, callWS: async (m) => m.type === 'radioha/snapshot' ? snap : m.type === 'radioha/gateway/configure' ? (await new Promise(r => setTimeout(r, 800)), window.__cfg = m, {{...snap.gateways.find(g => g.key === m.key), config: {{configurable: true, protocol: m.protocol, frequency: String(m.frequency), sync: m.sync || '2a d1', correction: String(m.correction ?? 110), auto: m.auto === undefined ? 'on' : m.auto ? 'on' : 'off'}}}}) : {{...snap.devices.find(d => d.key === m.key), name: m.name || 'renamed', custom_name: m.name, area: m.area}},
            connection: {{ subscribeMessage: async (cb) => {{ window.__push = cb; return () => {{}}; }} }} }};
</script></body></html>""", encoding="utf-8")
print("devices", len(devices), "gateways", len(gws), "->", (out / "mock.html").as_uri())
