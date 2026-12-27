/* RadioHA sidebar panel. Plain web component, no build step, no imports.
   Data: RadioHA snapshot, live updates, and configuration WebSocket commands. */
(() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ago = (t, now) => {
    if (!t) return "never";
    const s = Math.max(0, Math.round(now - t));
    if (s < 5) return "just now";
    if (s < 60) return `${s}s ago`;
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m ago`;
    return `${Math.floor(s / 86400)}d ago`;
  };
  const clock = (t) => { const d = new Date(t * 1000); return d.toLocaleTimeString([], { hour12: false }) + "." + String(d.getMilliseconds()).padStart(3, "0"); };
  const validBatteryPercentage = (value) => Number.isFinite(value) && value >= 0 && value <= 100;
  const validBatteryVoltage = (value) => Number.isFinite(value) && value > 0;
  const bars = (rssi) => (rssi == null ? 0 : rssi >= -60 ? 4 : rssi >= -70 ? 3 : rssi >= -80 ? 2 : rssi >= -90 ? 1 : 0);
  const quality = (rssi) => (rssi == null ? "none" : rssi >= -70 ? "good" : rssi >= -80 ? "fair" : "poor");
  // Link margin: SNR above the LoRa floor for the data rate (SF7 -7.5 dB ... SF12 -20 dB), or RSSI above -95 dBm on ESP-NOW.
  const snrFloor = (rate) => { const sf = Number((/^SF(\d+)/.exec(rate || "") || [])[1]); return sf >= 6 && sf <= 12 ? -7.5 - 2.5 * (sf - 7) : null; };
  const marginOf = (rssi, snr, rate) => rate === "ESPNOW" ? (rssi == null ? null : rssi + 95) : (snr == null || snrFloor(rate) == null ? null : Math.round((snr - snrFloor(rate)) * 10) / 10);
  const marginQuality = (m) => m == null ? "" : m < 5 ? "poor" : m < 10 ? "fair" : "good";
  const marginWord = (m) => m == null ? "" : m < 5 ? "about to drop out" : m < 10 ? "little to spare" : "healthy";
  const snrText = (snr) => snr == null ? "" : `${Number(snr).toFixed(1).replace(/\.0$/, "")} dB`;
  // Plain words for a LoRa data rate, always shown with the technical value. "Power" rather than "battery": not every
  // device runs on one. The 125 kHz rates are the ones a US915 device reports on; 500 kHz ones are mostly gateway replies.
  const RATE_WORDS = { 7: ["Fastest", "shortest range", "least power"], 8: ["Fast", "short range", "low power"],
    9: ["Slow", "longer range", "more power"], 10: ["Slowest", "longest range", "most power"] };
  const rateParts = (rate) => { const m = /^SF(\d+)BW(\d+)/.exec(rate || ""); return m ? { sf: Number(m[1]), bw: Number(m[2]) } : null; };
  const rateWords = (rate) => { const r = rateParts(rate); if (!r) return null;
    return r.bw === 125 ? RATE_WORDS[r.sf] || null : r.bw === 500 ? (r.sf === 8 ? ["Extra fast", "shortest range", "least power"] : [r.sf <= 9 ? "Fast" : "Slow", "wide channel"]) : null; };
  const rateTech = (rate) => { const r = rateParts(rate); return r ? `SF${r.sf} · ${r.bw} kHz` : rate || ""; };
  // "Fastest · shortest range · least power (SF7 · 125 kHz)"
  const rateFull = (rate) => { const w = rateWords(rate); return w ? `${w.join(" · ")} (${rateTech(rate)})` : rateTech(rate); };
  const US915_DR = ["SF10BW125", "SF9BW125", "SF8BW125", "SF7BW125", "SF8BW500"];
  const drFull = (dr) => { const rate = US915_DR[dr], w = rateWords(rate); return rate ? `${w ? w[0].toLowerCase() + " rate, " : ""}${rateTech(rate)}, DR${dr}` : `DR${dr}`; };
  // What counts as a weak or a good signal depends on the radio: LoRa is read far below where FSK or Wi-Fi give up.
  const SIGNAL_SCALES = {
    lora: { label: "LoRa", lo: -135, hi: -40, fair: -115, good: -100 },
    espnow: { label: "ESP-NOW", lo: -100, hi: -30, fair: -85, good: -72 },
    fsk: { label: "this radio", lo: -110, hi: -40, fair: -80, good: -70 },
  };
  const signalScale = (d, s = d.signal?.[d.best_gateway] || {}) => {
    if (s.data_rate === "ESPNOW" || (s.frequency || 0) > 2.4e9 || (!s.data_rate && d.last_frequency_hz > 2.4e9)) return SIGNAL_SCALES.espnow;
    if (/^SF\d/.test(s.data_rate || "") || d.kind === "makerfabs_soil" || d.subtype === "makerfabs_soil" || d.protocol === "makerfabs") return SIGNAL_SCALES.lora;
    if (d.protocol === "lorawan") return d.link_margin?.data_rate === "ESPNOW" ? SIGNAL_SCALES.espnow : SIGNAL_SCALES.lora;
    return SIGNAL_SCALES.fsk;
  };
  const isMakerfabs = (d) => d.kind === "makerfabs_soil" || d.subtype === "makerfabs_soil" || d.protocol === "makerfabs";
  // The gauge under a signal reading: red, yellow and green zones for the radio, with a marker at the signal.
  const gaugeHtml = (rssi, k) => {
    if (rssi == null) return "";
    const pct = (v) => Math.max(0, Math.min(100, (v - k.lo) / (k.hi - k.lo) * 100)).toFixed(1);
    const word = { good: "good", fair: "fair", poor: "weak" }[rssi >= k.good ? "good" : rssi >= k.fair ? "fair" : "poor"];
    return `<span class="rg" role="img" aria-label="Signal ${rssi} dBm, ${word} for ${k.label}" title="${rssi} dBm: ${word} for ${k.label}. Red below ${k.fair} dBm, yellow to ${k.good} dBm, green above."
      style="background:linear-gradient(90deg,var(--bad) 0 ${pct(k.fair)}%,var(--warn) ${pct(k.fair)}% ${pct(k.good)}%,var(--ok) ${pct(k.good)}% 100%)"><i style="left:${pct(rssi)}%"></i></span>`;
  };
  const marginBadge = (margin, rate, snr, floor) => margin == null ? "" :
    `<span class="mg ${marginQuality(margin)}" title="Link margin ${margin} dB: ${marginWord(margin)}. ${rate === "ESPNOW" ? `Signal above the ESP-NOW floor of ${floor} dBm` : `SNR ${snrText(snr)} against a floor of ${floor} dB at ${rate}`}.">${Math.round(margin)} dB</span>`;
  const scaledQuality = (rssi, k) => (rssi == null ? "none" : rssi >= k.good ? "good" : rssi >= k.fair ? "fair" : "poor");
  const scaledBarsHtml = (rssi, k) => {
    const n = rssi == null ? 0 : rssi >= k.good + 10 ? 4 : rssi >= k.good ? 3 : rssi >= k.fair ? 2 : rssi >= k.fair - 10 ? 1 : 0;
    return `<span class="bars ${scaledQuality(rssi, k)}">${[1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}" style="height:${3 + i * 3}px"></i>`).join("")}</span>`;
  };
  const barsHtml = (rssi) => {
    const n = bars(rssi), q = quality(rssi);
    return `<span class="bars ${q}">${[1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}" style="height:${3 + i * 3}px"></i>`).join("")}</span>`;
  };
  const ICONS = {
    motion: "M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9.9 8.9 7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3A7.3 7.3 0 0 0 19 13v-2a5 5 0 0 1-4.3-2.4l-1-1.6a2 2 0 0 0-2.5-.8L6 8.3V13h2V9.6l1.9-.7Z",
    pico: "M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Zm4 3a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Zm0 5.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Zm0 5.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z",
    light: "M12 2a7 7 0 0 0-4 12.7V17a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-2.3A7 7 0 0 0 12 2ZM9 20v1a1 1 0 0 0 1 1h4a1 1 0 0 0 1-1v-1H9Z",
    other: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 15h-2v-2h2v2Zm0-4h-2V7h2v6Z",
    makerfabs_soil: "M12 2c-1.3 2-4 5-4 7.8a4 4 0 0 0 8 0C16 7 13.3 4 12 2Zm0 10a2 2 0 0 1-2-2.2h1.3c0 .5.3.9.7.9V12ZM3 15.5h18v1.8H3Zm2 4h5v1.6H5Zm9 0h5v1.6h-5Z",
    pencil: "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25Zm17.71-10.1a1 1 0 0 0 0-1.41l-2.45-2.45a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.94-1.72Z",
    tower: "M12 10a2 2 0 0 0-1 3.7V22h2v-8.3A2 2 0 0 0 12 10Zm-4.2-2.2-1.4-1.4a8 8 0 0 0 0 11.2l1.4-1.4a6 6 0 0 1 0-8.4Zm8.4 0a6 6 0 0 1 0 8.4l1.4 1.4a8 8 0 0 0 0-11.2l-1.4 1.4ZM4.9 4.9 3.5 3.5a12 12 0 0 0 0 17l1.4-1.4a10 10 0 0 1 0-14.2Zm14.2 0a10 10 0 0 1 0 14.2l1.4 1.4a12 12 0 0 0 0-17l-1.4 1.4Z",
  };
  ICONS.shade = "M3 3h18v3H3V3Zm2 4h14v3H5V7Zm0 4h14v3H5v-3Zm0 4h14v3H5v-3Zm6 4h2v2h-2v-2Z";
  ICONS.wt_climate = "M15 13V5a3 3 0 0 0-6 0v8a5 5 0 1 0 6 0Zm-3-9a1 1 0 0 1 1 1v3h-2V5a1 1 0 0 1 1-1Z";
  ICONS.wt_leak = "M12 2.5S5.5 10 5.5 15a6.5 6.5 0 0 0 13 0C18.5 10 12 2.5 12 2.5Z";
  ICONS.wt_pir = ICONS.motion; ICONS.wt_hub = ICONS.tower; ICONS.wt_tag = ICONS.wt_climate;
  const icon = (k) => `<svg viewBox="0 0 24 24" class="ic" aria-hidden="true"><path d="${ICONS[k] || ICONS.other}"/></svg>`;
  const incompatibleIcon = `<svg viewBox="0 0 24 24" class="ic incompatible-icon" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="m6 6 12 12"/></svg>`;
  // Half the nominal receive bandwidth of RadioHA's Caseta, WirelessTag and Makerfabs profiles.
  const RX_HALF_BANDWIDTH_MHZ = { lutron_caseta: 0.1015, wirelesstag: 0.029, makerfabs: 0.0625 };
  const radioMHz = (value) => `${Number(Number(value).toFixed(4))} MHz`;
  const OFFLINE_S = { motion: 2700, gateway: 900, wt_climate: 3600, wt_pir: 3600, wt_leak: 3600, makerfabs_soil: 10800, lorawan_device: 3600 };
  const hexSync = (v) => String(v || "").replace(/[^0-9a-f]/gi, "").toLowerCase();
  const WT_ROLES = {
    primary: { label: "Be the gateway", detail: "Serve this network with the old Tag Manager off. Select a tag to acknowledge." },
    listener: { label: "Listen to another gateway", detail: "Hear tags on the existing Tag Manager’s network with ACKs disarmed." },
    migration: { label: "Migrate tags", detail: "Listen while the old Tag Manager runs. Review the slots before switching it off." },
  };
  // Where the packet-forwarder settings are on each gateway's own page.
  const GATEWAY_MODELS = {
    dragino: { label: "Dragino (LPS8, LG308, DLOS8 and similar)",
      where: "In the gateway's menu open LoRaWAN, then LoRaWAN (on newer firmware: LoRaWAN — Semtech UDP). Set Service Provider to Custom / Private LoRaWAN.",
      plan: "Open LoRa, then LoRa, and set the Frequency Plan to match your devices, for example US915 with sub-band 2 (channels 8–15).",
      save: "Click Save&Apply on both pages." },
    other: { label: "Another gateway",
      where: "Find the packet forwarder or LoRaWAN network server settings. Choose Semtech UDP (also called the legacy packet forwarder), not Basics Station or MQTT.",
      plan: "Set the frequency plan to match your devices, for example US915 with sub-band 2 (channels 8–15).",
      save: "Save and apply the settings. Some gateways need a restart." },
  };
  const ADD_TECH = {
    wirelesstag: { label: "WirelessTag", description: "Temperature, humidity, motion and leak tags", owner: "WirelessTag app",
      link: "https://mytaglist.com/eth/", steps: ["Select the Tag Manager for this network.", "Power one unassociated tag, then choose Add a New Tag and Scan.", "Choose the found tag and press Associate. RadioHA watches for its first report."] },
    lutron_caseta: { label: "Lutron Caseta", description: "Pico remotes, sensors, lights and switches", owner: "Lutron app",
      steps: ["Open the Lutron app for the Caseta Smart Hub.", "Choose Add Device and follow the instructions for the device.", "Operate or trigger the device once to send a report to the listening gateway."] },
    makerfabs: { label: "Makerfabs", description: "Raw LoRa soil moisture sensors",
      steps: ["Power on or restart the sensor to send a reading.", "Match the device ID on the sensor label to the report below."] },
    esphome_radio: { label: "ESPHome", description: "Sensor nodes reporting over ESP-NOW or raw LoRa",
      steps: ["Install the RadioHA reporter package on the node and provision its key in Home Assistant.", "Power on or restart the node to send its sensor catalog."] },
    lorawan: { label: "LoRaWAN", description: "Class A devices that join with an AppKey" },
    lorawan_sc: { label: "Single-channel LoRaWAN", description: "YoLink Compatible and other ABP devices on one fixed channel, read by a LilyGO or Heltec" },
  };
  const YOLINK_OUI = "D88B4C";
  // Why a paste could not be adopted yet. The backend matches the key to a heard uplink's MIC to learn the address.
  const ADOPT_REASONS = {
    no_frames: "No uplink from this device has been heard yet. Trigger it (YoLink Compatible sensors send on motion or on a timer) or wait a moment, then adopt again.",
    no_match: "The pasted key did not match any uplink RadioHA has heard. Check that the key tool read this device, wait for a fresh uplink, then try again.",
    multiple_matches: "More than one heard device matched this key, so RadioHA can’t tell them apart. Remove the duplicate, then try again.",
    already_added: "This device is already added.",
    bad_key: "The key in the pasted config isn’t a valid 32-character key. Re-copy it from the key tool.",
  };

  const CSS = `
  :host{display:block;height:100%;overflow:auto;background:var(--primary-background-color,#111418);color:var(--primary-text-color,#e6e9ee);
    font-family:var(--paper-font-body1_-_font-family,Roboto,"Segoe UI",sans-serif);font-size:14px;
    --acc:#1f8fff;--ok:#2ecc71;--warn:#f5a623;--bad:#ff5252;--card:var(--card-background-color,#1c2128);--line:var(--divider-color,rgba(255,255,255,.12));--mut:var(--secondary-text-color,#9aa4b2)}
  *{box-sizing:border-box}
  .top{display:flex;align-items:center;gap:12px;padding:0 20px;height:56px;border-bottom:1px solid var(--line);background:var(--card);position:sticky;top:0;z-index:5}
  .logo{width:32px;height:32px;border-radius:8px;background:var(--acc);display:grid;place-items:center}
  .logo .ic{width:20px;height:20px;fill:#fff}
  .top h1{font-size:18px;font-weight:500;margin:0;letter-spacing:.2px}
  .top .sub{color:var(--mut);font-size:12px}
  .sp{flex:1}
  .pill{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.6px;text-transform:uppercase;background:rgba(46,204,113,.14);color:var(--ok)}
  .pill.off{background:rgba(255,82,82,.14);color:var(--bad)} .pill.idle{background:rgba(154,164,178,.16);color:var(--mut)}
  .pill b{width:7px;height:7px;border-radius:50%;background:currentColor}
  .wrap{padding:20px;max-width:1720px;margin:0 auto}
  .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:18px}
  .tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
  .tile .k{font-size:11px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut)}
  .tile .v{font-size:26px;font-weight:300;margin-top:4px;font-variant-numeric:tabular-nums}
  .tile .n{font-size:12px;color:var(--mut);margin-top:2px}
  .tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:14px}
  .tabs button{background:none;border:0;color:var(--mut);padding:10px 16px;font:inherit;font-weight:500;cursor:pointer;border-bottom:2px solid transparent;margin-bottom:-1px}
  .tabs button.on{color:var(--acc);border-bottom-color:var(--acc)}
  .tabs .cnt{font-size:11px;background:var(--line);border-radius:999px;padding:1px 7px;margin-left:6px;color:var(--primary-text-color)}
  .bar{display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
  .bar input{background:var(--card);border:1px solid var(--line);border-radius:6px;color:inherit;padding:7px 10px;font:inherit;min-width:220px;outline:none}
  .bar input:focus{border-color:var(--acc)}
  .chip{border:1px solid var(--line);background:none;color:var(--mut);border-radius:999px;padding:5px 12px;font:inherit;font-size:12px;cursor:pointer}
  .chip.on{background:var(--acc);border-color:var(--acc);color:#fff}
  .panel{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
  table{width:100%;border-collapse:collapse}
  th{font-size:11px;text-transform:uppercase;letter-spacing:.7px;color:var(--mut);font-weight:500;text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);white-space:nowrap;cursor:pointer;user-select:none}
  td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:middle;white-space:nowrap}
  tr:last-child td{border-bottom:0}
  tbody tr{cursor:pointer} tbody tr:hover{background:rgba(31,143,255,.07)} tbody tr.sel{background:rgba(31,143,255,.13)}
  .dot{width:9px;height:9px;border-radius:50%;display:inline-block;background:var(--mut)} .dot.ok{background:var(--ok)} .dot.bad{background:var(--bad)}
  .nm{display:flex;align-items:center;gap:10px} .nm .ic{width:20px;height:20px;fill:var(--mut);flex:none}
  .nm small,.mono{font-family:"Roboto Mono",Consolas,monospace;font-size:11.5px;color:var(--mut)}
  .nm div{display:flex;flex-direction:column;line-height:1.25}
  .st{display:inline-block;padding:2px 9px;border-radius:5px;font-size:12px;font-weight:500;background:var(--line)}
  .st.on{background:rgba(245,166,35,.18);color:var(--warn)} .st.act{background:rgba(31,143,255,.16);color:var(--acc)}
  .reset-alert{display:inline-block;width:17px;height:17px;line-height:17px;text-align:center;border-radius:50%;background:var(--bad);color:#fff;font-weight:800;font-size:12px;cursor:help;vertical-align:middle}
  .reset-banner{border:1px solid var(--bad);background:rgba(255,82,82,.10);border-radius:8px;padding:10px 12px;margin-bottom:14px;font-size:13px;line-height:1.4;display:flex;flex-direction:column;gap:6px} .reset-banner strong{color:var(--bad)} .reset-banner .btn.danger{align-self:flex-start;margin-top:2px}
  .sig{display:inline-flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums}
  .link-status{display:inline-flex;align-items:center;gap:6px}
  .battery-status{display:inline-flex;flex:none;cursor:help}
  .battery-gauge{width:13px;height:20px}
  .battery-gauge.low{color:var(--bad)}.battery-gauge.medium{color:var(--warn)}.battery-gauge.high{color:var(--ok)}
  .bars{display:inline-flex;align-items:flex-end;gap:2px;height:16px}
  .bars i{width:4px;border-radius:1px;background:var(--line)}
  .bars.good i.on{background:var(--ok)} .bars.fair i.on{background:var(--warn)} .bars.poor i.on{background:var(--bad)}
  .sys{display:inline-block;font-size:11px;font-weight:600;letter-spacing:.3px;border-radius:5px;padding:2px 8px;border:1px solid currentColor}
  .sys.caseta{color:#1f8fff} .sys.wtag{color:#b67cff} .sys.other{color:var(--mut)}
  .sys.espnow{color:#12a594;line-height:1.15;padding:3px 8px;text-align:center} .sys.espnow b,.sys.espnow small{display:block} .sys.espnow b{font-weight:600} .sys.espnow small{font-size:9.5px;font-weight:500;letter-spacing:.2px;white-space:nowrap}
  .tag{display:inline-block;font-size:10px;font-weight:600;letter-spacing:.3px;border-radius:4px;padding:1px 6px;margin-left:6px;vertical-align:middle;border:1px solid currentColor;white-space:nowrap}
  .tag.likely-yolink{color:#f5a623} .tag.unverified{color:var(--mut)}
  .badge{display:inline-block;font-size:9.5px;font-weight:700;letter-spacing:.5px;text-transform:uppercase;border-radius:4px;padding:1px 6px;margin-left:6px;vertical-align:middle;background:rgba(255,82,82,.16);color:var(--bad)}
  .lw-cand{margin-top:12px} .lw-cand th{cursor:default} .lw-cand-act{white-space:nowrap} .lw-cand-act .chip{margin:2px 4px 2px 0;vertical-align:middle} .lw-cand-act a.chip{display:inline-block;text-decoration:none}
  .lw-cand-row{cursor:pointer} .lw-cand-row:hover{background:rgba(140,140,140,.10)} .lw-cand-row.sel{background:rgba(140,140,140,.16)} .lw-cand-row:focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
  .lw-cand-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px;padding:12px 14px 2px}
  .lw-cand-head h3{margin:0;font-size:14px;font-weight:600} .lw-cand-head .note{margin:0}
  .disclaimer{font-size:11px;font-style:italic}
  .cfg textarea{width:100%;background:var(--primary-background-color);border:1px solid var(--line);border-radius:6px;color:inherit;padding:6px 9px;font:inherit;outline:none;min-height:70px;resize:vertical}
  .cfg textarea:focus{border-color:var(--acc)} .cfg textarea.mono{font-family:"Roboto Mono",Consolas,monospace;font-size:12px}
  .sig{cursor:help}
  .go{background:none;border:1px solid var(--line);color:var(--acc);border-radius:6px;width:30px;height:28px;display:inline-grid;place-items:center;cursor:pointer;padding:0}
  .go .ic{width:16px;height:16px;fill:currentColor}
  .go:hover{background:var(--acc);border-color:var(--acc);color:#fff}
  .gwn{color:var(--mut);font-size:12px} .num{text-align:right;font-variant-numeric:tabular-nums}
  .empty{padding:36px;text-align:center;color:var(--mut)}
  .proto-radio .h{display:flex;align-items:center;gap:8px;margin-bottom:10px}.proto-radio .h svg{width:18px;height:18px;fill:var(--mut)}
  .proto-st{display:inline-block;padding:2px 9px;border-radius:5px;font-size:12px;font-weight:500;white-space:nowrap;background:var(--line);color:var(--mut)}
  .proto-st.ok{background:rgba(46,204,113,.14);color:var(--ok)}.proto-st.acc{background:rgba(31,143,255,.16);color:var(--acc)}
  .proto-st.warn{background:rgba(245,166,35,.18);color:var(--warn)}.proto-st.bad{background:rgba(255,82,82,.12);color:var(--bad)}
  #protocols tr[data-proto]{cursor:pointer}#protocols .chip b{font-weight:600;margin-left:2px}#proto-q{min-width:260px}
  #protocols td:first-child{white-space:normal;min-width:170px}
  .proto-detail td{background:rgba(127,127,127,.06);font-size:13px;white-space:normal}
  .proto-listen{margin-top:10px;display:grid;gap:6px}.proto-listen .row{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  .proto-lost{color:var(--warn);font-size:12px}
  .warnbox{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:8px 10px;margin:0 0 10px;border-radius:6px;background:rgba(245,166,35,.14);font-size:13px;white-space:normal}
  .proto-listen .warnbox{margin:0}
  .cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:14px}
  .gw{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
  .gw .h{display:flex;align-items:center;gap:10px;margin-bottom:12px} .gw .h .ic{width:22px;height:22px;fill:var(--acc)}
  .gw .h b{font-size:16px;font-weight:500}
  .kv{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:13px} .kv span:nth-child(odd){color:var(--mut)}
  .radio{margin-top:12px;padding-top:12px;border-top:1px solid var(--line);display:flex;gap:8px;flex-wrap:wrap}
  .wscan{margin-top:8px;overflow-x:auto} .wscan table{width:100%;border-collapse:collapse;font-size:12px} .wscan th{text-align:left;color:var(--mut);font-weight:500;font-size:11px;padding:4px 6px}
  .wscan td{padding:4px 6px;border-top:1px solid var(--line);white-space:nowrap} .wscan td small{display:block;color:var(--mut);font-weight:400;white-space:normal} .wscan-home td{font-weight:600}
  .rsec{margin-top:14px;padding:12px;border:1px solid var(--line);border-radius:8px}
  .rsec-h{display:flex;align-items:baseline;justify-content:space-between;gap:10px;margin-bottom:10px} .rsec-h b{font-size:14px;font-weight:600} .rsec-h span{font-size:12px;color:var(--mut)}
  .tag{font-size:11px;border:1px solid var(--line);border-radius:5px;padding:2px 8px;color:var(--mut)}
  .gw a,.drawer a{color:var(--acc);text-decoration:none;font-size:13px}
  .packet-summary{white-space:normal;min-width:135px}.packet-summary .packet-decode{margin-left:6px}
  .packet-toggle{display:grid;place-items:center;width:28px;height:28px;padding:0;background:none;color:var(--acc);border:1px solid var(--line);border-radius:6px;cursor:pointer}
  .packet-toggle svg{width:16px;height:16px}.packet-toggle[aria-expanded="true"] svg{transform:rotate(180deg)}
  .packet-decode{display:inline-block;padding:2px 6px;border-radius:4px;border:1px solid currentColor;font-size:11px;white-space:nowrap;color:var(--mut)}
  .packet-decode.pass{color:var(--ok)}.packet-decode.fail{color:var(--bad)}
  .packet-detail td{background:var(--card);white-space:normal}
  .packet-hex{margin:6px 0 10px;font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
  .packet-detail .chip[aria-disabled="true"]{opacity:.55;cursor:default}
  .heard{display:inline-flex;gap:6px;flex-wrap:wrap}
  .heard span{font-size:11px;border-radius:5px;padding:1px 7px;background:var(--line);font-variant-numeric:tabular-nums}
  .heardby{margin-top:7px;display:flex;flex-direction:column;gap:5px}
  .rps{display:flex;gap:5px;flex-wrap:wrap}
  .rp{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;font-size:10.5px;font-variant-numeric:tabular-nums;color:var(--mut);white-space:nowrap}
  .rp b{font-weight:600} .rp.good{color:var(--ok)} .rp.fair{color:var(--warn)} .rp.poor{color:var(--bad)} .rp.best{border-color:currentColor}
  .divm{display:inline-flex;align-items:center;gap:5px;font-size:10.5px;color:var(--mut)} .divm.warn{color:var(--warn)}
  .divbars{display:inline-flex;gap:2px;align-items:center} .divbars i{width:4px;height:10px;border-radius:1px;background:var(--line)}
  .divbars i.on{background:var(--ok)} .divm.warn .divbars i.on{background:var(--warn)}
  .scroll{overflow-x:auto}
  /* LoRaWAN traffic. Series colours: a validated categorical palette, one slot per spreading factor, in fixed order. */
  #lorawan{--lw0:#8a94a3;--lw1:#257de0;--lw2:#f47230;--lw3:#00b894;--lw4:#f2a600;--lw5:#ee7fac;--lw6:#008a17;--lw7:#6a4ce2}
  @media (prefers-color-scheme:dark){#lorawan{--lw1:#338ced;--lw2:#e76624;--lw3:#00a888;--lw4:#d28e05;--lw5:#e24d8b;--lw6:#0aac23;--lw7:#9887ef}}
  .lw-seg{display:inline-flex;gap:4px;margin-right:8px}
  .sigcol{display:inline-flex;flex-direction:column;gap:4px}
  /* Long lists of readings and group names must not push the signal columns off the side. */
  #db td.statecell{white-space:normal;min-width:170px;max-width:300px;line-height:1.9}
  #db .nm small{display:block;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .gwsig{min-width:170px;flex:none} .gwsig .rg{min-width:90px}
  .sigrow{display:flex;align-items:center;gap:6px} .sigrow .rg{flex:1}
  .chip-n{opacity:.7;font-variant-numeric:tabular-nums;margin-left:2px}
  .rg{position:relative;display:block;height:5px;min-width:64px;border-radius:3px;background:var(--line)}
  .rg i{position:absolute;top:-3px;width:4px;height:11px;margin-left:-2px;border-radius:2px;background:var(--primary-text-color);box-shadow:0 0 0 1.5px var(--card)}
  .lw-mark{stroke:var(--mut);stroke-width:1;stroke-dasharray:3 3}
  .snr{color:var(--mut);font-size:11px;margin-left:4px}
  .mg{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;font-size:10.5px;font-variant-numeric:tabular-nums;white-space:nowrap;color:var(--mut)}
  .mg::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
  .fw-card{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0;display:grid;gap:7px}
  .fw-card.failed{border-color:var(--bad)} .fw-card.done{border-color:var(--ok)}
  .fw-bar{height:10px;border-radius:999px;background:rgba(127,127,127,.22);overflow:hidden}
  .fw-bar i{display:block;height:100%;border-radius:999px;background:var(--acc);transition:width .6s linear}
  .fw-bar.restarting i,.fw-bar.done i{background:var(--ok)} .fw-bar.waiting i{width:0}
  .fw-nums{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--mut);align-items:baseline} .fw-nums b{font-size:15px;color:var(--primary-text-color,inherit)}
  .fw-card .chip{justify-self:start} .fw-line{font-size:13px} .fw-err{color:var(--bad)} #fw-pick{display:grid;gap:10px;margin-top:8px;justify-items:start} .fw-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center} .fw-row label{font-size:13px} .fw-row .btn{margin:0} #fw-pick[hidden]{display:none}
  .mg.good{color:var(--ok)} .mg.fair{color:var(--warn)} .mg.poor{color:var(--bad)}
  .mgline{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:2px 0 8px;border-bottom:1px solid var(--line)}
  .lw-card{padding:14px 16px;margin-bottom:14px;overflow:visible}
  .lw-h{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:6px} .lw-h b{font-weight:500;font-size:15px}
  .lw-legend{display:inline-flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--mut);margin-left:auto}
  .lw-legend i,.lw-dot{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:baseline}
  .lw-ct{display:flex;align-items:baseline;gap:10px;margin-top:10px;font-size:12px;text-transform:uppercase;letter-spacing:.7px;color:var(--mut)}
  .lw-ct .note{text-transform:none;letter-spacing:0}
  .lw-svg{display:block;width:100%;height:auto;max-height:190px}
  .lw-grid{stroke:var(--line);stroke-width:1;stroke-dasharray:2 3} .lw-grid.base{stroke-dasharray:none}
  .lw-ax{font-size:10px;fill:var(--mut);font-variant-numeric:tabular-nums}
  .lw-hit{fill:transparent} .lw-hit:hover{fill:var(--primary-text-color);fill-opacity:.07}
  .lw-two{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px}
  .lw-bars{display:grid;gap:5px}
  .lw-bar{display:grid;grid-template-columns:minmax(120px,38%) 1fr 64px;gap:10px;align-items:center;font-size:13px;padding:2px 0}
  .lw-bn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .lw-bn small{color:var(--mut);font-size:11px}
  .lw-bt{height:10px;border-radius:0 4px 4px 0;background:transparent;border-left:1px solid var(--line)} .lw-bt i{display:block;height:100%;background:var(--lw1);border-radius:0 4px 4px 0}
  .lw-bv{text-align:right;font-variant-numeric:tabular-nums;color:var(--mut);font-size:12px}
  .lw-empty{color:var(--mut);padding:18px 0;text-align:center;font-size:13px}
  #lorawan select,#lorawan #lw-q{background:var(--card);color:inherit;border:1px solid var(--line);border-radius:8px;padding:6px 10px;font:inherit;font-size:13px}
  #lorawan #lw-q{min-width:220px}
  .lw-log td,.lw-log th{padding:7px 10px} .lw-log th{cursor:default}
  .lw-log tr[data-lw-id]{cursor:pointer} .lw-log tr[data-lw-id]:hover,.lw-log tr.open{background:rgba(127,127,127,.08)}
  .lw-log tr[data-lw-id]:focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
  .lw-log .num{text-align:right;font-variant-numeric:tabular-nums} .lw-car{color:var(--mut);width:18px;padding-right:0!important}
  .lw-dir{display:inline-grid;place-items:center;width:18px;height:18px;border-radius:50%;font-size:12px;font-weight:700;margin-right:4px;background:rgba(127,127,127,.16)}
  .lw-dir.down{background:var(--acc);color:#fff}
  .lw-rg{display:block;width:84px;margin-top:3px} .lw-rg .rg{height:3px;min-width:0} .lw-rg .rg i{top:-2px;width:3px;height:7px;margin-left:-1.5px}
  .lw-mut{color:var(--mut)} .lw-more{color:var(--mut);font-size:11px;border:1px solid var(--line);border-radius:999px;padding:0 6px;margin-left:4px}
  .lw-x td{white-space:normal;background:rgba(127,127,127,.05);padding:14px 10px 16px}
  .lw-detail{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:18px 28px}
  .lw-detail h5{margin:0 0 8px;font-size:11px;text-transform:uppercase;letter-spacing:.7px;color:var(--mut);font-weight:500;display:flex;align-items:center;gap:10px}
  .lw-detail .chip{padding:2px 10px;text-transform:none;letter-spacing:0}
  .lw-raw{grid-column:1/-1} .lw-hex{word-break:break-all;white-space:normal;color:var(--primary-text-color)}
  .lw-detail>*{min-width:0} .lw-gw{margin-top:10px;width:100%;max-width:520px} .lw-gw td,.lw-gw th{padding:4px 10px 4px 0;border-bottom:1px solid var(--line);white-space:nowrap}
  .lw-gw td:first-child,.lw-gw th:first-child{white-space:normal;overflow-wrap:anywhere} .lw-gw td:last-child,.lw-gw th:last-child{padding-right:0}
  .lw-best{color:var(--ok);font-size:10px;font-weight:600;letter-spacing:.5px;text-transform:uppercase;margin-left:6px}
  .lw-flags{display:inline-flex;gap:6px;flex-wrap:wrap} .lw-flag{font-size:11px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;color:var(--mut);opacity:.55}
  .lw-flag.on{opacity:1;color:var(--primary-text-color);border-color:var(--primary-text-color)} .lw-flag.on::before{content:"✓ "}
  .tip{position:fixed;z-index:50;pointer-events:none;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;box-shadow:0 8px 28px rgba(0,0,0,.45);min-width:250px;display:none}
  .tip h4{margin:0 0 8px;font-size:12px;text-transform:uppercase;letter-spacing:.7px;color:var(--mut);font-weight:500}
  .tip .r{display:grid;grid-template-columns:1fr auto auto;gap:10px;align-items:center;padding:3px 0;font-size:13px}
  .tip .r em{font-style:normal;color:var(--mut);font-size:11px}
  .tip .best{color:var(--ok);font-size:10px;font-weight:600;margin-left:6px;letter-spacing:.5px}
  .drawer{position:fixed;top:56px;right:0;bottom:0;width:380px;max-width:100vw;background:var(--card);border-left:1px solid var(--line);z-index:20;padding:18px;overflow:auto;transform:translateX(100%);transition:transform .18s ease}
  .drawer.open{transform:none;box-shadow:-12px 0 32px rgba(0,0,0,.35)}
  .drawer h2{margin:0;font-size:18px;font-weight:500} .drawer h3{font-size:11px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut);margin:20px 0 8px;font-weight:500}
  .drawer-title:not([hidden]){display:flex;align-items:center;gap:6px;padding-right:30px}
  .drawer-title h2{overflow-wrap:anywhere}
  .edit-name{border:0;border-radius:5px;padding:4px;display:grid;place-items:center;background:transparent;color:var(--mut);cursor:pointer;flex:none}
  .edit-name .ic{width:16px;height:16px;fill:currentColor}
  .edit-name:hover,.edit-name:focus-visible{color:var(--acc);background:var(--primary-background-color)}
  .device-name-form{padding-right:30px}.device-form-actions{display:flex;align-items:center;gap:8px;margin-top:8px}
  .drawer [data-save-change][hidden]{display:none}
  form[data-mode="off"] [data-tx],form[data-mode="auto"] [data-tx="fixed"],form[data-mode="fixed"] [data-tx="auto"]{display:none}
  .device-form-actions .btn{margin:0}.drawer button:disabled{opacity:.5;cursor:default}
  .drawer .x{position:absolute;top:12px;right:12px;background:none;border:0;color:var(--mut);font-size:22px;cursor:pointer}
  .drawer label{display:block;font-size:12px;color:var(--mut);margin:8px 0 3px}
  .drawer input,.drawer select{width:100%;background:var(--primary-background-color);border:1px solid var(--line);border-radius:6px;color:inherit;padding:7px 10px;font:inherit}
  .interval-controls{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
  .room-now{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 10px;margin:4px 0 8px}.room-now b{font-size:22px;font-weight:600}
  .loc table{width:100%;border-collapse:collapse;font-size:13px}.loc td{padding:6px 6px 6px 0;border-top:1px solid var(--line);vertical-align:middle}
  .loc td.sig{width:28%;min-width:80px}.loc td.num{white-space:nowrap;color:var(--mut)}.loc .chip{padding:3px 10px;white-space:nowrap}
  .loc-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}.loc-head h3{margin:0}
  .pset{display:grid;grid-template-columns:minmax(120px,38%) minmax(0,1fr);gap:4px 12px;align-items:center;padding:8px 0;border-top:1px solid var(--line)}
  .pset[hidden]{display:none}.pset>label{font-size:13px}.pset .ctl{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.pset .ctl select,.pset .ctl input{flex:1;min-width:90px}
  .pset .ctl input[type=number]{flex:0 0 96px}.pset .note{grid-column:2;margin-top:0}
  .pst{font-size:12px;padding:2px 8px;border-radius:5px;background:var(--line);white-space:nowrap}.pst.ok{color:var(--ok)}.pst.wait{color:var(--warn)}.pst.bad{color:var(--bad)}
  .interval-controls input[type=number]{width:7rem}.interval-controls .btn{margin:0}
  .interval-controls label input,.interval-controls label select{display:block;margin-top:3px}
  .interval-controls input[type=text],.interval-controls select{width:12rem;max-width:100%}
  .interval-status{display:flex;align-items:center;gap:6px;margin-top:6px;font-size:12px;color:var(--mut)}
  .interval-status svg{width:16px;height:16px;flex:none;color:var(--acc)}.interval-status.confirmed svg{color:var(--ok)}
  .btn.danger{background:transparent;color:var(--bad);border:1px solid var(--bad)}
  .btn{margin-top:12px;background:var(--acc);color:#fff;border:0;border-radius:6px;padding:8px 16px;font:inherit;font-weight:500;cursor:pointer}
  .grow{display:grid;grid-template-columns:1fr auto auto;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--line);font-size:13px}
  .incompatible-icon{display:block;width:19px;height:19px;color:var(--bad)}
  .radio-compat{position:relative;grid-column:span 2;padding:4px;border-radius:5px;cursor:help}
  .radio-compat-reason{display:none;position:absolute;z-index:2;right:0;top:calc(100% + 3px);width:220px;max-width:calc(100vw - 60px);padding:8px;border:1px solid var(--line);border-radius:6px;background:var(--card);box-shadow:0 4px 12px rgba(0,0,0,.2);text-align:left;font-weight:400}
  .radio-compat:hover .radio-compat-reason,.radio-compat:focus .radio-compat-reason{display:block}
  .note{color:var(--mut);font-size:12px;margin-top:6px}
  .lwf{margin-top:14px}.lwf>summary{cursor:pointer;font-weight:600;font-size:14px}.lwf h4{margin:14px 0 6px;font-size:13px}
  .lwf table{width:100%;border-collapse:collapse;font-size:12px}.lwf td,.lwf th{padding:4px 6px;text-align:left;border-bottom:1px solid var(--line,rgba(127,127,127,.25));vertical-align:top}
  .lwf th{color:var(--mut);font-weight:500}.lwf .dir-up{color:var(--ok,#2e7d32)}.lwf .dir-down{color:var(--acc,#1565c0)}.lwf .bad{color:var(--err,#c62828)}
  .lwf input[type=checkbox]{width:auto;display:inline-block;margin:0 6px 0 0;flex:none}.lwf label{display:inline-flex;align-items:center;margin:0;width:auto}
  .lwf .scroll{max-height:320px;overflow:auto}.lwf .row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.lwf .row input[type=number]{width:80px}.lwf .row input[type=text]{flex:1;min-width:140px}
  .cfg{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
  .cfg h5{margin:0 0 8px;font-size:11px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut);font-weight:500}
  .cfg .f{display:grid;grid-template-columns:110px 1fr;gap:8px 10px;align-items:center;font-size:13px}
  .cfg .f>span{color:var(--mut)}
  .cfg select,.cfg input{width:100%;background:var(--primary-background-color);border:1px solid var(--line);border-radius:6px;color:inherit;padding:6px 9px;font:inherit;outline:none}
  .cfg select:focus,.cfg input:focus{border-color:var(--acc)}
  .cfg input.mono{font-family:"Roboto Mono",Consolas,monospace}
  .cfg .chk{display:flex;gap:8px;align-items:center;cursor:pointer}
  .cfg .chk input{width:auto;padding:0;margin:0}
  .cfg .row{display:flex;align-items:center;gap:10px;margin-top:12px}
  .cfg .btn{margin-top:0} .cfg .btn[disabled]{opacity:.45;cursor:default}
  .cfg .msg{font-size:12px;color:var(--mut)} .cfg .msg.err{color:var(--bad)} .cfg .msg.ok{color:var(--ok)}
  .wt-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px}
  .wt-head h5{margin:0}.wt-head select{width:auto;max-width:65%}
  .wt-role{font-weight:600}.wt-role ~ .note{margin-bottom:5px}
  .wt-slots{max-height:300px;overflow:auto;border:1px solid var(--line);border-radius:6px;margin:8px 0}
  .wt-slots table{font-size:12px}.wt-slots th,.wt-slots td{padding:6px 8px}.wt-slots th{position:sticky;top:0;background:var(--card);cursor:default}
  .wt-slots td:first-child,.wt-slots td:last-child{white-space:nowrap}.wt-slots small{display:block;color:var(--mut)}
  .wt-slots .note{margin:0;padding:9px}.wt-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}
  .wt-actions .chip,.wt-head .chip,.wt-slots .chip{margin:0;white-space:normal}.wt-actions .chip[disabled]{opacity:.45;cursor:default}
  .scan-range{display:flex;gap:8px;flex-wrap:wrap;align-items:end}.scan-range label{flex:1;min-width:86px;color:var(--mut);font-size:12px}
  .scan-range input{display:block;margin-top:4px}.scan-label{font-weight:600;margin-top:10px}
  .scan-busy{display:inline-flex;align-items:center;gap:6px;font-variant-numeric:tabular-nums}
  .scan-busy i{width:28px;height:5px;border-radius:3px;background:linear-gradient(90deg,var(--warn) var(--busy),var(--line) var(--busy))}
  #airtime{display:flex;flex-direction:column}
  .air-head{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:4px 0 12px}
  .air-gws{display:flex;gap:6px;flex-wrap:wrap}
  #airtime{--wave-reference:#9462d5}
  .spec-wrap{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 10px 4px;margin-top:6px}
  .spec-svg{width:100%;height:auto;display:block}
  .spec-svg{cursor:crosshair;touch-action:pan-y}.spec-cursor{pointer-events:none}
  .spec-sweep{color:var(--warn);pointer-events:none}
  .air-legend{display:flex;gap:14px;flex-wrap:wrap;margin:10px 2px 0;font-size:12px;color:var(--mut)}
  .air-legend .sw{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
  .air-detail{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:10px;margin-top:14px}
  .air-val{font-size:17px;font-weight:600;margin-top:2px}
  .air-watch{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:12px}.air-watch .btn{margin:0}.air-watch .note{margin:0}
  .btn[disabled]{opacity:.45;cursor:default}
  .air-warn{color:var(--warn);font-size:12px;margin-top:6px}
  .air-watch{position:relative}
  .air-confirm{position:absolute;left:0;bottom:calc(100% + 10px);z-index:6;width:min(560px,calc(100vw - 48px));box-sizing:border-box;border:1px solid var(--warn);border-radius:10px;padding:12px 14px;
    background:var(--card);box-shadow:0 10px 30px rgba(0,0,0,.45);font-size:13px;color:var(--primary-text-color,inherit)}
  .air-confirm::after{content:"";position:absolute;left:28px;top:100%;border:8px solid transparent;border-top-color:var(--warn)}
  .air-link{background:none;border:0;padding:0;margin-left:6px;color:var(--acc);font:inherit;cursor:pointer;text-decoration:underline}
  .air-confirm strong{display:block;margin-bottom:4px}.air-confirm .row{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
  .air-confirm .btn{margin:0}.air-confirm .btn.ghost{background:none;border:1px solid var(--line);color:inherit}
  .air-listen{margin:8px 2px 0;font-size:12px;color:var(--mut)}.air-listen b{color:var(--acc);font-weight:600}
  .live-head{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:4px 0 6px}.live-head .btn{margin:0}
  .live-drop{margin-top:14px;padding-top:12px;border-top:2px solid var(--acc)}
  .live-title small{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px;color:var(--acc);margin-right:8px}
  .live-title{font-size:18px;font-weight:600;font-variant-numeric:tabular-nums}.live-title span{font-size:12px;font-weight:400;color:var(--mut);margin-left:6px}
  .live-pill{display:inline-flex;align-items:center;gap:6px;border-radius:999px;padding:4px 10px;font-size:12px;border:1px solid var(--line);color:var(--mut)}
  .live-pill.on{color:var(--bad);border-color:currentColor}.live-pill.on::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
  .live-wrap canvas{display:block;width:100%;height:230px}.live-wrap .note{margin:6px 2px 6px}
  .live-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:12px}
  .live-tiles .v small{font-size:13px;color:var(--mut);margin-left:4px}
  .live-meter{height:6px;border-radius:3px;background:var(--line);margin-top:10px;overflow:hidden}.live-meter i{display:block;height:100%;width:0;background:var(--ok);border-radius:3px}
  .live-meter i.warn{background:var(--warn)}.live-meter i.bad{background:var(--bad)}
  .live-bursts{margin-top:12px}.live-list{max-height:320px;overflow:auto;margin-top:8px}
  .live-list .b{display:grid;grid-template-columns:64px 66px 62px 58px 1fr;gap:8px;padding:6px 0;border-bottom:1px solid var(--line);font-size:12.5px;font-variant-numeric:tabular-nums;align-items:baseline}
  .live-list .b span:nth-child(-n+4){font-family:ui-monospace,Menlo,Consolas,monospace;white-space:nowrap}
  .live-list .b.head{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.6px}.live-list .b.head span{font-family:inherit}
  .live-list .mine .src{color:var(--acc)}.live-list .other .src{color:var(--bad)}.live-list .failed .src{color:var(--warn)}.air-capture{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0 2px}.air-capture .k{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--mut)}.live-list .src small{color:var(--mut);margin-left:6px}
  .live-list .dim{color:var(--mut)}
  .top .btn{margin:0;white-space:nowrap}
  dialog{width:min(530px,calc(100vw - 28px));max-height:calc(100vh - 28px);border:1px solid var(--line);border-radius:12px;padding:20px;background:var(--card);color:inherit;font:inherit}
  .cov{overflow-x:auto}.cov h3{margin:0;padding:14px 16px 4px;font-size:15px}.cov .note{margin:0;padding:0 16px 10px}.cov .gw-top{padding:0 16px 10px;gap:6px}
  .cov th{cursor:default}.cov td small{display:block;color:var(--mut);font-size:11px}.cov td.best b{color:var(--ok)}.cov td.best{box-shadow:inset 0 0 0 1.5px var(--ok);border-radius:8px}.cov td.old{opacity:.55}.cov td.none{color:var(--mut)}
  .cov .rg{max-width:150px;margin:7px 0 5px}.cov small.low{color:var(--warn)}.cov small.poor{color:var(--bad)}.cov .mut{color:var(--mut);font-size:12px}.cov tfoot td{border-bottom:0;color:var(--mut);font-size:12px}
  .gw-wide{grid-column:1/-1}.gw-top{display:flex;flex-wrap:wrap;align-items:center;gap:12px}.gw-top .btn{margin:0}.gw-top .note{margin:0}
  .gw.pend{border-color:var(--warn)}.gw.pend .btn{margin:0}.tabs .cnt.pend{background:var(--warn);color:#1b1b1b;font-weight:600;white-space:nowrap}
  .gw-ignored{color:var(--mut);font-size:13px}.gw-ignored summary{cursor:pointer}
  .gww-kv{margin:8px 0}.gww-kv .chip{padding:1px 9px;margin-left:6px}.gww-wait{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:14px 0}.gww-wait .note{margin:0}
  .gww-row{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin:8px 0}.gww-row .h{display:flex;align-items:center;gap:8px}.gww-row .sp{flex:1}
  #gw-wizard .cfg{border-top:0;padding-top:0}#gw-wizard .cfg label{display:block;margin:10px 0 4px;font-size:12px;color:var(--mut)}#gw-wizard input[readonly]{opacity:.7}
  dialog::backdrop{background:rgba(0,0,0,.62)}.pair-head{display:flex;align-items:center;justify-content:space-between;gap:12px}
  .pair-head h2{margin:0;font-size:19px}.pair-close{background:none;border:0;color:inherit;font-size:22px;cursor:pointer}
  .profile-list{display:grid;margin-top:14px}.profile-row{display:flex;gap:12px;align-items:center;padding:10px 0;border-bottom:1px solid var(--line)}
  .profile-row div{flex:1;min-width:0;overflow-wrap:anywhere}.profile-row small{display:block;color:var(--mut);margin-top:4px}
  .deployment-notes{margin:8px 0;overflow-wrap:anywhere;font-size:13px}.deployment-notes span{display:block;white-space:pre-wrap}
  .profile-form label{display:block;margin-top:10px;color:var(--mut)}
  .profile-form :is(input,select,textarea),#lw-settings textarea{width:100%;background:var(--primary-background-color);color:inherit;border:1px solid var(--line);border-radius:6px;padding:8px;font:inherit;box-sizing:border-box}
  .profile-form textarea,#lw-settings textarea{resize:vertical}.profile-code,.profile-output{font-family:var(--mono,monospace)!important}
  .profile-output{font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:230px;overflow:auto;margin:8px 0}
  .profile-test{margin-top:14px}.profile-references{display:flex;flex-wrap:wrap;gap:10px}
  .profile-test [hidden]{display:none}
  .profile-references label{flex:1;min-width:110px}.profile-form fieldset{border:0;margin:0;padding:0;min-width:0}
  .profile-tools{display:flex;align-items:center;gap:8px;margin-top:12px}.profile-tools input{flex:1;min-width:0}.profile-row a{color:var(--acc)}
  .profile-short{display:none}.profile-delete{color:var(--bad)}
  .pair-options{display:grid;gap:9px;margin:12px 0}.pair-options button{display:grid;gap:3px;text-align:left;font:inherit;color:inherit;background:var(--primary-background-color);border:1px solid var(--line);border-radius:7px;padding:11px;cursor:pointer}
  .pair-options button:hover,.pair-options button:focus-visible{border-color:var(--acc)}.pair-options small{color:var(--mut)}
  .pair-list{margin:8px 0;padding-left:21px}.pair-list li{margin:6px 0}
  .device-actions select{max-width:100%;margin:4px 0;background:var(--primary-background-color);color:inherit;border:1px solid var(--line);padding:5px;border-radius:5px}
  @media(max-width:700px){.wrap{padding:12px}.hide-s{display:none}}
  @media(max-width:540px){.top{padding:0 8px;gap:6px}.top .logo,.top .sub,.profile-long{display:none}.profile-short{display:inline}.top .btn{padding:6px 8px}}
  `;

  class RadioHAPanel extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._devices = new Map(); this._gateways = new Map(); this._packets = [];
      this._packetDetails = new Map();
      this._tab = "devices"; this._filter = "all"; this._q = ""; this._sort = { k: "name", d: 1 };
      this._lw = { span: 3600, metric: "packets", data: null, error: null, loading: false, loadedAt: 0, paused: false, open: new Set(), type: "all", q: "" };
      this._sel = null; this._paused = false; this._skew = 0; this._started = false;
      this._gwEdit = {}; this._gwMsg = {}; this._gwBusy = {}; this._gwForce = true;
      this._pendingGw = []; this._ignoredGw = []; this._gwWiz = null;
      this._wtEdit = new Map(); this._wtView = new Map(); this._wtAll = new Set(); this._wtMsg = new Map();
      this._scanOpen = new Set(); this._scanEdit = new Map(); this._scanData = new Map(); this._scanMsg = new Map();
      this._scanLoading = new Set(); this._scanSeen = new Map(); this._scanLive = new Map();
      this._airGw = null; this._airMetric = "busy"; this._airPin = new Map();
      this._airLive = new Map(); this._airAnim = null; this._airConfirm = null;
      this._airClient = Math.random().toString(36).slice(2) + Date.now().toString(36);
      this._pair = null; this._deviceGateway = new Map(); this._deviceCheck = new Map(); this._unpair = null;
      this._joins = [];
      this._candidates = [];
      this._selCand = null; this._candDrawerKey = null;
      this._candFrames = null; this._candFramesOpen = false; this._candFramesSeen = null;
      this._hideUnadopted = this._hideUnadoptedPref();
      this._powerOptions = {};
      this._profileCatalog = null;
      this._profileEditor = null;
      this._proto = { data: null, loading: false, error: null, q: "", state: "now", open: null, stamp: "" };
      this._clearAppKey = this._clearAppKey.bind(this);
    }
    set hass(h) {
      const previous = this._hass;
      this._hass = h;
      if (!this._started && h) { this._started = true; this._start(); }
      const menu = this.shadowRoot.querySelector("ha-menu-button");
      if (menu) menu.hass = h;
      if ((this._tab === "gateways" || this._sel) && [...this._gateways.values()].some((g) => ["protocol", "frequency", "sync", "makerfabs_ready"].some((field) => {
        const id = g.config?.entities?.[field];
        return id && previous?.states?.[id]?.state !== h?.states?.[id]?.state;
      }))) {
        this._gwForce = true;
        if (!this._raf) this._raf = requestAnimationFrame(() => { this._raf = 0; this._render(); });
      }
    }
    set narrow(n) { this._narrow = n; const m = this.shadowRoot.querySelector("ha-menu-button"); if (m) { m.narrow = n; m.style.display = n ? "" : "none"; } }
    set panel(p) { this._panel = p; }
    set route(r) { this._route = r; }
    connectedCallback() {
      this._build();
      window.addEventListener("pagehide", this._clearAppKey);
      this._timer = setInterval(() => this._render(), 5000);
    }
    disconnectedCallback() {
      window.removeEventListener("pagehide", this._clearAppKey);
      this._clearAppKey();
      clearInterval(this._timer);
      this._airLeave();
      if (this._unsub) {
        this._unsub.then((u) => u && u()).catch(() => {});
        this._unsub = null;
      }
      this._started = false;
    }
    now() { return Date.now() / 1000 + this._skew; }

    async _start() {
      try {
        const snap = await this._hass.callWS({ type: "radioha/snapshot" });
        this._skew = snap.now - Date.now() / 1000;
        snap.devices.forEach((d) => this._devices.set(d.key, d));
        snap.gateways.forEach((g) => this._gateways.set(g.key, g));
        this._packets = snap.packets.slice().reverse();
        this._joins = snap.lorawan_joins || [];
        this._candidates = snap.lorawan_candidates || [];
        this._setPending(snap.pending_gateways);
        this._pluginProblems = snap.plugin_problems || [];
        this._powerOptions = snap.power_options || {};
        this._error = null;
        this._unsub = this._hass.connection.subscribeMessage((m) => this._update(m), { type: "radioha/subscribe" });
      } catch (e) { this._error = (e && e.message) || String(e); }
      this._render();
    }
    _update(m) {
      if (m.watch) {
        const mine = this._airLiveState(m.watch.key);
        // A panel that stopped or left keeps its own "Stopped" view while other people go on watching.
        if (!(mine.detached && mine.id === m.watch.id)) this._airWatchMerge(m.watch.key, m.watch, false);
        if (this._airGw === m.watch.key) this._renderAirtime(this.now());
        return;
      }
      if (m.spectrum) {
        const { key, scan } = m.spectrum, gateway = this._gateways.get(key);
        this._scanLive.set(key, m.spectrum);
        if (gateway) this._gateways.set(key, { ...gateway, spectrum_scan: scan });
        if (this._airGw === key) this._renderAirtime(this.now());
        return;
      }
      if (m.lorawan_joins) this._joins = m.lorawan_joins;
      if (m.lorawan_candidates) this._candidates = m.lorawan_candidates;
      if (m.pending_gateways) { this._setPending(m.pending_gateways); this._gwForce = true; }
      (m.removed_gateways || []).forEach((key) => { this._gateways.delete(key); this._gwForce = true; });
      if (this._gwWiz && (m.pending_gateways || m.gateways?.length)) this._renderGwWiz();
      (m.devices || []).forEach((d) => this._devices.set(d.key, d));
      (m.gateways || []).forEach((g) => {
        this._gateways.set(g.key, g);
        const scan = g.spectrum_scan;
        if (this._scanOpen.has(g.key) && scan && scan.status !== "running" && this._scanSeen.get(g.key) !== scan.id) {
          this._loadSpectrum(g.key);
        }
      });
      if (!this._paused) {
        (m.packets || []).forEach((p) => {
          const i = this._packets.findIndex((x) => x.seq === p.seq);
          if (i >= 0) this._packets[i] = p; else this._packets.unshift(p);
        });
        if (this._packets.length > 300) this._packets.length = 300;
        if (m.packets?.length && this._packetDetails.size) {
          const kept = new Set(this._packets.map((p) => p.seq));
          for (const seq of this._packetDetails.keys()) if (!kept.has(seq)) this._packetDetails.delete(seq);
        }
      }
      if (!this._raf) this._raf = requestAnimationFrame(() => { this._raf = 0; this._render(); });
    }

    _build() {
      const r = this.shadowRoot;
      this._packetMarkup = "";
      r.innerHTML = `<style>${CSS}</style>
        <div class="top"><ha-menu-button style="display:none"></ha-menu-button><div class="logo">${icon("tower")}</div>
          <div><h1>RadioHA</h1><div class="sub">Radio gateways and the devices they hear</div></div><div class="sp"></div>
          <button class="chip" id="open-profile-library" aria-label="LoRaWAN profile library"><span class="profile-long">LoRaWAN profiles</span><span class="profile-short">Profiles</span></button>
          <button class="btn" id="add-device">Add device</button><span id="live" class="hide-s"></span></div>
        <div class="wrap"><div class="tiles" id="tiles"></div>
          <div class="tabs" id="tabs"></div>
          <div id="devices"><div class="bar"><input id="q" placeholder="Search name, area, type or radio ID">
            <span id="chips"></span><span class="sp"></span><button class="chip" id="toggle-unadopted" type="button" aria-pressed="false">Show unadopted</button></div><div class="panel scroll"><table><thead id="dh"></thead><tbody id="db"></tbody></table></div>
            <div id="lw-candidates"></div>
            <div class="note">Hover a signal indicator to see signal strength at each gateway. Click a row for details.</div></div>
          <div id="gateways" class="cards"></div>
          <div id="packets"><div class="bar"><button class="chip" id="pause"></button><span class="note" style="margin:0">Newest first. Identical packets heard by several gateways are merged.</span></div>
            <div class="panel scroll"><table><thead><tr><th>Time</th><th>Packet</th><th>Device</th><th>Heard by</th><th>Details</th></tr></thead><tbody id="pb"></tbody></table></div></div>
          <div id="airtime"></div>
          <div id="lorawan"></div>
          <div id="protocols"></div>
        </div><div class="tip" id="tip"></div><div class="drawer" id="drawer"></div><dialog id="pair" aria-labelledby="pair-title"></dialog><dialog id="gw-wizard" aria-labelledby="gww-title"></dialog>
        <dialog id="profile-library" aria-labelledby="profile-title"></dialog>`;
      const $ = (id) => r.getElementById(id);
      $("q").addEventListener("input", (e) => { this._q = e.target.value.toLowerCase(); this._render(); });
      $("toggle-unadopted").addEventListener("click", () => { this._hideUnadopted = this._hideUnadoptedPref(!this._hideUnadopted); this._render(); });
      $("add-device").addEventListener("click", () => { this._pair = { step: "tech" }; this._renderPair(); });
      $("open-profile-library").addEventListener("click", () => this._openProfileLibrary());
      $("profile-library").addEventListener("close", () => { this._profileEditor = null; });
      $("profile-library").addEventListener("click", (e) => {
        const button = e.target.closest("button[data-profile-action]");
        if (button) this._profileAction(button);
      });
      $("profile-library").addEventListener("submit", (e) => {
        e.preventDefault();
        this._saveProfile(e.target);
      });
      $("profile-library").addEventListener("input", (e) => {
        if (e.target.id !== "profile-search") return;
        this._profileEditor.query = e.target.value;
        $("profile-library").querySelector(".profile-list").innerHTML = this._profileRows(this._profileEditor.query);
      });
      $("profile-library").addEventListener("change", (e) => {
        if (e.target.dataset.profileUpload) this._readProfileFile(e.target);
        if (e.target.id === "payload-direction") this._updatePayloadTest(e.target.form);
      });
      $("pair").addEventListener("click", (e) => { const b = e.target.closest("button[data-pair]"); if (b) this._pairClick(b); });
      $("gw-wizard").addEventListener("click", (e) => { const b = e.target.closest("button[data-gww]"); if (b) this._gwWizClick(b); });
      $("gw-wizard").addEventListener("submit", (e) => { e.preventDefault(); if (e.target.matches("[data-gww-form]")) this._gwWizSave(e.target); });
      $("gw-wizard").addEventListener("change", (e) => { if (e.target.dataset.gwwModel !== undefined && this._gwWiz) { this._gwWiz.model = e.target.value; this._renderGwWiz(); } });
      $("gw-wizard").addEventListener("close", () => { clearInterval(this._gwWizTimer); this._gwWiz = null; });
      $("pair").addEventListener("submit", (e) => {
        if (e.target.matches("[data-join-register]")) { e.preventDefault(); this._registerJoin(e.target); return; }
        if (e.target.matches("[data-abp-adopt]")) { e.preventDefault(); this._adoptByKey(e.target); return; }
        if (e.target.matches("[data-abp-register]")) { e.preventDefault(); this._registerAbp(e.target); return; }
        if (!e.target.matches("[data-join-approval]")) return;
        e.preventDefault();
        this._approveJoin(e.target);
      });
      $("pair").addEventListener("input", (e) => {
        if (e.target.id === "abp-dev-eui") {
          const hint = this.shadowRoot.getElementById("abp-yolink-hint");
          if (hint) hint.hidden = !e.target.value.replace(/[\s:-]/g, "").toUpperCase().startsWith(YOLINK_OUI);
        }
        if (e.target.id === "join-profile-search") this._fillJoinProfiles(e.target.form);
        if (e.target.id === "lorawan-app-key" && e.target.hasAttribute("aria-invalid")) {
          e.target.removeAttribute("aria-invalid");
          e.target.form.querySelector("[data-join-error]").hidden = true;
        }
      });
      $("pair").addEventListener("change", (e) => {
        if (e.target.id === "join-device-profile") this._showJoinDeploymentNotes(e.target.form);
      });
      $("pair").addEventListener("close", () => { this._clearAppKey(); this._pair = null; });
      $("tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { this._tab = b.dataset.t; this._render(); } });
      $("protocols").addEventListener("click", (e) => this._protoClick(e));
      $("protocols").addEventListener("input", (e) => {
        if (e.target.id !== "proto-q") return;
        this._proto.q = e.target.value;
        this._protoRows();
      });
      $("chips").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { this._filter = b.dataset.f; this._render(); } });
      $("dh").addEventListener("click", (e) => { const th = e.target.closest("th"); if (th && th.dataset.k) { this._sort = { k: th.dataset.k, d: this._sort.k === th.dataset.k ? -this._sort.d : 1 }; this._render(); } });
      $("pause").addEventListener("click", () => { this._paused = !this._paused; this._render(); });
      $("pb").addEventListener("click", (e) => {
        const button = e.target.closest("button[data-packet-action]");
        if (button) this._packetAction(button);
      });
      const db = $("db");
      db.addEventListener("click", (e) => { const go = e.target.closest(".go"); if (go) { this._go(go); return; } const tr = e.target.closest("tr"); if (tr && tr.dataset.k) { this._sel = this._sel === tr.dataset.k ? null : tr.dataset.k; this._selCand = null; this._drawerKey = null; this._render(); } });
      db.addEventListener("mousemove", (e) => { const sig = e.target.closest(".sig"), tr = sig && sig.closest("tr"); if (tr && tr.dataset.k) this._showTip(tr.dataset.k, e); else this._hideTip(); });
      db.addEventListener("mouseleave", () => this._hideTip());
      $("lw-candidates").addEventListener("click", (e) => {
        const b = e.target.closest("button[data-adopt-cand]");
        if (b) { this._pair = { step: "instructions", tech: "lorawan_sc", gateway: null, addr: b.dataset.addr || null }; this._renderPair(); return; }
        if (e.target.closest("a")) return;                       // the "Get keys" link
        const row = e.target.closest("[data-cand-addr]");        // the Details button or a bare row click
        if (row) this._openCandidate(row.dataset.candAddr);
      });
      $("drawer").addEventListener("click", (e) => {
        const adopt = e.target.closest("button[data-adopt-cand]");
        if (adopt) { this._pair = { step: "instructions", tech: "lorawan_sc", gateway: null, addr: adopt.dataset.addr || null }; this._renderPair(); return; }
        const ca = e.target.closest("button[data-cand-action]");
        if (ca) { if (ca.dataset.candAction === "refresh") this._loadCandFrames(this._selCand); return; }
        const save = e.target.closest("[data-device-field-save]");
        if (save) {
          e.preventDefault();
          this._saveDeviceField(save.closest("form"));
          return;
        }
        const action = e.target.closest("button[data-device-action]");
        if (action) { this._handleDeviceAction(action.dataset.deviceAction); return; }
        if (e.target.closest(".x")) { this._sel = null; this._selCand = null; this._render(); }
        if (e.target.closest(".edit-name")) this._editDeviceName(true);
        if (e.target.closest(".cancel-name")) this._editDeviceName(false);
        const go = e.target.closest(".go"); if (go) this._go(go);
      });
      $("drawer").addEventListener("toggle", (e) => {
        if (e.target.matches?.("[data-cand-frames]")) { this._candFramesOpen = e.target.open; if (e.target.open) this._loadCandFrames(this._selCand); return; }
        if (e.target.matches?.("[data-lw-history]")) { this._lwHistoryOpen = e.target.open ? this._sel : null; return; }
        if (e.target.matches?.("[data-lw-tx-history]")) { this._lwTxOpen = e.target.open ? this._sel : null; return; }
        if (e.target.matches?.("[data-lw-fold]")) { (this._lwFolds ||= {})[e.target.dataset.lwFold] = e.target.open ? this._sel : null; return; }
        if (!e.target.matches?.("[data-lw-frames]")) return;
        this._lwFrames = { ...(this._lwFrames?.key === this._sel ? this._lwFrames : {}), key: this._sel, open: e.target.open };
        if (e.target.open) this._loadFrames(this._sel);
      }, true);
      $("drawer").addEventListener("click", (e) => {
        const b = e.target.closest("button[data-lw-action]");
        if (b) this._framesAction(b.dataset.lwAction, b.dataset.value, b);
        const act = e.target.closest("button[data-plugin-action]");
        if (act) this._pluginCall(act, { type: "radioha/lorawan/device/action", name: act.dataset.pluginAction });
        const place = e.target.closest("button[data-place]");
        if (place) this._namePlace(place);
      });
      $("drawer").addEventListener("change", (e) => {
        if (e.target.matches("[data-lw-class-c]")) this._framesAction("class", e.target.checked, e.target);
      });
      $("drawer").addEventListener("submit", (e) => {
        if (e.target.matches("[data-lw-downlink]")) {
          e.preventDefault();
          const f = e.target.elements;
          this._framesAction("queue", { fport: f.fport.valueAsNumber, payload: f.payload.value, confirm: f.confirm.checked }, e.submitter);
          return;
        }
        if (!e.target.dataset.lorawanSetting) return;
        e.preventDefault();
        this._saveLoRaWANSetting(e.target, e.submitter);
      });
      $("drawer").addEventListener("keydown", (e) => {
        if (e.key === "Escape" && e.target.closest(".device-name-form")) {
          e.stopPropagation();
          this._editDeviceName(false);
        }
      });
      $("drawer").addEventListener("change", (e) => {
        this._updateSaveButton(e.target.form);
        if (e.target.dataset.deviceGateway && this._sel) this._deviceGateway.set(this._sel, e.target.value);
      });
      $("drawer").addEventListener("input", (e) => this._updateSaveButton(e.target.form));
      const gwBox = $("gateways");
      gwBox.addEventListener("change", (e) => e.target.dataset.wtField ? this._wtChange(e) : this._gwChange(e));
      gwBox.addEventListener("input", (e) => {
        if (e.target.dataset.scanField) {
          const card = e.target.closest(".gw"), key = card?.dataset.g;
          if (!key) return;
          const range = this._scanRange(this._gateways.get(key));
          this._scanEdit.set(key, { ...range, [e.target.dataset.scanField]: e.target.value });
          const button = card.querySelector('[data-scan="run"]');
          if (button) button.disabled = !this._scanValid(this._gateways.get(key), this._scanEdit.get(key)) || !this._scanCanRun(this._gateways.get(key));
        } else if (e.target.tagName === "INPUT") this._gwChange(e, true);
      });
      gwBox.addEventListener("click", (e) => {
        if (e.target.closest("button[data-gw-add]")) { this._gwWizOpen(); return; }
        const cov = e.target.closest("button[data-cov]"); if (cov) { this._covSystem = cov.dataset.cov; this._gwForce = true; this._render(); return; }
        const pendingGw = e.target.closest("button[data-gw-pending]");
        if (pendingGw) { this._gwPendingAction(pendingGw.dataset.gwPending, pendingGw.closest("[data-eui]").dataset.eui); return; }
        const editGw = e.target.closest("button[data-gw-edit]");
        if (editGw) { const g = this._gateways.get(editGw.closest(".gw").dataset.g); this._gwWizOpen({ step: "name", edit: true, eui: g.lorawan.eui, name: g.name, plan: g.lorawan.channel_plan }); return; }
        const removeGw = e.target.closest("button[data-gw-remove]");
        if (removeGw) { this._gwRemove(removeGw.closest(".gw").dataset.g); return; }
        const wifiScan = e.target.closest("button[data-gw-wifi-scan]");
        if (wifiScan) { this._runWifiScan(wifiScan.closest(".gw").dataset.g); return; }
        const power = e.target.closest("button[data-gw-power]");
        if (power) { this._setGatewayPower(power.closest(".gw").dataset.g); return; }
        const joins = e.target.closest("button[data-gw-joins]");
        if (joins) {
          this._pair = { step: "instructions", tech: "lorawan", gateway: joins.closest(".gw").dataset.g };
          this._renderPair();
          return;
        }
        const config = e.target.closest("button[data-gw-config]");
        if (config) { this._gwToggleConfig(config.closest(".gw")?.dataset.g); return; }
        const scan = e.target.closest("button[data-scan]");
        if (scan) { this._scanClick(scan); return; }
        const wt = e.target.closest("button[data-wt]");
        if (wt) { this._wtClick(wt); return; }
        const b = e.target.closest(".apply"); if (b && !b.disabled) this._gwApply(b.dataset.g);
      });
      const airBox = $("airtime");
      airBox.addEventListener("click", (e) => {
        const gw = e.target.closest("[data-air-gw]");
        if (gw) {
          if (gw.dataset.airGw !== this._airGw && this._airLive.get(this._airGw)?.open) this._airWatchStop(this._airGw, true);
          this._airGw = gw.dataset.airGw; this._airConfirm = null; this._render(); return;
        }
        const m = e.target.closest("[data-air-metric]");
        if (m) { this._airMetric = m.dataset.airMetric; this._render(); return; }
        const run = e.target.closest("[data-air-run]");
        if (run && !run.disabled) { this._runSpectrum(this._gateways.get(this._airGw)); return; }
        const watch = e.target.closest("[data-air-watch]");
        if (watch) {
          if (!watch.disabled) this._airWatchAsk(this._airGw, watch.dataset.airWatch === "" ? null : Number(watch.dataset.airWatch));
          return;
        }
        if (e.target.closest("[data-air-warn-reset]")) { this._airSkipWarning(false); this._render(); return; }
        const confirm = e.target.closest("[data-air-confirm]");
        if (confirm) {
          const ask = this._airConfirm; this._airConfirm = null;
          if (ask && confirm.dataset.airConfirm === "never") { this._airSkipWarning(true); this._airWatch(ask.key, ask.mhz); return; }
          if (!ask || confirm.dataset.airConfirm === "cancel") this._render();
          else if (confirm.dataset.airConfirm === "join") this._airWatchOpen(ask.key);
          else this._airWatch(ask.key, ask.mhz, false, ask.inUse);
          return;
        }
        if (e.target.closest("[data-air-live-open]")) { this._airWatchOpen(this._airGw); return; }
        if (e.target.closest("[data-air-live-back]") || e.target.closest("[data-air-live-stop]")) { this._airWatchStop(this._airGw, true); return; }
        const captureChip = e.target.closest("[data-air-capture]");
        if (captureChip) {
          const live = this._airLiveState(this._airGw);
          live.capture = captureChip.dataset.airCapture;
          this._render();
          if (live.status === "running") this._airWatch(this._airGw, live.mhz, true);
          return;
        }
        const exportButton = e.target.closest("[data-air-live-export]");
        if (exportButton) { if (!exportButton.disabled) this._airExport(this._airGw); return; }
        const resume = e.target.closest("[data-air-live-resume]");
        if (resume) { if (!resume.disabled) this._airWatch(this._airGw, this._airLiveState(this._airGw).mhz); return; }
        const plot = e.target.closest("svg.spec-svg");
        if (plot) {
          const f = this._airPlotFreq(plot, e.clientX), cur = this._airPin.get(this._airGw);
          if (f == null) return;
          if (cur === f) this._airPin.delete(this._airGw); else this._airPin.set(this._airGw, f);
          this._airConfirm = null;
          if (this._airLive.get(this._airGw)?.open) { this._airWatchStop(this._airGw, true); return; }   // another channel: the live view goes away
          this._render(); return;
        }
      });
      const hover = (e) => {
        const plot = e.target.closest?.("svg.spec-svg");
        const f = plot ? this._airPlotFreq(plot, e.clientX) : null;
        this._airHover = f == null ? null : { f, index: [...airBox.querySelectorAll("svg.spec-svg")].indexOf(plot) };
        this._airCursor();
      };
      airBox.addEventListener("pointermove", hover);
      airBox.addEventListener("pointerdown", hover);
      airBox.addEventListener("pointerleave", () => { this._airHover = null; this._airCursor(); });
      airBox.addEventListener("input", (e) => {
        if (!e.target.dataset.airField) return;
        const key = this._airGw, gateway = this._gateways.get(key);
        if (!gateway) return;
        const range = this._scanRange(gateway);
        this._scanEdit.set(key, { ...range, [e.target.dataset.airField]: e.target.value });
        const btn = airBox.querySelector("[data-air-run]");
        if (btn) btn.disabled = !this._scanValid(this._gateways.get(key), this._scanEdit.get(key)) || !this._scanCanRun(this._gateways.get(key));
      });
      if (this._hass) this.hass = this._hass;
      if (this._narrow != null) this.narrow = this._narrow;
      this._render();
    }

    // LoRaWAN messages carried by ESP-NOW rather than a LoRa radio: last heard in the 2.4 GHz band.
    _overEspnow(d) { return d.protocol === "lorawan" && d.last_frequency_hz >= 2.4e9 && d.last_frequency_hz <= 2.5e9; }
    // A LoRaWAN device whose DevEUI starts with the YoSmart OUI is probably a YoLink unit, though we cannot be sure.
    _likelyYolink(d) {
      if (d.protocol !== "lorawan") return false;
      const eui = String(d.dev_eui || (d.key && d.key.startsWith("lorawan:") ? d.key.slice("lorawan:".length) : "")).replace(/[\s:-]/g, "").toUpperCase();
      return eui.startsWith(YOLINK_OUI);
    }
    _sysHtml(d) { const s = d.system || "Other";
      const likely = this._likelyYolink(d) ? ` <span class="tag likely-yolink" title="DevEUI prefix ${YOLINK_OUI} is registered to YoSmart (YoLink). Unverified.">Likely YoLink</span>` : "";
      if (this._overEspnow(d)) return `<span class="sys espnow" title="LoRaWAN joining and encryption, carried over ESP-NOW on 2.4 GHz"><b>LoRaWAN</b><small>over ESP-NOW</small></span>${likely}`;
      return `<span class="sys ${s === "Caseta" ? "caseta" : s === "WirelessTag" ? "wtag" : "other"}">${esc(s)}</span>${likely}`; }
    _goHtml(d) {
      const arrow = '<svg viewBox="0 0 24 24" class="ic"><path d="M14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7ZM19 19H5V5h7V3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7h-2v7Z"/></svg>';
      if (d.ha_device_id) return `<button class="go" data-d="${esc(d.ha_device_id)}" title="Go to device" aria-label="Go to device">${arrow}</button>`;
      if (d.entity_id) return `<button class="go" data-e="${esc(d.entity_id)}" title="Go to entity" aria-label="Go to entity">${arrow}</button>`;
      return "";
    }
    _go(b) {
      if (b.dataset.e) this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: b.dataset.e }, bubbles: true, composed: true }));
      else if (b.dataset.d) { history.pushState(null, "", `/config/devices/device/${b.dataset.d}`); window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } })); }
    }
    _temp(c) { const f = this._hass && this._hass.config && this._hass.config.unit_system && /F/.test(this._hass.config.unit_system.temperature || ""); return f ? (c * 9 / 5 + 32).toFixed(1) + " °F" : c.toFixed(1) + " °C"; }
    // ---- gateway configuration form -------------------------------------------------------------------------------
    _gwConfig(g) {
      const c = { ...g.config };
      for (const [field, entityId] of Object.entries(c.entities || {})) {
        const value = this._hass?.states?.[entityId]?.state;
        if (value !== undefined) c[field] = ["unavailable", "unknown"].includes(value) ? null : value;
      }
      return c;
    }
    _gwOnline(g, now) {
      if (g.lorawan) return now - (g.lorawan.last_contact || 0) < 60;
      const c = this._gwConfig(g);
      if (c.espnow_ready === "on") return true;
      return c.entities?.makerfabs_ready ? c.makerfabs_ready === "on" : g.last_seen && now - g.last_seen < OFFLINE_S.gateway;
    }
    _gwCurrent(g) { const c = this._gwConfig(g); return { protocol: c.protocol || "", frequency: c.frequency != null ? String(+(+c.frequency).toFixed(4)) : "", sync: c.sync || "", correction: c.correction != null ? String(+(+c.correction).toFixed(1)) : "", auto: c.auto === "on" }; }
    _gwToggleConfig(key, open = !this._gwEdit[key]) {
      const g = this._gateways.get(key);
      if (!g || !this._gwConfig(g).configurable || this._hass?.user?.is_admin === false || this._gwBusy[key]) return;
      if (open) this._gwEdit[key] = this._gwCurrent(g);
      else delete this._gwEdit[key];
      delete this._gwMsg[key];
      this._gwForce = true;
      this._render();
      const card = [...this.shadowRoot.querySelectorAll(".gw")].find((item) => item.dataset.g === key);
      card?.querySelector(open ? '[data-f="protocol"]' : '[data-gw-config="open"]')?.focus({ preventScroll: true });
    }
    _gwNetwork(g, v) {
      const nets = ((g.protocols || {})[v.protocol] || {}).networks || [];
      const i = nets.findIndex((n) => Math.abs(n.frequency - parseFloat(v.frequency)) < 0.00006 && hexSync(n.sync) === hexSync(v.sync));
      return { nets, i };
    }
    _gwChange(e, typing) {
      const card = e.target.closest(".gw"), g = card && this._gateways.get(card.dataset.g); if (!g || !e.target.dataset.f) return;
      const v = this._gwEdit[g.key], f = e.target.dataset.f, protos = g.protocols || {};
      if (!v || this._gwBusy[g.key]) return;
      if (f === "protocol") {
        v.protocol = e.target.value; const p = protos[v.protocol] || {};
        if (p.frequency) v.frequency = String(p.frequency);
        if (p.networks && p.networks[0]) v.sync = p.networks[0].sync;
      } else if (f === "network") {
        const n = ((protos[v.protocol] || {}).networks || [])[+e.target.value];
        if (n) { v.frequency = String(n.frequency); v.sync = n.sync; }
      } else if (f === "auto") v.auto = e.target.checked;
      else v[f] = e.target.value;
      delete this._gwMsg[g.key];
      if (typing) {                                   // keep the caret: only refresh the button and preset, not the inputs
        const dirty = this._gwDirty(g, v), b = card.querySelector(".apply"), sel = card.querySelector('[data-f="network"]');
        if (b) b.disabled = !dirty || !this._gwValid(g, v);
        if (sel) { const { i } = this._gwNetwork(g, v); sel.value = i < 0 ? "-1" : String(i); }
        return;
      }
      this._gwForce = true; this._render();
    }
    _gwFrequencyBounds(g, protocol) { return this._gwConfig(g).frequency_bounds || (protocol === "makerfabs" ? [902, 928] : [387, 464]); }
    _gwValid(g, v) {
      const f = Number(v.frequency), [min, max] = this._gwFrequencyBounds(g, v.protocol);
      return !!v.protocol && f >= min && f <= max && (v.protocol !== "wirelesstag" || hexSync(v.sync).length === 4)
        && (v.correction === "" || Math.abs(Number(v.correction)) <= 200);
    }
    _gwDirty(g, v) { const c = this._gwCurrent(g); return v.protocol !== c.protocol || Math.abs(Number(v.frequency) - Number(c.frequency)) > 0.00006 || (v.protocol === "wirelesstag" && (hexSync(v.sync) !== hexSync(c.sync) || !!v.auto !== c.auto)) || (v.correction !== "" && Math.abs(parseFloat(v.correction) - parseFloat(c.correction || 0)) > 0.04); }
    async _gwApply(key) {
      const g = this._gateways.get(key), v = this._gwEdit[key]; if (!g || !v || !this._gwValid(g, v)) return;
      this._gwBusy[key] = true; this._gwMsg[key] = { t: "Sending to the gateway…" }; this._gwForce = true; this._render();
      try {
        const msg = { type: "radioha/gateway/configure", key };
        const cur = this._gwCurrent(g), c = this._gwConfig(g), protocolChanged = v.protocol !== cur.protocol;
        if (protocolChanged) msg.protocol = v.protocol;
        if (protocolChanged || Math.abs(Number(v.frequency) - Number(cur.frequency)) > 0.00006) msg.frequency = Number(v.frequency);
        if (v.protocol === "wirelesstag" && (protocolChanged || hexSync(v.sync) !== hexSync(cur.sync))) msg.sync = hexSync(v.sync).replace(/(..)(..)/, "$1 $2");
        if (v.protocol === "wirelesstag" && c.auto != null && !!v.auto !== cur.auto) msg.auto = !!v.auto;
        if (c.correction != null && v.correction !== "" && Math.abs(parseFloat(v.correction) - parseFloat(cur.correction || 0)) > 0.04) msg.correction = parseFloat(v.correction);
        const res = await this._hass.callWS(msg);
        this._gateways.set(res.key, res); delete this._gwEdit[key];
        this._gwMsg[key] = { t: "Radio settings applied.", c: "ok" };
      } catch (err) { this._gwMsg[key] = { t: (err && err.message) || String(err), c: "err" }; }
      this._gwBusy[key] = false; this._gwForce = true; this._render();
    }
    _gwFormHtml(g) {
      const c = this._gwConfig(g);
      if (!c.configurable || this._hass?.user?.is_admin === false) return "";
      const v = this._gwEdit[g.key], msg = this._gwMsg[g.key];
      const status = msg ? `<span class="msg ${esc(msg.c)}" role="status">${esc(msg.t)}</span>` : "";
      if (!v) return `<div class="cfg"><div class="row"><button type="button" class="chip" data-gw-config="open">${c.protocol && c.frequency != null ? "Reconfigure" : "Configure"}</button>${status}</div></div>`;
      const protos = g.protocols || {}, { nets, i } = this._gwNetwork(g, v);
      const [min, max] = this._gwFrequencyBounds(g, v.protocol);
      const dirty = this._gwDirty(g, v), wt = v.protocol === "wirelesstag", busy = this._gwBusy[g.key];
      return `<div class="cfg" aria-label="Radio configuration"><h5>Radio configuration</h5><fieldset ${busy ? "disabled" : ""} style="border:0;margin:0;padding:0;min-width:0"><div class="f">
        <span>Listening for</span><select aria-label="What this gateway listens for" data-f="protocol">${!v.protocol ? `<option value="" selected disabled>Choose a system</option>` : !protos[v.protocol] ? `<option selected>${esc(v.protocol)}</option>` : ""}${Object.entries(protos).map(([k, p]) => `<option value="${esc(k)}" ${k === v.protocol ? "selected" : ""}>${esc(p.label)}</option>`).join("")}</select>
        ${wt && nets.length ? `<span>Network</span><select aria-label="WirelessTag network" data-f="network">${nets.map((n, j) => `<option value="${j}" ${j === i ? "selected" : ""}>${esc(n.label)}</option>`).join("")}<option value="-1" ${i < 0 ? "selected" : ""}>Custom</option></select>` : ""}
        <span>Frequency (MHz)</span><input aria-label="Frequency in MHz" data-f="frequency" inputmode="decimal" value="${esc(v.frequency)}" title="${min} to ${max} MHz">
        ${wt ? `<span>Sync word</span><input data-f="sync" value="${esc(v.sync)}" title="Two bytes in hex, for example 2a d1">` : ""}
        ${c.correction != null ? `<span>Crystal trim</span><input data-f="correction" inputmode="decimal" value="${esc(v.correction)}" title="This gateway's crystal error in ppm, -200 to 200. Positive tunes higher.">` : ""}
        ${wt && c.auto != null ? `<span>Auto trim</span><label class="chk"><input type="checkbox" data-f="auto" ${v.auto ? "checked" : ""}> Track crystal trim automatically</label>` : ""}</div>
        <div class="row"><button class="btn apply" data-g="${esc(g.key)}" ${dirty && this._gwValid(g, v) && !busy ? "" : "disabled"}>Apply</button>
        <button type="button" class="chip" data-gw-config="cancel">Cancel</button>${status}</div></fieldset></div>`;
    }
    _wtNetworks(g, slots) {
      const c = this._gwConfig(g), setup = g.wirelesstag_setup;
      const networks = new Map();
      const add = (sync, frequency, label) => {
        const key = hexSync(sync);
        if (key.length === 4 && !networks.has(key)) networks.set(key, { frequency, label: label || `Network ${key}` });
      };
      if (c.protocol === "wirelesstag") {
        const preset = (g.protocols?.wirelesstag?.networks || []).find((n) => hexSync(n.sync) === hexSync(c.sync) && Math.abs(n.frequency - Number(c.frequency)) < 0.00006);
        add(c.sync, Number(c.frequency), preset?.label);
      }
      for (const n of g.protocols?.wirelesstag?.networks || []) add(n.sync, n.frequency, n.label);
      if (setup) add(setup.network, setup.frequency);
      for (const slot of slots) add(slot.network);
      return networks;
    }
    _wtSlots() {
      const slots = [];
      for (const device of this._devices.values()) {
        const match = /^wirelesstag:([0-9a-f]{4}):(\d+)$/i.exec(device.key);
        if (match && Number(match[2]) >= 1 && Number(match[2]) <= 254) {
          slots.push({ device, network: match[1].toLowerCase(), number: Number(match[2]) });
        }
      }
      return slots.sort((a, b) => a.number - b.number);
    }
    _wtChange(e) {
      const key = e.target.closest(".gw")?.dataset.g, g = this._gateways.get(key);
      if (!g) return;
      const field = e.target.dataset.wtField;
      if (field === "view") this._wtView.set(key, e.target.value);
      else {
        const edit = this._wtEdit.get(key) || this._wtDefaults(g);
        this._wtEdit.set(key, { ...edit, [field]: e.target.value });
      }
      this._gwForce = true; this._render();
    }
    _wtDefaults(g) {
      const setup = g.wirelesstag_setup, net = setup?.network || hexSync(this._gwConfig(g).sync);
      return { role: setup?.role || "", network: this._wtNetworks(g, []).has(net) ? net : "" };
    }
    async _wtClick(button) {
      const key = button.closest(".gw")?.dataset.g, g = this._gateways.get(key), action = button.dataset.wt;
      if (!g || button.disabled) return;
      let args;
      if (action === "all") this._wtAll.has(key) ? this._wtAll.delete(key) : this._wtAll.add(key);
      else if (action === "edit") this._wtEdit.set(key, this._wtDefaults(g));
      else if (action === "cancel") this._wtEdit.delete(key);
      else if (action === "setup") {
        const edit = this._wtEdit.get(key), net = this._wtNetworks(g, []).get(edit?.network);
        if (!edit?.role || !net?.frequency) return;
        args = { role: edit.role, frequency: net.frequency, sync: edit.network };
      } else if (action === "cutover") {
        if (!window.confirm("Has the old Tag Manager been switched off? Continue to select a tag for acknowledgements.")) return;
        args = {};
      } else if (action === "ack") args = { slot: Number(button.dataset.slot) };
      if (args) {
        this._gwBusy[key] = true; this._wtMsg.set(key, { text: "Applying…" });
        this._gwForce = true; this._render();
        try {
          const updated = await this._hass.callWS({ type: "radioha/gateway/wirelesstag", key, action, ...args });
          this._gateways.set(key, updated);
          if (action === "setup") { this._wtEdit.delete(key); this._wtView.set(key, updated.wirelesstag_setup.network); }
          this._wtMsg.delete(key);
        } catch (e) { this._wtMsg.set(key, { text: e.message || String(e), error: true }); }
        finally { this._gwBusy[key] = false; }
      }
      this._gwForce = true; this._render();
    }
    _wtGatewayHtml(g, allSlots, now) {
      const c = this._gwConfig(g), setup = g.wirelesstag_setup, canEdit = this._hass?.user?.is_admin !== false && c.configurable;
      const networks = this._wtNetworks(g, allSlots), desired = this._wtView.get(g.key) || setup?.network || hexSync(c.sync);
      const network = networks.has(desired) ? desired : networks.keys().next().value;
      if (network === undefined) return "";
      const isTuned = c.protocol === "wirelesstag" && setup?.network === hexSync(c.sync)
        && Math.abs(setup?.frequency - Number(c.frequency)) < 0.00006;
      const canAck = canEdit && c.entities?.ack_slot && isTuned && network === setup?.network
        && (setup.role === "primary" || setup.role === "migration" && setup.source_removed);
      const slots = allSlots.filter((s) => s.network === network);
      const seen = (s) => s.device?.signal?.[g.key] || {};
      const heard = slots.filter((s) => seen(s).wirelesstag_last >= setup?.listening_since
        && seen(s).wirelesstag_frequency === Math.round(setup?.frequency * 10000) * 100).length;
      const showAll = this._wtAll.has(g.key), byNumber = new Map(slots.map((s) => [s.number, s]));
      const rows = showAll ? Array.from({ length: 254 }, (_, i) => byNumber.get(i + 1) || { number: i + 1 }) : slots;
      const edit = this._wtEdit.get(g.key) || (!setup ? this._wtDefaults(g) : null);
      const busy = this._gwBusy[g.key], message = this._wtMsg.get(g.key), armed = Number(c.ack_slot);
      const roleHtml = canEdit && edit ? `<div class="f">
        <span>Gateway role</span><select aria-label="Gateway role" data-wt-field="role"><option value="">Choose how to use this gateway</option>${Object.entries(WT_ROLES).map(([k, r]) => `<option value="${k}" ${edit.role === k ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select>
        <span>Network</span><select aria-label="Setup network" data-wt-field="network"><option value="">Choose a WirelessTag network</option>${[...networks].filter(([, n]) => n.frequency >= 387 && n.frequency <= 464).map(([k, n]) => `<option value="${k}" ${edit.network === k ? "selected" : ""}>${esc(n.label)}</option>`).join("")}</select></div>
        ${edit.role ? `<div class="note">${esc(WT_ROLES[edit.role].detail)}</div>` : ""}<div class="wt-actions"><button class="btn" data-wt="setup" ${edit.role && networks.get(edit.network)?.frequency && !busy ? "" : "disabled"}>${edit.role === "migration" ? "Start listening for migration" : "Apply WirelessTag setup"}</button>${setup ? `<button class="chip" data-wt="cancel">Cancel</button>` : ""}</div>`
        : setup ? `<div class="wt-actions"><span class="wt-role">${esc(WT_ROLES[setup.role]?.label)}</span><span class="mono">${esc(setup.network)}</span>${canEdit ? `<button class="chip" data-wt="edit">Change setup</button>` : ""}</div>` : "";
      const migrationHtml = !edit && setup?.role === "migration" && network === setup.network ?
        `<div class="note">${heard} of ${slots.length} known slots heard here since listening began. ${setup.source_removed ? "Old Tag Manager marked switched off." : "Keep the old Tag Manager on while checking the slot list."}</div>
        ${canEdit && !setup.source_removed ? `<div class="wt-actions"><button class="chip" data-wt="cutover" ${heard && isTuned && c.entities?.ack_slot && !busy ? "" : "disabled"}>Old Tag Manager is off</button></div>` : ""}` : "";
      return `<section class="cfg" aria-label="WirelessTag setup and slots">
        <div class="wt-head"><h5>WirelessTag slots</h5><select data-wt-field="view" aria-label="Slot inventory network">${[...networks].map(([k, n]) => `<option value="${k}" ${k === network ? "selected" : ""}>${esc(n.label)}</option>`).join("")}</select></div>
        ${roleHtml}${migrationHtml}
        ${setup && !isTuned && !edit ? `<div class="note">The radio is tuned away from the saved WirelessTag setup.</div>` : ""}
        ${["primary", "migration"].includes(edit?.role || setup?.role) ? `<div class="note">This firmware acknowledges one selected slot at a time. ${canAck ? (armed ? `Slot ${armed} is armed.` : "ACKs are disarmed.") : ""}</div>` : ""}
        <div class="wt-actions"><span>${slots.length} known ${slots.length === 1 ? "slot" : "slots"}</span><button class="chip" data-wt="all">${showAll ? "Show known slots" : "Show all 254 slots"}</button></div>
        <div class="wt-slots">${rows.length ? `<table><thead><tr><th>Slot</th><th>Tag</th><th>Heard here</th>${canAck ? "<th>ACK</th>" : ""}</tr></thead><tbody>${rows.map((s) => {
          const signal = seen(s), last = signal.wirelesstag_last || signal.last;
          return `<tr><td class="mono">${s.number}<small>0x${s.number.toString(16).padStart(2, "0")}</small></td><td>${esc(s.device?.name || "Unknown")}${s.device?.area ? `<small>${esc(s.device.area)}</small>` : ""}</td><td>${ago(last, now)}${last && signal.rssi != null ? `<small>${esc(signal.rssi)} dBm</small>` : ""}</td>${canAck ? `<td>${armed === s.number ? `<button class="chip on" data-wt="ack" data-slot="0" ${busy ? "disabled" : ""}>Disarm</button>` : s.device ? `<button class="chip" data-wt="ack" data-slot="${s.number}" ${busy ? "disabled" : ""}>Arm</button>` : "—"}</td>` : ""}</tr>`;
        }).join("")}</tbody></table>` : `<div class="note">No tags are known on this network yet.</div>`}</div>
        ${message ? `<div class="msg ${message.error ? "err" : ""}" role="status">${esc(message.text)}</div>` : ""}</section>`;
    }
    _scanProfile(g) {
      return g.spectrum_profile || { min_mhz: 387, max_mhz: 464, start_mhz: 430, end_mhz: 438 };
    }
    _scanRange(g) {
      const p = this._scanProfile(g);
      return this._scanEdit.get(g.key) || { start: String(p.start_mhz), end: String(p.end_mhz) };
    }
    _scanValid(g, range) {
      if (!g || !range?.start || !range?.end) return false;
      const { min_mhz, max_mhz } = this._scanProfile(g);
      const first = Number(range.start), last = Number(range.end);
      return first >= min_mhz && last <= max_mhz && first <= last && last - first <= 8.000001
        && [first, last].every((mhz) => Math.abs(mhz * 20 - Math.round(mhz * 20)) < 0.000001);
    }
    _scanSupported(g) {
      if (!g || (!g.spectrum_profile && this._gwConfig(g).entities?.makerfabs_ready)) return false;
      return g.spectrum_supported || !!this._hass?.services?.esphome?.[`${g.key.replace(/-/g, "_")}_scan_radio_channels`];
    }
    _scanCanRun(g) {
      if (!this._scanSupported(g)) return false;
      const c = this._gwConfig(g);
      const ready = c.entities?.makerfabs_ready ? c.makerfabs_ready === "on" : c.ack_slot != null && Number(c.ack_slot) === 0;
      return this._hass?.user?.is_admin !== false && c.protocol && ready
        && g.spectrum_scan?.status !== "running" && !this._gwBusy[g.key];
    }
    async _loadSpectrum(key) {
      if (this._scanLoading.has(key)) return;
      this._scanLoading.add(key);
      const before = this._gateways.get(key)?.spectrum_scan;
      try {
        const data = await this._hass.callWS({ type: "radioha/gateway/spectrum", key });
        this._scanData.set(key, data);
        if (data.scan?.status !== "running") this._scanSeen.set(key, data.scan?.id);
        const gateway = this._gateways.get(key);
        if (gateway && gateway.spectrum_scan === before && before?.id !== data.scan?.id) {
          this._gateways.set(key, { ...gateway, spectrum_scan: data.scan });
        }
        this._scanMsg.delete(key);
      } catch (e) { this._scanMsg.set(key, e.message || String(e)); }
      finally { this._scanLoading.delete(key); this._gwForce = true; this._render(); }
    }
    async _scanClick(button) {
      const key = button.closest(".gw")?.dataset.g, g = this._gateways.get(key);
      if (!g || button.disabled) return;
      if (button.dataset.scan === "toggle") {
        if (this._scanOpen.has(key)) this._scanOpen.delete(key);
        else { this._scanOpen.add(key); this._loadSpectrum(key); }
      } else if (button.dataset.scan === "run") await this._runSpectrum(g);
      this._gwForce = true; this._render();
    }
    _scanHtml(g, now) {
      const open = this._scanOpen.has(g.key);
      const header = `<div class="wt-head"><h5>Channel interference</h5><button class="chip" data-scan="toggle" aria-expanded="${open}">${open ? "Collapse" : "Scan and history"}</button></div>`;
      if (!open) return `<section class="cfg" aria-label="Channel interference">${header}</section>`;
      const data = this._scanData.get(g.key), scan = g.spectrum_scan || data?.scan, settings = this._gwConfig(g);
      const range = this._scanRange(g), { min_mhz, max_mhz } = this._scanProfile(g);
      const statuses = { running: "Scanning", completed: "Scan complete", partial: "Partial results", cancelled: "Scan cancelled", radio_error: "Radio error", timed_out: "Scan timed out", rejected: "Scan rejected" };
      const busy = (value) => `<span class="scan-busy"><i style="--busy:${Math.min(100, Math.max(0, Number(value) || 0))}%"></i>${Number(value).toFixed(0)}%</span>`;
      const readings = Object.entries(data?.radios || {});
      return `<section class="cfg" aria-label="Channel interference">${header}
        ${this._hass?.user?.is_admin !== false && this._scanSupported(g) ? `<div class="scan-range">
          <label>Start (MHz)<input type="number" min="${min_mhz}" max="${max_mhz}" step="0.05" value="${esc(range.start)}" data-scan-field="start"></label>
          <label>End (MHz)<input type="number" min="${min_mhz}" max="${max_mhz}" step="0.05" value="${esc(range.end)}" data-scan-field="end"></label>
          <button class="btn" data-scan="run" ${this._scanCanRun(g) && this._scanValid(g, range) ? "" : "disabled"}>Run scan</button></div>
          <div class="note">50 kHz steps, up to 8 MHz. The radio briefly pauses packet reception.${Number(settings.ack_slot) > 0 ? " Disarm ACKs to scan." : ""}</div>` : !this._scanSupported(g) ? `<div class="note">Scanning requires gateway firmware with spectrum sampling.</div>` : ""}
        ${scan ? `<div class="msg" role="status">${esc(statuses[scan.status] || scan.status)} · ${esc(scan.received)} / ${esc(scan.total)} frequencies</div>` : ""}
        ${this._scanMsg.has(g.key) ? `<div class="msg err" role="status">${esc(this._scanMsg.get(g.key))}</div>` : ""}
        ${readings.some(([, rows]) => rows.length) ? `<div class="note">${esc(data.bandwidth_khz)} kHz filter. Busy means ≥ ${esc(data.busy_dbm)} dBm. Each scan samples current radio activity.</div>${readings.map(([radio, rows]) => `<div class="scan-label">${esc(radio)}</div><div class="wt-slots"><table><thead><tr><th>MHz</th><th>Latest mean</th><th>Latest busy</th><th>All-scan busy</th><th>Peak</th><th>Scans</th></tr></thead><tbody>${rows.slice().sort((a, b) => a.last_busy - b.last_busy || a.last_mean - b.last_mean).map((row) => `<tr><td class="mono">${row.mhz.toFixed(3)}<small>${ago(row.last, now)}</small></td><td>${row.last_mean.toFixed(1)} dBm</td><td>${busy(row.last_busy)}</td><td>${busy(row.busy)}</td><td>${row.peak.toFixed(1)} dBm</td><td>${esc(row.scans)}</td></tr>`).join("")}</tbody></table></div>`).join("")}` : `<div class="note">${this._scanLoading.has(g.key) ? "Loading scan history…" : "No measurements yet."}</div>`}</section>`;
    }
    _airOccupants() {
      // Reference frequencies do not identify the source of measured energy.
      return [
        { f: 433.602, bw: 0.0625, t: "caseta", n: "Caséta Type A" },
        { f: 433.920, bw: 0.060, t: "ism", n: "433.92 ISM / TPMS" },
        { f: 434.075, bw: 0.025, t: "ism", n: "LPD433" },
        { f: 433.300, bw: 0.050, t: "ism", n: "Weather" },
        { f: 908.420, bw: 0, t: "zwave", n: "Z-Wave" },
        { f: 912, bw: 0, t: "zwave", n: "Z-Wave LR" },
        { f: 916, bw: 0, t: "zwave", n: "Z-Wave" },
        { f: 920, bw: 0, t: "zwave", n: "Z-Wave LR" },
      ];
    }
    _airPlotFreq(svg, clientX) {
      // Pointer position → the nearest 50 kHz step of this chart, or null outside the plot.
      const box = svg.getBoundingClientRect(), d = svg.dataset;
      if (!box.width) return null;
      const vx = (clientX - box.left) / box.width * Number(d.w), lo = Number(d.lo), hi = Number(d.hi);
      const raw = lo + (vx - Number(d.l)) / Number(d.pw) * (hi - lo), first = Number(d.first), last = Number(d.last);
      if (raw < lo || raw > hi) return null;
      const snapped = first + Math.round((Math.max(first, Math.min(last, raw)) - first) / 0.05) * 0.05;
      return Math.round(snapped * 1000) / 1000;
    }
    _airCursor() {
      // Draw (or hide) the crosshair. Called again after the chart is redrawn so it does not blink away.
      const svgs = [...this.shadowRoot.getElementById("airtime").querySelectorAll("svg.spec-svg")], h = this._airHover;
      svgs.forEach((svg, index) => {
        const g = svg.querySelector(".spec-cursor");
        if (!g) return;
        if (!h || h.index !== index) { g.setAttribute("visibility", "hidden"); return; }
        const d = svg.dataset, lo = Number(d.lo), hi = Number(d.hi), L = Number(d.l), pw = Number(d.pw), bw = Number(d.bw);
        const x = L + (h.f - lo) / (hi - lo) * pw, bar = svg.querySelector(`[data-air-chan="${h.f}"]`);
        g.querySelector("line").setAttribute("x1", x); g.querySelector("line").setAttribute("x2", x);
        g.querySelector(".col").setAttribute("x", x - bw / 2);
        g.querySelector(".tag").setAttribute("transform", `translate(${x + 204 > L + pw ? x - 200 : x + 8} 0)`);
        g.querySelector(".f").textContent = `${h.f.toFixed(3)} MHz`;
        g.querySelector(".d").textContent = bar ? `${bar.dataset.busy}% busy · ${bar.dataset.mean} dBm · click to pin` : "not measured yet";
        g.setAttribute("visibility", "visible");
      });
    }
    _airListening() {
      // Where every RadioHA radio is receiving right now, from each gateway's own settings.
      const width = { lutron_caseta: 0.203, wirelesstag: 0.058, makerfabs: 0.125, esphome_radio: 0.125 };
      const label = { lutron_caseta: "Caséta", wirelesstag: "WirelessTag", makerfabs: "Makerfabs LoRa", esphome_radio: "ESPHome LoRa", lorawan: "LoRaWAN" };
      const out = [];
      for (const g of this._gateways.values()) {
        const c = this._gwConfig(g), name = g.name.replace(/^RadioHA\s+/, "") || g.name;
        const plan = /US915.*?sub-?band\s*(\d)/i.exec(g.lorawan?.channel_plan || "");
        if (g.lorawan && plan) {
          const n = Number(plan[1]) - 1, first = 902.3 + 1.6 * n;
          out.push({ key: g.key, name, what: `LoRaWAN ch ${8 * n}–${8 * n + 7}`, f: first + 0.7, bands: [...Array(8)].map((_, i) => [first + 0.2 * i, 0.125]).concat([[903.0 + 1.6 * n, 0.5]]) });
        } else if (Number.isFinite(Number(c.frequency)) && c.frequency != null && c.frequency !== "") {
          const f = Number(c.frequency);
          out.push({ key: g.key, name, what: label[c.protocol] || c.protocol || "receiving", f, bands: [[f, width[c.protocol] || 0.05]] });
        }
      }
      return out;
    }
    async _runSpectrum(g) {
      if (!g) return;
      const key = g.key, range = this._scanRange(g);
      if (!this._scanCanRun(g) || !this._scanValid(g, range)) return;
      this._gwBusy[key] = true; this._scanMsg.delete(key); this._gwForce = true;
      this._render();
      try {
        const data = await this._hass.callWS({ type: "radioha/gateway/scan", key, start: Number(range.start), end: Number(range.end) });
        this._scanData.set(key, data);
        const latest = this._gateways.get(key), cur = latest?.spectrum_scan, next = data.scan;
        const advanced = cur?.id === next?.id
          ? cur && (cur.status !== "running" || cur.received > next.received)
          : cur && cur.id !== g.spectrum_scan?.id;
        if (latest && next && !advanced) {
          this._gateways.set(key, { ...latest, spectrum_scan: next });
        }
      } catch (e) { this._scanMsg.set(key, e.message || String(e)); }
      finally { this._gwBusy[key] = false; this._gwForce = true; this._render(); }
    }
    _spectrumSVG(rows, g, c, sweep) {
      const metric = this._airMetric, W = 1000, H = 240, L = 46, R = 14, T = 16, B = 26, pw = W - L - R, ph = H - T - B, baseY = T + ph;
      let lo = sweep?.start_mhz ?? rows[0].mhz, hi = sweep?.end_mhz ?? rows[rows.length - 1].mhz;
      lo -= 0.03; hi += 0.03;
      const x = (f) => L + (f - lo) / (hi - lo) * pw;
      const bw = Math.max(1.2, (0.05 / (hi - lo)) * pw * 0.86);
      const valOf = (r) => metric === "busy" ? r.last_busy : metric === "mean" ? r.last_mean : r.last_peak;
      const yOf = (v) => { let n = metric === "busy" ? v / 100 : (v + 120) / 100; n = Math.max(0, Math.min(1, n)); return baseY - n * ph; };
      const colOf = (r) => r.last_busy >= 50 ? "var(--bad)" : r.last_busy >= 20 ? "var(--warn)" : "var(--ok)";
      const pin = this._airPin.get(g.key);
      const bars = rows.map((r) => {
        const cx = x(r.mhz), y = yOf(valOf(r)), h = Math.max(0.6, baseY - y), pinned = pin != null && Math.abs(r.mhz - pin) < 1e-6;
        const title = `${r.mhz.toFixed(3)} MHz — ${r.last_busy.toFixed(0)}% busy, mean ${r.last_mean.toFixed(1)} dBm, peak ${r.last_peak.toFixed(1)} dBm, ${r.scans} scan(s)`;
        return `<rect class="spec-bar" data-air-chan="${r.mhz}" data-busy="${r.last_busy.toFixed(0)}" data-mean="${r.last_mean.toFixed(0)}" x="${(cx - bw / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="1" fill="${colOf(r)}"${pinned ? ' stroke="var(--primary-text-color,#e6e9ee)" stroke-width="1.2"' : ""}><title>${esc(title)}</title></rect>`;
      }).join("");
      const yticks = metric === "busy" ? [0, 25, 50, 75, 100] : [-120, -100, -80, -60, -40, -20];
      const yAxis = yticks.map((v) => { const yy = yOf(v); return `<line x1="${L}" y1="${yy.toFixed(1)}" x2="${W - R}" y2="${yy.toFixed(1)}" stroke="var(--line)" stroke-width="0.5"/><text x="${L - 6}" y="${(yy + 3).toFixed(1)}" text-anchor="end" font-size="10" fill="var(--mut)">${v}${metric === "busy" ? "%" : ""}</text>`; }).join("");
      let xAxis = "";
      for (let i = 0; i <= 4; i++) { const f = lo + (hi - lo) * i / 4, xx = x(f); xAxis += `<text x="${xx.toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="var(--mut)" font-family="monospace">${f.toFixed(2)}</text>`; }
      const occ = this._airOccupants().filter((o) => o.f >= lo && o.f <= hi).map((o) => {
        const col = { caseta: "var(--acc)", zwave: "var(--wave-reference)", ism: "var(--mut)" }[o.t];
        const x0 = x(Math.max(lo, o.f - o.bw / 2)), x1 = x(Math.min(hi, o.f + o.bw / 2));
        return `<rect x="${x0.toFixed(1)}" y="${T}" width="${Math.max(2, x1 - x0).toFixed(1)}" height="${ph}" fill="${col}" opacity="0.08"/>` +
          `<line x1="${x(o.f).toFixed(1)}" y1="${T}" x2="${x(o.f).toFixed(1)}" y2="${baseY}" stroke="${col}" stroke-width="0.8" stroke-dasharray="3 3"/>` +
          `<text x="${x(o.f).toFixed(1)}" y="${T + 9}" text-anchor="middle" font-size="9" fill="${col}">${esc(o.n)}</text>`;
      }).join("");
      // Where RadioHA itself is listening: the band each radio receives, a line at its centre, and a flag naming it.
      const tuned = this._airListening().map((m, i) => {
        const own = m.key === g.key, shown = m.bands.filter(([f, w]) => f + w / 2 >= lo && f - w / 2 <= hi);
        if (!shown.length) return "";
        const shade = shown.map(([f, w]) => {
          const x0 = x(Math.max(lo, f - w / 2)), x1 = x(Math.min(hi, f + w / 2));
          return `<rect x="${x0.toFixed(1)}" y="${T}" width="${Math.max(2, x1 - x0).toFixed(1)}" height="${ph}" fill="var(--acc)" opacity="${own ? 0.2 : 0.11}"><title>${esc(m.name)} listens here: ${f.toFixed(3)} MHz, ${Math.round(w * 1000)} kHz wide (${esc(m.what)})</title></rect>`;
        }).join("");
        const fx = Math.max(L + 2, Math.min(W - R - 2, x(Math.max(lo, Math.min(hi, m.f)))));
        const text = `${m.name} · ${m.what}`, tw = text.length * 5.6 + 12, ty = T + 16 + (i % 3) * 15;
        const left = fx + tw > W - R;
        return `${shade}<line x1="${fx.toFixed(1)}" y1="${T}" x2="${fx.toFixed(1)}" y2="${baseY}" stroke="var(--acc)" stroke-width="${own ? 1.6 : 1}"${own ? "" : ' stroke-dasharray="6 3"'}/>
          <g pointer-events="none"><rect x="${(left ? fx - tw : fx).toFixed(1)}" y="${ty}" width="${tw.toFixed(1)}" height="13" rx="3" fill="var(--acc)"/>
          <text x="${(left ? fx - tw + 6 : fx + 6).toFixed(1)}" y="${ty + 9.5}" font-size="9.5" font-weight="600" fill="#fff">${esc(text)}</text></g>`;
      }).join("");
      const cursor = sweep ? `<g class="spec-sweep" transform="translate(${x(sweep.frequency_mhz).toFixed(1)} 0)" aria-hidden="true">
        <line y1="${T}" y2="${baseY}" stroke="currentColor" stroke-width="2"/>
        <path d="M-5 ${T - 5}h10l-5 7Z" fill="currentColor"/>
      </g>` : "";
      const base = `<line x1="${L}" y1="${baseY}" x2="${W - R}" y2="${baseY}" stroke="var(--line)" stroke-width="1"/>`;
      // The whole plot is clickable: a crosshair follows the pointer and snaps to the 50 kHz steps of the sweep.
      const first = sweep?.start_mhz ?? rows[0].mhz, last = sweep?.end_mhz ?? rows[rows.length - 1].mhz;
      const hit = `<rect data-air-plot x="${L}" y="${T}" width="${pw}" height="${ph}" fill="transparent"/>`;
      const pick = `<g class="spec-cursor" visibility="hidden"><rect class="col" y="${T}" width="${bw.toFixed(1)}" height="${ph}" fill="var(--primary-text-color,#e6e9ee)" opacity="0.14"/>
        <line y1="${T}" y2="${baseY}" stroke="var(--primary-text-color,#e6e9ee)" stroke-width="1"/>
        <g class="tag"><rect y="${baseY - 44}" width="192" height="34" rx="4" fill="var(--card,#1c2128)" stroke="var(--primary-text-color,#e6e9ee)" stroke-width="0.8"/>
        <text class="f" x="8" y="${baseY - 29}" font-size="12" font-weight="700" font-family="monospace" fill="var(--primary-text-color,#e6e9ee)"></text>
        <text class="d" x="8" y="${baseY - 16}" font-size="10" fill="var(--mut)"></text></g></g>`;
      return `<svg class="spec-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Spectrum occupancy" data-lo="${lo}" data-hi="${hi}" data-first="${first}" data-last="${last}" data-l="${L}" data-pw="${pw}" data-w="${W}" data-bw="${bw.toFixed(1)}">${yAxis}${occ}${bars}${tuned}${base}${xAxis}${cursor}${hit}${pick}</svg>`;
    }
    _spectrumBlock(rows, g, c, radioName, now, sweep) {
      const pin = this._airPin.get(g.key);
      const row = pin != null ? rows.find((r) => Math.abs(r.mhz - pin) < 1e-6) : null;
      const kv = (k, v) => `<div class="tile"><div class="k">${esc(k)}</div><div class="air-val">${esc(v)}</div></div>`;
      const detail = row ? `<div class="air-detail">${kv("Channel", row.mhz.toFixed(3) + " MHz")}${kv("Latest mean", row.last_mean.toFixed(1) + " dBm")}${kv("Latest busy", row.last_busy.toFixed(0) + " %")}${kv("All-scan busy", row.busy.toFixed(0) + " %")}${kv("Peak", row.peak.toFixed(1) + " dBm")}${kv("Scans", String(row.scans))}</div>
        <div class="note">Last measured ${ago(row.last, now)}. These numbers are the totals of the sweeps so far.</div>${this._airWatchButton(g, c, row.mhz)}`
        : `<div class="note">Move across the chart to line up a frequency, then click to pin it, read its numbers and watch it live.</div>`;
      const firstMHz = sweep?.start_mhz ?? rows[0].mhz;
      const us900 = firstMHz >= 902 && firstMHz <= 928;
      const legendItem = (label, color) => `<span><span class="sw" style="background:${color}"></span>${label}</span>`;
      const lastMHz = sweep?.end_mhz ?? rows[rows.length - 1].mhz;
      const listening = this._airListening().map((m) => {
        const inside = m.bands.some(([f, w]) => f + w / 2 >= firstMHz && f - w / 2 <= lastMHz);
        const where = m.bands.length > 1 ? `${m.bands[0][0].toFixed(1)}–${m.bands[m.bands.length - 2][0].toFixed(1)} MHz` : `${m.f.toFixed(3)} MHz`;
        return `<b>${esc(m.name)}</b> ${where} (${esc(m.what)})${inside ? "" : " — outside this sweep"}`;
      });
      const legend = `<div class="air-legend">${legendItem("quiet", "var(--ok)")}${legendItem("busy", "var(--warn)")}${legendItem("congested", "var(--bad)")}${legendItem("RadioHA listening", "var(--acc)")}${us900
        ? legendItem("Z-Wave / Z-Wave LR", "var(--wave-reference)") : legendItem("other ISM", "var(--mut)")}</div>
        ${listening.length ? `<div class="air-listen">RadioHA is listening on: ${listening.join(" · ")}</div>` : ""}`;
      return `<div class="scan-label">${esc(radioName)}</div><div class="spec-wrap">${this._spectrumSVG(rows, g, c, sweep)}</div>${legend}${detail}`;
    }
    // ---- live view of one channel ----
    _airLiveState(key) {
      let s = this._airLive.get(key);
      if (!s) { s = { open: false, mhz: null, id: null, status: null, points: [], bursts: [], stats: null, msg: null, busy: false }; this._airLive.set(key, s); }
      return s;
    }
    _airWatchMerge(key, w, full) {
      const s = this._airLiveState(key);
      if (!w) return s;
      if (full || s.id !== w.id) { s.points = []; s.bursts = []; s.stats = null; }
      Object.assign(s, { id: w.id, status: w.status, watchMhz: w.mhz, listening: w.listening, radio: w.radio, expires: w.expires,
        viewers: w.viewers || [], startedBy: w.started_by, replacedBy: w.replaced_by, others: [] });
      if (w.points?.length) {
        s.points.push(...w.points);
        const cut = this.now() - 65, drop = s.points.findIndex((p) => p[0] >= cut);
        if (drop > 0) s.points.splice(0, drop); else if (drop < 0) s.points = [];
      }
      if (w.bursts?.length) {
        const byId = new Map(s.bursts.map((b) => [b.id, b]));
        w.bursts.forEach((b) => byId.set(b.id, b));
        s.bursts = [...byId.values()].sort((a, b) => b.t - a.t).slice(0, 40);
      }
      if (w.stats) s.stats = w.stats;
      if (s.capture == null && w.capture) s.capture = w.capture;       // joined a view that already captures pulses
      return s;
    }
    _airOwnChannel(g, mhz) {
      const tuned = Number(this._gwConfig(g).frequency);
      return mhz == null || (Number.isFinite(tuned) && Math.abs(mhz - tuned) <= 0.025);
    }
    _airSkipWarning(set) {
      // "Don't ask again" for the interruption warning, remembered in this browser.
      const name = "radioha-air-skip-interrupt-warning";
      try {
        if (set === true) localStorage.setItem(name, "1"); else if (set === false) localStorage.removeItem(name);
        return localStorage.getItem(name) === "1";
      } catch (e) { return false; }
    }
    _hideUnadoptedPref(set) {
      // "Hide unadopted" state, remembered in this browser. Defaults on so newly heard, un-added radios stay out of the way.
      const name = "radioha-hide-unadopted";
      try {
        if (set === true) localStorage.setItem(name, "1"); else if (set === false) localStorage.setItem(name, "0");
        const value = localStorage.getItem(name);
        return value === null ? true : value === "1";
      } catch (e) { return set !== false; }
    }
    _airWatchAsk(key, mhz) {
      // Watching another channel takes the radio away from its devices: say so and ask first.
      const g = this._gateways.get(key);
      if (!g) return;
      if (this._airOwnChannel(g, mhz) || this._airSkipWarning()) { this._airConfirm = null; this._airWatch(key, mhz); return; }
      this._airConfirm = { key, mhz, inUse: false };
      this._render();
    }
    async _airWatch(key, mhz, extend, takeover) {
      const s = this._airLiveState(key);
      if (!key || s.busy) return;
      s.busy = true;
      const before = extend ? null : { ...s };
      if (!extend) {
        Object.assign(s, { open: true, detached: false, mhz, msg: null, exported: null, status: "starting", id: null, points: [], bursts: [], stats: null, listening: null, watchMhz: mhz, radio: null, viewers: [], startedBy: null });
        this._render();
      }
      try {
        const r = await this._hass.callWS({ type: "radioha/gateway/watch", key, action: "start", mhz: mhz ?? null, seconds: 60, client: this._airClient, takeover: !!takeover, capture: mhz != null ? s.capture || "off" : "off" });
        this._airWatchMerge(key, r.watch, true);
        s.msg = null;
      } catch (e) {
        if (e.code === "watch_in_use" && !extend) {
          // Someone else is watching another channel on this radio. Put the view back and let the user choose.
          Object.assign(s, before, { busy: true });
          this._airConfirm = { key, mhz, inUse: true, text: e.message };
        } else {
          s.msg = e.message || String(e);
          if (!extend) s.status = "rejected";
        }
      } finally { s.busy = false; this._render(); }
    }
    async _airWatchOpen(key) {
      const s = this._airLiveState(key), current = this._gateways.get(key)?.watch;
      if (current?.status === "running") {
        // Join the watch that is already running, as one more viewer. Same channel, so nobody is interrupted.
        s.detached = false;
        await this._airWatch(key, current.listening ? null : current.mhz);
        return;
      }
      try {
        const r = await this._hass.callWS({ type: "radioha/gateway/watch", key, action: "read" });
        if (r.watch?.status === "running") {
          // Join the watch that is already running, as one more viewer.
          s.detached = false;
          await this._airWatch(key, r.watch.listening ? null : r.watch.mhz);
          return;
        }
        if (r.watch) { this._airWatchMerge(key, r.watch, true); s.open = true; s.detached = false; s.mhz = r.watch.listening ? null : r.watch.mhz; s.msg = null; }
      } catch (e) { s.msg = e.message || String(e); }
      this._render();
    }
    async _airExport(key) {
      const s = this._airLiveState(key);
      if (s.exporting) return;
      s.exporting = true; s.msg = null; this._render();
      try {
        const r = await this._hass.callWS({ type: "radioha/gateway/watch", key, action: "export" });
        const raw = atob(r.export.zip), bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        const url = URL.createObjectURL(new Blob([bytes], { type: "application/zip" }));
        const link = document.createElement("a");
        link.href = url; link.download = r.export.name;
        this.shadowRoot.appendChild(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
        s.exported = `Saved ${r.export.name}: ${r.export.packets} frame${r.export.packets === 1 ? "" : "s"}, ${r.export.bursts} burst${r.export.bursts === 1 ? "" : "s"}.`;
      } catch (e) { s.msg = e.message || String(e); }
      s.exporting = false; this._render();
    }
    async _airWatchStop(key, close) {
      const s = this._airLiveState(key);
      if (close) s.open = false;
      const running = s.status === "running";
      if (running) { s.status = "stopped"; s.detached = true; }
      this._render();
      if (!running) return;
      try {
        const r = await this._hass.callWS({ type: "radioha/gateway/watch", key, action: "stop", client: this._airClient });
        // Other people may still be watching: the radio stays where it is for them.
        s.others = r.watch?.status === "running" ? r.watch.viewers || [] : [];
      } catch (e) { s.msg = e.message || String(e); }
      this._render();
    }
    _airLeave() {
      // Leaving the Airtime tab: end the watches this panel has open, so a parked radio goes back to receiving.
      if (this._airAnim) { clearInterval(this._airAnim); this._airAnim = null; }
      for (const [key, s] of this._airLive) {
        if (!s.open || s.status !== "running") continue;
        s.status = "stopped"; s.detached = true;
        this._hass?.callWS({ type: "radioha/gateway/watch", key, action: "stop", client: this._airClient }).catch(() => {});
      }
    }
    _airWatchButton(g, c, mhz) {
      // mhz null = the channel the radio receives on.
      const admin = this._hass?.user?.is_admin !== false, own = this._airOwnChannel(g, mhz);
      if (this._airLive.get(g.key)?.open) return "";
      const label = mhz == null ? "Watch receive channel live" : `Watch ${mhz.toFixed(3)} MHz live`;
      const why = !g.watch_supported ? "Needs the updated gateway firmware." : !admin ? "Needs an administrator."
        : own ? "This is the receive channel: packets keep being decoded and each one names its burst."
        : "Interrupts reception: the radio parks here and hears none of its devices until you stop.";
      const ask = this._airConfirm?.key === g.key && (this._airConfirm.mhz ?? null) === (mhz ?? null) ? this._airConfirm : null;
      const what = mhz == null ? "the receive channel" : `${mhz.toFixed(3)} MHz`;
      const pop = !ask ? "" : `<div class="air-confirm" role="alertdialog" aria-label="Confirm live view"><strong>${ask.inUse ? "This radio is in use" : `Watch ${what} live?`}</strong>
        ${ask.inUse ? esc(ask.text) : `This interrupts reception. ${esc(g.name)} leaves ${Number.isFinite(Number(c.frequency)) ? Number(c.frequency).toFixed(3) + " MHz" : "its channel"} and hears none of its devices until you stop or leave the view. Anything they send meanwhile is missed${Number(g.devices_heard) ? ` (${g.devices_heard} devices heard recently)` : ""}.`}
        <div class="row">${ask.inUse ? `<button class="btn" data-air-confirm="join">Join their view</button><button class="btn ghost" data-air-confirm="start">End theirs and watch ${what}</button>`
          : `<button class="btn" data-air-confirm="start">Interrupt reception and watch</button><button class="btn ghost" data-air-confirm="never" title="Start now and skip this warning in this browser from now on">Don't ask again</button>`}<button class="btn ghost" data-air-confirm="cancel">Cancel</button></div></div>`;
      const reset = !own && this._airSkipWarning() ? `<button class="air-link" data-air-warn-reset>Ask me first again</button>` : "";
      return `<div class="air-watch">${pop}<button class="${mhz == null ? "chip" : "btn"}" data-air-watch="${mhz == null ? "" : mhz}" ${g.watch_supported && admin ? "" : "disabled"}>${label}</button><span class="note">${why}${reset}</span></div>`;
    }
    _airLiveHtml(g, s, c) {
      const running = s.status === "running", f = s.watchMhz ?? Number(c.frequency);
      const labels = { starting: "Starting…", running: "Live", ended: "Ended", stopped: "Stopped", cancelled: "Cancelled by the gateway", radio_error: "Radio error", rejected: "Not started",
        replaced: `Ended: ${s.replacedBy || "another user"} switched this radio to another channel` };
      const admin = this._hass?.user?.is_admin !== false, me = this._hass?.user?.name;
      const mode = s.listening == null ? "" : s.listening
        ? "This is the channel the radio receives on. Packets keep being decoded, and each one names its burst."
        : `<span class="air-warn">Reception is interrupted: ${esc(g.name)} is parked on this channel and hears none of its devices until everyone watching stops or leaves this view.</span>`;
      const cap = s.capture || "off";
      const capture = s.listening === false && g.capture_supported && admin ? `<div class="air-capture"><span class="k">Pulse capture</span>
          ${[["off", "Off"], ["ook", "On/off keying"], ["fsk", "Frequency-shift keying"]].map(([v, t]) => `<button class="chip ${cap === v ? "on" : ""}" data-air-capture="${v}">${t}</button>`).join("")}
          <span class="note">${cap === "off" ? "Experimental. Records the edge timings of each burst on this channel, to try in rtl_433."
            : `Recording each burst's edge timings with a wider filter (203 kHz). <b data-air-live-captures>0</b> captured. Use Export capture, then run rtl_433 on pulses.ook.`}</span></div>` : "";
      const people = running ? (s.viewers || []).filter((name) => name !== me) : s.others || [];
      const shared = people.length ? `<div class="note">${running ? "Also watching" : "Still watching, so the radio stays on this channel"}: ${people.map(esc).join(", ")}.${running && s.startedBy && s.startedBy !== me ? ` Started by ${esc(s.startedBy)}.` : ""}</div>` : "";
      const action = running ? (admin ? `<button class="btn" data-air-live-stop>Stop</button>` : `<button class="chip" data-air-live-back>Close</button>`)
        : `${admin ? `<button class="btn" data-air-live-resume ${s.status === "starting" ? "disabled" : ""}>${s.status === "starting" ? "Starting…" : "Resume"}</button>` : ""}<button class="chip" data-air-live-back>Close</button>`;
      return `<div class="live-head">
          <div class="live-title"><small>Live</small>${Number.isFinite(f) ? f.toFixed(3) + " MHz" : "Receive channel"}<span>${esc(g.name)}${s.radio ? " · " + esc(s.radio) : ""}</span></div>
          <div class="sp"></div><span class="live-pill ${running ? "on" : ""}">${esc(labels[s.status] || s.status || "")}</span>
          <button class="chip" data-air-live-export ${s.exporting || !s.id ? "disabled" : ""} title="Download the frames, bursts and signal level of this live view as a zip file, with a Wireshark capture">${s.exporting ? "Exporting…" : "Export capture"}</button>${action}</div>
        ${s.msg ? `<div class="msg err" role="status">${esc(s.msg)}</div>` : ""}${s.exported ? `<div class="note" role="status">${esc(s.exported)}</div>` : ""}
        ${mode ? `<div class="note">${mode}</div>` : ""}${shared}${capture}
        <div class="spec-wrap live-wrap"><canvas data-air-live-canvas role="img" aria-label="Signal level over the last 60 seconds"></canvas>
          <div class="note">Last 60 seconds. Green: strongest signal in each slice. Grey line: average. Dashed line: burst threshold, 8 dB above the noise floor. Blue dots are packets RadioHA decoded. Amber dots are frames in a format RadioHA knows that did not decode, such as a failed checksum. Red dots are other signals.</div></div>
        <div class="live-tiles">
          <div class="tile"><div class="k">Airtime busy</div><div class="v" data-air-live-busy>—</div><div class="live-meter"><i data-air-live-meter></i></div></div>
          <div class="tile"><div class="k">Noise floor</div><div class="v" data-air-live-floor>—</div></div>
          <div class="tile"><div class="k">Bursts / min</div><div class="v" data-air-live-rate>—</div></div></div>
        <div class="tile live-bursts"><div class="k">Recent bursts</div><div class="live-list" data-air-live-bursts></div></div>`;
    }
    _airLiveDraw() {
      const box = this.shadowRoot.getElementById("airtime"), cv = box.querySelector("[data-air-live-canvas]");
      const s = this._airLive.get(this._airGw);
      if (!cv || !s) return;
      const now = this.now(), st = s.stats || {};
      const put = (sel, html) => { const el = box.querySelector(sel); if (el && el._markup !== html) { el.innerHTML = html; el._markup = html; } };
      put("[data-air-live-busy]", st.busy != null ? `${st.busy.toFixed(st.busy < 10 ? 1 : 0)}<small>%</small>` : "—");
      put("[data-air-live-floor]", st.floor != null ? `${st.floor.toFixed(0)}<small>dBm</small>` : "—");
      put("[data-air-live-captures]", String(st.captures || 0));
      put("[data-air-live-rate]", st.bursts_per_min != null ? String(Math.round(st.bursts_per_min)) : "—");
      const meter = box.querySelector("[data-air-live-meter]");
      if (meter) { meter.style.width = `${Math.min(100, st.busy || 0)}%`; meter.className = st.busy >= 50 ? "bad" : st.busy >= 20 ? "warn" : ""; }
      const near = this._airOccupants().find((o) => Math.abs(o.f - s.watchMhz) <= Math.max(o.bw / 2, 0.03));
      const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour12: false });
      put("[data-air-live-bursts]", s.bursts.length ? `<div class="b head"><span>Time</span><span>Signal</span><span>Size</span><span>Length</span><span>Source</span></div>` + s.bursts.map((b) => {
        const known = b.bytes != null, failed = !known && b.failed > 0;
        const formats = { lutron_caseta: "Lutron Caséta", wirelesstag: "WirelessTag", makerfabs: "Makerfabs LoRa" };
        const reasons = { checksum: "failed checksum", framing: "broken framing", pairing: "pairing packet, not decoded", cut_short: "signal ended early", timeout: "no valid end found" };
        const src = known ? esc(b.source || b.summary || b.protocol || "Decoded packet") + (b.source && b.summary ? `<small>${esc(b.summary)}</small>` : "")
          : failed ? `${esc(formats[b.protocol] || b.protocol || "Known")} format, not decoded<small>${esc(reasons[b.reason] || b.reason || "")}${b.failed > 1 ? ` ×${b.failed}` : ""}</small>`
          : near ? `Unknown signal<small>near ${esc(near.n)}</small>` : "Unknown signal";
        const pulses = b.pulses ? `<small>${b.pulses} pulses captured</small>` : "";
        return `<div class="b ${known ? "mine" : failed ? "failed" : "other"}"><span>${clock(b.t)}</span><span>${b.peak != null ? Math.round(b.peak) + " dBm" : "—"}</span>
          <span>${known ? `${b.bytes} B${b.packets > 1 ? ` ×${b.packets}` : ""}` : '<i class="dim">—</i>'}</span>
          <span>${b.ms != null ? `${Math.max(b.ms, 10)} ms` : '<i class="dim">weak</i>'}</span><span class="src">${src}${pulses}</span></div>`;
      }).join("") : `<div class="note">${s.status === "running" ? "Listening… no bursts yet." : "No bursts were recorded."}</div>`);

      const w = cv.clientWidth, h = cv.clientHeight || 230, dpr = window.devicePixelRatio || 1;
      if (!w) return;
      if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
      const ctx = cv.getContext("2d"), css = getComputedStyle(box), color = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
      const ok = color("--ok", "#2ecc71"), warn = color("--warn", "#f5a623"), bad = color("--bad", "#ff5252"), acc = color("--acc", "#1f8fff");
      const mut = color("--mut", "#9aa4b2"), line = color("--line", "rgba(128,128,128,.3)");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
      const L = 44, R = 10, T = 10, B = 22, pw = w - L - R, ph = h - T - B, span = 60;
      const end = s.status === "running" || !s.points.length ? now : s.points[s.points.length - 1][0];
      const pts = s.points.filter((p) => p[0] >= end - span && p[0] <= end + 1);
      let top = -60, bot = st.floor != null ? Math.floor((st.floor - 6) / 10) * 10 : -120;
      for (const p of pts) if (p[1] + 5 > top) top = Math.ceil((p[1] + 5) / 10) * 10;
      bot = Math.min(bot, top - 40);
      const X = (t) => L + (1 - (end - t) / span) * pw;
      const Y = (v) => T + (1 - (Math.max(bot, Math.min(top, v)) - bot) / (top - bot)) * ph;
      ctx.font = "10px sans-serif"; ctx.lineWidth = 1; ctx.textBaseline = "middle";
      for (let v = bot; v <= top; v += top - bot > 60 ? 20 : 10) {
        ctx.strokeStyle = line; ctx.beginPath(); ctx.moveTo(L, Y(v) + 0.5); ctx.lineTo(w - R, Y(v) + 0.5); ctx.stroke();
        ctx.fillStyle = mut; ctx.textAlign = "right"; ctx.fillText(String(v), L - 6, Y(v));
      }
      ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
      for (let a = 0; a <= span; a += 15) ctx.fillText(a ? `−${a} s` : "now", Math.min(w - R - 10, Math.max(L + 14, X(end - a))), h - 6);
      // One column per pixel: the strongest level and the average of the bins that fall in it.
      const n = Math.max(1, Math.floor(pw)), peak = new Float32Array(n).fill(NaN), sum = new Float32Array(n), cnt = new Uint16Array(n);
      for (const p of pts) {
        const i = Math.min(n - 1, Math.max(0, Math.floor(X(p[0]) - L)));
        if (!(peak[i] >= p[1])) peak[i] = p[1];
        sum[i] += p[2]; cnt[i]++;
      }
      for (let i = 1, gap = 0; i < n; i++) {                   // bridge short gaps between bins
        if (cnt[i]) gap = 0;
        else if (cnt[i - 1] && ++gap <= 6) { peak[i] = peak[i - 1]; sum[i] = sum[i - 1] / cnt[i - 1]; cnt[i] = 1; }
      }
      const base = T + ph;
      const loud = (i) => st.threshold != null && peak[i] >= st.threshold;
      ctx.strokeStyle = ok;
      for (const strong of [false, true]) {                    // noise stays faint, bursts stand out
        ctx.globalAlpha = strong ? 0.95 : 0.3; ctx.beginPath();
        for (let i = 0; i < n; i++) if (cnt[i] && loud(i) === strong) { ctx.moveTo(L + i + 0.5, base); ctx.lineTo(L + i + 0.5, Y(peak[i])); }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      ctx.strokeStyle = mut; ctx.beginPath();
      for (let i = 0, pen = false; i < n; i++) {
        if (!cnt[i]) { pen = false; continue; }
        const y = Y(sum[i] / cnt[i]);
        if (pen) ctx.lineTo(L + i + 0.5, y); else ctx.moveTo(L + i + 0.5, y);
        pen = true;
      }
      ctx.stroke();
      if (st.threshold != null && st.threshold > bot && st.threshold < top) {
        ctx.strokeStyle = warn; ctx.setLineDash([5, 4]); ctx.beginPath(); ctx.moveTo(L, Y(st.threshold)); ctx.lineTo(w - R, Y(st.threshold)); ctx.stroke(); ctx.setLineDash([]);
      }
      for (const b of s.bursts) {
        const t = b.t + (b.ms || 0) / 2000;
        if (t < end - span || t > end || b.peak == null) continue;
        ctx.fillStyle = b.bytes != null ? acc : b.failed > 0 ? warn : bad;
        ctx.beginPath(); ctx.arc(X(t), Math.max(T + 4, Y(b.peak)), 3.2, 0, 2 * Math.PI); ctx.fill();
      }
      ctx.strokeStyle = line; ctx.beginPath(); ctx.moveTo(L, base + 0.5); ctx.lineTo(w - R, base + 0.5); ctx.stroke();
    }
    _renderAirtime(now) {
      if (this._tab !== "airtime") { this._airLeave(); return; }
      const r = this.shadowRoot, box = r.getElementById("airtime");
      const ae = r.activeElement, editing = ae && box.contains(ae) && (ae.tagName === "INPUT" || ae.tagName === "SELECT");
      const gws = [...this._gateways.values()];
      if (!gws.length) { box.innerHTML = `<div class="empty">No gateway has reported yet.</div>`; return; }
      const scannable = gws.filter((x) => this._scanSupported(x));
      if (!this._airGw || !this._gateways.has(this._airGw)) this._airGw = (scannable[0] || gws[0]).key;
      const g = this._gateways.get(this._airGw), c = this._gwConfig(g), supported = this._scanSupported(g);
      if (supported && !this._scanLoading.has(g.key) && !this._scanMsg.has(g.key)) {
        const sc = g.spectrum_scan, done = sc && sc.status !== "running" && this._scanSeen.get(g.key) !== sc.id;
        if (!this._scanData.has(g.key) || done) this._loadSpectrum(g.key);
      }
      const data = this._scanData.get(g.key), metric = this._airMetric, scan = g.spectrum_scan || data?.scan;
      const lv = this._airLive.get(g.key), liveOpen = !!lv?.open;
      const ask = this._airConfirm?.key === g.key ? this._airConfirm : null;
      if (liveOpen && lv.status === "running" && !lv.busy && !document.hidden && lv.expires - now < 25) this._airWatch(g.key, lv.mhz, true);
      const canScan = this._hass?.user?.is_admin !== false && supported;
      const range = this._scanRange(g), { min_mhz, max_mhz } = this._scanProfile(g);
      const statuses = { running: "Scanning", completed: "Scan complete", partial: "Partial results", cancelled: "Scan cancelled", radio_error: "Radio error", timed_out: "Scan timed out", rejected: "Scan rejected" };
      const gwChips = gws.map((x) => `<button class="chip ${x.key === this._airGw ? "on" : ""}"${this._scanSupported(x) ? "" : ' title="Scanning not supported by this firmware yet"'} data-air-gw="${esc(x.key)}">${esc(x.name)}</button>`).join("");
      const metricChips = [["busy", "Busy %"], ["mean", "Mean dBm"], ["peak", "Peak dBm"]].map(([m, l]) => `<button class="chip ${metric === m ? "on" : ""}" data-air-metric="${m}">${l}</button>`).join("");
      const radios = { ...data?.radios };
      const live = this._scanLive.get(g.key);
      const hasLiveRows = live && scan && live.scan.id === scan.id &&
        (data?.scan?.id !== scan.id || live.scan.received >= data.scan.received);
      const updated = hasLiveRows ? live : data;
      const sweep = scan?.status === "running" && Number.isFinite(scan.start_mhz) ? scan : null;
      const me = this._hass?.user?.name;
      const watching = g.watch?.status === "running" && (g.watch.viewers || []).length > 0 && !(liveOpen && lv.status === "running");
      const watchers = watching ? g.watch.viewers.join(" and ") : "";
      const canRun = this._scanCanRun(g) && this._scanValid(g, range) && !(g.watch?.status === "running" && (g.watch.viewers || []).length);
      const steps = Math.max(1, Math.round((Number(range.end) - Number(range.start)) / 0.05) + 1);
      const sweepSeconds = Number.isFinite(steps) ? Math.max(1, Math.ceil(steps * 0.033)) : 5;
      if (!sweep && hasLiveRows && scan.radio && live.active_rows.length &&
          (data?.scan?.id !== scan.id || data.scan.status === "running")) {
        const rows = new Map((radios[scan.radio] || []).map((row) => [row.mhz, row]));
        live.active_rows.forEach((row) => rows.set(row.mhz, row));
        radios[scan.radio] = [...rows.values()].sort((a, b) => a.mhz - b.mhz);
      }
      const radioNames = Object.keys(radios).filter((rn) => radios[rn]?.length);
      const controls = `
        <p class="note" style="margin-top:0">How busy each slice of the band is, measured by the gateway's own radio. ${supported ? "The radio briefly pauses reception during a sweep." : ""} Move across the chart to line up a frequency, then click to pin it.</p>
        <div class="air-head"><div class="air-gws">${gwChips}</div><div class="sp"></div>${supported ? `<div class="air-gws">${metricChips}</div>` : ""}</div>
        ${!supported ? `<div class="tile"><div class="k">${esc(g.name)} can't be swept yet</div><div class="note">${g.lorawan ? "The SX1302's spectrum scan requires a separate SX1261 radio." : "This gateway doesn't expose a spectrum scan service."}</div></div>`
          : canScan ? `<div class="scan-range">
              <label>Start (MHz)<input type="number" min="${min_mhz}" max="${max_mhz}" step="0.05" value="${esc(range.start)}" data-air-field="start"></label>
              <label>End (MHz)<input type="number" min="${min_mhz}" max="${max_mhz}" step="0.05" value="${esc(range.end)}" data-air-field="end"></label>
              <button class="btn" data-air-run ${canRun ? "" : "disabled"}>Run sweep</button></div>
              <div class="air-warn">A sweep interrupts reception: ${esc(g.name)} hears none of its devices for about ${sweepSeconds} s while it steps across the band.</div>
              <div class="note">50 kHz steps, up to 8 MHz wide.${Number(c.ack_slot) > 0 ? " Disarm ACKs to scan." : ""}${data ? ` ${esc(data.bandwidth_khz)} kHz filter · busy ≥ ${esc(data.busy_dbm)} dBm.` : ""}</div>
              ${watching ? `<div class="air-warn">${esc(watchers)} ${g.watch.viewers.length > 1 ? "are" : "is"} watching ${Number(g.watch.mhz).toFixed(3)} MHz live on this radio. A sweep has to wait until that view is closed.</div>` : ""}`
            : `<div class="note">Running a sweep needs an admin and gateway firmware with spectrum sampling.</div>`}
        ${supported && !liveOpen ? (watching
          ? `<div class="air-watch"><button class="chip" data-air-live-open>Join the live view of ${Number(g.watch.mhz).toFixed(3)} MHz</button><span class="note">Started by ${esc(g.watch.started_by || "someone")}. Joining does not disturb it.</span></div>`
          : this._airWatchButton(g, c, null)) : ""}`;
      const progress = scan ? `${statuses[scan.status] || scan.status}${scan.status === "running" && scan.started_by && scan.started_by !== me ? ` (started by ${scan.started_by}) · reception interrupted` : ""} · ${scan.received} / ${scan.total} frequencies${sweep ? ` · ${sweep.frequency_mhz.toFixed(3)} MHz` : ""}` : "";
      const references = min_mhz >= 902 && max_mhz <= 928 ? `<div class="note"><strong>US 900 MHz references</strong><br>
        Z-Wave uses 908.42 and 916 MHz. Z-Wave Long Range uses 912 and 920 MHz.<br>
        LoRaWAN US915 uses 902.3–914.9 MHz uplink centers and 923.3–927.5 MHz downlink centers.<br>
        Wi-Fi HaLow can occupy MHz-wide channels. Wi-SUN utility networks and UHF RFID readers can hop across 902–928 MHz. Identify the source with a packet or waveform capture.</div>` : "";
      const liveMarkup = liveOpen ? `<div class="live-drop">${this._airLiveHtml(g, lv, c)}</div>` : "";
      const results = !supported ? "" : `${this._scanMsg.has(g.key) ? `<div class="msg err" role="status">${esc(this._scanMsg.get(g.key))}</div>` : ""}
        ${sweep ? this._spectrumBlock(updated?.scan?.id === sweep.id ? updated.active_rows || [] : [], g, c, sweep.radio || "", now, sweep)
          : radioNames.length ? radioNames.map((rn) => this._spectrumBlock(radios[rn], g, c, rn, now)).join("")
          : `<div class="note">${this._scanLoading.has(g.key) ? "Loading scan history…" : "No measurements yet — run a sweep to chart the band."}</div>`}`;
      if (!box.querySelector("[data-air-live]")) {
        box.innerHTML = '<div data-air-controls></div><div class="msg" data-air-progress role="status"></div><div data-air-results></div><div data-air-live></div><div data-air-refs></div>';
        this._airControlsMarkup = this._airResultsMarkup = this._airLiveMarkup = this._airRefsMarkup = null;
      }
      if (liveMarkup !== this._airLiveMarkup) {
        const drop = box.querySelector("[data-air-live]"), opening = !this._airLiveMarkup && liveMarkup;
        drop.innerHTML = liveMarkup; this._airLiveMarkup = liveMarkup;
        if (opening) requestAnimationFrame(() => drop.scrollIntoView({ block: "nearest", behavior: "smooth" }));
      }
      if (references !== this._airRefsMarkup) { box.querySelector("[data-air-refs]").innerHTML = references; this._airRefsMarkup = references; }
      if (!editing && controls !== this._airControlsMarkup) {
        box.querySelector("[data-air-controls]").innerHTML = controls;
        this._airControlsMarkup = controls;
      }
      const button = box.querySelector("[data-air-run]");
      if (button) button.disabled = !canRun;
      const status = box.querySelector("[data-air-progress]");
      status.hidden = !supported || !progress;
      if (status.textContent !== progress) status.textContent = progress;
      if (results !== this._airResultsMarkup) {
        box.querySelector("[data-air-results]").innerHTML = results;
        this._airResultsMarkup = results;
        this._airCursor();
      }
      const animate = liveOpen && lv.status === "running";
      if (animate && !this._airAnim) {
        this._airAnim = setInterval(() => { if (this._tab === "airtime" && !document.hidden) this._airLiveDraw(); }, 125);
      } else if (!animate && this._airAnim) { clearInterval(this._airAnim); this._airAnim = null; }
      if (liveOpen) this._airLiveDraw();
    }
    _compatibleGateways(tech) {
      return [...this._gateways.values()].filter((g) => {
        if (g.supported_protocols) return g.supported_protocols.includes(tech);
        const c = this._gwConfig(g);
        return c.protocol === tech || Object.values(g.radios || {}).some((r) => r.protocol === tech)
          || (c.configurable && g.protocols?.[tech]);
      });
    }
    _pairClick(button) {
      const p = this._pair;
      if (!p) return;
      const value = button.dataset.value;
      switch (button.dataset.pair) {
        case "close": this._pair = null; this.shadowRoot.getElementById("pair").close(); return;
        case "tech": this._pair = { step: value === "other" ? "other" : "gateway", tech: value }; break;
        case "gateway": {
          const gateway = this._gateways.get(value);
          Object.assign(p, { step: "instructions", gateway: value || null,
            started: gateway && (p.tech === "esphome_radio" || this._gwConfig(gateway).protocol === p.tech) ? this.now() : null });
          break;
        }
        case "back":
          if (p.step === "approve_join" || p.step === "register_join") this._pair = { step: "instructions", tech: p.tech, gateway: p.gateway };
          else this._pair = p.step === "instructions" ? { step: "gateway", tech: p.tech } : { step: "tech" };
          break;
        case "join": {
          const join = this._joins.find((j) => j.gateway === p.gateway && j.dev_eui === value && j.status === "pending");
          if (!join) return;
          this._pair = { step: "approve_join", tech: p.tech, gateway: p.gateway, join };
          this._renderPair();
          this._loadJoinProfiles();
          return;
        }
        case "register":
          this._pair = { step: "register_join", tech: p.tech, gateway: p.gateway };
          this._renderPair();
          this._loadJoinProfiles();
          return;
        case "sc_tune": this._scTune(p.gateway); return;
        case "watch": p.started = this.now(); break;
        case "settings":
          this._pair = null; this.shadowRoot.getElementById("pair").close(); this._tab = "gateways"; this._gwToggleConfig(p.gateway, true); this._render();
          [...this.shadowRoot.querySelectorAll(".gw")].find((g) => g.dataset.g === p.gateway)?.scrollIntoView({ block: "start" });
          return;
        case "device":
          this._pair = null; this.shadowRoot.getElementById("pair").close(); this._sel = value; this._selCand = null; this._tab = "devices"; this._drawerKey = null; this._render(); return;
      }
      this._renderPair();
    }
    _gatewayJoins(gateway) {
      return this._joins.filter((j) => j.gateway === gateway && (j.status !== "pending" || this.now() - j.seen_at < 3600));
    }
    _joinHtml(p, g) {
      if (p.step === "register_join") return `<p>Enter the identifiers from the device's label or box. It joins the first time it asks; no button press has to be caught.</p>
        <form data-join-register class="cfg" autocomplete="off">
          <label for="reg-dev-eui">DevEUI</label><input id="reg-dev-eui" name="dev_eui" class="mono" type="text" maxlength="40" autocapitalize="off" spellcheck="false" required>
          <label for="reg-join-eui">JoinEUI (AppEUI), optional</label><input id="reg-join-eui" name="join_eui" class="mono" type="text" maxlength="40" autocapitalize="off" spellcheck="false">
          <div class="note">Leave empty to accept whichever JoinEUI the device sends.</div>
          <label for="reg-app-key">AppKey</label><input id="reg-app-key" name="app_key" class="mono" type="text" maxlength="80" autocomplete="off" autocapitalize="off" spellcheck="false" required>
          <div class="note">16 characters for each EUI and 32 for the key (0–9, A–F). Spaces, colons and dashes are allowed.</div>
          <div class="msg err" role="status" data-join-error hidden></div>
          <label for="join-profile-search">Find a profile</label>
          <input id="join-profile-search" type="search" placeholder="Manufacturer, model, or SKU">
          <label for="join-device-profile">Device profile</label>
          <select id="join-device-profile" name="profile"><option value="">Generic LoRaWAN</option></select>
          <div class="note" data-join-profiles-status role="status">Loading profiles…</div>
          <div data-join-deployment-notes></div>
          <div class="wt-actions"><button class="btn" type="submit">Add device</button></div></form>`;
      if (p.step === "approve_join") return `<p>Verify the DevEUI against the sensor label, then enter its AppKey.</p>
        <div class="kv"><span>DevEUI</span><span class="mono">${esc(p.join.dev_eui)}</span><span>JoinEUI</span><span class="mono">${esc(p.join.join_eui)}</span></div>
        ${p.join.manufacturer_hint ? `<p class="note">The DevEUI prefix suggests ${esc(p.join.manufacturer_hint)}. Check the label or device app for the model.</p>` : ""}
        <form data-join-approval class="cfg" autocomplete="off" novalidate>${p.join.open_key ? `<div class="msg" role="note"><b>Open key.</b> This device uses the shared open key, so there is no key to enter. Anyone in radio range could read or fake its readings: fine for a sensor, not for something that controls anything.</div>` : `<label for="lorawan-app-key">AppKey</label>
          <input id="lorawan-app-key" class="mono" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" required aria-describedby="lorawan-app-key-format lorawan-app-key-error">
          <div class="note" id="lorawan-app-key-format">Enter the device’s 32-character Application Key (0–9, A–F). Spaces, colons and dashes are allowed.</div>`}
          <div class="msg err" id="lorawan-app-key-error" role="status" data-join-error hidden></div>
          <label for="join-profile-search">Find a profile</label>
          <input id="join-profile-search" type="search" value="${esc(p.join.manufacturer_hint || "")}" placeholder="Manufacturer, model, or SKU">
          <label for="join-device-profile">Device profile</label>
          <select id="join-device-profile" name="profile"><option value="">Generic LoRaWAN</option></select>
          <div class="note" data-join-profiles-status role="status">Loading profiles…</div>
          <div data-join-deployment-notes></div>
          <div class="wt-actions"><button class="btn" type="submit">Accept join</button></div></form>`;
      const rows = this._gatewayJoins(p.gateway);
      const canApprove = this._hass?.user?.is_admin === true;
      const labels = { pending: "Pending approval", ready: "Approved. Press the sensor’s User button to send a fresh request.",
        waiting_uplink: "Join Accept queued. Waiting for the sensor’s first uplink.", joined: "Joined. Sensor uplink verified." };
      return `<p>${g ? esc(g.name) : "LoRaWAN gateway"}${g?.lorawan ? ` · ${esc(g.lorawan.channel_plan)}` : ""}</p>
        ${!canApprove ? `<p class="note">A Home Assistant administrator can approve join requests.</p>` : ""}
        <div class="pair-options" aria-label="LoRaWAN join requests">${rows.map((j) => {
          const name = `<b class="mono">${esc(j.dev_eui)}</b>`;
          if (j.status === "pending" && canApprove) return `<button data-pair="join" data-value="${esc(j.dev_eui)}">${name}<small>${j.manufacturer_hint ? `Possible ${esc(j.manufacturer_hint)} · ` : ""}Pending approval${j.open_key ? " · open key, no key needed" : ""} · ${esc(j.rssi)} dBm</small></button>`;
          return `<div class="cfg">${name}<div class="msg" role="status">${esc(labels[j.status])}${j.error ? ` ${esc(j.error)}` : ""}</div>${j.key_origin === "exchange" ? `<div class="note">Private key, agreed over the air. The open key is no longer accepted from this device.</div>` : j.open_key ? `<div class="note">Open key. A node with key exchange on replaces it with a private key within a minute of joining.</div>` : ""}</div>`;
        }).join("") || `<p class="note">Press the sensor’s User button to capture a join request.</p>`}</div>
        ${canApprove ? `<div class="wt-actions"><button class="chip" data-pair="register">Add a device from its label</button></div>` : ""}`;
    }
    async _scTune(key) {
      const p = this._pair;
      if (!key || p?.scTuning) return;
      p.scTuning = true;
      this._renderPair();
      try {
        await this._hass.callWS({ type: "radioha/gateway/configure", key, protocol: "lorawan_sc" });
      } catch (e) {
        window.alert(e.message || "Could not switch the gateway to the single YoLink Compatible channel.");
      } finally {
        if (this._pair === p) { p.scTuning = false; this._renderPair(); }
      }
    }
    _singleChannelHtml(p, g) {
      const c = g ? this._gwConfig(g) : null;
      const onChannel = c && c.protocol === "lorawan_sc";
      const freq = c && onChannel ? c.frequency : "910.3";
      const tune = !g ? "" : onChannel
        ? `<div class="msg" role="note"><b>${esc(g.name)}</b> is listening on ${esc(freq)} MHz (SF7, single channel).</div>`
        : `<div class="note">${esc(g.name)} is set to another system. Point it at the single YoLink Compatible channel to hear these devices.</div>
           <div class="wt-actions"><button class="btn" data-pair="sc_tune">Listen on 910.3 MHz (single channel)</button></div>`;
      const added = p.added ? `<div class="msg" role="status"><b>${esc(p.added)}</b> added. It will appear once it is heard on the channel.</div>` : "";
      const adopted = p.adopted ? `<div class="msg ok" role="status"><b>${esc(p.adopted.dev_eui)}</b> adopted${p.adopted.dev_addr ? ` as DevAddr <span class="mono">${esc(p.adopted.dev_addr)}</span>` : ""}. RadioHA decrypts its uplinks from now on.</div>` : "";
      const picked = p.addr ? `<div class="msg" role="note">You picked the device heard at DevAddr <span class="mono">${esc(p.addr)}</span>. Get its keys, then paste below to adopt — RadioHA matches the key to an uplink it already heard.</div>` : "";
      return `<p>Add a device by its session keys. It never joins; RadioHA decrypts its uplinks from the first one it hears, and never asks it to change rate or channel.</p>
        ${picked}${tune}${added}${adopted}
        <div class="wt-actions"><a class="btn" href="https://sweitzja.github.io/radioha/yolink/?ha=1" target="_blank" rel="noopener noreferrer">Retrieve keys (opens the key tool)</a></div>
        <form data-abp-adopt class="cfg" autocomplete="off">
          <label for="abp-adopt-config">Paste YoLink-Compatible config</label>
          <textarea id="abp-adopt-config" name="config" class="mono" rows="4" autocapitalize="off" spellcheck="false" placeholder='{"radioha":"yolink-compatible", ...}'></textarea>
          <div class="note">Paste the configuration the key tool copied. RadioHA matches it against an uplink it has already heard to learn the address, so the device must have reported at least once (it sends on motion or on a timer). The config carries no address.</div>
          <div class="msg" role="status" data-abp-adopt-msg hidden></div>
          <div class="wt-actions"><button class="btn" type="submit">Adopt from pasted config</button></div></form>
        <form data-abp-register class="cfg" autocomplete="off">
          <h5>Or enter the keys by hand</h5>
          <label for="abp-dev-eui">DevEUI</label><input id="abp-dev-eui" name="dev_eui" class="mono" type="text" maxlength="40" autocapitalize="off" spellcheck="false" required>
          <div class="msg" role="note" id="abp-yolink-hint" hidden><b>YoLink Compatible device.</b> It is ABP and never joins, so RadioHA holds its session keys and decrypts from the first uplink. For YoLink Compatible the NwkSKey and AppSKey are both the AppKey.</div>
          <label for="abp-dev-addr">DevAddr</label><input id="abp-dev-addr" name="dev_addr" class="mono" type="text" maxlength="20" autocapitalize="off" spellcheck="false" value="${esc(p.addr || "")}" required>
          <label for="abp-nwk-key">NwkSKey</label><input id="abp-nwk-key" name="nwk_key" class="mono" type="text" maxlength="80" autocomplete="off" autocapitalize="off" spellcheck="false" required>
          <label for="abp-app-key">AppSKey</label><input id="abp-app-key" name="app_key" class="mono" type="text" maxlength="80" autocomplete="off" autocapitalize="off" spellcheck="false" required>
          <div class="note">8 characters for the DevAddr and 32 for each session key (0–9, A–F). Spaces, colons and dashes are allowed. For YoLink Compatible, enter the AppKey as both session keys.</div>
          <label for="abp-join-eui">DevEUI’s JoinEUI (AppEUI), optional</label><input id="abp-join-eui" name="join_eui" class="mono" type="text" maxlength="40" autocapitalize="off" spellcheck="false">
          <div class="msg err" role="status" data-join-error hidden></div>
          <div class="wt-actions"><button class="btn" type="submit">Add device</button></div></form>
        <div class="note disclaimer">YoLink is a trademark of YoSmart, Inc.; RadioHA is not affiliated with or endorsed by YoSmart. “YoLink Compatible” refers to radio interoperability only.</div>`;
    }
    async _registerAbp(form) {
      const p = this._pair, f = form.elements, error = form.querySelector("[data-join-error]"), button = form.querySelector('button[type="submit"]');
      if (p?.tech !== "lorawan_sc" || p.saving) return;
      p.saving = button.disabled = true;
      error.hidden = true;
      try {
        const result = await this._hass.callWS({ type: "radioha/lorawan/device/register_abp", dev_eui: f.dev_eui.value,
          dev_addr: f.dev_addr.value, nwk_key: f.nwk_key.value, app_key: f.app_key.value, join_eui: f.join_eui.value || null });
        f.nwk_key.value = f.app_key.value = "";
        if (this._pair !== p) return;
        this._joins = result.devices;
        this._pair = { step: "instructions", tech: p.tech, gateway: p.gateway, added: f.dev_eui.value };
        this._renderPair();
      } catch (e) {
        error.textContent = e.message || "Could not add the device.";
        error.hidden = false;
      } finally { p.saving = button.disabled = false; }
    }
    async _adoptByKey(form) {
      // Paste the key tool's config packet. The backend matches its AppKey to a heard uplink's MIC to recover the DevAddr.
      const p = this._pair, f = form.elements;
      const msg = form.querySelector("[data-abp-adopt-msg]"), button = form.querySelector('button[type="submit"]');
      if (p?.tech !== "lorawan_sc" || p.adopting) return;
      const show = (text, ok) => { msg.textContent = text; msg.className = `msg ${ok ? "ok" : "err"}`; msg.hidden = false; };
      const raw = (f.config.value || "").trim();
      if (!raw) { show("Paste the configuration the key tool copied.", false); return; }
      let packet;
      try { packet = JSON.parse(raw); } catch (e) { show("That is not the config the key tool copies. Use Retrieve keys, copy there, then paste here.", false); return; }
      if (!packet || typeof packet !== "object") { show("That is not the config the key tool copies. Use Retrieve keys, copy there, then paste here.", false); return; }
      // Never surface the key hex: pull only the fields we forward, trimming separators.
      const devEui = String(packet.dev_eui || "").replace(/[\s:-]/g, "");
      const appKey = String(packet.app_key || "").replace(/[\s:-]/g, "");
      const appEui = packet.app_eui ? String(packet.app_eui).replace(/[\s:-]/g, "")
        : (packet.join_eui ? String(packet.join_eui).replace(/[\s:-]/g, "") : null);
      const deviceType = packet.device_type ? String(packet.device_type) : null;
      if (!devEui || !appKey) { show("The pasted config is missing its device ID or key. Re-copy it from the key tool.", false); return; }
      p.adopting = button.disabled = true;
      msg.hidden = true;
      try {
        const result = await this._hass.callWS({ type: "radioha/lorawan/device/adopt_by_key",
          app_key: appKey, dev_eui: devEui, device_type: deviceType, app_eui: appEui });
        if (this._pair !== p) return;
        if (result.adopted) {
          f.config.value = "";
          this._joins = result.devices || this._joins;
          this._pair = { step: "instructions", tech: p.tech, gateway: p.gateway, adopted: { dev_eui: result.dev_eui || devEui, dev_addr: result.dev_addr } };
          this._renderPair();
          return;
        }
        show(ADOPT_REASONS[result.reason] || "RadioHA could not adopt this device yet. Wait for it to send an uplink, then try again.", false);
      } catch (e) {
        show(e.message || "Could not adopt the device.", false);
      } finally { p.adopting = false; button.disabled = false; }
    }
    async _loadJoinProfiles() {
      const form = this.shadowRoot.querySelector("[data-join-approval],[data-join-register]");
      const status = form.querySelector("[data-join-profiles-status]");
      try {
        this._profileCatalog = await this._hass.callWS({ type: "radioha/lorawan/profiles" });
        if (form.isConnected) this._fillJoinProfiles(form);
      } catch (err) {
        status.textContent = "Profile library unavailable. You can select a profile after joining.";
      }
    }
    _findProfiles(query) {
      const words = query.toLowerCase().trim().split(/\s+/);
      return (this._profileCatalog || []).filter((p) => {
        const label = `${p.manufacturer} ${p.name} ${p.model} ${p.sku || ""} ${p.description || ""} ${p.deployment_notes || ""}`.toLowerCase();
        return words.every((word) => label.includes(word));
      });
    }
    _fillJoinProfiles(form) {
      if (!this._profileCatalog) return;
      const query = form.querySelector("#join-profile-search").value, profiles = this._findProfiles(query);
      const select = form.elements.profile, selected = select.value;
      const exact = query.trim().toLowerCase();
      const matches = profiles.filter((p) => exact && (p.model.toLowerCase() === exact || p.sku === exact));
      select.innerHTML = '<option value="">Generic LoRaWAN</option>' + profiles.map((p) =>
        `<option value="${esc(p.id)}">${esc(p.manufacturer)} ${esc(p.name)} (${esc(p.model)})</option>`).join("");
      select.value = matches.length === 1 ? matches[0].id : profiles.some((p) => p.id === selected) ? selected : "";
      form.querySelector("[data-join-profiles-status]").textContent = profiles.length ? "" : "No matching profiles.";
      this._showJoinDeploymentNotes(form);
    }
    _showJoinDeploymentNotes(form) {
      const profile = this._profileCatalog?.find((entry) => entry.id === form.elements.profile.value);
      form.querySelector("[data-join-deployment-notes]").innerHTML = this._deploymentNotes(profile?.deployment_notes);
    }
    _clearAppKey() {
      for (const id of ["lorawan-app-key", "abp-nwk-key", "abp-app-key", "abp-adopt-config"]) {
        const input = this.shadowRoot.getElementById(id);
        if (input) input.value = "";
      }
    }
    async _approveJoin(form) {
      const p = this._pair;
      if (p?.step !== "approve_join" || p.saving) return;
      const input = form.querySelector("#lorawan-app-key");
      const button = form.querySelector('button[type="submit"]');
      const error = form.querySelector("[data-join-error]");
      const key = input ? input.value.replace(/[\s:-]/g, "") : null;      // no input: the device uses the open key
      if (input && !/^[0-9a-f]{32}$/i.test(key)) {
        const identifier = key.toUpperCase();
        const eui = identifier === p.join.dev_eui ? "DevEUI" : identifier === p.join.join_eui ? "JoinEUI" : "";
        error.textContent = eui ? `You entered the ${eui}. Copy the device’s 32-character Application Key into AppKey.`
          : "Enter all 32 hexadecimal characters of the device’s Application Key using 0–9 and A–F.";
        error.hidden = false;
        input.setAttribute("aria-invalid", "true");
        input.focus();
        return;
      }
      input?.removeAttribute("aria-invalid");
      p.saving = button.disabled = true;
      error.hidden = true;
      try {
        const approval = await this._hass.callWS({ type: "radioha/lorawan/join/approve", gateway: p.gateway,
          dev_eui: p.join.dev_eui, app_key: key, profile: form.elements.profile.value || null });
        if (input) input.value = "";
        if (this._pair !== p) return;
        this._joins = this._joins.map((j) => j.dev_eui === approval.dev_eui && j.status === "pending" ? approval : j);
        this._pair = { step: "instructions", tech: p.tech, gateway: p.gateway };
        this._renderPair();
      } catch (e) {
        error.textContent = e.message || "Could not approve the join request.";
        error.hidden = false;
      } finally {
        p.saving = button.disabled = false;
      }
    }
    _renderPair() {
      const dialog = this.shadowRoot.getElementById("pair"), p = this._pair;
      if (!dialog || !p) return;
      const info = ADD_TECH[p.tech], g = this._gateways.get(p.gateway);
      const makerfabs = p.tech === "makerfabs", esphomeRadio = p.tech === "esphome_radio";
      const hub = p.tech === "wirelesstag" ? "Tag Manager" : "Caseta Smart Hub";
      let body;
      if (p.step === "tech") body = `<div class="pair-options" aria-label="Device technology">${Object.entries(ADD_TECH).map(([k, t]) => `<button data-pair="tech" data-value="${k}"><b>${esc(t.label)}</b><small>${esc(t.description)}</small></button>`).join("")}<button data-pair="tech" data-value="other"><b>Other technology</b><small>Use a Home Assistant integration</small></button></div>`;
      else if (p.step === "other") body = `<div class="note">Choose the device’s integration in Home Assistant to start pairing.</div><div class="wt-actions"><a href="/config/integrations">Open Devices & services</a></div>`;
      else if (p.step === "gateway") {
        const candidates = this._compatibleGateways(p.tech);
        body = `<p>Select a gateway for ${esc(info.label)}.</p><div class="pair-options">${candidates.map((gw) => {
          const c = this._gwConfig(gw);
          const channel = gw.lorawan ? esc(gw.lorawan.channel_plan) : `${esc(c.frequency)} MHz${c.sync && p.tech === "wirelesstag" ? ` · Sync ${esc(c.sync)}` : ""}`;
          const espnow = c.entities?.espnow_ready || gw.radios?.espnow;
          const link = esphomeRadio ? (espnow ? (c.protocol === "makerfabs" ? "ESP-NOW and raw LoRa" : "ESP-NOW") : "Raw LoRa") : (c.protocol === p.tech ? channel : "Supports this technology · radio needs switching");
          return `<button data-pair="gateway" data-value="${esc(gw.key)}"><b>${esc(gw.name)}</b><small>${link}</small></button>`;
        }).join("") || `<p class="note">No compatible RadioHA gateway has been discovered.</p>`}${makerfabs || esphomeRadio || p.tech === "lorawan" || p.tech === "lorawan_sc" ? "" : `<button data-pair="gateway" data-value=""><b>Pair with the existing ${hub}</b><small>Continue with the manufacturer’s pairing steps</small></button>`}</div>`;
      } else if (p.tech === "lorawan") body = this._joinHtml(p, g);
      else if (p.tech === "lorawan_sc") body = this._singleChannelHtml(p, g);
      else {
        const config = g ? this._gwConfig(g) : null, listening = !g || esphomeRadio || config.protocol === p.tech;
        const network = hexSync(config?.sync);
        const selectedNetwork = g?.protocols?.wirelesstag?.networks?.find((n) => hexSync(n.sync) === network);
        const candidates = p.started ? [...this._devices.values()].filter((d) => {
          if (d.protocol !== p.tech || d.kind === "wt_hub" || p.tech === "wirelesstag" && network && !d.key.startsWith(`wirelesstag:${network}:`)) return false;
          const signal = g && d.signal?.[g.key];
          return (g ? signal?.wirelesstag_last || signal?.last || signal?.relay_last : d.last_seen) >= p.started;
        }).sort((a, b) => b.last_seen - a.last_seen) : [];
        const reports = p.started ? `<h4>Reports during setup</h4><div class="pair-options" data-pair-reports>${candidates.map((d) => `<button data-pair="device" data-value="${esc(d.key)}"><b>${esc(d.name)}</b><small>${esc(d.kind_label)} · ${ago(d.last_seen, this.now())}</small></button>`).join("") || `<span class="note">Waiting for a report.</span>`}</div>` : "";
        body = `<p>${makerfabs || esphomeRadio ? `${esc(g.name)} listens for the sensor's broadcasts.` : `Pair on the ${hub}${selectedNetwork ? ` for ${esc(selectedNetwork.label)}` : ""}.${g ? ` ${esc(g.name)} listens for the result.` : ""}`}</p>
          ${listening ? `<ol class="pair-list">${info.steps.map((step) => `<li>${esc(step)}</li>`).join("")}</ol><div class="wt-actions">${info.link ? `<a href="${info.link}" target="_blank" rel="noopener noreferrer">Open ${esc(info.owner)}</a>` : ""}${g && !p.started ? `<button class="btn" data-pair="watch">Watch for reports</button>` : ""}</div>${reports}` : `<div class="note">Switch this gateway to ${esc(info.label)} before watching for the paired device.</div><button class="btn" data-pair="settings">Open gateway setup</button>`}
          ${p.tech === "wirelesstag" && !p.started ? `<div class="note">Use one unassociated tag at a time.</div>` : ""}`;
      }
      const title = p.tech === "lorawan" && (p.step === "instructions" || p.step === "approve_join") ? "LoRaWAN joins" : p.step === "register_join" ? "Add a LoRaWAN device" : p.tech === "lorawan_sc" && p.step === "instructions" ? "Single-channel LoRaWAN" : p.step === "instructions" ? `${makerfabs ? "Find" : "Pair"} a ${esc(info.label)} device` : "Add device";
      const html = `<div class="pair-head"><h2 id="pair-title">${title}</h2><button data-pair="close" class="pair-close" aria-label="Close">×</button></div>${body}${p.step !== "tech" ? `<div class="wt-actions"><button data-pair="back" class="chip">Back</button></div>` : ""}`;
      if (html !== this._pairHtml) { this._pairHtml = html; dialog.innerHTML = html; }
      if (!dialog.open) dialog.showModal();
    }
    _wakeGateways(d) {
      const network = d.key.split(":")[1];
      return this._compatibleGateways("wirelesstag").filter((g) => {
        const c = this._gwConfig(g), setup = g.wirelesstag_setup;
        return g.wake_supported && c.protocol === "wirelesstag" && c.entities?.ack_slot && c.ack_slot != null
          && hexSync(c.sync) === network && setup?.network === network && Math.abs(setup.frequency - Number(c.frequency)) < 0.00006
          && (setup.role === "primary" || setup.role === "migration" && setup.source_removed);
      }).sort((a, b) => (d.signal?.[b.key]?.last || 0) - (d.signal?.[a.key]?.last || 0));
    }
    async _handleDeviceAction(action) {
      const d = this._devices.get(this._sel);
      if (!d) return;
      if (action === "check") this._deviceCheck.set(d.key, { since: this.now() });
      if (action === "unpair") this._unpair = this._unpair === d.key ? null : d.key;
      if (action === "wake") {
        const candidates = this._wakeGateways(d), g = candidates.find((gw) => gw.key === this._deviceGateway.get(d.key)) || candidates[0];
        if (!g || this._gwBusy[g.key]) return;
        const slot = Number(d.key.split(":")[2]), c = this._gwConfig(g);
        if (Number(c.ack_slot) && Number(c.ack_slot) !== slot && !window.confirm(`Switch ACKs from slot ${c.ack_slot} to slot ${slot} and wake this tag?`)) return;
        this._gwBusy[g.key] = true;
        this._deviceCheck.set(d.key, { since: this.now(), gateway: g.key, message: "Requesting wake…" });
        this._render();
        try {
          const updated = await this._hass.callWS({ type: "radioha/gateway/wirelesstag", key: g.key, action: "wake", slot });
          this._gateways.set(g.key, updated);
          delete this._deviceCheck.get(d.key).message;
        } catch (e) { this._deviceCheck.get(d.key).message = e.message || String(e); }
        finally { this._gwBusy[g.key] = false; }
      }
      this._render();
    }
    _deviceActionsHtml(d, now) {
      const match = /^wirelesstag:([0-9a-f]{4}):(\d+)$/i.exec(d.key);
      const canChange = this._hass?.user?.is_admin !== false;
      const gateways = match && canChange ? this._wakeGateways(d) : [];
      const selected = gateways.find((g) => g.key === this._deviceGateway.get(d.key)) || gateways[0];
      const check = this._deviceCheck.get(d.key);
      const seen = check?.gateway ? d.signal?.[check.gateway]?.wirelesstag_last : d.last_seen;
      const message = check?.message || (check ? (seen >= check.since ? `Report received ${ago(seen, now)}.` : now - check.since < 60 ? "Waiting for a new report…" : "No new report within the first minute.") : "");
      return `<div class="device-actions"><h3>Device actions</h3><div class="wt-actions"><button class="chip" data-device-action="check">Check activity</button>
        ${selected ? `<button class="chip" data-device-action="wake" ${this._gwBusy[selected.key] ? "disabled" : ""}>Wake tag</button>` : ""}${match && canChange ? `<button class="chip" data-device-action="unpair" aria-expanded="${this._unpair === d.key}">Unpair tag…</button>` : ""}</div>
        ${gateways.length > 1 ? `<label>Wake gateway<select data-device-gateway="1">${gateways.map((g) => `<option value="${esc(g.key)}" ${selected.key === g.key ? "selected" : ""}>${esc(g.name)}</option>`).join("")}</select></label>` : ""}
        ${match && canChange && !selected ? `<div class="note">Wake requires a gateway serving this WirelessTag network.</div>` : ""}
        ${this._unpair === d.key && match ? `<div class="note">In WirelessTag, select network ${esc(match[1])} and confirm the identity of ${esc(d.name)} (slot ${esc(match[2])}). Choose More → Unassociate on the tag and wait for the Tag Manager’s confirmation.</div><div class="wt-actions"><a href="${ADD_TECH.wirelesstag.link}" target="_blank" rel="noopener noreferrer">Open WirelessTag to unpair</a></div>` : ""}
        ${message ? `<div class="note" role="status">${esc(message)}</div>` : ""}</div>`;
    }
    _gwName(k) { const g = this._gateways.get(k); return g ? g.name : k; }
    _offline(d, now) {
      const lim = d.protocol === "esphome_radio" ? Math.max(120, 3 * (d.state?.report_interval_s || 0)) :
        Math.max(OFFLINE_S[d.kind] || 0, 2 * (d.state?.report_interval_s || 0));
      return lim ? !d.last_seen || now - d.last_seen > lim : false;
    }
    // ---- Protocols: what can be decoded with the gateways deployed here ----
    _protoStates() {
      return { running: ["Decoding now", "ok", "A gateway is set to this protocol and RadioHA creates its devices."],
        ready: ["Ready to switch on", "acc", "A gateway supports it but is set to another protocol."],
        capture: ["Record only", "warn", "A gateway can record the signal. Decoding is a manual export through rtl_433."],
        no_decoder: ["No decoder yet", "mut", "A gateway's radio can receive it, but RadioHA cannot decode it."],
        no_radio: ["Needs another radio", "bad", "No deployed gateway can receive it."] };
    }
    async _loadProtocols() {
      const p = this._proto;
      if (p.loading) return;
      p.loading = true;
      try { p.data = await this._hass.callWS({ type: "radioha/protocols" }); p.error = null; }
      catch (e) { p.error = (e && e.message) || String(e); }
      p.loading = false;
      this._protoBuilt = false;
      this._renderProtocols();
    }
    // One line per gateway that can be switched to this protocol: a button, or what it is doing now.
    _protoListenHtml(x) {
      const p = this._proto, admin = this._hass?.user?.is_admin !== false;
      if (!(x.choices || []).length) return "";
      return `<div class="proto-listen">${x.choices.map((c) => {
        const id = `${x.id}|${c.gateway}`, busy = p.busy === id, msg = p.msg && p.msg.id === id ? `<span class="msg ${esc(p.msg.c)}" role="status">${esc(p.msg.t)}</span>` : "";
        if (c.active) return `<div class="row"><span class="proto-st ok">Listening on ${esc(c.name)}</span>${msg}</div>`;
        if (!admin) return `<div class="row"><span class="gwn">${esc(c.name)} can listen for this. An administrator can switch it.</span></div>`;
        if (c.manual) return `<div class="row"><button class="chip" data-proto-act="gateways">Set up on ${esc(c.name)}</button><span class="gwn">Needs a network chosen on the gateway.</span></div>`;
        const stops = c.stops.map((s) => `${s.name}${s.covered ? ` (still heard by ${s.by.join(", ")})` : " (no other gateway hears it)"}`);
        const lost = c.stops.some((s) => !s.covered);
        if (p.confirm === id) return `<div class="row warnbox"><span>Switching ${esc(c.name)} stops it hearing ${esc(stops.join("; "))}.</span>
          <button class="btn" data-proto-act="listen" data-id="${esc(x.id)}" data-key="${esc(c.gateway)}" data-sure="1" ${busy ? "disabled" : ""}>Switch</button>
          <button class="chip" data-proto-act="listen-cancel">Cancel</button>${msg}</div>`;
        return `<div class="row"><button class="chip" data-proto-act="listen" data-id="${esc(x.id)}" data-key="${esc(c.gateway)}" data-sure="${c.stops.length ? 0 : 1}" ${busy ? "disabled" : ""}>Listen on ${esc(c.name)}</button>
          ${c.stops.length ? `<span class="${lost ? "proto-lost" : "gwn"}">Stops ${esc(stops.join("; "))}</span>` : c.open ? `<span class="gwn">Free: no device depends on what it hears now</span>` : ""}${msg}</div>`;
      }).join("")}</div>`;
    }
    async _protoListen(id, key, sure) {
      const p = this._proto, x = p.data?.protocols.find((item) => item.id === id), c = x?.choices?.find((item) => item.gateway === key);
      if (!c || p.busy) return;
      const tag = `${id}|${key}`;
      if (!sure) { p.confirm = tag; p.msg = null; this._protoRows(); return; }
      p.busy = tag; p.msg = { id: tag, t: "Sending to the gateway…" }; this._protoRows();
      try {
        const msg = { type: "radioha/gateway/configure", key, protocol: c.setting };
        if (c.frequency != null) msg.frequency = c.frequency;
        const res = await this._hass.callWS(msg);
        this._gateways.set(res.key, res);
        p.msg = { id: tag, t: `${c.name} is now listening for this.`, c: "ok" };
      } catch (err) { p.msg = { id: tag, t: (err && err.message) || String(err), c: "err" }; }
      p.busy = null; p.confirm = null;
      await this._loadProtocols();
    }
    _renderProtocols() {
      const box = this.shadowRoot.getElementById("protocols"), p = this._proto;
      if (this._tab !== "protocols") { this._protoBuilt = false; return; }
      // Reload when a gateway appears or changes protocol: availability depends on them.
      const stamp = [...this._gateways.values()].map((g) => `${g.key}:${this._gwConfig(g).protocol}:${g.capture_supported}`).join("|");
      if (!p.loading && (p.data == null || p.stamp !== stamp) && !p.error) { p.stamp = stamp; this._loadProtocols(); }
      if (p.data == null) { box.innerHTML = `<div class="empty">${p.error ? esc(p.error) : "Loading protocols…"}</div>`; return; }
      if (this._protoBuilt) return;                                  // keep the search box and scroll position between refreshes
      this._protoBuilt = true;
      const states = this._protoStates(), c = p.data.counts;
      const span = (ranges) => ranges.map(([a, b]) => `${a}–${b}`).join(", ");
      const radios = p.data.radios.length ? p.data.radios.map((r) => `<div class="gw proto-radio"><div class="h">${icon("tower")}<b>${esc(r.name)}</b></div>
          <div class="kv"><span>Radio</span><span>${r.types.length ? esc(r.types.map((t) => p.data.radio_types[t]?.label || t).join(" + ")) : "Unknown"}</span>
          <span>Tunes</span><span>${r.ranges.length ? esc(span(r.ranges)) + " MHz" : "—"}</span>
          <span>Signal types</span><span>${esc(r.keying.map((k) => ({ OOK: "On/off keying", FSK: "FSK", LoRa: "LoRa" })[k] || k).join(", ") || "—")}</span>
          <span>Pulse capture</span><span>${r.capture ? "Yes" : "No"}</span>
          <span>Set to</span><span>${esc(r.types.includes("SX1302") ? "LoRaWAN" : p.data.protocols.find((x) => x.id === r.current)?.name || r.current || "—")}</span></div></div>`).join("")
        : `<div class="empty">No gateway has reported yet, so nothing can be received.</div>`;
      const chips = [["now", "Available now", c.running + c.ready], ["capture", "Record only", c.capture], ["no_decoder", "No decoder yet", c.no_decoder],
        ["no_radio", "Needs another radio", c.no_radio], ["all", "All", p.data.protocols.length]];
      const unheard = (p.data.unheard || []).map((u) => `<div class="warnbox row"><span>No gateway is listening for <b>${esc(u.name)}</b> (${u.devices} ${u.devices === 1 ? "device" : "devices"}).</span>
          <button class="chip" data-proto-open="${esc(u.id)}" data-proto-tab="${u.state === "ready" ? "now" : "no_radio"}">${u.state === "ready" ? "Choose a gateway" : "Show"}</button></div>`).join("");
      box.innerHTML = `${unheard}<div class="note" style="margin:0 0 10px">Pick what you want to hear in the list below and choose a gateway for it: RadioHA sets the frequency and radio settings. A radio listens to one setting at a time, so what is available depends on what each gateway is set to.</div>
        <div class="cards">${radios}</div>
        <div class="bar" style="margin-top:18px"><input id="proto-q" placeholder="Search brand, model, kind or frequency" value="${esc(p.q)}">
          <span id="proto-chips">${chips.map(([k, l, n]) => `<button class="chip ${p.state === k ? "on" : ""}" data-proto-state="${k}">${l} <b>${n}</b></button>`).join(" ")}</span></div>
        <div class="note" id="proto-hint" style="margin:0 0 10px"></div>
        <div class="panel scroll"><table><thead><tr><th>Protocol</th><th class="hide-s">Kind</th><th>Frequency</th><th class="hide-s">Signal</th><th>Gateways</th><th>Status</th></tr></thead><tbody id="proto-rows"></tbody></table></div>
        <div class="note">Simple sensor protocols come from the rtl_433 project (${p.data.protocols.filter((x) => x.decoder === "rtl_433").length} decoders). Where its source states no frequency, any gateway whose signal type fits is counted.</div>`;
      this._protoRows();
    }
    _protoRows() {
      const p = this._proto, body = this.shadowRoot.getElementById("proto-rows");
      if (!body || !p.data) return;
      const states = this._protoStates(), q = p.q.trim().toLowerCase();
      const want = p.state === "now" ? ["running", "ready"] : p.state === "all" ? Object.keys(states) : [p.state];
      const order = Object.keys(states);
      const list = p.data.protocols.filter((x) => want.includes(x.state)
        && (!q || `${x.name} ${x.category} ${x.keying} ${x.coding} ${(x.frequencies_mhz || []).join(" ")} ${states[x.state][0]}`.toLowerCase().includes(q)))
        .sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state) || (a.decoder === "RadioHA" ? 0 : 1) - (b.decoder === "RadioHA" ? 0 : 1) || a.name.localeCompare(b.name));
      const hint = this.shadowRoot.getElementById("proto-hint");
      hint.textContent = p.state === "all" ? "" : p.state === "now" ? "RadioHA decodes these and creates their devices." : states[p.state][2];
      const name = (key) => this._gateways.get(key)?.name || key;
      body.innerHTML = list.length ? list.map((x) => {
        const [label, tone] = states[x.state], open = p.open === x.id;
        const freq = (x.frequencies_mhz || []).length ? x.frequencies_mhz.map((f) => Number(f).toFixed(f % 1 ? 2 : 0)).join(", ") + " MHz" : `<span class="gwn">not stated</span>`;
        let detail = "";
        if (open) {
          const actions = [];
          if (x.id === "lorawan") actions.push(`<button class="chip" data-proto-act="profiles">Open LoRaWAN profiles (${x.profiles})</button>`);
          const listen = this._protoListenHtml(x);
          if (x.state === "ready" && !listen) actions.push(`<button class="chip" data-proto-act="gateways">Go to Gateways</button>`);
          if (x.state === "capture") for (const key of x.gateways) for (const f of x.frequencies_mhz || []) {
            const g = this._gateways.get(key), b = g && this._gwFrequencyBounds(g, this._gwConfig(g).protocol);
            if (g && b && f >= b[0] && f <= b[1]) actions.push(`<button class="chip" data-proto-act="watch" data-key="${esc(key)}" data-mhz="${f}">Record ${f} MHz on ${esc(g.name)}</button>`);
          }
          detail = `<tr class="proto-detail"><td colspan="6"><div>${esc(x.reason)}</div>
            <div class="kv" style="margin-top:8px">${x.fields?.length ? `<span>Reports</span><span>${esc(x.fields.join(", "))}</span>` : ""}
            <span>Coding</span><span>${esc(x.coding || "—")}${x.short_us ? ` · shortest pulse ${esc(x.short_us)} µs` : ""}</span>
            <span>Radio types</span><span>${esc((x.radios || []).map((t) => p.data.radio_types[t]?.label || t).join(", ") || "—")}</span>
            <span>Decoder</span><span>${esc(x.decoder)}${x.rtl_433_protocol != null ? ` protocol ${esc(x.rtl_433_protocol)}` : ""}${x.decoder === "rtl_433" && x.source ? ` · ${esc(x.source.replace("rtl_433 ", ""))}` : ""}</span></div>
            ${listen}${actions.length ? `<div class="wt-actions">${actions.join(" ")}</div>` : ""}</td></tr>`;
        }
        return `<tr data-proto="${esc(x.id)}" class="${open ? "sel" : ""}"><td><div class="nm"><div><span>${esc(x.name)}</span></div></div></td>
          <td class="hide-s">${esc(x.category)}</td><td>${freq}</td><td class="hide-s">${esc(({ OOK: "On/off keying", FSK: "FSK" })[x.keying] || x.keying)}</td>
          <td>${x.gateways.length ? x.gateways.map((k) => `<span class="tag">${esc(name(k))}</span>`).join(" ") : `<span class="gwn">none</span>`}</td>
          <td><span class="proto-st ${tone}">${label}</span></td></tr>${detail}`;
      }).join("") : `<tr><td colspan="6" class="empty">Nothing matches.</td></tr>`;
    }
    _protoClick(e) {
      const p = this._proto, chip = e.target.closest("[data-proto-state]"), act = e.target.closest("[data-proto-act]"), row = e.target.closest("tr[data-proto]");
      const jump = e.target.closest("[data-proto-open]");
      if (jump) {
        p.state = jump.dataset.protoTab; p.q = ""; p.open = jump.dataset.protoOpen; this._protoBuilt = false; this._renderProtocols();
      } else if (chip) {
        p.state = chip.dataset.protoState; p.open = null;
        this.shadowRoot.querySelectorAll("#proto-chips .chip").forEach((b) => b.classList.toggle("on", b === chip));
        this._protoRows();
      } else if (act) {
        const what = act.dataset.protoAct;
        if (what === "profiles") this._openProfileLibrary();
        else if (what === "gateways") { this._tab = "gateways"; this._render(); }
        else if (what === "listen") this._protoListen(act.dataset.id, act.dataset.key, act.dataset.sure === "1");
        else if (what === "listen-cancel") { p.confirm = null; this._protoRows(); }
        else if (what === "watch") {
          const key = act.dataset.key, mhz = Number(act.dataset.mhz);
          this._tab = "airtime"; this._airGw = key; this._airLiveState(key).capture = "ook";
          this._render(); this._airWatchAsk(key, mhz);
        }
      } else if (row) { p.open = p.open === row.dataset.proto ? null : row.dataset.proto; this._protoRows(); }
    }

    async _openProfileLibrary() {
      const editor = this._profileEditor = { step: "list", loading: true };
      this._renderProfileLibrary();
      try {
        this._profileCatalog = await this._hass.callWS({ type: "radioha/lorawan/profiles" });
      } catch (err) {
        editor.error = err.message || "Could not load the profile library.";
      } finally {
        editor.loading = false;
        if (this._profileEditor === editor) this._renderProfileLibrary();
      }
    }
    _deploymentNotes(notes) {
      return notes ? `<p class="deployment-notes"><strong>Deployment notes</strong><span>${esc(notes)}</span></p>` : "";
    }
    _profileRows(query = "") {
      const editable = this._hass?.user?.is_admin === true;
      return this._findProfiles(query).map((profile) => `<div class="profile-row"><div><b>${esc(profile.name)}</b>
        <small>${esc(profile.manufacturer)} · ${esc(profile.model)}${profile.sku ? ` · SKU ${esc(profile.sku)}` : ""}${profile.decoder ? (profile.native ? " · RadioHA decoder" : " · Imported decoder") : ""}${profile.encoder ? " · Encoder" : ""}
        ${profile.source ? ` · <a href="${esc(profile.source)}" target="_blank" rel="noopener noreferrer">Vendor codec</a>` : ""}</small>
        ${profile.description ? `<small>${esc(profile.description)}</small>` : ""}${this._deploymentNotes(profile.deployment_notes)}</div>
        ${editable ? `<button type="button" class="chip" data-profile-action="edit" data-profile-id="${esc(profile.id)}" aria-label="Edit ${esc(profile.name)}">Edit</button>` : ""}</div>`).join("") || '<p class="note">No matching profiles.</p>';
    }
    _renderProfileLibrary() {
      const dialog = this.shadowRoot.getElementById("profile-library"), editor = this._profileEditor;
      const editable = this._hass?.user?.is_admin === true;
      const entry = editor.entry, query = editor.query || "";
      const definition = entry?.configuration || entry?.report_interval;
      let body;
      if (editor.step === "edit") {
        body = `<form class="profile-form" data-profile-form>
          <label for="profile-mfr">Manufacturer name</label><input id="profile-mfr" name="manufacturer" maxlength="100" value="${esc(entry?.manufacturer || "")}" required>
          <label for="profile-name">Device name</label><input id="profile-name" name="name" maxlength="100" value="${esc(entry?.name || "")}" required>
          <label for="profile-model">Device model number</label><input id="profile-model" name="model" maxlength="100" value="${esc(entry?.model || "")}" required>
          <label for="profile-description">Device description</label><textarea id="profile-description" name="description" maxlength="1000" rows="3">${esc(entry?.description || "")}</textarea>
          <label for="profile-deployment-notes">Deployment notes</label><textarea id="profile-deployment-notes" name="deployment_notes" maxlength="1000" rows="3">${esc(entry?.deployment_notes || "")}</textarea>
          ${entry?.native ? (definition ? `<details open><summary>Configuration fields</summary><pre class="profile-output">${esc(JSON.stringify(definition, null, 2))}</pre></details>` : '<p class="note">This profile has no writable configuration fields.</p>') : `
          <details open><summary>Configuration fields</summary>
            <label for="profile-configuration">Configuration fields (JSON)</label>
            <textarea id="profile-configuration" class="profile-code" name="configuration" maxlength="16384" rows="5" spellcheck="false" placeholder='{"fport":1,"fields":[{"name":"minutes","label":"Minutes","type":"integer","min":5}]}'>${entry?.configuration ? esc(JSON.stringify(entry.configuration, null, 2)) : ""}</textarea>
            <p class="note">Use the field names expected by the downlink encoder.</p>
          </details>`}
          ${entry?.native ? `<details open><summary>Built-in uplink decoder (Python)</summary><pre class="profile-output" data-native-uplink></pre></details>
            ${entry.encoder ? '<details open><summary>Built-in downlink encoder (Python)</summary><pre class="profile-output" data-native-downlink></pre></details>' : ""}
            <div class="note" data-formatter-status role="status">Loading built-in code…</div>` : `
            <fieldset data-formatter-fields ${entry?.has_formatter ? "disabled" : ""}>
            <label for="profile-formatter">Uplink decoder or combined formatter (JavaScript / JSON)</label>
            <textarea id="profile-formatter" class="profile-code" name="formatter" maxlength="786432" rows="5" spellcheck="false"></textarea>
            <label for="profile-upload">Import formatter file</label><input id="profile-upload" type="file" accept=".js,.json,.txt" data-profile-upload="formatter">
            <details data-encoder-section><summary>Separate downlink encoder</summary>
              <label for="profile-encoder">Downlink JavaScript</label><textarea id="profile-encoder" class="profile-code" name="downlink_encoder" maxlength="262144" rows="5" spellcheck="false"></textarea>
              <label for="profile-encoder-upload">Import encoder file</label><input id="profile-encoder-upload" type="file" accept=".js,.txt" data-profile-upload="encoder">
            </details>
            </fieldset>
            ${entry?.has_formatter ? '<div class="note" data-formatter-status role="status">Loading saved formatter…</div>' : entry?.source ? '<div class="note">Import a vendor formatter to view and test its code here.</div>' : ""}`}
          ${entry?.source ? `<div class="note"><a href="${esc(entry.source)}" target="_blank" rel="noopener noreferrer">Open vendor codec</a></div>` : ""}
          <details class="profile-test"><summary>Test payload</summary>
            <div class="profile-references">
              <label>Direction<select id="payload-direction"><option value="decode">Decode uplink</option><option value="encode">Encode downlink</option></select></label>
              <label>FPort<input id="payload-port" type="number" min="1" max="223" value="2"></label>
              <label data-decode-input>Encoding<select id="payload-encoding"><option value="auto">Auto</option><option value="hex">Hex</option><option value="base64">Base64</option><option value="json">JSON</option></select></label>
            </div>
            <label for="payload-text" data-payload-label>Uplink payload (hex, Base64, or JSON)</label>
            <textarea id="payload-text" class="profile-code" maxlength="16384" rows="3" spellcheck="false"></textarea>
            <label for="payload-upload">Upload payload</label><input id="payload-upload" type="file" accept=".hex,.b64,.base64,.json,.txt" data-profile-upload="payload">
            <details data-decode-input><summary>Optional soil ADC references</summary>
              <div class="profile-references"><label>Dry ADC<input id="payload-dry" type="number" min="0" max="65535"></label>
              <label>Wet ADC<input id="payload-wet" type="number" min="0" max="65535"></label></div>
            </details>
            <div class="wt-actions"><button type="button" class="chip" data-profile-action="test">Run test</button></div>
            <pre class="profile-output" data-payload-result role="status"></pre>
          </details>
          <div class="wt-actions"><button type="submit" class="btn">Save profile</button><button type="button" class="chip" data-profile-action="list">Cancel</button>
          ${entry ? `<button type="button" class="chip profile-delete" data-profile-action="remove" data-profile-id="${esc(entry.id)}">Delete profile</button>` : ""}</div>
          <div class="note" role="status" data-profile-message></div></form>`;
      } else if (editor.step === "remove") {
        body = `<p>Delete ${esc(entry.manufacturer)} ${esc(entry.name)} (${esc(entry.model)}) from the library?</p>
          <div class="wt-actions"><button type="button" class="chip profile-delete" data-profile-action="delete">Delete profile</button>
          <button type="button" class="chip" data-profile-action="list">Cancel</button></div><div class="note" role="status" data-profile-message></div>`;
      } else if (editor.loading || editor.error) {
        body = `<p role="status">${esc(editor.error || "Loading profiles…")}</p>${editor.error ? '<button type="button" class="chip" data-profile-action="retry">Retry</button>' : ""}`;
      } else {
        body = `<div class="profile-tools profile-form"><input id="profile-search" type="search" aria-label="Search profiles" placeholder="Search profiles" value="${esc(query)}">
          ${editable ? '<button type="button" class="btn" data-profile-action="add">Add profile</button>' : ""}</div>
          <div class="profile-list">${this._profileRows(query)}</div>`;
      }
      dialog.innerHTML = `<div class="pair-head"><h2 id="profile-title">LoRaWAN profile library</h2><button type="button" class="pair-close" data-profile-action="close" aria-label="Close profile library">×</button></div>${body}`;
      if (!dialog.open) dialog.showModal();
    }
    _profileAction(button) {
      const action = button.dataset.profileAction;
      if (action === "close") { this.shadowRoot.getElementById("profile-library").close(); return; }
      if (action === "retry") { this._openProfileLibrary(); return; }
      if (action === "test") { this._testProfile(button); return; }
      if (action === "delete") { this._mutateProfile({ action, profile_id: this._profileEditor.entry.id }, button); return; }
      const entry = this._profileCatalog?.find((profile) => profile.id === button.dataset.profileId);
      const query = this._profileEditor.query;
      if (action === "list") this._profileEditor = { step: "list", query };
      else if (action === "add" || entry) this._profileEditor = { step: action === "remove" ? "remove" : "edit", entry, query };
      this._renderProfileLibrary();
      if (action === "edit" && (entry?.native || entry?.has_formatter)) this._loadProfileFormatter();
    }
    async _loadProfileFormatter() {
      const form = this.shadowRoot.querySelector("[data-profile-form]");
      const status = form.querySelector("[data-formatter-status]");
      const entry = this._profileEditor.entry;
      try {
        const { uplink, downlink } = await this._hass.callWS({ type: "radioha/lorawan/profiles/formatter", profile_id: entry.id });
        if (!form.isConnected) return;
        if (entry.native) {
          form.querySelector("[data-native-uplink]").textContent = uplink;
          const encoder = form.querySelector("[data-native-downlink]");
          if (encoder) encoder.textContent = downlink;
        } else {
          const separate = downlink === uplink ? "" : downlink;
          form.elements.formatter.value = uplink;
          form.elements.downlink_encoder.value = separate;
          form.querySelector("[data-encoder-section]").open = Boolean(separate);
          form.querySelector("[data-formatter-fields]").disabled = false;
          form._loadedFormatter = { uplink, downlink: separate };
        }
        status.textContent = "";
      } catch (err) {
        status.textContent = err.message || "Could not load this profile’s code. Reopen the profile to try again.";
      }
    }
    async _readProfileFile(input) {
      const file = input.files[0];
      if (!file) return;
      const upload = input.dataset.profileUpload, form = input.form;
      const status = form.querySelector(upload === "payload" ? "[data-payload-result]" : "[data-profile-message]");
      const maximum = upload === "payload" ? 16384 : upload === "formatter" && /\.json$/i.test(file.name) ? 786432 : 262144;
      const target = { formatter: "#profile-formatter", encoder: "#profile-encoder", payload: "#payload-text" }[upload];
      try {
        if (file.size > maximum) throw new Error(`Choose a file up to ${maximum / 1024} KiB.`);
        const contents = await file.text();
        if (input.files[0] === file) {
          form.querySelector(target).value = contents.replace(/^\uFEFF/, "");
          status.textContent = `Loaded ${file.name}.`;
        }
      } catch (err) {
        status.textContent = err.message || "Could not read this file.";
      } finally {
        if (input.files[0] === file) input.value = "";
      }
    }
    _updatePayloadTest(form) {
      const decoding = form.querySelector("#payload-direction").value === "decode";
      form.querySelector("[data-payload-label]").textContent = decoding ? "Uplink payload (hex, Base64, or JSON)" : "Downlink parameters (JSON)";
      form.querySelectorAll("[data-decode-input]").forEach((el) => { el.hidden = !decoding; });
      form.querySelector("[data-payload-result]").textContent = "";
    }
    _profileFormFields(form) {
      const { downlink_encoder, ...fields } = Object.fromEntries(new FormData(form));
      if (form._loadedFormatter && fields.formatter === form._loadedFormatter.uplink && downlink_encoder === form._loadedFormatter.downlink) {
        delete fields.formatter;
      } else if (downlink_encoder?.trim()) {
        fields.formatter = JSON.stringify({ radioha_formatters: {
          up_formatter_parameter: fields.formatter,
          down_formatter_parameter: downlink_encoder,
        } });
      }
      return fields;
    }
    async _testProfile(button) {
      const form = button.form, entry = this._profileEditor.entry, field = (id) => form.querySelector(`#payload-${id}`);
      const output = form.querySelector("[data-payload-result]");
      const fport = field("port").valueAsNumber, direction = field("direction").value;
      const { formatter } = this._profileFormFields(form);
      const config = { type: "radioha/lorawan/profiles/test", direction, fport, payload: field("text").value, encoding: field("encoding").value };
      if (entry) config.profile_id = entry.id;
      if (formatter !== undefined) config.formatter = formatter;
      if (direction === "decode") {
        for (const ref of ["dry", "wet"]) {
          if (field(ref).value !== "") config[`${ref}_adc`] = field(ref).valueAsNumber;
        }
      }
      if (!field("port").checkValidity() || !Number.isInteger(fport)) {
        output.textContent = "Enter an FPort from 1 to 223.";
        return;
      }
      button.disabled = true;
      output.textContent = "Running test…";
      try {
        const result = await this._hass.callWS(config);
        output.textContent = JSON.stringify(result, null, 2);
      } catch (err) {
        output.textContent = err.message || "Could not run the payload test.";
      } finally {
        button.disabled = false;
      }
    }
    _saveProfile(form) {
      if (!form.matches("[data-profile-form]")) return;
      const entry = this._profileEditor.entry;
      const fields = this._profileFormFields(form);
      this._mutateProfile({ action: entry ? "update" : "create", ...(entry ? { profile_id: entry.id } : {}), ...fields }, form.querySelector('[type="submit"]'));
    }
    async _mutateProfile(data, button) {
      const editor = this._profileEditor;
      const message = button.closest("dialog").querySelector("[data-profile-message]");
      if (editor.busy) return;
      editor.busy = button.disabled = true;
      try {
        this._profileCatalog = await this._hass.callWS({ type: "radioha/lorawan/profiles/update", ...data });
        if (this._profileEditor === editor) {
          this._profileEditor = { step: "list", query: data.action === "create" ? "" : editor.query };
          this._renderProfileLibrary();
        }
        this._render();
      } catch (err) {
        message.textContent = err.message || "Could not save the profile.";
      } finally {
        editor.busy = button.disabled = false;
      }
    }
    _loRaWANSettings(d, editable) {
      const app = d.lorawan_app;
      const soil = this._soilSettings(d, editable);
      if (!app) return soil;
      const current = app.readings.report_interval_s;
      const request = app.interval?.request;
      const pending = app.formatter_request;
      const minutes = request?.minutes ?? (current != null ? current / 60 : "");
      const profiles = this._profileCatalog ? Object.fromEntries(this._profileCatalog.map((p) => [p.id, `${p.manufacturer} ${p.name} (${p.model})`])) : app.profiles;
      const input = editable ? `<form data-lorawan-setting="profile"><label for="lw-profile">Device profile</label>
        <select id="lw-profile" name="profile" data-saved-value="${esc(app.profile || "")}"><option value="">Generic LoRaWAN</option>${Object.entries(profiles).map(([key, name]) => `<option value="${esc(key)}" ${key === app.profile ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>
        <button type="submit" class="btn" data-save-change hidden>Save profile</button><div class="note" role="status"></div></form>` :
        `<p>${esc(profiles[app.profile] || "Generic LoRaWAN")}</p>`;
      const interval = app.interval && editable ? `<form data-lorawan-setting="interval"><label for="lw-interval">Report interval (minutes)</label>
        <div class="interval-controls"><input id="lw-interval" name="minutes" type="number" min="${app.interval.min}" max="${app.interval.max}" step="1" value="${esc(minutes)}" data-saved-value="${esc(minutes)}" required>
        <button type="submit" class="btn" data-save-change hidden>Queue interval</button></div><div class="note" role="status"></div></form>` : "";
      const reportedInterval = current != null && (!interval || current / 60 !== minutes) ? `<div class="note">Reported interval ${esc(current / 60)} min</div>` : "";
      const decoded = Object.keys(app.decoded || {}).length ? `<h3>Decoded uplink</h3><pre class="profile-output">${esc(JSON.stringify(app.decoded, null, 2))}</pre>` : "";
      const command = app.configuration ? this._configurationForm(app, editable) :
        app.formatter_encoder && editable ? `<form data-lorawan-setting="command">
        <label for="lw-command-port">Downlink FPort</label><input id="lw-command-port" name="fport" type="number" min="1" max="223" required>
        <label for="lw-command-data">Downlink parameters (JSON)</label><textarea id="lw-command-data" class="profile-code" name="command" rows="3" maxlength="16384" spellcheck="false" required></textarea>
        <button type="submit" class="btn">Queue command</button><div class="note" role="status"></div></form>` : "";
      const commandLabels = { queued: "Queued for the next report",
        sent: "Sent to radio", acknowledged: "Acknowledged by the device", failed: "Not acknowledged" };
      const commandStatus = pending && !app.configuration?.request ?
        `<div class="note" role="status">FPort ${esc(pending.fport)} · ${esc(commandLabels[pending.status])}${pending.max_tries > 1 && pending.status === "sent" ? ` (send ${esc(pending.tries || 1)} of ${esc(pending.max_tries)}, waiting for the device)` : ""}${pending.error ? ` · ${esc(pending.error)}` : ""}</div>` : "";
      const rate = app.data_rate, rateText = !rate ? "" : rate.state === "raised" ? `Raised automatically (${drFull(rate.dr)})`
        : rate.state === "requested" ? `Asked the device to move up (${drFull(rate.dr)})` : rate.state === "refused" ? "The device declined a faster data rate"
        : rate.state === "lowered" ? `The device slowed down by itself after missing answers (${drFull(rate.dr)}) · measuring again (${rate.samples} of ${rate.needed} reports)`
        : `Measuring signal (${rate.samples} of ${rate.needed} reports)`;
      const tx = app.tx_power, limit = (dbm) => dbm >= 30 ? "full power" : `a limit of ${dbm} dBm`;
      const txText = !tx ? "" : tx.state === "refused" ? "The device declined a transmit power change. Save the settings to ask again"
        : tx.state === "requested" ? `Asked the device for ${limit(tx.requested_dbm)}`
        : tx.state === "off" ? "Full power, not managed"
        : tx.state === "waiting" ? "Waiting for a report with adaptive data rate switched on"
        : tx.mode === "auto" ? `Automatic, now at ${limit(tx.dbm)} · ${Math.min(tx.samples, tx.needed)} of ${tx.needed} reports since the last change${tx.worst_snr != null ? ` · weakest ${tx.worst_snr} dB` : ""}`
        : `At ${limit(tx.dbm)}`;
      const dbmOptions = (from, chosen) => { let html = ""; for (let dbm = from; dbm >= 2; dbm -= 2) html += `<option value="${dbm}"${dbm === chosen ? " selected" : ""}>${dbm >= 30 ? "Full power" : dbm + " dBm"}</option>`; return html; };
      const txForm = tx && editable ? `<form data-lorawan-setting="tx_power" data-mode="${esc(tx.mode)}"><label for="lw-tx-mode">Transmit power</label>
        <select id="lw-tx-mode" name="mode" data-saved-value="${esc(tx.mode)}">${[["off", "Full power (not managed)"], ["auto", "Automatic: as low as the signal allows"], ["fixed", "Fixed limit"]].map(([value, label]) => `<option value="${value}"${value === tx.mode ? " selected" : ""}>${label}</option>`).join("")}</select>
        <div class="profile-references" data-tx="auto"><label>Reserve to keep (dB)<input name="reserve" type="number" min="3" max="25" step="1" value="${esc(tx.reserve)}" data-saved-value="${esc(tx.reserve)}" required></label>
          <label>Measure at<select name="second" data-saved-value="${tx.second ? 1 : 0}"><option value="0"${tx.second ? "" : " selected"}>Strongest gateway</option><option value="1"${tx.second ? " selected" : ""}>Second-strongest gateway</option></select></label>
          <label>Lowest limit allowed<select name="lowest_dbm" data-saved-value="${esc(tx.lowest_dbm)}">${dbmOptions(20, tx.lowest_dbm)}</select></label></div>
        <div class="profile-references" data-tx="fixed"><label>Power limit<select name="level_dbm" data-saved-value="${esc(tx.level_dbm)}">${dbmOptions(30, tx.level_dbm)}</select></label></div>
        <div class="note" data-tx="managed">The limit caps the radio's output. A limit above what the radio can reach changes nothing; most sensors top out near 20 dBm. RadioHA sends a change in its answer to a report, and only once the device is at its fastest data rate.</div>
        <button type="submit" class="btn" data-save-change hidden>Save transmit power</button><div class="note" role="status"></div></form>` : "";
      const ds = app.device_status, dsText = !ds ? "" : `${ds.power === "external" ? "External power" : ds.power === "battery" ? `Battery ${ds.battery_percent}%` : "Battery level not reported"} · link margin ${ds.margin_db} dB`;
      const when = (at) => new Date(at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const events = app.events || [];
      const history = `<details class="lwf" data-lw-history${this._lwHistoryOpen === d.key ? " open" : ""}><summary>History${events.length ? ` (${events.length})` : ""}</summary>
        ${events.length ? `<div class="note">Latest first. Joins, data-rate changes, messages that were not heard and firmware updates, as RadioHA saw them. The last 100 are kept.</div>
        <div class="scroll"><table><tr><th>Time</th><th>What happened</th></tr>${events.map((e) => `<tr><td style="white-space:nowrap">${esc(when(e.at))}</td><td${e.warn ? ' class="bad"' : ""} style="white-space:normal;overflow-wrap:anywhere">${esc(e.text)}</td></tr>`).join("")}</table></div>`
        : `<div class="note">Nothing yet. Joins, data-rate changes, messages that were not heard and firmware updates appear here.</div>`}</details>`;
      const txEvents = tx?.history || [];
      const txHistory = !tx ? "" : `<details class="lwf" data-lw-tx-history${this._lwTxOpen === d.key ? " open" : ""}><summary>Transmit power history${txEvents.length ? ` (${txEvents.length})` : ""}</summary>
        ${txEvents.length ? `<div class="note">Latest first. Every power change with the reading that caused it, and every time the settings were saved. Compare the times with History above to tie a problem to a change. The last 100 are kept.</div>
        <div class="scroll"><table><tr><th>Time</th><th>Limit</th><th>What happened</th></tr>${txEvents.map((e) => `<tr><td style="white-space:nowrap">${esc(when(e.at))}</td><td style="white-space:nowrap">${e.dbm == null ? "" : `${e.was_dbm >= 30 ? "full" : e.was_dbm} → ${e.dbm >= 30 ? "full" : e.dbm + " dBm"}`}</td><td${e.warn ? ' class="bad"' : ""} style="white-space:normal;overflow-wrap:anywhere">${esc(e.text)}</td></tr>`).join("")}</table></div>`
        : `<div class="note">No change yet. Each power change appears here with the reading that caused it.</div>`}</details>`;
      return `${this._locationHtml(d, editable)}${this._pluginHtml(d, editable)}<h3>LoRaWAN configuration</h3>${dsText ? `<div class="note" title="Reported by the device's radio, asked once a day">Device status: ${esc(dsText)}</div>` : ""}${rateText ? `<div class="note" title="Best signal-to-noise ratio ${esc(rate.best_snr)} dB">Data rate: ${esc(rateText)}</div>` : ""}${txText ? `<div class="note">Transmit power: ${esc(txText)}</div>` : ""}${input}${this._deploymentNotes(app.deployment_notes)}${(this._pluginProblems || []).map((line) => `<div class="note" role="status" style="color:var(--bad)">A device plugin in radioha_devices was skipped. ${esc(line)}</div>`).join("")}${interval}${reportedInterval}
        ${app.interval ? '<div data-interval-status role="status"></div>' : ""}${txForm}${txHistory}
        ${decoded}${app.formatter_error ? `<div class="note" role="status">${esc(app.formatter_error)}</div>` : ""}${command}
        ${app.configuration ? '<div data-configuration-status role="status"></div>' : ""}${commandStatus}${soil}
        ${history}
        ${this._hass.user?.is_admin ? `<details class="lwf" data-lw-frames${this._lwFrames?.key === d.key && this._lwFrames.open ? " open" : ""}><summary>Frames and commands</summary><div data-lw-frames-body><div class="note">Loading…</div></div></details>` : ""}
        ${this._hass.user?.is_admin ? `<form class="edit" data-lorawan-setting="remove"><button type="submit" class="btn danger">Remove device</button>
          <div class="note">Deletes its key, session and Home Assistant entities. It must be approved again to rejoin.</div><div class="note" role="status"></div></form>` : ""}`;
    }
    _fold(name, key) { return `data-lw-fold="${name}"${this._lwFolds?.[name] === key ? " open" : ""}`; }
    _stamp(at) { return new Date(at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); }
    // Where a tracker is: the place of the strongest beacon or access point it heard that the user has named.
    _locationHtml(d, editable) {
      const loc = d.lorawan_app?.location;
      if (!loc) return "";
      const scale = { label: "a nearby transmitter", lo: -100, hi: -30, fair: -85, good: -70 };
      const room = loc.room, seen = loc.scan?.seen || [];
      const button = (mac, name) => editable ? `<button type="button" class="chip" data-place="${esc(mac)}" data-place-name="${esc(name || "")}">${name ? "Rename" : "Name this place"}</button>` : "";
      const rows = seen.map((e) => `<tr><td>${e.name ? esc(e.name) : `<span class="mono" title="Not named yet">${esc(e.mac)}</span>`}<div class="note" style="margin:0">${e.kind === "wifi" ? "Wi-Fi access point" : "Bluetooth beacon"}${e.name ? ` · <span class="mono">${esc(e.mac)}</span>` : ""}</div></td>
        <td class="sig">${gaugeHtml(e.rssi, scale)}</td><td class="num">${esc(e.rssi)} dBm${e.offset ? ` (${e.offset > 0 ? "+" : ""}${esc(e.offset)})` : ""}</td><td>${button(e.mac, e.name)}</td></tr>`).join("");
      const heard = new Set(seen.map((e) => e.mac)), others = loc.places.filter((place) => !heard.has(place.mac));
      const head = room ? `<div class="room-now"><b>${esc(room.name)}</b><span class="note" style="margin:0">since ${esc(this._stamp(room.since))}${room.pending ? ` · ${esc(room.pending)} was stronger in the last report` : ""}</span></div>`
        : `<div class="note">No room yet. Name one of the transmitters below after the place it sits in, and this tracker gets a Room.</div>`;
      const moves = loc.history;
      return `<section class="loc"><h3>Location</h3>${head}
        ${loc.scan ? `<div class="note">Last scan, ${esc(this._stamp(loc.scan.at))}. The room is the named place with the strongest signal; a new room must win by 6 dB, or twice in a row.</div><table>${rows || '<tr><td class="note">The scan heard nothing.</td></tr>'}</table>` : ""}
        ${others.length ? `<details class="lwf" ${this._fold("places", d.key)}><summary>Other named places (${others.length})</summary><table>${others.map((place) => `<tr><td>${esc(place.name)}</td><td class="mono">${esc(place.mac)}</td><td>${button(place.mac, place.name)}</td></tr>`).join("")}</table></details>` : ""}
        ${moves.length ? `<details class="lwf" ${this._fold("rooms", d.key)}><summary>Room history (${moves.length})</summary><div class="note">Latest first, with the reason for each move. The last 100 are kept.</div>
          <div class="scroll"><table><tr><th>Time</th><th>Move</th><th>Why</th></tr>${moves.map((m) => `<tr><td style="white-space:nowrap">${esc(this._stamp(m.at))}</td><td>${m.from ? `${esc(m.from)} → ` : ""}${esc(m.to)}</td><td style="white-space:normal">${esc(m.why)}</td></tr>`).join("")}</table></div></details>` : ""}</section>`;
    }
    // The device's own settings and buttons, drawn from what its profile declares. Nothing here is written per model.
    _pluginHtml(d, editable) {
      const p = d.lorawan_app?.plugin;
      if (!p) return "";
      const text = (f, v) => v == null ? "" : f.type === "select" ? (f.options.find((o) => o.value === v)?.label ?? String(v)) : f.type === "boolean" ? (v ? "On" : "Off") : `${v}${f.unit ? ` ${f.unit}` : ""}`;
      const states = { queued: ["wait", "Waiting for the device's next report"], sent: ["wait", "Sent, waiting for the device to acknowledge"],
        acknowledged: ["wait", "Acknowledged, waiting for the device to report it"], failed: ["bad", "Not acknowledged. Save again to retry"],
        differs: ["bad", "The device still reports a different value"] };
      const current = (name) => p.wanted[name]?.value ?? p.reported[name];
      const rows = p.fields.map((f) => {
        const want = p.wanted[f.name], known = f.name in p.reported, value = current(f.name);
        const attrs = `name="${esc(f.name)}" data-value-type="${esc(f.type)}"${editable && p.editable ? "" : " disabled"}`;
        const options = f.type === "select" ? f.options : f.type === "boolean" ? [{ value: true, label: "On" }, { value: false, label: "Off" }] : null;
        const saved = value == null ? "" : options ? JSON.stringify(value) : String(value);
        const control = options ? `<select ${attrs} data-saved-value="${esc(saved)}">${value == null ? '<option value="">Not known yet</option>' : ""}${options.map((o) => `<option value="${esc(JSON.stringify(o.value))}"${o.value === value ? " selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`
          : `<input ${attrs} type="number" step="${f.type === "integer" ? 1 : "any"}"${f.min != null ? ` min="${esc(f.min)}"` : ""}${f.max != null ? ` max="${esc(f.max)}"` : ""} value="${esc(saved)}" data-saved-value="${esc(saved)}">${f.unit ? `<span class="note" style="margin:0">${esc(f.unit)}</span>` : ""}`;
        const [tone, label] = want ? states[want.state] || states.queued : known ? ["ok", "Confirmed"] : ["", "Not reported yet"];
        const tries = want?.state === "sent" && want.tries > 1 ? ` (send ${want.tries} of ${p.max_tries})` : "";
        const shown = !f.show_if || Object.entries(f.show_if).every(([name, v]) => current(name) === v);
        return `<div class="pset"${f.show_if ? ` data-show-if="${esc(JSON.stringify(f.show_if))}"` : ""}${shown ? "" : " hidden"}><label>${esc(f.label)}</label>
          <div class="ctl">${control}<span class="pst ${tone}">${esc(label + tries)}</span></div>
          ${want && known ? `<div class="note">The device reports: ${esc(text(f, p.reported[f.name]))}</div>` : ""}${f.help ? `<div class="note">${esc(f.help)}</div>` : ""}</div>`;
      }).join("");
      const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`, span = (s) => s < 5400 ? count(Math.round(s / 60), "minute") : s < 172800 ? count(Math.round(s / 3600), "hour") : count(Math.round(s / 86400), "day");
      const wait = `A change is sent in answer to the device's next report${p.wait_s ? `, which can be up to ${span(p.wait_s)} away` : ""}. It shows as confirmed once the device reports the new value itself.`;
      const actions = editable ? p.actions.map((a) => `<button type="button" class="chip" data-plugin-action="${esc(a.name)}" title="${esc(a.help)}"${a.pending ? " disabled" : ""}>${esc(a.label)}${a.pending ? " · waiting for the device" : ""}</button>`).join("") : "";
      const log = p.history;
      return `<section class="loc"><div class="loc-head"><h3>Device settings</h3><div class="interval-controls">${actions}</div></div><div class="note" role="status" data-plugin-status></div>
        ${p.fields.length ? `<form data-lorawan-setting="plugin">${rows}<div class="note">${esc(wait)}${p.reported_at ? ` Last reported ${esc(this._stamp(p.reported_at))}.` : " The device has not reported its settings yet: use Read settings."}</div>
          <button type="submit" class="btn" data-save-change hidden>Save changes</button><div class="note" role="status"></div></form>` : ""}
        <details class="lwf" ${this._fold("plugin", d.key)}><summary>Settings history${log.length ? ` (${log.length})` : ""}</summary>
        ${log.length ? `<div class="note">Latest first. Every change asked for, when the device acknowledged it and when it reported the new value. The last 100 are kept.</div>
          <div class="scroll"><table><tr><th>Time</th><th>What happened</th></tr>${log.map((e) => `<tr><td style="white-space:nowrap">${esc(this._stamp(e.at))}</td><td${e.warn ? ' class="bad"' : ""} style="white-space:normal;overflow-wrap:anywhere">${esc(e.text)}</td></tr>`).join("")}</table></div>`
        : `<div class="note">Nothing yet. Each change appears here with what came of it.</div>`}</details></section>`;
    }
    async _pluginCall(button, message) {
      const key = this._sel, status = button.closest("section")?.querySelector("[data-plugin-status]");
      button.disabled = true;
      try {
        const device = await this._hass.callWS({ key, ...message });
        this._devices.set(device.key, device);
        if (this._sel === key) { this._loRaWANSettingsHtml = null; this._render(); }
      } catch (err) {
        button.disabled = false;
        if (status) status.textContent = err.message || "Could not reach the device.";
      }
    }
    _namePlace(button) {
      const was = button.dataset.placeName;
      const name = window.prompt(was ? "Rename this place. Leave it empty to forget this transmitter." : "Which place is this transmitter in? For example: Garage", was);
      if (name == null || name.trim() === was || (!was && !name.trim())) return;
      this._pluginCall(button, { type: "radioha/lorawan/place", mac: button.dataset.place, name: name.trim() });
    }
    _configurationForm(app, editable) {
      if (!editable) return "";
      const saved = app.configuration.request?.values;
      const fields = app.configuration.fields.map((field) => {
        const value = saved ? saved[field.name] : field.default;
        const required = field.required === false ? "" : " required";
        const attributes = `name="${esc(field.name)}" data-value-type="${esc(field.type)}"${required}`;
        let control;
        if (field.type === "boolean" || field.type === "select") {
          const options = field.type === "select" ? field.options : [{ value: true, label: "On" }, { value: false, label: "Off" }];
          const selected = options.find((option) => option.value === value);
          const initial = selected ? JSON.stringify(selected.value) : "";
          control = `<select ${attributes} data-saved-value="${esc(initial)}"><option value="">Choose…</option>${options.map((option) =>
            `<option value="${esc(JSON.stringify(option.value))}"${option === selected ? " selected" : ""}>${esc(option.label)}</option>`).join("")}</select>`;
        } else {
          const limits = field.type === "text" ? `type="text" maxlength="${field.max_length ?? 256}"` :
            `type="number" step="${field.type === "integer" ? 1 : "any"}"${field.min != null ? ` min="${esc(field.min)}"` : ""}${field.max != null ? ` max="${esc(field.max)}"` : ""}`;
          control = `<input ${attributes} ${limits} value="${esc(value)}" data-saved-value="${esc(value)}">`;
        }
        return `<label>${esc(field.label)}${control}</label>`;
      }).join("");
      return `<form data-lorawan-setting="configuration" data-profile="${esc(app.profile)}">
        <div class="interval-controls">${fields}</div><button type="submit" class="btn" data-save-change hidden>Queue settings</button><div class="note" role="status"></div></form>`;
    }
    _intervalStatus(request) {
      if (!request) return "";
      const acknowledged = request.status === "acknowledged";
      const confirmed = acknowledged || request.status === "confirmed";
      const date = confirmed && Number.isFinite(request.synced_at) ? new Date(request.synced_at * 1000) : null;
      const icon = confirmed ? '<rect x="3" y="3" width="14" height="14" rx="2"/><path d="m6 10 3 3 5-6"/>' :
        '<circle cx="10" cy="11.5" r="6"/><path d="M8 2h4m-2 0v3.5m0 2.5v3.5l2 1"/>';
      const label = confirmed ? (date ? `Last sync <time datetime="${date.toISOString()}">${esc(date.toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }))}</time>` : acknowledged ? "Device acknowledged" : "Interval confirmed") :
        request.status === "sent" ? "Sent · waiting for confirmation" : "Queued for next report";
      return `<div class="interval-status${confirmed ? " confirmed" : ""}"${acknowledged ? ' title="The device acknowledged receiving the configuration command."' : ""}>
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icon}</svg>
        <span>${label}${request.error ? ` · ${esc(request.error)}` : ""}</span></div>`;
    }
    _renderSyncStatus(box, request) {
      if (!box) return;
      const markup = this._intervalStatus(request);
      if (markup !== box._statusHtml) box.innerHTML = box._statusHtml = markup;
    }
    _soilSettings(d, editable) {
      const calibration = d.soil_calibration;
      if (!calibration) return "";
      const message = calibration.reference === "manufacturer" ? "Using Makerfabs’s typical 3.0 V ADC readings." :
        calibration.dry_adc == null ? "Enter the ADC readings for dry and saturated soil to calculate a percentage." : "Using this sensor’s dry and wet ADC readings.";
      return `<h3>Soil moisture calibration</h3><div class="note">${message}</div>${editable ? `<form data-lorawan-setting="soil">
        <div class="profile-references"><label>Dry ADC<input name="dry_adc" type="number" min="0" max="65535" value="${esc(calibration.dry_adc ?? "")}" data-saved-value="${esc(calibration.dry_adc ?? "")}" required></label>
        <label>Wet ADC<input name="wet_adc" type="number" min="0" max="65535" value="${esc(calibration.wet_adc ?? "")}" data-saved-value="${esc(calibration.wet_adc ?? "")}" required></label></div>
        <div class="wt-actions"><button type="submit" class="btn" data-save-change hidden>Save calibration</button>
        ${calibration.reference === "device" ? '<button type="submit" class="chip" value="reset" formnovalidate>Reset calibration</button>' : ""}</div>
        <div class="note" role="status"></div></form>` : ""}`;
    }
    // Wi-Fi traffic on each 2.4 GHz channel, as surveyed by a gateway's ESP-NOW radio.
    _wifiScanHtml(g, now) {
      const scan = g.wifi_scan;
      if (!g.wifi_scan_supported && !scan) return "";
      const busy = this._wifiScanBusy === g.key, error = this._wifiScanMsg?.key === g.key ? this._wifiScanMsg.text : "";
      const top = scan ? Math.max(1, ...scan.channels.map((c) => c.frames_per_s)) : 1;
      const rows = scan ? scan.channels.map((c) => {
        const marks = [c.channel === scan.home_channel ? "in use" : "", c.channel === scan.quietest ? "quietest of 1, 6, 11" : ""].filter(Boolean).join(" · ");
        return `<tr${c.channel === scan.home_channel ? ' class="wscan-home"' : ""}><td>${c.channel}${marks ? ` <small>${marks}</small>` : ""}</td>
          <td><span class="scan-busy"><i style="--busy:${Math.round(100 * c.frames_per_s / top)}%"></i>${Math.round(c.frames_per_s)}/s</span></td>
          <td>${c.access_points}</td><td>${c.strongest_dbm == null ? "—" : `${c.strongest_dbm} dBm`}</td></tr>`;
      }).join("") : "";
      const advice = !scan || scan.quietest == null ? "" : scan.quietest === scan.home_channel ? `Channel ${scan.home_channel} is the quietest of 1, 6 and 11.` :
        `Channel ${scan.quietest} is quieter than channel ${scan.home_channel}. Moving means changing the channel on this gateway and on every node.`;
      return `<section class="cfg" aria-label="Wi-Fi channel interference"><div class="wt-head"><h5>Channel interference</h5>${g.wifi_scan_supported && this._hass?.user?.is_admin !== false ? `<button class="chip" data-gw-wifi-scan ${busy ? "disabled" : ""}>${busy ? "Scanning…" : "Scan channels"}</button>` : ""}</div>
        ${error ? `<div class="msg err" role="status">${esc(error)}</div>` : ""}
        ${scan ? `<div class="wscan"><table><thead><tr><th>Channel</th><th>Wi-Fi frames</th><th title="Access points heard on this channel">APs</th><th>Strongest</th></tr></thead><tbody>${rows}</tbody></table></div>
          <div class="note">Scanned ${ago(scan.at, now)}. ${esc(advice)}</div>` : ""}
        <div class="note">Counts Wi-Fi traffic only; Zigbee, Bluetooth and microwave ovens do not show. A scan takes about 5 seconds, and nodes are not heard while it runs.</div></section>`;
    }
    async _runWifiScan(key) {
      if (this._wifiScanBusy) return;
      this._wifiScanBusy = key; this._wifiScanMsg = null; this._gwForce = true; this._render();
      try {
        const view = await this._hass.callWS({ type: "radioha/gateway/wifi_scan", key });
        this._gateways.set(view.key, view);
      } catch (err) { this._wifiScanMsg = { key, text: err.message || "The scan failed." }; }
      this._wifiScanBusy = null; this._gwForce = true; this._render();
    }
    // ---- Add a gateway: the wizard, and unknown gateways waiting to be added ----
    _setPending(view) {
      if (!view) return;
      this._pendingGw = view.pending || []; this._ignoredGw = view.ignored || [];
    }
    _gwPendingHtml(now) {
      const admin = this._hass?.user?.is_admin;
      return this._pendingGw.map((p) => `<div class="gw pend" data-eui="${esc(p.eui)}"><div class="h">${icon("tower")}<b>New gateway found</b><div class="sp"></div><span class="pill idle"><b></b>Not added</span></div>
        <div class="kv"><span>Gateway EUI</span><span class="mono">${esc(p.eui)}</span><span>Sending from</span><span class="mono">${esc(p.ip)}</span>
        <span>First seen</span><span>${ago(p.first_seen, now)}</span><span>Last seen</span><span>${ago(p.last_seen, now)}</span><span>Messages</span><span>${Number(p.packets).toLocaleString()}</span></div>
        <div class="note">Nothing this gateway hears is used until you add it.</div>
        ${admin ? `<div class="wt-actions"><button class="btn" data-gw-pending="add">Add this gateway</button><button class="chip" data-gw-pending="ignore">Ignore</button></div>` : ""}</div>`).join("");
    }
    // Which gateway hears which device, how strongly, and how many of the device's packets each gateway caught.
    _coverageHtml(gws, devs, now) {
      const heard = devs.filter((d) => Object.values(d.signal || {}).some((s) => s.rssi != null));
      if (gws.length < 2 || !heard.length) return "";
      const systems = [...new Set(heard.map((d) => d.system || "Other"))].sort();
      if (!systems.includes(this._covSystem)) this._covSystem = systems.includes("LoRaWAN") ? "LoRaWAN" : systems[0];
      const rows = heard.filter((d) => (d.system || "Other") === this._covSystem).sort((a, b) => String(a.name).localeCompare(String(b.name)));
      const cols = gws.filter((g) => rows.some((d) => d.signal?.[g.key]?.rssi != null));
      const best = {}, hears = {};
      const body = rows.map((d) => {
        const stale = Math.max(3 * (Number(d.state?.report_interval_s) || 0), 3600);
        let top = null;
        cols.forEach((g) => { const s = d.signal?.[g.key]; if (s?.avg != null && now - s.last <= stale && (top == null || s.avg > d.signal[top].avg)) top = g.key; });
        if (top) best[top] = (best[top] || 0) + 1;
        return `<tr><td><span>${esc(d.name)}</span></td>${cols.map((g) => {
          const s = d.signal?.[g.key];
          if (!s || s.rssi == null) return `<td class="none">Not heard</td>`;
          const old = now - s.last > stale; if (!old) hears[g.key] = (hears[g.key] || 0) + 1;
          const of = s.base_packets == null ? 0 : d.packets - s.base_packets, got = Math.min(s.count - (s.base_count || 0), of);
          const pct = of > 0 ? Math.round(100 * got / of) : null;
          const rate = pct == null ? "" : `<small class="${of < 5 ? "" : pct < 75 ? "poor" : pct < 95 ? "low" : ""}">${of < 5 ? `Caught ${got} of ${of}` : `Caught ${pct}% (${got.toLocaleString()} of ${of.toLocaleString()})`}</small>`;
          // Link speed: LoRa bit rate is SF x BW / 2^SF, less the 4/5 coding overhead.
          const lr = /^SF(\d+)BW(\d+)/.exec(s.data_rate || ""), bps = lr ? lr[1] * lr[2] * 1000 / 2 ** lr[1] * 0.8 : 0;
          const link = lr ? `<small title="Spreading factor ${lr[1]}, ${lr[2]} kHz bandwidth, about ${Math.round(bps).toLocaleString()} bits per second">${rateWords(s.data_rate) ? esc(rateWords(s.data_rate).join(" · ")) + "<br>" : ""}SF${lr[1]} · ${lr[2]} kHz · ${bps >= 1000 ? (bps / 1000).toFixed(1) + " kbps" : Math.round(bps) + " bps"}</small>` : s.data_rate === "ESPNOW" ? `<small>ESP-NOW</small>` : "";
          return `<td class="${g.key === top ? "best" : ""}${old ? " old" : ""}" title="Latest ${s.rssi} dBm${s.snr != null ? `, signal-to-noise ${s.snr} dB` : ""}${s.data_rate ? `, ${esc(s.data_rate)}` : ""}"><b>${Math.round(s.avg ?? s.rssi)} dBm</b>${s.snr != null ? ` <span class="mut">SNR ${s.snr}</span>` : ""}${gaugeHtml(Math.round(s.avg ?? s.rssi), signalScale(d, s))}${link}${rate}<small>${old ? "Last heard " : ""}${ago(s.last, now)}</small></td>`;
        }).join("")}</tr>`;
      }).join("");
      const chips = systems.length > 1 ? `<div class="gw-top">${systems.map((s) => `<button class="chip${s === this._covSystem ? " on" : ""}" data-cov="${esc(s)}">${esc(s)}</button>`).join("")}</div>` : "";
      return `<div class="panel gw-wide cov"><h3>Coverage</h3><div class="note">Average signal each gateway gets from each device, and the share of the device's packets it caught since counting began for that pair. The strongest gateway for each device is outlined in green.</div>${chips}
        <table><thead><tr><th>Device</th>${cols.map((g) => `<th>${esc(g.name)}</th>`).join("")}</tr></thead><tbody>${body}</tbody>
        <tfoot><tr><td>${rows.length} device${rows.length === 1 ? "" : "s"}</td>${cols.map((g) => `<td>Hears ${hears[g.key] || 0}, strongest for ${best[g.key] || 0}</td>`).join("")}</tr></tfoot></table></div>`;
    }
    _gwIgnoredHtml() {
      if (!this._ignoredGw.length || !this._hass?.user?.is_admin) return "";
      return `<details class="gw-wide gw-ignored"><summary>Ignored gateways (${this._ignoredGw.length})</summary>${this._ignoredGw.map((eui) => `<div class="wt-actions" data-eui="${esc(eui)}"><span class="mono">${esc(eui)}</span><button class="chip" data-gw-pending="restore">Stop ignoring</button></div>`).join("")}
        <div class="note">A gateway you stop ignoring is listed again the next time it sends to Home Assistant.</div></details>`;
    }
    async _gwPendingAction(action, eui) {
      if (action === "add") { this._gwWizOpen({ step: "name", eui, found: true }); return; }
      try {
        this._setPending(await this._hass.callWS({ type: "radioha/gateways/pending", eui, action }));
        this._gwForce = true; this._render();
      } catch (err) { window.alert(err.message || "Could not change the gateway list."); }
    }
    async _gwRemove(key) {
      const g = this._gateways.get(key);
      if (!g || !window.confirm(`Remove ${g.name}? RadioHA stops using what it hears. Devices stay, and you can add the gateway again later.`)) return;
      try { await this._hass.callWS({ type: "radioha/gateways/lorawan/remove", key }); }
      catch (err) { window.alert(err.message || "Could not remove the gateway."); }
    }
    _gwWizOpen(state = {}) {
      this._gwWiz = { step: "kind", model: "dragino", ...state };
      clearInterval(this._gwWizTimer);
      this._gwWizTimer = setInterval(() => this._gwWizTick(), 3000);
      this._renderGwWiz();
      this._gwWizLoad();
    }
    async _gwWizLoad() {
      const w = this._gwWiz;
      if (!w || w.loading) return;
      w.loading = true;
      try { w.setup = await this._hass.callWS({ type: "radioha/gateways/setup" }); w.setupError = null; }
      catch (err) { w.setupError = err.message || String(err); }
      w.loading = false;
      if (this._gwWiz === w) this._renderGwWiz();
    }
    _gwWizTick() {
      const w = this._gwWiz;
      if (!w) { clearInterval(this._gwWizTimer); return; }
      if (w.step === "esphome") this._gwWizLoad();
      else if (w.step === "listen" || w.step === "done") this._renderGwWiz();
    }
    _gwWizClose() {
      clearInterval(this._gwWizTimer);
      this._gwWiz = null;
      const dialog = this.shadowRoot.getElementById("gw-wizard");
      if (dialog?.open) dialog.close();
    }
    _gwWizClick(b) {
      const w = this._gwWiz, value = b.dataset.value;
      if (!w) return;
      switch (b.dataset.gww) {
        case "close": this._gwWizClose(); return;
        case "go": w.step = value; if (value === "listen") w.listenStart = this.now(); break;
        case "back": w.step = { listen: "point", name: w.found ? "kind" : "listen", esphome: w.fromEsp32 ? "esp32" : "kind" }[w.step] || "kind"; w.fromEsp32 = false; break;
        case "esp-next": w.step = "esphome"; w.fromEsp32 = true; this._gwWizLoad(); break;
        case "pick": w.step = "name"; w.eui = value; w.found = false; w.manual = false; break;
        case "manual": w.step = "name"; w.eui = ""; w.found = false; w.manual = true; break;
        case "copy":
          navigator.clipboard?.writeText(value).then(() => { b.textContent = "Copied"; setTimeout(() => { b.textContent = "Copy"; }, 1500); }).catch(() => {});
          return;
      }
      this._renderGwWiz();
    }
    async _gwWizSave(form) {
      const w = this._gwWiz, error = form.querySelector("[data-gww-error]"), button = form.querySelector("button[type=submit]");
      if (!w) return;
      error.hidden = true; button.disabled = true;
      try {
        const view = await this._hass.callWS({ type: "radioha/gateways/lorawan/save", eui: form.eui.value, name: form.name.value,
          channel_plan: form.channel_plan.value, new: !w.edit });
        this._gateways.set(view.key, view);
        this._gwForce = true;
        if (w.edit) { this._gwWizClose(); this._render(); return; }
        w.step = "done"; w.key = view.key; w.addedAt = this.now();
        this._tab = "gateways"; this._render(); this._renderGwWiz();
      } catch (err) {
        error.textContent = err.message || "Could not save the gateway."; error.hidden = false; button.disabled = false;
      }
    }
    _renderGwWiz() {
      const dialog = this.shadowRoot.getElementById("gw-wizard"), w = this._gwWiz;
      if (!dialog || !w) return;
      const now = this.now(), s = w.setup, port = s?.port ?? 1700;
      const address = s?.address || "Home Assistant's IP address";
      const copy = (v) => s?.address || v !== address ? ` <button type="button" class="chip" data-gww="copy" data-value="${esc(v)}">Copy</button>` : "";
      const lwGateways = [...this._gateways.values()].filter((g) => g.lorawan);
      let title = "Add a gateway", body, back = true;
      if (w.step === "kind") {
        back = false;
        const found = this._pendingGw.length;
        body = `<p>What do you have?</p><div class="pair-options">
          <button data-gww="go" data-value="point"><b>A LoRaWAN gateway you bought</b><small>Dragino, RAK, LilyGO T-SX1302 or any other gateway that runs the Semtech packet forwarder</small></button>
          <button data-gww="go" data-value="esp32"><b>An ESP32 board with a radio</b><small>A CC1101 for 433 MHz devices or an SX1276 for LoRa. It needs RadioHA firmware first</small></button>
          <button data-gww="esp-next"><b>It is already in Home Assistant</b><small>Check which ESPHome devices RadioHA sees as gateways</small></button></div>
          ${found ? `<div class="note">${found === 1 ? "One gateway is" : `${found} gateways are`} already sending to Home Assistant. <button type="button" class="chip" data-gww="go" data-value="listen">Show ${found === 1 ? "it" : "them"}</button></div>` : ""}`;
      } else if (w.step === "point") {
        const m = GATEWAY_MODELS[w.model] || GATEWAY_MODELS.other;
        body = `<p>Step 1 of 3. Open the gateway's own settings page and point it at Home Assistant.</p>
          <div class="cfg"><label for="gww-model">Gateway</label><select id="gww-model" data-gww-model>${Object.entries(GATEWAY_MODELS).map(([k, v]) => `<option value="${k}"${k === w.model ? " selected" : ""}>${esc(v.label)}</option>`).join("")}</select></div>
          <ol class="pair-list"><li>${esc(m.where)}</li><li>Enter these values:
          <div class="kv gww-kv"><span>Server address</span><span class="mono">${esc(address)}${copy(address)}</span>
          <span>Uplink port</span><span class="mono">${esc(port)}</span><span>Downlink port</span><span class="mono">${esc(port)}</span></div></li>
          <li>${esc(m.plan)}</li><li>${esc(m.save)}</li></ol>
          <div class="note">Type the address as numbers. A name such as homeassistant.local often does not work on a gateway.</div>
          ${w.setupError ? `<div class="msg err">${esc(w.setupError)}</div>` : s && !s.listening ? `<div class="msg err">RadioHA could not open UDP port ${esc(port)} on Home Assistant, so no gateway can reach it. Check the Home Assistant log.</div>` : ""}
          <div class="wt-actions"><button class="btn" data-gww="go" data-value="listen">Next: find the gateway</button></div>`;
      } else if (w.step === "listen") {
        const list = this._pendingGw, waited = now - (w.listenStart || now);
        body = `<p>Step 2 of 3. ${list.length ? "Choose your gateway." : `Waiting for a gateway to send to ${esc(address)} port ${esc(port)}.`}</p>
          ${list.length ? `<div class="pair-options">${list.map((p) => `<button data-gww="pick" data-value="${esc(p.eui)}"><b class="mono">${esc(p.eui)}</b><small>Sending from ${esc(p.ip)} · last heard ${ago(p.last_seen, now)}</small></button>`).join("")}</div>
            <div class="note">The EUI is printed on the gateway's settings page, and often on its label.</div>`
            : `<div class="gww-wait"><span class="pill idle"><b></b>Listening</span><span class="note">A gateway usually shows up within 30 seconds of saving its settings.</span></div>
            ${waited > 60 ? `<div class="note"><b>Nothing yet.</b> Check these on the gateway:<ul class="pair-list"><li>Its settings were saved and applied.</li><li>The server address is ${esc(address)}, typed as numbers, not a name.</li><li>Both ports are ${esc(port)}.</li><li>It is set to Semtech UDP, not Basics Station or MQTT.</li><li>It is on the same network as Home Assistant, with no firewall between them.</li></ul></div>` : ""}`}
          ${this._ignoredGw.length ? `<div class="note">${this._ignoredGw.length} ignored ${this._ignoredGw.length === 1 ? "gateway is" : "gateways are"} not listed. Stop ignoring ${this._ignoredGw.length === 1 ? "it" : "them"} at the bottom of the Gateways tab.</div>` : ""}
          <div class="wt-actions"><button type="button" class="chip" data-gww="manual">Enter the EUI by hand</button></div>`;
      } else if (w.step === "name") {
        if (w.edit) { title = "Gateway settings"; back = false; }
        const plans = s?.channel_plans || ["US915", ...[1, 2, 3, 4, 5, 6, 7, 8].map((n) => `US915 sub-band ${n}`)];
        const usual = w.plan || lwGateways[0]?.lorawan.channel_plan || "US915 sub-band 2";
        const name = w.name ?? (w.eui ? `LoRaWAN gateway ${w.eui.slice(-4)}` : "");
        body = `${w.edit ? "" : `<p>${w.found ? "" : "Step 3 of 3. "}Name the gateway and choose its channel plan.</p>`}
          <form data-gww-form class="cfg" autocomplete="off">
          <label for="gww-eui">Gateway EUI</label><input id="gww-eui" name="eui" class="mono" type="text" maxlength="40" value="${esc(w.eui || "")}" ${w.manual ? "required" : "readonly"} autocapitalize="off" spellcheck="false">
          ${w.manual ? `<div class="note">16 characters (0–9, A–F), from the gateway's settings page or label. Dashes and colons are allowed.</div>` : ""}
          <label for="gww-name">Name</label><input id="gww-name" name="name" type="text" maxlength="60" value="${esc(name)}" required>
          <label for="gww-plan">Channel plan</label><select id="gww-plan" name="channel_plan">${plans.map((p) => `<option${p === usual ? " selected" : ""}>${esc(p)}</option>`).join("")}</select>
          <div class="note">Choose the plan the gateway itself is set to. "US915" alone means all 64 channels.${lwGateways.length && !w.edit ? ` Your other LoRaWAN ${lwGateways.length === 1 ? "gateway uses" : "gateways use"} ${esc(lwGateways[0].lorawan.channel_plan)}.` : ""}</div>
          <div class="msg err" role="status" data-gww-error hidden></div>
          <div class="wt-actions"><button class="btn" type="submit">${w.edit ? "Save" : "Add gateway"}</button></div></form>`;
      } else if (w.step === "done") {
        back = false; title = "Gateway added";
        const g = this._gateways.get(w.key), on = g && this._gwOnline(g, now);
        body = g ? `<p><b>${esc(g.name)}</b> has been added. No restart is needed.</p>
          <div class="kv"><span>Link to Home Assistant</span><span>${on ? `<span class="pill"><b></b>Online</span>` : now - w.addedAt > 45 ? "Not heard from yet. Check that the gateway is still powered and sending." : "Waiting for the gateway…"}</span>
          <span>Radio packets</span><span>${g.packets ? `${g.packets.toLocaleString()} heard, the last ${ago(g.last_seen, now)}` : "None yet"}</span></div>
          ${g.packets ? "" : `<div class="note">The count rises when a LoRaWAN device in range transmits. You can close this now; the gateway's card keeps counting.</div>`}
          <div class="wt-actions"><button class="btn" data-gww="close">Done</button></div>` : `<p>The gateway was removed.</p>`;
      } else if (w.step === "esp32") {
        const repo = "https://github.com/sweitzja/radioha/blob/main";
        body = `<p>An ESP32 gateway runs RadioHA's firmware, installed with ESPHome.</p>
          <ol class="pair-list"><li>Take the file for your radio: <a href="${repo}/esphome/radioha-gateway.yaml" target="_blank" rel="noopener noreferrer">radioha-gateway.yaml</a> for a CC1101 (433 MHz: Lutron Caseta, WirelessTag), or <a href="${repo}/esphome/radioha-makerfabs.yaml" target="_blank" rel="noopener noreferrer">radioha-makerfabs.yaml</a> for an SX1276 or RFM95 (LoRa).</li>
          <li>Change the pins to match your board. Wiring is in <a href="${repo}/docs/GATEWAY_DESIGN.md" target="_blank" rel="noopener noreferrer">GATEWAY_DESIGN.md</a> and <a href="${repo}/docs/LORA_GATEWAY.md" target="_blank" rel="noopener noreferrer">LORA_GATEWAY.md</a>.</li>
          <li>Install it with ESPHome Device Builder.</li><li>Add the device when Home Assistant discovers it.</li></ol>
          <div class="wt-actions"><button class="btn" data-gww="esp-next">Next: check it in Home Assistant</button></div>`;
      } else {
        const rows = s?.esphome || [], found = rows.filter((e) => e.gateway), others = rows.filter((e) => !e.gateway);
        const row = (e) => {
          const g = this._gateways.get(e.gateway), heard = g?.last_seen;
          return `<div class="gww-row"><div class="h"><b>${esc(e.name)}</b><div class="sp"></div><span class="pill ${heard ? "" : "idle"}"><b></b>${heard ? "Working" : "No packet yet"}</span></div>
            <div class="note">${heard ? `RadioHA gateway. Last packet ${ago(heard, now)}.` : "RadioHA gateway firmware found. It shows on the Gateways tab and counts packets once a device in range transmits."}</div></div>`;
        };
        body = `<p>RadioHA finds an ESP32 gateway by itself once its firmware is installed and the device has been added to Home Assistant through ESPHome. There is nothing to switch on.</p>
          ${w.setupError ? `<div class="msg err">${esc(w.setupError)}</div>` : !s ? `<div class="note">Loading…</div>` : `<h4>Gateways found (${found.length})</h4>${found.map(row).join("") || `<div class="note">None yet. A gateway appears here within a few seconds of being added to Home Assistant.</div>`}
          ${others.length ? `<details class="gw-ignored"><summary>${others.length} other ESPHome ${others.length === 1 ? "device" : "devices"} without RadioHA gateway firmware</summary><div class="note">${others.map((e) => esc(e.name)).join(" · ")}</div>
            <div class="note">If your board is in this list, it is running different firmware. Install one of RadioHA's gateway files on it.</div></details>` : ""}
          <div class="wt-actions"><a href="/config/integrations/integration/esphome">Open ESPHome in Home Assistant</a></div>`}
          <div class="note">This list refreshes by itself.</div>`;
      }
      const html = `<div class="pair-head"><h2 id="gww-title">${title}</h2><button type="button" data-gww="close" class="pair-close" aria-label="Close">×</button></div>${body}${back ? `<div class="wt-actions"><button type="button" data-gww="back" class="chip">Back</button></div>` : ""}`;
      if (html !== w.html) { w.html = html; dialog.innerHTML = html; }
      if (!dialog.open) dialog.showModal();
    }
    async _setGatewayPower(key) {
      const g = this._gateways.get(key), now = g?.lorawan?.tx_power ?? 14;
      const answer = window.prompt(`Reply power for ${g.name}, 0 to 27 dBm. The gateway's own settings decide which powers it can produce; higher reaches farther.`, now);
      if (answer === null) return;
      const dbm = Number(answer);
      if (!Number.isInteger(dbm) || dbm < 0 || dbm > 27) { window.alert("Enter a whole number from 0 to 27."); return; }
      try {
        const view = await this._hass.callWS({ type: "radioha/lorawan/gateway/power", key, dbm });
        this._gateways.set(view.key, view); this._render();
      } catch (err) { window.alert(err.message || "Could not change the reply power."); }
    }
    // ---- LoRaWAN traffic: everything the gateways heard and sent ----
    _lwSeries(rate) {
      // Colour follows the spreading factor, in a fixed order; the exact data rate is in the tooltip and the log.
      if (rate === "ESPNOW") return { slot: 7, label: "ESP-NOW" };
      const sf = Number((/^SF(\d+)/.exec(rate || "") || [])[1]);
      return sf >= 7 && sf <= 12 ? { slot: sf - 6, label: `SF${sf}` } : { slot: 0, label: "Other" };
    }
    _lwChannel(p) {
      const f = p.frequency_hz;
      if (p.data_rate === "ESPNOW" || f > 2.4e9) return f > 2.4e9 ? `ESP-NOW · ch ${Math.round((f / 1e6 - 2407) / 5)}` : "ESP-NOW";
      if (!f) return "";
      const mhz = f / 1e6, near = (x) => Math.abs(x - Math.round(x)) < 0.02;
      let n = null;
      // US915: 125 kHz uplink channels 0-63, 500 kHz uplink channels 64-71, downlink channels 0-7. The grids do not overlap.
      if (p.dir === "down") { if (near((mhz - 923.3) / 0.6)) n = Math.round((mhz - 923.3) / 0.6); }
      else if (near((mhz - 902.3) / 0.2)) n = Math.round((mhz - 902.3) / 0.2);
      else if (near((mhz - 903.0) / 1.6)) n = 64 + Math.round((mhz - 903.0) / 1.6);
      return `${mhz.toFixed(1)} MHz${n != null && n >= 0 && n < 72 ? ` · ch ${n}` : ""}`;
    }
    _lwWho(frame, names) {
      const id = frame.dev_addr || frame.dev_eui;
      if (!id) return { name: "", id: "" };
      return { name: names?.[id] || "", id };
    }
    _lwAir(ms) { return ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)} s` : `${Math.round(ms)} ms`; }
    async _lwLoad(force) {
      const s = this._lw;
      if (s.loading || (!force && Date.now() - s.loadedAt < 4500)) return;
      s.loading = true;
      try {
        const data = await this._hass.callWS({ type: "radioha/lorawan/traffic", span: s.span, limit: 300 });
        if (s.paused && s.data) data.packets = s.data.packets;      // the charts keep moving; the log holds still
        s.data = data; s.error = null;
      } catch (err) { s.error = err.message || "Could not load the traffic."; }
      s.loading = false; s.loadedAt = Date.now();
      this._lwPaint();
    }
    _lwRender() {
      const root = this.shadowRoot.getElementById("lorawan");
      if (!root.firstChild) {
        root.innerHTML = `<div class="bar">
            <span class="lw-seg" role="group" aria-label="Time span">${[[3600, "1 hour"], [21600, "6 hours"], [86400, "24 hours"]].map(([v, l]) => `<button class="chip" data-lw-span="${v}">${l}</button>`).join("")}</span>
            <span class="lw-seg" role="group" aria-label="Measure">${[["packets", "Packets"], ["airtime", "Airtime"]].map(([v, l]) => `<button class="chip" data-lw-metric="${v}">${l}</button>`).join("")}</span>
            <span class="note" style="margin:0" id="lw-status"></span></div>
          <div class="tiles" id="lw-tiles"></div>
          <div class="panel lw-card"><div class="lw-h"><b>Traffic over time</b><span id="lw-legend" class="lw-legend"></span></div>
            <div id="lw-up"></div><div id="lw-down"></div></div>
          <div class="lw-two"><div class="panel lw-card"><div class="lw-h"><b>Devices</b><span class="note" style="margin:0">uplinks, busiest first</span></div><div id="lw-devices"></div></div>
            <div class="panel lw-card"><div class="lw-h"><b>Channels</b><span class="note" style="margin:0">uplinks, in frequency order</span></div><div id="lw-channels"></div></div></div>
          <div class="lw-two" style="margin-top:14px"><div class="panel lw-card"><div class="lw-h"><b>Signal-to-noise ratio</b><span class="note" style="margin:0" id="lw-snr-n"></span></div><div id="lw-snr"></div></div>
            <div class="panel lw-card"><div class="lw-h"><b>Signal strength</b><span class="note" style="margin:0" id="lw-rssi-n"></span></div><div id="lw-rssi"></div></div></div>
          <div class="bar" style="margin-top:16px"><b style="font-weight:500">Packet log</b>
            <select id="lw-type" aria-label="Packet type"><option value="all">All packets</option><option value="up">Uplinks</option><option value="down">Downlinks</option><option value="join">Joins</option><option value="mine">My devices</option><option value="other">Other networks</option><option value="failed">Downlinks not sent</option></select>
            <input id="lw-q" placeholder="Device name, address or EUI" aria-label="Filter by device">
            <button class="chip" id="lw-pause"></button><button class="chip" id="lw-csv">Download CSV</button>
            <span class="note" style="margin:0" id="lw-count"></span></div>
          <div class="panel scroll"><table class="lw-log"><thead><tr><th></th><th>Time</th><th>Packet</th><th>Device</th><th class="num">Counter</th><th class="num">Port</th><th>Channel</th><th>Data rate</th><th>Signal</th><th class="num">Bytes</th><th class="num">Airtime</th><th>MAC commands</th></tr></thead><tbody id="lw-rows"></tbody></table></div>
          <div class="note">Kept in memory since Home Assistant started: the newest 1,000 packets and 24 hours of totals. Copies of one packet heard by several gateways are one row. Packets from devices on other networks are included, because they use the same air.</div>`;
        root.addEventListener("click", (e) => {
          const s = this._lw, t = e.target;
          const span = t.closest("[data-lw-span]"), metric = t.closest("[data-lw-metric]"), row = t.closest("tr[data-lw-id]"), copy = t.closest("[data-lw-copy]");
          if (span) { s.span = Number(span.dataset.lwSpan); this._lwLoad(true); this._lwPaint(); }
          else if (metric) { s.metric = metric.dataset.lwMetric; this._lwPaint(); }
          else if (t.closest("#lw-pause")) { s.paused = !s.paused; if (!s.paused) this._lwLoad(true); this._lwPaint(); }
          else if (t.closest("#lw-csv")) this._lwCsv();
          else if (copy) { navigator.clipboard?.writeText(copy.dataset.lwCopy); copy.textContent = "Copied"; }
          else if (row && !t.closest(".lw-x")) { const id = Number(row.dataset.lwId); s.open.has(id) ? s.open.delete(id) : s.open.add(id); this._lwRows(); }
        });
        root.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.matches("tr[data-lw-id]")) { e.preventDefault(); e.target.click(); } });
        root.querySelector("#lw-type").addEventListener("change", (e) => { this._lw.type = e.target.value; this._lwRows(); });
        root.querySelector("#lw-q").addEventListener("input", (e) => { this._lw.q = e.target.value.trim().toLowerCase(); this._lwRows(); });
        const tip = this.shadowRoot.getElementById("tip");
        root.addEventListener("mousemove", (e) => {
          const mark = e.target.closest("[data-lw-tip]");
          if (!mark) { if (this._lwTipOn) { tip.style.display = "none"; this._lwTipOn = false; } return; }
          tip.innerHTML = mark.dataset.lwTip; tip.style.display = "block"; this._lwTipOn = true;
          const w = tip.offsetWidth, h = tip.offsetHeight;
          tip.style.left = Math.max(8, Math.min(e.clientX + 14, window.innerWidth - w - 8)) + "px";
          tip.style.top = Math.max(8, e.clientY - h - 12 > 8 ? e.clientY - h - 12 : e.clientY + 16) + "px";
        });
        root.addEventListener("mouseleave", () => { tip.style.display = "none"; this._lwTipOn = false; });
        this._lwPaint();
      }
      this._lwLoad(false);
    }
    _lwPaint() {
      const root = this.shadowRoot.getElementById("lorawan"), s = this._lw, d = s.data;
      if (!root.firstChild) return;
      root.querySelectorAll("[data-lw-span]").forEach((b) => b.classList.toggle("on", Number(b.dataset.lwSpan) === s.span));
      root.querySelectorAll("[data-lw-metric]").forEach((b) => b.classList.toggle("on", b.dataset.lwMetric === s.metric));
      root.querySelector("#lw-pause").textContent = s.paused ? "▶ Resume log" : "❚❚ Pause log";
      root.querySelector("#lw-status").innerHTML = s.error ? `<span style="color:var(--bad)">${esc(s.error)}</span>` : d ? "Updates every 5 seconds" : "Loading…";
      if (!d) return;
      const sum = (side) => d.series.reduce((t, row) => { for (const v of Object.values(row[side])) { t[0] += v[0]; t[1] += v[1]; } return t; }, [0, 0]);
      const up = sum(1), down = sum(2), spanLabel = s.span === 3600 ? "the last hour" : s.span === 21600 ? "the last 6 hours" : "the last 24 hours";
      const mine = Object.keys(d.devices).filter((id) => d.names[id]).length, all = Object.keys(d.devices).length;
      root.querySelector("#lw-tiles").innerHTML = [
        ["Uplinks", up[0].toLocaleString(), `heard in ${spanLabel}`],
        ["Downlinks", down[0].toLocaleString(), `sent in ${spanLabel}`],
        ["Airtime", this._lwAir(up[1] + down[1]), `${this._lwAir(up[1])} up · ${this._lwAir(down[1])} down`],
        ["Devices heard", all, `${mine} of mine · ${all - mine} from other networks`],
      ].map(([k, v, n]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="n">${n}</div></div>`).join("");
      const used = new Map();
      for (const row of d.series) for (const side of [1, 2]) for (const rate of Object.keys(row[side])) { const g = this._lwSeries(rate); used.set(g.slot, g.label); }
      root.querySelector("#lw-legend").innerHTML = [...used.entries()].sort((a, b) => (a[0] || 99) - (b[0] || 99))
        .map(([slot, label]) => `<span><i style="background:var(--lw${slot})"></i>${esc(label)}</span>`).join("");
      root.querySelector("#lw-up").innerHTML = this._lwChart(1, "Uplinks");
      root.querySelector("#lw-down").innerHTML = this._lwChart(2, "Downlinks");
      const idx = s.metric === "airtime" ? 1 : 0;
      const bars = (entries, label, tipLabel, order) => {
        const rows = order ? entries.sort(order) : entries.sort((a, b) => b[1][idx] - a[1][idx] || b[1][0] - a[1][0]).slice(0, 10);
        if (!rows.length) return `<div class="lw-empty">Nothing heard in ${spanLabel}.</div>`;
        const peak = Math.max(...rows.map((r) => r[1][idx]), 1e-9);
        return `<div class="lw-bars">${rows.map(([key, v]) => { const [main, sub] = label(key);
          return `<div class="lw-bar" data-lw-tip="${esc(`<h4>${esc(tipLabel(key))}</h4><div class="r"><span>Packets</span><b>${v[0].toLocaleString()}</b></div><div class="r"><span>Airtime</span><b>${this._lwAir(v[1])}</b></div>`)}">
            <span class="lw-bn">${esc(main)}${sub ? ` <small>${esc(sub)}</small>` : ""}</span><span class="lw-bt"><i style="width:${Math.max(1.5, 100 * v[idx] / peak).toFixed(1)}%"></i></span>
            <span class="lw-bv">${idx ? this._lwAir(v[1]) : v[0].toLocaleString()}</span></div>`; }).join("")}</div>${entries.length > rows.length ? `<div class="note">${entries.length - rows.length} more not shown.</div>` : ""}`;
      };
      root.querySelector("#lw-devices").innerHTML = bars(Object.entries(d.devices), (id) => d.names[id] ? [d.names[id], id] : [id, "not mine"], (id) => d.names[id] ? `${d.names[id]} · ${id}` : id);
      const channelName = (hz) => this._lwChannel({ frequency_hz: Number(hz), dir: "up" });
      root.querySelector("#lw-channels").innerHTML = bars(Object.entries(d.channels), (hz) => Number(hz) > 2.4e9 ? [channelName(hz), "2.4 GHz"] : [(Number(hz) / 1e6).toFixed(1) + " MHz", channelName(hz).split(" · ")[1] || ""], (hz) => channelName(hz), (a, b) => Number(a[0]) - Number(b[0]));
      const snr = this._lwHist(d.snr, { step: 2, lo: -22, hi: 16, unit: "dB", marks: [[-7.5, "SF7 floor"], [-15, "SF10 floor"]], label: "Signal-to-noise ratio of LoRa receptions" });
      root.querySelector("#lw-snr").innerHTML = snr.html; root.querySelector("#lw-snr-n").textContent = snr.note;
      const rssi = this._lwHist(d.rssi, { step: 5, lo: -135, hi: -25, unit: "dBm", marks: [], label: "Signal strength of LoRa receptions" });
      root.querySelector("#lw-rssi").innerHTML = rssi.html; root.querySelector("#lw-rssi-n").textContent = rssi.note;
      this._lwRows();
    }
    _lwHist(levels, { step, lo, hi, unit, marks, label }) {
      // One bar per step of signal level; every LoRa reception counts once for each gateway that heard it.
      const entries = Object.entries(levels || {}).map(([k, n]) => [Number(k), n]), total = entries.reduce((t, e) => t + e[1], 0);
      if (!total) return { html: `<div class="lw-empty">No LoRa receptions in this time span. ESP-NOW reports no signal-to-noise ratio.</div>`, note: "" };
      const count = Math.round((hi - lo) / step), bins = new Array(count).fill(0);
      for (const [v, n] of entries) bins[Math.max(0, Math.min(count - 1, Math.floor((v - lo) / step)))] += n;
      const sorted = entries.sort((a, b) => a[0] - b[0]);
      let seen = 0, median = sorted[0][0];
      for (const [v, n] of sorted) { seen += n; if (seen >= total / 2) { median = v; break; } }
      const W = 460, H = 150, L = 34, R = 8, T = 16, B = 20, pw = W - L - R, ph = H - T - B, bw = pw / count, peak = Math.max(...bins);
      const nice = (x) => { const p = 10 ** Math.floor(Math.log10(Math.max(x, 1))), n = x / p; return Math.max(2, (n <= 1 ? 1 : n <= 2 ? 2 : n <= 4 ? 4 : n <= 6 ? 6 : 10) * p); };
      const top = nice(peak), x = (v) => L + (v - lo) / (hi - lo) * pw, y = (n) => T + ph - ph * n / top;
      const grid = [0, 0.5, 1].map((f) => `<line x1="${L}" x2="${W - R}" y1="${y(top * f).toFixed(1)}" y2="${y(top * f).toFixed(1)}" class="lw-grid${f ? "" : " base"}"/><text x="${L - 6}" y="${(y(top * f) + 3.5).toFixed(1)}" text-anchor="end" class="lw-ax">${Math.round(top * f).toLocaleString()}</text>`).join("");
      const bars = bins.map((n, i) => { const from = lo + i * step, h = n ? Math.max(1.5, ph * n / top) : 0;
        return `${n ? `<rect x="${(L + i * bw + 1).toFixed(1)}" y="${(T + ph - h).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="var(--lw1)"/>` : ""}<rect x="${(L + i * bw).toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${ph}" class="lw-hit" data-lw-tip="${esc(`<h4>${from} to ${from + step} ${unit}</h4><div class="r"><span>Receptions</span><b>${n.toLocaleString()}</b><em>${(100 * n / total).toFixed(0)}%</em></div>`)}"/>`; }).join("");
      const tickStep = step * Math.ceil(count / 6);
      let ticks = "";
      for (let v = Math.ceil(lo / tickStep) * tickStep; v <= hi; v += tickStep) if (x(v) < W - R - 30) ticks += `<text x="${x(v).toFixed(1)}" y="${H - 5}" text-anchor="middle" class="lw-ax">${v}</text>`;
      const lines = marks.map(([v, text]) => `<line x1="${x(v).toFixed(1)}" x2="${x(v).toFixed(1)}" y1="${T - 4}" y2="${T + ph}" class="lw-mark"/><text x="${(x(v) + 3).toFixed(1)}" y="${T - 6}" class="lw-ax">${text}</text>`).join("");
      return { html: `<svg viewBox="0 0 ${W} ${H}" class="lw-svg" role="img" aria-label="${label}, as a histogram">${grid}${bars}${lines}${ticks}<text x="${W - R}" y="${H - 5}" text-anchor="end" class="lw-ax">${unit}</text></svg>`,
        note: `${total.toLocaleString()} receptions · median ${median} ${unit}` };
    }
    _lwChart(side, title) {
      const s = this._lw, d = s.data, idx = s.metric === "airtime" ? 1 : 0;
      const step = s.span === 3600 ? 60 : s.span === 21600 ? 300 : 1200, count = Math.round(s.span / step);
      const end = Math.floor(d.now / step) * step + step, start = end - count * step;
      const bins = Array.from({ length: count }, () => new Map());
      for (const row of d.series) {
        const at = Math.floor((row[0] - start) / step);
        if (at < 0 || at >= count) continue;
        for (const [rate, v] of Object.entries(row[side])) {
          const g = this._lwSeries(rate), cell = bins[at].get(g.slot) || { label: g.label, v: [0, 0], rates: new Set() };
          cell.v[0] += v[0]; cell.v[1] += v[1]; cell.rates.add(rate); bins[at].set(g.slot, cell);
        }
      }
      const totals = bins.map((b) => [...b.values()].reduce((t, c) => t + c.v[idx], 0));
      const rawPeak = Math.max(...totals, 0), unit = idx ? (rawPeak >= 1000 ? 1000 : 1) : 1;
      const nice = (x) => { if (x <= 0) return 1; const p = 10 ** Math.floor(Math.log10(x)), n = x / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 4 ? 4 : n <= 6 ? 6 : 10) * p; };   // halves stay whole numbers
      const peak = Math.max(nice(rawPeak / unit) * unit, idx ? 1 : 2);
      const W = 960, H = 150, L = 44, R = 8, T = 8, B = 20, pw = W - L - R, ph = H - T - B, bw = pw / count, gap = Math.min(2, bw * 0.2);
      const y = (v) => T + ph - ph * v / peak;
      const fmtY = (v) => idx ? (unit === 1000 ? `${(v / 1000).toLocaleString()} s` : `${Math.round(v)} ms`) : Math.round(v).toLocaleString();
      const grid = [0, 0.5, 1].map((f) => `<line x1="${L}" x2="${W - R}" y1="${y(peak * f).toFixed(1)}" y2="${y(peak * f).toFixed(1)}" class="lw-grid${f ? "" : " base"}"/><text x="${L - 6}" y="${(y(peak * f) + 3.5).toFixed(1)}" text-anchor="end" class="lw-ax">${fmtY(peak * f)}</text>`).join("");
      const hhmm = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
      const tickEvery = Math.round(count / 6);
      let ticks = "";
      for (let i = 0; i <= count; i += tickEvery) ticks += `<text x="${(L + i * bw).toFixed(1)}" y="${H - 5}" text-anchor="${i === 0 ? "start" : i >= count ? "end" : "middle"}" class="lw-ax">${hhmm(start + i * step)}</text>`;
      let marks = "", hits = "";
      bins.forEach((bin, i) => {
        const x = L + i * bw + gap / 2, w = Math.max(1, bw - gap), cells = [...bin.entries()].sort((a, b) => a[0] - b[0]);
        let base = 0;
        cells.forEach(([slot, cell], n) => {
          const y1 = y(base + cell.v[idx]), y0 = y(base), h = Math.max(1, y0 - y1 - (n < cells.length - 1 ? 1 : 0));
          marks += `<rect x="${x.toFixed(1)}" y="${(y0 - h).toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="${Math.min(2, w / 3).toFixed(1)}" fill="var(--lw${slot})"/>`;
          base += cell.v[idx];
        });
        const from = start + i * step, lines = cells.slice().reverse().map(([slot, cell]) => `<div class="r"><span><i class="lw-dot" style="background:var(--lw${slot})"></i>${esc([...cell.rates].join(", "))}</span><b>${cell.v[0].toLocaleString()}</b><em>${this._lwAir(cell.v[1])}</em></div>`).join("");
        const body = cells.length ? lines : `<div class="r"><span>No ${title.toLowerCase()}</span><b></b><em></em></div>`;
        hits += `<rect x="${(L + i * bw).toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${ph}" class="lw-hit" data-lw-tip="${esc(`<h4>${title} · ${hhmm(from)}–${hhmm(from + step)}</h4>${body}`)}"/>`;
      });
      const total = totals.reduce((a, b) => a + b, 0);
      return `<div class="lw-ct"><span>${title}</span><span class="note" style="margin:0">${idx ? this._lwAir(total) + " on air" : Math.round(total).toLocaleString() + " packets"} · ${step === 60 ? "per minute" : `per ${step / 60} minutes`}</span></div>
        <svg viewBox="0 0 ${W} ${H}" class="lw-svg" role="img" aria-label="${title} over time by spreading factor; the packet log below has the same data as a table">${grid}${marks}${ticks}${hits}</svg>`;
    }
    _lwFiltered() {
      const s = this._lw, d = s.data;
      if (!d) return [];
      return d.packets.filter((p) => {
        const f = p.frame, id = f.dev_addr || f.dev_eui || "", name = d.names[id] || "";
        const join = f.type.startsWith("Join");
        if (s.type === "up" && p.dir !== "up") return false;
        if (s.type === "down" && p.dir !== "down") return false;
        if (s.type === "join" && !join) return false;
        if (s.type === "mine" && !name) return false;
        if (s.type === "other" && (name || p.dir !== "up")) return false;
        if (s.type === "failed" && !(p.dir === "down" && p.result && p.result !== "NONE")) return false;
        return !s.q || `${name} ${id} ${f.join_eui || ""}`.toLowerCase().includes(s.q);
      });
    }
    _lwRows() {
      const root = this.shadowRoot.getElementById("lorawan"), s = this._lw, d = s.data, body = root.querySelector("#lw-rows");
      if (!d || !body) return;
      const list = this._lwFiltered(), gwName = (key) => d.gateways[key] || key;
      root.querySelector("#lw-count").textContent = `${list.length.toLocaleString()} of ${d.packets.length.toLocaleString()} shown${s.paused ? " · paused" : ""}`;
      const flag = (on, label) => `<span class="lw-flag ${on ? "on" : ""}">${label}</span>`;
      body.innerHTML = list.length ? list.slice(0, 200).map((p) => {
        const f = p.frame, who = this._lwWho(f, d.names), g = this._lwSeries(p.data_rate), best = p.gateways[0] || {}, open = s.open.has(p.id);
        const failed = p.dir === "down" && p.result && p.result !== "NONE";
        const mac = (f.mac || []).map((m) => m.name).join(", ");
        const signal = p.dir === "up" ? `${best.rssi ?? "—"} dBm${best.snr != null ? ` · ${best.snr} dB` : ""}${p.gateways.length > 1 ? ` <span class="lw-more">+${p.gateways.length - 1}</span>` : ""}${best.rssi != null ? `<span class="lw-rg">${gaugeHtml(best.rssi, p.data_rate === "ESPNOW" ? SIGNAL_SCALES.espnow : SIGNAL_SCALES.lora)}</span>` : ""}` : failed ? `<span class="st off">${esc(p.result.replaceAll("_", " ").toLowerCase())}</span>` : `<span class="lw-mut">sent by ${esc(gwName(best.gateway))}</span>`;
        let detail = "";
        if (open) {
          const radio = [["Direction", p.dir === "up" ? "Uplink (device to network)" : "Downlink (network to device)"], ["Time", new Date(p.at * 1000).toLocaleString() + "." + String(Math.round(p.at * 1000) % 1000).padStart(3, "0")],
            ["Channel", this._lwChannel(p) || "—"], ["Data rate", p.data_rate === "ESPNOW" ? "ESP-NOW" : rateFull(p.data_rate) || "—"], ["Coding rate", p.data_rate === "ESPNOW" ? "—" : "4/5"], ["Size", `${p.size} bytes`], ["Airtime", this._lwAir(p.airtime_ms)],
            ...(p.dir === "down" ? [["Sent by", gwName(best.gateway)], ["Gateway's answer", p.result === "NONE" ? "Accepted" : (p.result || "—").replaceAll("_", " ").toLowerCase()], ...(p.power != null ? [["Power asked", `${p.power} dBm`]] : [])] : [])];
          const heard = p.dir === "up" ? `<table class="lw-gw"><thead><tr><th>Heard by</th><th class="num">RSSI</th><th class="num">SNR</th><th class="num">Margin</th></tr></thead><tbody>${p.gateways.map((x, i) => { const m = marginOf(x.rssi, x.snr, p.data_rate);
            return `<tr><td>${esc(gwName(x.gateway))}${i === 0 && p.gateways.length > 1 ? ` <span class="lw-best">best</span>` : ""}</td><td class="num">${x.rssi ?? "—"} dBm</td><td class="num">${x.snr != null ? x.snr + " dB" : "—"}</td><td class="num">${m != null ? `<span class="mg ${marginQuality(m)}" title="${esc(marginWord(m))}">${m} dB</span>` : "—"}</td></tr>`; }).join("")}</tbody></table>` : "";
          const frame = [["Type", `${f.type}${f.mhdr ? ` (MHDR ${f.mhdr})` : ""}`]];
          if (f.dev_eui) frame.push(["DevEUI", f.dev_eui], ["JoinEUI", f.join_eui], ["DevNonce", f.dev_nonce]);
          if (f.encrypted != null) frame.push(["Contents", `${f.encrypted} bytes, encrypted with the device's key`]);
          if (f.dev_addr) {
            frame.push(["DevAddr", f.dev_addr + (who.name ? ` · ${who.name}` : " · not one of RadioHA's devices")], ["Counter", p.known?.counter != null && p.known.counter !== f.fcnt ? `${f.fcnt} (full count ${p.known.counter})` : f.fcnt]);
            frame.push(["Flags", `<span class="lw-flags">${flag(f.adr, "ADR")}${flag(f.ack, "ACK")}${p.dir === "up" ? flag(f.adr_ack_req, "ADRACKReq") + flag(f.class_b, "Class B") : flag(f.pending, "More data waiting")}</span>`, true]);
            frame.push(["MAC commands", (f.mac || []).length ? f.mac.map((m) => `${esc(m.name)}${m.data ? ` <span class="mono">${esc(m.data)}</span>` : ""}`).join("<br>") : "None", true]);
            frame.push(["Port", f.fport ?? "None (no application data)"]);
            if (f.frm_payload != null) frame.push([f.fport === 0 ? "MAC commands, encrypted" : "Payload, encrypted", f.frm_payload ? `<span class="mono lw-hex">${esc(f.frm_payload)}</span>` : "Empty", true]);
            if (p.known?.payload != null) frame.push(["Payload, decrypted", `<span class="mono lw-hex">${esc(p.known.payload) || "Empty"}</span>`, true]);
            if (p.known?.repeat) frame.push(["Note", "A repeat of a frame RadioHA already had"]);
          }
          if (f.mic) frame.push(["MIC", `<span class="mono">${esc(f.mic)}</span>`, true]);
          const kv = (rows) => `<div class="kv">${rows.map(([k, v, raw]) => `<span>${esc(k)}</span><span>${raw ? v : esc(v)}</span>`).join("")}</div>`;
          detail = `<tr class="lw-x"><td></td><td colspan="11"><div class="lw-detail"><section><h5>Radio</h5>${kv(radio)}${heard}</section><section><h5>Frame</h5>${kv(frame)}</section>
            <section class="lw-raw"><h5>Raw bytes <button class="chip" data-lw-copy="${esc(p.data)}">Copy</button></h5><div class="mono lw-hex">${esc(p.data.replace(/(..)/g, "$1 ").trim())}</div></section></div></td></tr>`;
        }
        return `<tr data-lw-id="${p.id}" tabindex="0" aria-expanded="${open}" class="${open ? "open" : ""}"><td class="lw-car">${open ? "▾" : "▸"}</td><td class="mono">${clock(p.at)}</td>
          <td><span class="lw-dir ${p.dir}">${p.dir === "up" ? "↑" : "↓"}</span> ${esc(f.type)}</td>
          <td>${who.name ? `${esc(who.name)} <small class="mono">${esc(who.id)}</small>` : who.id ? `<span class="mono">${esc(who.id)}</span>` : `<span class="lw-mut">—</span>`}</td>
          <td class="num">${f.fcnt ?? ""}</td><td class="num">${f.fport ?? ""}</td><td>${esc(this._lwChannel(p))}</td>
          <td title="${esc(rateFull(p.data_rate))}"><i class="lw-dot" style="background:var(--lw${g.slot})"></i>${rateWords(p.data_rate) ? `${esc(rateWords(p.data_rate)[0])} <span class="lw-mut">${esc(rateTech(p.data_rate))}</span>` : esc(p.data_rate === "ESPNOW" ? "ESP-NOW" : rateTech(p.data_rate) || "—")}</td><td>${signal}</td><td class="num">${p.size}</td><td class="num">${this._lwAir(p.airtime_ms)}</td><td>${esc(mac)}</td></tr>${detail}`;
      }).join("") : `<tr><td colspan="12" class="lw-empty">${d.packets.length ? "No packets match the filter." : "No LoRaWAN packets heard since Home Assistant started."}</td></tr>`;
    }
    _lwCsv() {
      const d = this._lw.data;
      if (!d) return;
      const cell = (v) => { const t = String(v ?? ""); return /[",\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; };
      const head = ["time", "direction", "type", "device", "dev_addr", "dev_eui", "counter", "port", "frequency_hz", "data_rate", "size", "airtime_ms", "gateways", "best_rssi", "best_snr", "result", "mac_commands", "data"];
      const lines = this._lwFiltered().map((p) => { const f = p.frame, id = f.dev_addr || f.dev_eui;
        return [new Date(p.at * 1000).toISOString(), p.dir, f.type, d.names[id] || "", f.dev_addr, f.dev_eui, f.fcnt, f.fport, p.frequency_hz, p.data_rate, p.size, p.airtime_ms,
          p.gateways.map((x) => d.gateways[x.gateway] || x.gateway).join("; "), p.gateways[0]?.rssi, p.gateways[0]?.snr, p.result, (f.mac || []).map((m) => m.name).join("; "), p.data].map(cell).join(","); });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([head.join(",") + "\r\n" + lines.join("\r\n") + "\r\n"], { type: "text/csv" }));
      link.download = `lorawan-packets-${new Date().toISOString().slice(0, 19).replaceAll(":", "")}.csv`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    }
    _forwarderStats(g, now) {
      const stats = g.lorawan?.stats, history = g.lorawan?.history || [];
      if (!stats) return "";
      const day = history.filter((h) => now - h[0] < 86400).reduce((sum, h) => [sum[0] + h[1], sum[1] + h[2], sum[2] + h[3]], [0, 0, 0]);
      const peak = Math.max(1, ...history.map((h) => h[1]));
      const bars = history.slice(-24).map((h, i) => `<rect x="${i * 5}" y="${(16 - 16 * h[1] / peak).toFixed(1)}" width="4" height="${(16 * h[1] / peak).toFixed(1)}"><title>${new Date(h[0] * 1000).getHours()}:00 · ${h[1]} received</title></rect>`).join("");
      return `<span>Radio, last 24 hours</span><span>${day[0].toLocaleString()} received · ${day[1].toLocaleString()} passed on · ${day[2].toLocaleString()} sent</span>
        <span>Received per hour</span><span><svg viewBox="0 0 120 16" width="120" height="16" fill="currentColor" role="img" aria-label="Packets received each hour">${bars}</svg></span>
        <span>Last report</span><span>${ago(stats.at, now)}${stats.ackr != null ? ` · ${esc(Math.round(stats.ackr))}% acknowledged by RadioHA` : ""}${stats.temp != null ? ` · ${esc(Math.round(stats.temp))} °C` : ""}</span>`;
    }
    async _loadFrames(key) {
      const state = this._lwFrames;
      if (!state || state.key !== key || state.loading) return;
      state.loading = true;
      state.seen = this._devices.get(key)?.last_seen;
      try {
        state.data = await this._hass.callWS({ type: "radioha/lorawan/device/frames", key });
        state.error = null;
      } catch (err) { state.error = err.message || "Could not load the frames."; }
      state.loading = false;
      if (this._lwFrames === state) this._paintFrames();
    }
    async _framesAction(action, value, control) {
      const key = this._sel, state = this._lwFrames;
      if (!state || state.key !== key) return;
      if (action === "refresh") { this._loadFrames(key); return; }
      if (action === "reset_counters" && !window.confirm("Accept this device's next report whatever its counter? Use this only after the device was reset or reflashed.")) return;
      if (action === "reprovision" && !window.confirm("Re-provision this device?\n\nOnly do this if YOU just reset or reflashed it. A device re-joining on the open key could be anyone who knows its DevEUI — the open key is public. Re-provisioning drops this device back to the open key to agree a new one; its history and entities are kept.")) return;
      const msg = { type: "radioha/lorawan/device/downlink", key, action };
      if (action === "queue") Object.assign(msg, value);
      if (action === "cancel") msg.command_id = value;
      if (action === "class") msg.class_c = value;
      if (control) control.disabled = true;
      try {
        state.data = await this._hass.callWS(msg);
        state.error = null;
        state.draft = action === "queue" ? null : state.draft;
      } catch (err) { state.error = err.message || "Could not do that."; }
      if (control) control.disabled = false;
      if (this._lwFrames === state) this._paintFrames();
    }
    _paintFrames() {
      const box = this.shadowRoot.querySelector("[data-lw-frames-body]"), state = this._lwFrames;
      if (!box || !state || state.key !== this._sel || !state.open) return;
      if (!state.data) { box.innerHTML = `<div class="note">${esc(state.error || "Loading…")}</div>`; return; }
      const form = box.querySelector("[data-lw-downlink]");
      if (form && box.contains(this.shadowRoot.activeElement)) {       // keep what is being typed
        state.draft = { fport: form.elements.fport.value, payload: form.elements.payload.value, confirm: form.elements.confirm.checked };
      }
      const { frames, downlinks: dl, gateways } = state.data, draft = state.draft || {};
      const gw = (key) => esc(gateways[key] || key || "—");
      const hex = (text) => text ? esc(text.match(/../g).join(" ").toUpperCase()) : "";
      const labels = { queued: "Waiting", sent: "Sent", acknowledged: "Acknowledged", failed: "Not acknowledged" };
      const command = (c, cancel) => `<tr><td>${esc(c.fport)}</td><td class="mono">${hex(c.payload) || "(empty)"}</td><td>${c.confirm ? "Confirmed" : "Unconfirmed"}</td>
        <td class="${c.status === "failed" || c.error ? "bad" : ""}">${esc(labels[c.status] || c.status)}${c.tries > 1 ? ` (send ${esc(c.tries)})` : ""}${c.error ? ` · ${esc(c.error)}` : ""}</td>
        <td>${cancel && c.status === "queued" ? `<button class="chip" data-lw-action="cancel" data-value="${esc(c.id)}">Cancel</button>` : ""}</td></tr>`;
      const pendingRows = dl ? [dl.current && !["acknowledged", "failed"].includes(dl.current.status) && !(dl.current.status === "sent" && !dl.current.confirm) ? command(dl.current, true) : "",
        ...dl.queue.map((c) => command(c, true))].join("") : "";
      const doneRows = dl ? [dl.current && !pendingRows.includes(`data-value="${dl.current.id}"`) && (dl.current.status !== "queued") && !(dl.current.status === "sent" && dl.current.confirm) ? command(dl.current, false) : "",
        ...dl.log.map((c) => command(c, false))].join("") : "";
      box.innerHTML = `${state.error ? `<div class="msg err" role="status">${esc(state.error)}</div>` : ""}
        ${dl ? `<div class="kv"><span>Device address</span><span class="mono">${esc(dl.dev_addr)}</span><span>JoinEUI</span><span class="mono">${esc(dl.join_eui || "—")}</span>
          <span>Joins</span><span>${esc(dl.joins)}</span><span>Counters</span><span>Up ${esc(dl.uplink_counter)} · down ${esc(dl.downlink_counter)}</span></div>
        <h4>Send a command</h4>
        <form data-lw-downlink autocomplete="off"><div class="row"><label for="lw-dl-port">Port</label><input id="lw-dl-port" name="fport" type="number" min="1" max="223" value="${esc(draft.fport ?? "")}" required>
          <label for="lw-dl-payload">Bytes (hex)</label><input id="lw-dl-payload" name="payload" type="text" class="mono" maxlength="400" spellcheck="false" placeholder="01 0A FF" value="${esc(draft.payload ?? "")}">
          <label><input name="confirm" type="checkbox"${draft.confirm ? " checked" : ""}> Ask the device to acknowledge</label><button type="submit" class="btn">Queue</button></div>
          <div class="note">Up to ${esc(dl.max_bytes)} bytes. ${dl.class_c ? "Sent at once." : "Sent after the device's next report, one command per report."}</div></form>
        <label class="row" style="margin-top:8px"><input type="checkbox" data-lw-class-c${dl.class_c ? " checked" : ""}> Always listening (Class C). Only for mains-powered devices set up for it.</label>
        ${pendingRows ? `<h4>Waiting</h4><table><tr><th>Port</th><th>Bytes</th><th>Type</th><th>Status</th><th></th></tr>${pendingRows}</table>` : ""}
        ${doneRows ? `<h4>Finished</h4><div class="scroll"><table><tr><th>Port</th><th>Bytes</th><th>Type</th><th>Status</th><th></th></tr>${doneRows}</table></div>` : ""}` : ""}
        <h4>Frames</h4><div class="row"><button class="chip" data-lw-action="refresh">Refresh</button>${dl ? `<button class="chip" data-lw-action="reset_counters" title="For a device that was reset or reflashed and kept its keys">Reset counters</button>` : ""}<span class="note" style="margin:0">Kept since Home Assistant last started.</span></div>
        ${this._lwFramesTable(frames, gateways)}`;
    }
    _lwFramesTable(frames, gateways) {
      const gw = (key) => esc(gateways[key] || key || "—");
      const hex = (text) => text ? esc(text.match(/../g).join(" ").toUpperCase()) : "";
      const frame = (f) => {
        const time = clock(f.at).slice(0, 8);
        if (f.kind === "uplink") {
          const heard = (f.gateways || []).map((g) => `${gw(g.gateway)} ${esc(g.rssi)} dBm${g.snr != null ? ` / ${esc(g.snr)} dB` : ""}`).join("<br>");
          return `<tr><td class="mono">${time}</td><td class="dir-up">↑ Uplink${f.confirmed ? " (confirmed)" : ""}${f.repeat ? " (repeat)" : ""}</td><td>${esc(f.counter)}</td><td>${f.fport ?? "—"}</td>
            <td class="mono">${hex(f.payload)}${f.mac ? `<div class="note">MAC ${hex(f.mac)}</div>` : ""}</td><td>${heard}${f.data_rate ? `<div class="note">${esc(f.data_rate)}${f.frequency_hz ? ` · ${(f.frequency_hz / 1e6).toFixed(1)} MHz` : ""}</div>` : ""}</td></tr>`;
        }
        if (f.kind === "downlink") {
          const ok = f.result === "NONE";
          return `<tr><td class="mono">${time}</td><td class="dir-down">↓ Downlink${f.confirmed ? " (confirmed)" : ""}${f.ack ? " + ACK" : ""}${f.window ? ` · ${esc(f.window)}` : ""}</td><td>${esc(f.counter)}</td><td>${f.fport ?? "—"}</td>
            <td class="mono">${hex(f.payload)}${f.mac ? `<div class="note">MAC ${hex(f.mac)}</div>` : ""}</td><td class="${ok ? "" : "bad"}">${gw(f.gateway)} · ${ok ? "sent" : esc(f.result)}</td></tr>`;
        }
        if (f.kind === "join_request") return `<tr><td class="mono">${time}</td><td class="dir-up">↑ Join request</td><td></td><td></td><td class="mono">nonce ${esc(f.nonce)}</td><td>${gw(f.gateway)} ${esc(f.rssi)} dBm</td></tr>`;
        if (f.kind === "join_accept") return `<tr><td class="mono">${time}</td><td class="dir-down">↓ Join accept</td><td></td><td></td><td></td><td class="${f.result === "NONE" ? "" : "bad"}">${gw(f.gateway)} · ${f.result === "NONE" ? "sent" : esc(f.result)}</td></tr>`;
        const kinds = { counters_reset: "Counters reset", reprovisioned: "Re-provisioned (reset to open key)", reset_seen: "Open-key join heard" };
        return `<tr><td class="mono">${time}</td><td>${esc(kinds[f.kind] || f.kind)}</td><td></td><td></td><td></td><td></td></tr>`;
      };
      return frames.length ? `<div class="scroll"><table><tr><th>Time</th><th>Frame</th><th>Count</th><th>Port</th><th>Data</th><th>Gateway</th></tr>${frames.map(frame).join("")}</table></div>` : `<div class="note">No frames yet.</div>`;
    }
    _openCandidate(addr) {
      if (!addr) return;
      this._sel = null; this._drawerKey = null;
      this._selCand = addr; this._candDrawerKey = null;
      this._candFrames = null; this._candFramesOpen = false; this._candFramesSeen = null;
      this._render();
    }
    _renderCandidateDrawer(cand, now) {
      const dr = this.shadowRoot.getElementById("drawer");
      if (this._candDrawerKey !== cand.dev_addr) {          // build the skeleton once per selection
        this._candDrawerKey = cand.dev_addr;
        this._drawerKey = null;                             // force the device drawer to rebuild next time
        const admin = this._hass?.user?.is_admin !== false;
        const tag = cand.vendor === "yolink"
          ? `<span class="tag likely-yolink" title="DevEUI OUI ${YOLINK_OUI} is registered to YoSmart (YoLink). Unverified.">YoLink Compatible (unverified)</span>`
          : `<span class="tag unverified">Unknown LoRaWAN</span>`;
        dr.innerHTML = `<button type="button" class="x" title="Close" aria-label="Close details">×</button>
          <div class="drawer-title"><h2 class="mono">${esc(cand.dev_addr)}</h2></div>
          <div style="margin-top:6px">${tag} <span class="badge">NO KEY</span></div>
          <p class="note" style="margin-top:10px">Heard in the clear but not decrypted — RadioHA holds no keys for this address. A data uplink carries only the address, never the DevEUI, so the maker can't be confirmed from the air. Only the frame envelope and signal are shown; the payload stays encrypted.</p>
          <div class="lw-cand-act" style="margin:10px 0 2px"><button class="chip" data-adopt-cand data-addr="${esc(cand.dev_addr)}">Adopt…</button> <a class="chip" href="https://sweitzja.github.io/radioha/yolink/?ha=1" target="_blank" rel="noopener noreferrer">Get keys ↗</a></div>
          <h3>Address</h3><div id="cand-addr-kv"></div>
          <h3>Signal by gateway</h3><div id="cand-signal"></div>
          <h3>Last frame</h3><div id="cand-frame"></div>
          ${admin ? `<details class="lwf" data-cand-frames${this._candFramesOpen ? " open" : ""}><summary>Frames heard</summary><div data-cand-frames-body><div class="note">Loading…</div></div></details>` : ""}`;
        if (this._candFramesOpen) this._loadCandFrames(cand.dev_addr);
      }
      const addrKv = this.shadowRoot.getElementById("cand-addr-kv");
      if (addrKv) addrKv.innerHTML = this._candAddrHtml(cand, now);
      const sig = this.shadowRoot.getElementById("cand-signal");
      if (sig) sig.innerHTML = this._candSignalHtml(cand);
      const fr = this.shadowRoot.getElementById("cand-frame");
      if (fr) fr.innerHTML = this._candFrameHtml(cand);
      if (this._candFramesOpen && cand.last_seen !== this._candFramesSeen) this._loadCandFrames(cand.dev_addr);
    }
    _candAddrHtml(cand, now) {
      const addr = parseInt(cand.dev_addr, 16);
      const typeZero = Number.isFinite(addr) && (addr >>> 31) === 0;
      const nwkid = typeZero ? (addr >>> 25) : null;
      const block = nwkid === 0 || nwkid === 1 ? "private / experimental network" : nwkid != null ? `network ID ${nwkid}` : null;
      return `<div class="kv"><span>Device address</span><span class="mono">${esc(cand.dev_addr)}</span>
        ${block ? `<span>Address block</span><span>${esc(block)}</span>` : ""}
        <span>Frames heard</span><span>${esc(cand.frames ?? "—")}</span>
        <span>First seen</span><span>${cand.first_seen ? ago(cand.first_seen, now) : "—"}</span>
        <span>Last seen</span><span>${cand.last_seen ? ago(cand.last_seen, now) : "—"}</span></div>`;
    }
    _candSignalHtml(cand) {
      const heard = cand.heard || [];
      if (!heard.length) return `<div class="note">No gateway signal recorded yet.</div>`;
      return `<div class="scroll"><table><tr><th>Gateway</th><th>RSSI</th><th>SNR</th></tr>${heard.map((h) =>
        `<tr><td>${esc(this._gwName(h.gateway))}</td><td>${h.rssi != null ? esc(h.rssi) + " dBm" : "—"}</td><td>${h.snr != null ? esc(h.snr) + " dB" : "—"}</td></tr>`).join("")}</table></div>
        <div class="note">From the most recent frame${cand.gateways ? ` · heard by ${esc(cand.gateways)} gateway${cand.gateways === 1 ? "" : "s"} in all` : ""}.</div>`;
    }
    _candFrameHtml(cand) {
      const f = cand.last_frame;
      if (!f) return `<div class="note">No frame detail yet.</div>`;
      const hex = (t) => t ? esc(t.match(/../g).join(" ").toUpperCase()) : "—";
      const flags = [f.confirmed ? "Confirmed" : "Unconfirmed", f.adr ? "ADR" : null, f.ack ? "ACK" : null].filter(Boolean).join(" · ");
      return `<div class="kv"><span>Type</span><span>${esc(f.type || "—")}</span>
        <span>Counter (FCnt)</span><span>${cand.fcnt ?? "—"}</span>
        <span>Port</span><span>${f.fport ?? "—"}</span>
        <span>Flags</span><span>${esc(flags || "—")}</span>
        <span>Frequency</span><span>${cand.frequency_hz ? (cand.frequency_hz / 1e6).toFixed(1) + " MHz" : "—"}</span>
        <span>Data rate</span><span>${esc(cand.data_rate || "—")}</span>
        <span>Size</span><span>${cand.size != null ? esc(cand.size) + " B" : "—"}${cand.airtime_ms != null ? ` · ${esc(cand.airtime_ms)} ms airtime` : ""}</span>
        <span>MIC</span><span class="mono">${hex(f.mic)}</span>
        <span>Payload (encrypted)</span><span class="mono">${hex(f.frm_payload)}</span>
        <span>Raw frame</span><span class="mono">${hex(f.data)}</span></div>`;
    }
    async _loadCandFrames(addr) {
      if (!addr) return;
      const prev = this._candFrames;
      const state = this._candFrames = { addr, loading: true, data: prev?.addr === addr ? prev.data : null, error: null };
      this._candFramesSeen = (this._candidates || []).find((c) => c.dev_addr === addr)?.last_seen ?? null;
      this._paintCandFrames();
      try {
        const data = await this._hass.callWS({ type: "radioha/lorawan/candidate/frames", dev_addr: addr });
        if (this._candFrames === state) { state.data = data; state.error = null; }
      } catch (err) { if (this._candFrames === state) state.error = err.message || "Could not load the frames."; }
      if (this._candFrames === state) { state.loading = false; this._paintCandFrames(); }
    }
    _paintCandFrames() {
      const box = this.shadowRoot.querySelector("[data-cand-frames-body]"), state = this._candFrames;
      if (!box) return;
      if (!state || !state.data) { box.innerHTML = `<div class="note">${esc(state && state.error || "Loading…")}</div>`; return; }
      box.innerHTML = `${state.error ? `<div class="msg err" role="status">${esc(state.error)}</div>` : ""}
        <div class="row"><button class="chip" data-cand-action="refresh">Refresh</button><span class="note" style="margin:0">Undecrypted — kept since Home Assistant last started.</span></div>
        ${this._lwFramesTable(state.data.frames, state.data.gateways)}`;
    }
    async _registerJoin(form) {
      const p = this._pair, f = form.elements, error = form.querySelector("[data-join-error]"), button = form.querySelector('button[type="submit"]');
      if (p?.step !== "register_join" || p.saving) return;
      p.saving = button.disabled = true;
      error.hidden = true;
      try {
        const result = await this._hass.callWS({ type: "radioha/lorawan/device/register", dev_eui: f.dev_eui.value, app_key: f.app_key.value,
          join_eui: f.join_eui.value || null, profile: f.profile.value || null });
        f.app_key.value = "";
        if (this._pair !== p) return;
        this._joins = result.devices;
        this._pair = { step: "instructions", tech: p.tech, gateway: p.gateway };
        this._renderPair();
      } catch (e) {
        error.textContent = e.message || "Could not add the device.";
        error.hidden = false;
      } finally { p.saving = button.disabled = false; }
    }
    async _saveLoRaWANSetting(form, submitter) {
      const key = this._sel, button = submitter || form.querySelector("button"), message = form.querySelector('[role="status"]');
      if (button.hidden || button.disabled) return;
      const fields = form.elements;
      let type = "radioha/lorawan/device/configure", setting;
      if (form.dataset.lorawanSetting === "remove") {
        const name = this._devices.get(key)?.name || "this device";
        if (!window.confirm(`Remove ${name}? Its key, session and entities are deleted. This cannot be undone.`)) return;
        button.disabled = true;
        try {
          await this._hass.callWS({ type: "radioha/lorawan/device/remove", key });
          this._devices.delete(key);
          if (this._sel === key) this._sel = null;
          this._loRaWANSettingsHtml = null;
          this._render();
        } catch (err) { message.textContent = err.message || "Could not remove the device."; button.disabled = false; }
        return;
      }
      switch (form.dataset.lorawanSetting) {
        case "profile": setting = { profile: fields.profile.value || null }; break;
        case "interval": setting = { interval_minutes: fields.minutes.valueAsNumber }; break;
        case "tx_power":
          type = "radioha/lorawan/device/tx_power";
          setting = { mode: fields.mode.value, reserve: fields.reserve.valueAsNumber, second: fields.second.value === "1",
            lowest_dbm: Number(fields.lowest_dbm.value), level_dbm: Number(fields.level_dbm.value) };
          break;
        case "plugin":
          type = "radioha/lorawan/device/settings";
          setting = { values: Object.fromEntries(Array.from(form.querySelectorAll("[data-value-type]"))
            .filter((input) => input.value !== "" && input.value !== input.dataset.savedValue && !input.closest("[hidden]"))
            .map((input) => [input.name, input.type === "number" ? input.valueAsNumber : JSON.parse(input.value)])) };
          break;
        case "command":
          type = "radioha/lorawan/device/command";
          setting = { fport: fields.fport.valueAsNumber, command: fields.command.value };
          break;
        case "configuration":
          type = "radioha/lorawan/device/configuration";
          setting = { profile_id: form.dataset.profile, values: Object.fromEntries(Array.from(form.querySelectorAll("[data-value-type]"))
            .filter((input) => input.value !== "").map((input) => [input.name,
              input.type === "number" ? input.valueAsNumber : input.tagName === "SELECT" ? JSON.parse(input.value) : input.value])) };
          break;
        case "soil":
          type = "radioha/device/soil/calibrate";
          setting = button.value === "reset" ? {} : { dry_adc: fields.dry_adc.valueAsNumber, wet_adc: fields.wet_adc.valueAsNumber };
          break;
      }
      button.disabled = true;
      try {
        const device = await this._hass.callWS({ type, key, ...setting });
        this._devices.set(device.key, device);
        if (this._sel === key) { this._loRaWANSettingsHtml = null; message.textContent = "Saved"; this._render(); }
      } catch (err) {
        message.textContent = err.message || "Could not save configuration.";
      } finally { button.disabled = false; }
    }
    _batteryVoltage(d) {
      const voltage = d.state?.battery_v;
      return validBatteryVoltage(voltage) ? `${voltage.toFixed(2)} V` : "";
    }
    _batteryGauge(d) {
      if (d.power_type === "external") return "";
      const s = d.state || {};
      const estimated = !validBatteryPercentage(s.battery_pct);
      const pct = estimated ? s.battery_estimate_pct : s.battery_pct;
      if (!validBatteryPercentage(pct) || (estimated && !validBatteryVoltage(s.battery_v))) return "";
      const level = pct < 20 ? "low" : pct < 50 ? "medium" : "high";
      const text = `${Math.round(pct)}%`;
      const label = estimated ? `Estimated battery ${text} from ${this._batteryVoltage(d)}` : `Battery ${text}`;
      const fill = 12 * pct / 100;
      return `<span class="battery-status" role="img" aria-label="${esc(label)}" title="${esc(label)}">
        <svg class="battery-gauge ${level}" viewBox="0 0 13 20" aria-hidden="true">
          <rect x="2" y="4" width="9" height="15" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/>
          <path d="M5 2h3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
          <rect x="3.5" y="${17.5 - fill}" width="6" height="${fill}" rx="0.75" fill="currentColor"/>
        </svg></span>`;
    }
    _heardBy(d) {
      const rows = this._signalRows(d);
      const heard = rows.filter((r) => r.s.rssi != null);
      const total = Math.max(rows.filter((r) => !r.mismatch).length, heard.length);
      if (total <= 1 || !heard.length) return "";
      // Only the count is shown here; the reading beside it is the best gateway's, and the drawer lists each one.
      const n = heard.length, partial = n < total;
      const names = heard.sort((a, b) => b.s.rssi - a.s.rssi).map((r) => r.g.name.replace(/^RadioHA\s+/, "") || r.g.name);
      const meter = `<span class="divbars">${[...Array(total)].map((_, i) => `<i class="${i < n ? "on" : ""}"></i>`).join("")}</span>`;
      return `<div class="heardby"><div class="divm${partial ? " warn" : ""}" title="Heard by ${n} of ${total} gateways that can receive this device${partial ? " — limited backup path" : ""}. Best: ${esc(names[0])}. Click the row for each gateway's signal.">${meter}${n}/${total} gateways</div></div>`;
    }
    _linkStatus(d, battery = this._batteryGauge(d)) {
      const rssi = d.best_rssi, snr = d.signal?.[d.best_gateway]?.snr, m = d.link_margin;
      const margin = m ? marginBadge(m.margin, m.data_rate, m.snr, m.floor) : "";
      const k = signalScale(d), gauge = gaugeHtml(rssi, k);
      return `<div class="link-status"><span class="sigcol"><span class="sig">${scaledBarsHtml(rssi, k)}<span>${rssi != null ? rssi + " dBm" : "—"}</span>${snr != null ? `<small class="snr">SNR ${snrText(snr)}</small>` : ""}</span>${gauge || margin ? `<span class="sigrow">${gauge}${margin}</span>` : ""}</span>${battery}${this._heardBy(d)}</div>`;
    }
    _lastActivity(d) {
      const command = d.state?.last_group_command;
      const casetaActuator = d.protocol === "lutron_caseta" && (d.kind === "shade" || d.kind === "light" || command);
      let latest = {at: d.last_seen || 0, source: casetaActuator ? "Individual RF" : ""};
      if (!casetaActuator) return latest;
      for (const [at, source] of [
        [d.caseta_cover_position?.at, "Lutron bridge"],
        [d.caseta_light_state?.at, "Lutron bridge"],
        [command?.at, command?.source === "pico" ? "Pico group" : "Group RF"],
        [d.state?.last_pico_press?.at, "Pico press"],
      ]) {
        if (at > latest.at) latest = {at, source};
      }
      return latest;
    }
    _lastActivityHtml(activity, now) {
      if (!activity.at || !activity.source) return ago(activity.at, now);
      const time = new Date(activity.at * 1000).toLocaleString();
      return `<span title="${esc(time)}">${ago(activity.at, now)}</span><br><span class="gwn">${esc(activity.source)}</span>`;
    }
    _rfPacketsHtml(d, now) {
      const group = d.state?.last_group_command;
      if (d.kind !== "shade" && !group) return d.packets;
      if (!group?.at) return `<span title="Individual RF packets">${d.packets}</span>`;
      const action = this._casetaButtonLabel(d, group.button);
      return `<span title="Individual RF packets">${d.packets}</span><br><span class="gwn" title="Group command heard ${ago(group.at, now)}">Group update · ${esc(action)}</span>`;
    }
    _deviceAreaHtml(d) {
      const area = esc(d.area || "—");
      const room = d.caseta_room;
      if (!room) return area;
      const name = room.name === d.area ? "" : ` · ${esc(room.name)}`;
      return `${area}<br><span class="gwn">Caséta room ${esc(room.id)}${name}</span>`;
    }
    _casetaButtonLabel(d, button) {
      if (d.kind === "shade" && button === "on") return "Open";
      if (d.kind === "shade" && button === "off") return "Close";
      return {on: "On", off: "Off", favorite: "Favorite", raise: "Raise", lower: "Lower"}[button] || button;
    }
    _casetaGroupsHtml(d, now) {
      const groups = d.caseta_groups || d.caseta_shade_groups;
      if (!groups) return "";
      const presets = (targets) => [
        targets.tilt == null ? "" : `tilt ${targets.tilt}%`,
        targets.position == null ? "" : `position ${targets.position}%`,
        targets.level == null ? "" : `level ${targets.level}%`,
      ].filter(Boolean).join(", ");
      const rows = Object.values(groups).map((group) => {
        const buttons = ["on", "favorite", "off", "raise", "lower"].filter((button) => Object.hasOwn(group.buttons, button)).map((button) => {
          const target = presets(group.buttons[button]);
          const label = this._casetaButtonLabel(d, button);
          return target ? `${label} (${target})` : label;
        });
        return `<div class="grow"><span>${esc(group.name)} <span class="gwn">${esc(buttons.join(" · "))}</span></span></div>`;
      }).join("");
      const update = d.state?.last_group_command;
      const activity = [[d.state?.last_pico_press, "Last Pico press"], [update, "Last group update"]]
        .map(([event, label]) => {
          const group = event && groups[event.pico];
          if (!group) return "";
          const target = presets(event.preset);
          return `<div class="note">${label} · ${esc(group.name)} · ${esc(this._casetaButtonLabel(d, event.button))} · ${ago(event.at, now)}${target ? " · Preset " + esc(target) : ""}</div>`;
        }).join("");
      return `<h3>Pico groups</h3>${rows}${activity}`;
    }

    _shadeRadioPositionHtml(state, now) {
      if (state.position_pct == null) return "";
      const value = state.position_pct === 0 ? "Closed" : Math.round(state.position_pct) + "%";
      const title = state.confirmed ? "The shade acknowledged this command" : "Radio command awaiting a shade acknowledgement";
      return `<span class="st ${state.position_pct > 0 ? "on" : ""}" title="${title}">${value}${state.confirmed ? "" : " (sent)"}</span> <span class="gwn">${ago(state.at, now)}</span>`;
    }

    _stateHtml(d, now) {
      // A device re-joining on the open key, while RadioHA holds a private key for it, means it was reset or
      // reflashed (or someone is spoofing its DevEUI). Flag it right in the State area, list and drawer alike.
      const alert = d.reset_seen ? `<span class="reset-alert" role="img" aria-label="Device may have been reset" title="This device re-joined on the shared open key, so it looks reset or reflashed. Open it and click “Re-provision” only if YOU reset it — the open key is public, so otherwise ignore this.">!</span> ` : "";
      return alert + this._stateBody(d, now);
    }

    _stateBody(d, now) {
      const s = d.state || {};
      const group = s.last_group_command;
      if (d.protocol === "esphome_radio" || d.esphome_sensors) {
        if (!d.esphome_report_at) return `<span class="st">Waiting for first report</span>`;
        if (now - d.esphome_report_at > Math.max(120, 3 * (s.report_interval_s || 0))) return `<span class="st">Report overdue</span>`;
        return Object.entries(d.esphome_sensors || {}).map(([key, sensor]) => {
          const value = s.readings?.[key];
          if (value == null || sensor.device_class === "battery" && sensor.unit === "%") return "";
          const reading = typeof value === "boolean" ? (value ? "On" : "Off") :
            sensor.device_class === "temperature" && sensor.unit === "°C" ? this._temp(value) :
            `${typeof value === "number" ? Number(value.toFixed(sensor.decimals)) : value}${sensor.unit ? ` ${sensor.unit}` : ""}`;
          return `<span class="st">${esc(sensor.name)} ${esc(reading)}</span>`;
        }).join(" ") || `<span class="st">Reported</span>`;
      }
      if (d.kind === "motion") return s.occupied == null ? `<span class="st">unknown</span>` : s.occupied ? `<span class="st on">Occupied</span>` : `<span class="st">Vacant</span>`;
      if (d.kind === "pico") return s.button ? `<span class="st ${now - (s.at || 0) < 10 ? "act" : ""}">${esc(s.button)} ${esc(s.action)}</span> <span class="gwn">${ago(s.at, now)}</span>` : `<span class="st">no press yet</span>`;
      if (d.kind === "shade") {
        const cover = d.caseta_cover_position;
        const requested = group?.preset?.tilt ?? group?.preset?.position;
        if (requested != null && group.at > Math.max(cover?.at || 0, s.at || 0)
          && requested !== (cover?.value ?? s.position_pct)) {
          return `<span class="st" title="Waiting for a shade position report">${requested === 0 ? "Close" : Math.round(requested) + "%"} (sent)</span>`;
        }
        if (!cover) return this._shadeRadioPositionHtml(s, now);
        const value = cover.value === 0 ? "Closed" : `${Math.round(cover.value)}%${cover.axis === "tilt" ? " tilt" : ""}`;
        return `<span class="st ${cover.value > 0 ? "on" : ""}">${value}</span> <span class="gwn" title="Updated ${ago(cover.at, now)}">Lutron bridge</span>`;
      }
      if (d.kind === "light" || d.caseta_light_state) {
        const bridge = d.caseta_light_state;
        const requested = group?.preset?.level;
        const level = bridge ? (bridge.on ? bridge.level : 0) : s.level_pct;
        const label = (value) => value === 0 ? "Off" : value == null || d.subtype === "switch" ? "On" : value + "%";
        if (requested != null && group.at > Math.max(bridge?.at || 0, s.at || 0)
          && requested !== level && !(bridge?.on && bridge.level == null && requested > 0)) {
          return `<span class="st" title="Waiting for a device report">${label(requested)} (sent)</span>`;
        }
        if (!bridge && s.level_pct == null) return "";
        return `<span class="st ${(bridge ? bridge.on : s.level_pct > 0) ? "on" : ""}">${label(level)}</span>${bridge ? ' <span class="gwn">Lutron bridge</span>' : ""}`;
      }
      if (d.protocol === "wirelesstag" || d.protocol === "makerfabs" || d.protocol === "lorawan" || d.protocol === "acurite") {
        const out = [];
        if (s.soil_adc != null) out.push(`<span class="st">Soil ADC ${esc(s.soil_adc)}</span>`);
        if (s.soil_moisture_pct != null) out.push(`<span class="st">${esc(s.soil_moisture_pct)}% soil moisture</span>`);
        if (s.motion != null) out.push(s.motion ? `<span class="st on">Motion</span>` : `<span class="st">Clear</span>`);
        if (s.wet != null) out.push(s.wet ? `<span class="st on">Wet${s.wet_probes ? " (" + s.wet_probes + ")" : ""}</span>` : `<span class="st">Dry</span>`);
        if (s.temperature != null) out.push(`<span class="st">${this._temp(s.temperature)}</span>`);
        if (s.humidity != null) out.push(`<span class="st">${s.humidity.toFixed(0)} %</span>`);
        if (d.protocol === "acurite" && s.wind_speed_ms != null) out.push(`<span class="st">Wind ${esc((s.wind_speed_ms * 3.6).toFixed(1))} km/h${s.wind_direction_deg != null ? " from " + esc(s.wind_direction_deg) + "°" : ""}</span>`);
        if (d.protocol === "acurite" && s.rain_accumulation_mm != null) out.push(`<span class="st" title="The station's running rain counter">Rain ${esc(s.rain_accumulation_mm.toFixed(1))} mm</span>`);
        if (s.pressure_kpa != null) out.push(`<span class="st">${esc(s.pressure_kpa.toFixed(1))} kPa</span>`);
        if (s.co2_ppm != null) out.push(`<span class="st">CO₂ ${esc(Math.round(s.co2_ppm))} ppm</span>`);
        if (s.soil_ph != null) out.push(`<span class="st">pH ${esc(s.soil_ph.toFixed(2))}</span>`);
        if (s.soil_ec != null) out.push(`<span class="st">EC ${esc(s.soil_ec.toFixed(2))} mS/cm</span>`);
        if (d.protocol === "lorawan" && s.lux != null) out.push(`<span class="st">${esc(s.lux.toFixed(2))} lx</span>`);
        if (d.protocol === "lorawan" && s.sos) out.push(`<span class="st on">SOS</span>`);
        if (d.protocol === "lorawan" && s.latitude != null && s.longitude != null) out.push(`<span class="st" title="Position the tracker reported${s.position_time ? " on " + esc(new Date(s.position_time * 1000).toLocaleString()) : ""}">${esc(Number(s.latitude).toFixed(5))}, ${esc(Number(s.longitude).toFixed(5))}</span>`);
        if (d.protocol === "lorawan" && s.positioning && s.positioning !== "ok") out.push(`<span class="st" title="Why the tracker sent no position">No fix: ${esc(s.positioning)}</span>`);
        if (d.protocol === "lorawan" && s.event && s.event !== "none" && !s.sos) out.push(`<span class="st">${esc(s.event)}</span>`);
        if (!out.length && d.protocol === "lorawan" && s.dev_addr) out.push(`<span class="st" title="DevAddr ${esc(s.dev_addr)}">Joined</span>`);
        if (d.kind === "wt_hub" && s.last) out.push(`<span class="gwn">${esc(s.last)}</span>`);
        return out.join(" ");
      }
      return "";
    }
    _gatewayCompatibility(d, g, frequency) {
      if (d.protocol === "lorawan") {
        // A sub-GHz LoRaWAN device is heard by LoRaWAN gateways (packet forwarders and single-channel "lite"
        // listeners); RadioHA's own nodes that report over ESP-NOW (2.4 GHz), by ESP-NOW radios.
        const espnow = (frequency > 2400 && frequency < 2500) || d.link_margin?.data_rate === "ESPNOW";
        // A LoRaWAN receiver: a packet-forwarder gateway, a single-channel LoRaWAN listener, or any gateway with a
        // non-ESP-NOW radio currently decoding LoRaWAN.
        const rfLorawan = !!g.lorawan || g.config?.protocol === "lorawan_sc"
          || Object.entries(g.radios || {}).some(([id, r]) => id !== "espnow" && r?.protocol === "lorawan");
        if (espnow ? "espnow" in (g.radios || {}) : rfLorawan) return null;
        return { label: "Incompatible radio", reason: espnow ? "This gateway has no ESP-NOW radio. This device reports over ESP-NOW."
          : `This gateway is not a LoRaWAN gateway. This device uses LoRaWAN${frequency ? ` at ${radioMHz(frequency)}` : ""}.` };
      }
      if (!ADD_TECH[d.protocol]) return null;
      const label = (p) => p === "makerfabs" ? "Makerfabs LoRa" : ADD_TECH[p]?.label || p;
      const c = this._gwConfig(g), supported = g.supported_protocols || c.options || [];
      const singleRadio = Object.keys(g.radios || {}).length <= 1;
      const bounds = singleRadio ? c.frequency_bounds : null;
      const range = bounds ? ` from ${radioMHz(bounds[0])} to ${radioMHz(bounds[1])}` : "";
      const device = label(d.protocol) + (frequency ? ` at ${radioMHz(frequency)}` : "");
      if (supported.length && !supported.includes(d.protocol) && c.protocol !== d.protocol) {
        return { label: "Incompatible radio", reason: `This gateway supports ${supported.map(label).join(" and ")}${range}. This device uses ${device}.` };
      }
      if (d.protocol === "esphome_radio") return null;
      if (bounds && frequency && (frequency < bounds[0] || frequency > bounds[1])) {
        return { label: "Outside tuning range", reason: `This gateway can tune${range}. This device was last heard at ${radioMHz(frequency)}.` };
      }
      if (!c.protocol || !singleRadio) return null;
      if (c.protocol !== d.protocol) {
        const current = c.frequency ? ` at ${radioMHz(c.frequency)}` : "";
        return { label: "Different radio mode", reason: `This gateway is set to ${label(c.protocol)}${current}. Switch it to ${device} to receive this device.` };
      }
      if (frequency && c.frequency && Math.abs(Number(c.frequency) - frequency) >= RX_HALF_BANDWIDTH_MHZ[d.protocol]) {
        return { label: "Different frequency", reason: `This gateway is tuned to ${radioMHz(c.frequency)}. This device was last heard at ${radioMHz(frequency)}.` };
      }
      const network = /^wirelesstag:([0-9a-f]{4}):/i.exec(d.key)?.[1]?.toLowerCase();
      const sync = hexSync(c.sync);
      if (network && sync.length === 4 && sync !== network) {
        return { label: "Different network", reason: `This gateway uses WirelessTag sync ${sync}. This tag uses sync ${network}.` };
      }
      return null;
    }
    _signalRows(d) {
      const lastWT = Object.values(d.signal || {}).filter((s) => s.wirelesstag_frequency)
        .sort((a, b) => b.wirelesstag_last - a.wirelesstag_last)[0];
      const frequency = (d.last_frequency_hz || lastWT?.wirelesstag_frequency || 0) / 1e6;
      const rows = [...this._gateways.values()].map((g) => ({ g, s: d.signal?.[g.key] || {}, mismatch: this._gatewayCompatibility(d, g, frequency) }));
      Object.keys(d.signal || {}).forEach((k) => { if (!this._gateways.has(k)) rows.push({ g: { key: k, name: k }, s: d.signal[k] }); });
      rows.sort((a, b) => Number(!!a.mismatch) - Number(!!b.mismatch) || (b.s.rssi ?? -999) - (a.s.rssi ?? -999));
      return rows;
    }
    // Firmware update of an ESPHome node over the radio: pick a file, then watch RadioHA send it piece by piece.
    _firmwareSetup(key) {
      clearInterval(this._fwTimer);
      const r = this.shadowRoot, box = r.getElementById("fw-update");
      if (!box) return;
      const file = r.getElementById("fw-file"), start = r.getElementById("fw-start"), error = r.getElementById("fw-error");
      const speed = () => { const v = r.getElementById("fw-speed")?.value; return v && v !== "auto" ? { speed: Number(v) } : {}; };
      const call = async (action, extra = {}) => {
        try {
          const result = await this._hass.callWS({ type: "radioha/lorawan/device/update", key, action, ...extra });
          if (this._drawerKey === key) this._firmwarePaint(result);
          return true;
        } catch (err) { if (action !== "status") error.textContent = err.message || "RadioHA could not do that."; return false; }
      };
      file.addEventListener("change", () => { start.disabled = !file.files.length; error.textContent = ""; });
      start.addEventListener("click", async () => {
        const chosen = file.files[0];
        if (!chosen) return;
        start.disabled = true; error.textContent = "";
        const data = await new Promise((resolve) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(",")[1] || ""); reader.readAsDataURL(chosen); });
        if (await call("start", { data, name: chosen.name, ...speed() })) file.value = ""; else start.disabled = false;
      });
      const builder = r.getElementById("fw-builder"), build = r.getElementById("fw-build");
      this._fwBuild = null;
      builder.addEventListener("click", async () => {
        error.textContent = "";
        if (this._fwBuild) {                                   // second press: send what was fetched
          builder.disabled = true;
          const sent = await call("start", { data: this._fwBuild.data, name: this._fwBuild.name, ...speed() });
          builder.disabled = false;
          if (sent) { this._fwBuild = null; builder.textContent = "Get the build from Device Builder"; build.textContent = ""; }
          return;
        }
        builder.disabled = true; build.textContent = "Asking Device Builder…";
        try {
          const d = this._devices.get(key);
          this._fwBuild = await this._builderFirmware([d?.esphome_name, d?.name, d?.custom_name]);
          const running = this._fwRunning?.image_id;
          build.innerHTML = `Build <span class="mono">${esc(this._fwBuild.id)}</span> · ${Math.round(this._fwBuild.size / 1024)} KB · ${running === this._fwBuild.id ? "the same as the node is running" : "not what the node is running"}`;
          builder.textContent = "Send this build";
        } catch (err) { build.textContent = ""; error.textContent = err.message || "Device Builder did not answer."; }
        builder.disabled = false;
      });
      box.addEventListener("click", (e) => {
        if (e.target.closest("[data-fw-cancel]")) call("cancel");
        const to = e.target.closest("[data-fw-speed]");
        if (to) call("speed", { speed: Number(to.dataset.fwSpeed) });
      });
      call("status");
      this._fwTimer = setInterval(() => {
        if (this._drawerKey !== key || !box.isConnected) { clearInterval(this._fwTimer); return; }
        call("status");
      }, 1000);
    }
    // The latest compiled OTA image of a node from the ESPHome Device Builder add-on, through Home Assistant's ingress.
    async _builderFirmware(names) {
      const hass = this._hass, wanted = names.filter(Boolean).map((n) => n.toLowerCase());
      const addons = (await hass.callWS({ type: "supervisor/api", endpoint: "/addons", method: "get" })).addons;
      const addon = addons.find((a) => /esphome/i.test(a.slug) && a.state === "started");
      if (!addon) throw new Error("The ESPHome Device Builder add-on is not running.");
      const base = (await hass.callWS({ type: "supervisor/api", endpoint: `/addons/${addon.slug}/info`, method: "get" })).ingress_url;
      const session = (await hass.callWS({ type: "supervisor/api", endpoint: "/ingress/session", method: "post" })).session;
      document.cookie = `ingress_session=${session};path=/api/hassio_ingress/;SameSite=Strict${location.protocol === "https:" ? ";Secure" : ""}`;
      const listed = await (await fetch(`${base}devices`)).json();
      const config = (listed.configured || []).find((c) => wanted.includes((c.friendly_name || "").toLowerCase()) || wanted.includes((c.name || "").toLowerCase()));
      if (!config) throw new Error(`Device Builder has no device named “${names.find(Boolean)}”.`);
      const ws = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}${base}ws`);
      try {
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("Device Builder did not answer.")); });
        const ask = (command, args) => new Promise((resolve, reject) => {
          const message_id = `radioha-${command}`, timer = setTimeout(() => reject(new Error("Device Builder did not answer.")), 10000);
          ws.addEventListener("message", (e) => {
            let m; try { m = JSON.parse(e.data); } catch { return; }
            if (m.message_id !== message_id) return;
            clearTimeout(timer);
            m.result !== undefined ? resolve(m.result) : reject(new Error(`No compiled firmware for ${config.configuration} in Device Builder. Compile it there first.`));
          });
          ws.send(JSON.stringify({ command, message_id, args }));
        });
        const { token } = await ask("firmware/download_token", { configuration: config.configuration, file: "firmware.ota.bin" });
        const response = await fetch(`${base}api/firmware/download?token=${encodeURIComponent(token)}`);
        if (!response.ok) throw new Error("Device Builder would not hand over the firmware.");
        const bytes = new Uint8Array(await response.arrayBuffer());
        let binary = "";
        for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        const id = [...bytes.slice(-32, -24)].map((b) => b.toString(16).padStart(2, "0")).join("");
        return { data: btoa(binary), name: config.configuration.replace(/\.ya?ml$/, "") + ".ota.bin", id, size: bytes.length };
      } finally { ws.close(); }
    }
    _firmwarePaint({ running, update: u, speeds }) {
      const r = this.shadowRoot, state = r.getElementById("fw-state");
      if (!state) return;
      this._fwRunning = running;
      const speedNames = { 7: "Fast", 8: "Medium", 9: "Slow", 10: "Slowest" };
      const speedRow = r.getElementById("fw-speed-row"), speedPick = r.getElementById("fw-speed");
      speedRow.hidden = !speeds;
      if (speeds && !speedPick.options.length) {
        const rate = (c) => c.per_100kb_s < 90 ? `${c.per_100kb_s} s` : `${Math.round(c.per_100kb_s / 60)} min`;
        speedPick.innerHTML = `<option value="auto">Automatic</option>` + speeds.choices.map((c) =>
          `<option value="${c.sf}">${speedNames[c.sf]} · ${rate(c)} per 100 KB${c.reach_db ? ` · ${c.reach_db} dB more reach` : ""}</option>`).join("");
      }
      if (speeds) r.getElementById("fw-speed-note").textContent = speeds.snr == null ? "Automatic starts at full speed and slows down if pieces are lost."
        : `Automatic would start at “${speedNames[speeds.suggested].toLowerCase()}” for this node’s signal (${speeds.snr} dB), and slows down if pieces are lost.`;
      r.getElementById("fw-running").innerHTML = running
        ? `Running firmware <span class="mono">${esc(running.image_id)}</span>${running.state ? ` · ${esc(running.state)}` : ""} · reported ${ago(running.at, Date.now() / 1000)}`
        : "The node has not said which firmware it runs yet. It does after a restart.";
      const active = u && ["waiting", "sending", "checking", "restarting"].includes(u.state);
      r.getElementById("fw-pick").hidden = !!active;
      if (!u) { state.innerHTML = ""; return; }
      const kb = (bytes) => `${Math.round(bytes / 1024)} KB`;
      const span = (s) => s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
      const fraction = u.state === "restarting" || u.state === "done" ? 1 : u.pieces ? u.held / u.pieces : 0;
      const left = u.remaining_s == null ? "" : u.remaining_s < 50 ? "under a minute left" : `about ${Math.ceil(u.remaining_s / 60)} min left`;
      const elapsed = u.started ? (u.finished || u.now) - u.started : 0;
      const line = {
        waiting: "Waiting for the node’s next report. Press its button to wake it now.",
        sending: `Sending over ${esc(u.radio)}${u.sf ? ` · ${speedNames[u.sf].toLowerCase()} speed` : ""}${u.slowed ? " · slowed down because pieces were being lost" : ""}${u.passes > 1 ? ` · filling gaps, round ${u.passes}` : ""}`,
        checking: "Asking the node what is missing",
        restarting: "The node checked the whole firmware. It is restarting into it.",
        done: `Updated${elapsed ? ` in ${span(elapsed)}` : ""}. The node is running the new firmware.`,
        failed: `Update failed. ${esc(u.error || "")}`, cancelled: "Update cancelled. The node keeps its firmware.",
      }[u.state] || u.state;
      const bar = active || u.state === "done" ? `<div class="fw-bar ${u.state}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(fraction * 100)}"><i style="width:${(fraction * 100).toFixed(1)}%"></i></div>
        <div class="fw-nums"><b>${Math.floor(fraction * 100)}%</b><span>${kb(Math.min(u.size, u.held * u.size / u.pieces))} of ${kb(u.size)} · ${u.held} of ${u.pieces} pieces${u.state === "sending" || u.state === "checking" ? ` · ${u.confirmed} confirmed by the node` : ""}</span><span>${left}${elapsed && active ? `${left ? " · " : ""}${span(elapsed)} so far` : ""}</span></div>` : "";
      state.innerHTML = `<div class="fw-card ${u.state}"><div class="fw-name"><span class="mono">${esc(u.name || "firmware")}</span> <span class="gwn">${esc(u.image_id)}</span></div>${bar}<div class="fw-line">${line}</div>${active ? `<div class="fw-row">${u.can_change && u.state !== "restarting" ? `${u.sf < 10 ? `<button type="button" class="chip" data-fw-speed="${u.sf + 1}" title="Twice as slow, about 2.5 dB more reach">Slower, more reach</button>` : ""}${u.sf > 7 ? `<button type="button" class="chip" data-fw-speed="${u.sf - 1}" title="Twice as fast, less reach">Faster</button>` : ""}` : ""}<button type="button" class="chip" data-fw-cancel>Cancel update</button></div>` : ""}</div>`;
    }
    _gatewaySignalHtml({ g, s, mismatch }, now, d) {
      const signal = s.rssi != null ? `direct ${ago(s.last, now)} · avg ${s.avg} · ${s.count} copies` :
        s.relay_rssi != null ? `relayed copies only (${s.relay_rssi} dBm)` : "not heard";
      const detail = mismatch ? mismatch.label + (s.last ? ` · last heard ${ago(s.last, now)} at ${s.rssi} dBm` : "") : signal;
      const indicator = mismatch ? `<span class="radio-compat" tabindex="0" role="img" data-compat-gateway="${esc(g.key)}" aria-label="${esc(mismatch.reason)}">${incompatibleIcon}<span class="radio-compat-reason" aria-hidden="true">${esc(mismatch.reason)}</span></span>` :
        (() => {
          // The same reading as the device table, for this gateway alone, so gateways can be compared.
          if (!d || s.rssi == null) return `${barsHtml(s.rssi)}<b>${s.rssi != null ? s.rssi + " dBm" : "—"}</b>`;
          const k = signalScale(d, s), rate = s.data_rate || (k === SIGNAL_SCALES.espnow ? "ESPNOW" : isMakerfabs(d) ? "SF9BW125" : null);
          const margin = marginOf(s.rssi, s.snr, rate), floor = rate === "ESPNOW" ? -95 : snrFloor(rate);
          return `<span class="sigcol gwsig"><span class="sig">${scaledBarsHtml(s.rssi, k)}<b>${s.rssi} dBm</b>${s.snr != null ? `<small class="snr">SNR ${snrText(s.snr)}</small>` : ""}</span><span class="sigrow">${gaugeHtml(s.rssi, k)}${marginBadge(margin, rate, s.snr, floor)}</span></span>`;
        })();
      return `<div class="grow"><span>${esc(g.name)}<br><span class="gwn">${esc(detail)}</span></span>${indicator}</div>`;
    }
    _showTip(key, e) {
      const d = this._devices.get(key), tip = this.shadowRoot.getElementById("tip"); if (!d) return;
      const now = this.now(), rows = this._signalRows(d);
      tip.innerHTML = `<h4>${esc(d.name)} — signal by gateway</h4>` + (rows.length ? rows.map(({ g, s, mismatch }, i) =>
        `<div class="r"><span>${esc(g.name)}${!mismatch && i === 0 && s.rssi != null && rows.length > 1 ? `<span class="best">BEST</span>` : ""}<br><em>${mismatch ? esc(mismatch.reason) : s.rssi != null ? `direct, ${ago(s.last, now)} · avg ${s.avg} dBm${s.snr != null ? ` · SNR ${snrText(s.snr)}` : ""}` : s.relay_rssi != null ? `only relayed copies (${s.relay_rssi} dBm, ${ago(s.relay_last, now)})` : "not heard"}</em></span>${mismatch ? incompatibleIcon : barsHtml(s.rssi)}<b>${!mismatch && s.rssi != null ? s.rssi + " dBm" : "—"}</b></div>`).join("") : `<div class="note">No gateway has reported yet.</div>`);
      tip.style.display = "block";
      const w = tip.offsetWidth, h = tip.offsetHeight;
      tip.style.left = Math.min(e.clientX + 16, window.innerWidth - w - 8) + "px";
      tip.style.top = Math.min(e.clientY + 16, window.innerHeight - h - 8) + "px";
    }
    _hideTip() { this.shadowRoot.getElementById("tip").style.display = "none"; }
    _packetDecodeBadge(result) {
      const [style, label] = result?.ok === true ? ["pass", "Decoded"] : result?.ok === false ? ["fail", "Decode failed"] : ["", "Checking"];
      return `<span class="packet-decode ${style}" title="${esc(result?.message || "")}">${label}</span>`;
    }
    async _packetAction(button) {
      const seq = Number(button.dataset.packetSeq), packet = this._packets.find((p) => p.seq === seq);
      if (!packet) return;
      const saved = this._packetDetails.get(seq);
      const details = saved?.capturedAt === packet.t ? saved : { capturedAt: packet.t };
      this._packetDetails.set(seq, details);
      if (button.dataset.packetAction === "toggle") {
        details.open = !details.open;
        this._renderPackets();
        return;
      }
      if (details.testing) return;
      details.testing = true;
      details.result = null;
      this._renderPackets();
      try {
        details.result = await this._hass.callWS({ type: "radioha/packet/test_decode", seq, captured_at: packet.t });
      } catch (err) {
        details.result = { ok: false, message: err.message || "Could not test the packet." };
      } finally {
        details.testing = false;
        this._renderPackets();
      }
    }
    _renderPackets() {
      const root = this.shadowRoot, body = root.getElementById("pb");
      const markup = this._packets.length ? this._packets.slice(0, 150).map((p) => {
        const device = p.device ? this._devices.get(p.device) : null;
        const saved = this._packetDetails.get(p.seq);
        const details = saved?.capturedAt === p.t ? saved : null;
        const open = Boolean(details?.open);
        const result = details?.result;
        const expanded = open ? `<tr class="packet-detail" id="packet-detail-${p.seq}"><td colspan="5">
          <strong>Raw hex</strong><pre class="packet-hex mono">${esc(p.hex)}</pre>
          <div class="wt-actions"><button type="button" class="chip" data-packet-action="test" data-packet-seq="${p.seq}" aria-disabled="${Boolean(details.testing)}">${details.testing ? "Testing…" : "Test decode"}</button>
          <span class="note" role="status">${result ? `${this._packetDecodeBadge(result)} ${esc(result.message)}` : esc(p.decode?.message || "")}</span></div>
          ${result?.fport != null ? `<div class="note">FPort ${esc(result.fport)}</div>` : ""}
          ${result?.values ? `<pre class="profile-output">${esc(JSON.stringify(result.values, null, 2))}</pre>` : ""}</td></tr>` : "";
        return `<tr><td class="mono">${clock(p.t)}</td><td class="packet-summary">${esc(p.summary)}${p.relayed ? ` <span class="gwn">relayed</span>` : ""}${this._packetDecodeBadge(result || p.decode)}</td>
          <td>${device ? esc(device.name) : `<span class="gwn">${esc(p.kind)}</span>`}</td><td><span class="heard">${Object.entries(p.heard || {}).map(([g, v]) => {
            const rx = p.lorawan_rx?.[g], snr = rx?.snr ?? p.snr?.[g];
            return `<span>${esc(this._gwName(g))} ${v != null ? v + " dBm" : ""}${snr != null ? ` · SNR ${snrText(snr)}` : ""}${rx ? ` · ${radioMHz(rx.frequency_hz / 1e6)} ${esc(rx.data_rate)}` : ""}</span>`;
          }).join("")}</span></td><td><button type="button" class="packet-toggle" data-packet-action="toggle" data-packet-seq="${p.seq}"
            aria-label="${open ? "Hide packet details" : "Show packet details"}" aria-expanded="${open}"${open ? ` aria-controls="packet-detail-${p.seq}"` : ""}>
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></button></td></tr>${expanded}`;
      }).join("") : `<tr><td colspan="5" class="empty">Waiting for packets…</td></tr>`;
      if (markup === this._packetMarkup) return;
      const focused = body.contains(root.activeElement) ? root.activeElement.dataset : null;
      body.innerHTML = this._packetMarkup = markup;
      if (focused?.packetAction) body.querySelector(`[data-packet-action="${focused.packetAction}"][data-packet-seq="${focused.packetSeq}"]`)?.focus({ preventScroll: true });
    }
    _updateSaveButton(form) {
      const button = form?.querySelector("[data-save-change]");
      if (form?.dataset.lorawanSetting === "tx_power") form.dataset.mode = form.elements.mode.value;   // shows that mode's fields
      if (form?.dataset.lorawanSetting === "plugin") for (const row of form.querySelectorAll("[data-show-if]")) {
        // A setting that only matters for one choice of another shows only while that choice is made.
        row.hidden = !Object.entries(JSON.parse(row.dataset.showIf)).every(([name, value]) => form.elements[name]?.value === JSON.stringify(value));
      }
      if (button) button.hidden = !Array.from(form.querySelectorAll("[data-saved-value]"))
        .some((input) => (form.dataset.lorawanSetting === "configuration" ? input.value : input.value.trim()) !== input.dataset.savedValue);
    }
    _editDeviceName(editing) {
      const r = this.shadowRoot, form = r.getElementById("device-name-form");
      const d = this._devices.get(this._sel);
      if (!d || !form || form.dataset.pending || this._hass?.user?.is_admin === false) return;
      r.getElementById("device-title").hidden = editing;
      form.hidden = !editing;
      if (editing) {
        const input = form.elements.namedItem("name");
        input.value = d.name;
        input.dataset.savedValue = d.name.trim();
        this._updateSaveButton(form);
        form.querySelector(".note").textContent = "";
        input.focus();
        input.select();
      } else r.querySelector(".edit-name").focus();
    }
    async _loadDeviceAreas(form, device) {
      const select = form.elements.namedItem("area_id"), note = form.querySelector('[role="status"]');
      try {
        const areas = await this._hass.callWS({ type: "config/area_registry/list" });
        if (!form.isConnected) return;
        areas.sort((a, b) => a.name.localeCompare(b.name));
        const current = areas.find((a) => a.area_id === device.area_id) || areas.find((a) => a.name === device.area);
        select.replaceChildren(new Option("No area", ""), ...areas.map((a) => new Option(a.name, a.area_id)));
        if (current) select.value = current.area_id;
        else if (device.area) {
          const previous = new Option(device.area, "__current__", false, true);
          previous.disabled = true;
          select.add(previous);
        }
        select.dataset.savedValue = select.value;
        select.disabled = false;
        form.querySelector("[data-device-field-save]").disabled = false;
        this._updateSaveButton(form);
        if (!areas.length) note.textContent = "No areas are configured in Home Assistant.";
      } catch (err) {
        select.replaceChildren(new Option(device.area || "No area", ""));
        note.textContent = err?.message || "Could not load Home Assistant areas.";
      }
    }
    async _saveDeviceField(form) {
      const key = this._sel, field = form.dataset.deviceField;
      if (!key || !["name", "area_id", "power_source"].includes(field) || form.dataset.pending || this._hass?.user?.is_admin === false) return;
      const input = form.elements.namedItem(field), value = input.value.trim(), note = form.querySelector('[role="status"]');
      if (input.disabled || (field === "area_id" && value === "__current__")) return;
      if (value === input.dataset.savedValue) {
        if (field === "name") this._editDeviceName(false);
        return;
      }
      if (field === "name" && !value) {
        note.textContent = "Enter a friendly name.";
        input.focus();
        return;
      }
      // Home Assistant's scoped registry can supply a non-iterable form.elements collection.
      const controls = form.querySelectorAll("input:enabled, select:enabled, button:enabled");
      form.dataset.pending = "true";
      let saved = false;
      try {
        controls.forEach((control) => { control.disabled = true; });
        note.textContent = "Saving…";
        const d = await this._hass.callWS({ type: "radioha/device/update", key, [field]: value });
        this._devices.set(d.key, d);
        input.dataset.savedValue = value;
        this._updateSaveButton(form);
        saved = true;
        note.textContent = field === "area_id" ? "Area saved." : "";
      } catch (e) { note.textContent = e?.message || String(e); }
      finally {
        controls.forEach((control) => { control.disabled = false; });
        delete form.dataset.pending;
      }
      if (this._sel === key && form.isConnected) {
        if (saved && field === "name") {
          this.shadowRoot.getElementById("device-name").textContent = this._devices.get(key).name;
          this._editDeviceName(false);
        } else input.focus();
      }
      if (saved) this._render();
    }

    _render() {
      const r = this.shadowRoot; if (!r.getElementById("tiles")) return;
      const $ = (id) => r.getElementById(id), now = this.now();
      const devs = [...this._devices.values()], gws = [...this._gateways.values()];
      const adoptedDev = (d) => !!(d.ha_device_id || d.entity_id);
      const gwOn = gws.filter((g) => this._gwOnline(g, now));
      const recent = this._packets.filter((p) => now - p.t < 300).length;
      const motion = devs.filter((d) => d.kind === "motion");
      const withSig = devs.filter((d) => d.best_rssi != null).sort((a, b) => a.best_rssi - b.best_rssi);
      $("live").innerHTML = this._error ? `<span class="pill off"><b></b>${esc(this._error)}</span>` : gwOn.length ? `<span class="pill"><b></b>Live</span>` : `<span class="pill idle"><b></b>No gateway heard</span>`;
      $("tiles").innerHTML = [
        ["Gateways", `${gwOn.length}<span style="font-size:15px;color:var(--mut)"> / ${gws.length}</span>`, "online"],
        ["Devices", devs.length, `${motion.length} motion · ${devs.filter((d) => d.kind === "pico").length} Pico · ${devs.filter((d) => d.kind === "light").length} dimmers/switches · ${devs.filter((d) => d.protocol === "wirelesstag" && d.kind !== "wt_hub").length} tags`],
        ["Packets", recent, "in the last 5 minutes"],
        ["Weakest link", withSig.length ? withSig[0].best_rssi + " dBm" : "—", withSig.length ? esc(withSig[0].name) : "no direct signal yet"],
      ].map(([k, v, n]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="n">${n}</div></div>`).join("");
      const lwTab = this._hass?.user?.is_admin && (gws.some((g) => g.lorawan || g.radios?.espnow) || devs.some((d) => d.protocol === "lorawan"));
      if (this._tab === "lorawan" && !lwTab) this._tab = "devices";
      $("tabs").innerHTML = [["devices", "Devices", devs.length], ["gateways", "Gateways", gws.length, this._pendingGw.length], ["protocols", "Protocols", null], ["airtime", "Airtime", null], ...(lwTab ? [["lorawan", "LoRaWAN traffic", null]] : []), ["packets", "Live packets", null]]
        .map(([t, l, c, p]) => `<button data-t="${t}" class="${this._tab === t ? "on" : ""}">${l}${c != null ? `<span class="cnt">${c}</span>` : ""}${p ? `<span class="cnt pend" title="Gateways sending to Home Assistant that have not been added">${p} pending</span>` : ""}</button>`).join("");
      ["devices", "gateways", "protocols", "airtime", "lorawan", "packets"].forEach((t) => { $(t).style.display = this._tab === t ? "" : "none"; });
      if (this._tab === "lorawan") this._lwRender();

      // devices
      // One chip for each radio system that has devices, largest first.
      const systems = new Map();
      devs.forEach((d) => { const name = d.system || "Other"; systems.set(name, (systems.get(name) || 0) + 1); });
      if (this._filter !== "all" && !systems.has(this._filter)) this._filter = "all";
      $("chips").innerHTML = [["all", "All", devs.length], ...[...systems.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([name, n]) => [name, name, n])]
        .map(([f, l, n]) => `<button class="chip ${this._filter === f ? "on" : ""}" data-f="${esc(f)}" aria-pressed="${this._filter === f}">${esc(l)} <span class="chip-n">${n}</span></button>`).join(" ");
      const tgl = $("toggle-unadopted");
      if (tgl) {
        const hidden = devs.filter((d) => !adoptedDev(d)).length + (this._candidates?.length || 0);
        const showing = !this._hideUnadopted;
        tgl.classList.toggle("on", showing);
        tgl.setAttribute("aria-pressed", String(showing));
        tgl.title = showing
          ? "Unadopted devices and radios are shown. Click to hide them."
          : "Unadopted devices and radios are hidden. Click to show them so you can adopt new ones.";
        tgl.textContent = showing ? "Show unadopted" : (hidden ? `Show unadopted (${hidden})` : "Show unadopted");
      }
      const cols = [["name", "Device"], ["system", "System"], ["kind_label", "Type"], ["area", "Area"], ["state", "State"], ["last_seen", "Last activity"], ["best_rssi", "Signal"], ["packets", "RF packets"]];
      $("dh").innerHTML = `<tr><th></th>${cols.map(([k, l]) => `<th data-k="${k}" class="${k === "packets" ? "num" : ""} ${k === "area" || k === "kind_label" ? "hide-s" : ""}">${l}${this._sort.k === k ? (this._sort.d > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}<th></th></tr>`;
      const val = (d, k) => {
        if (k === "last_seen") return this._lastActivity(d).at;
        if (k === "state") return d.caseta_cover_position?.value ?? JSON.stringify(d.state || {});
        if (k === "best_rssi") return d.best_rssi ?? -999;
        return d[k] ?? "";
      };
      const list = devs.filter((d) => (!this._hideUnadopted || adoptedDev(d)) && (this._filter === "all" || (d.system || "Other") === this._filter) && (!this._q || `${d.name} ${d.area || ""} ${d.caseta_room?.name || ""} ${d.key} ${d.system || ""} ${d.kind_label || ""}`.toLowerCase().includes(this._q)))
        .sort((a, b) => { const x = val(a, this._sort.k), y = val(b, this._sort.k); return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * this._sort.d; });
      $("db").innerHTML = list.length ? list.map((d) => {
        const off = this._offline(d, now), id = d.key.split(":").slice(1).join(":");
        const activity = this._lastActivity(d);
        const battery = this._batteryGauge(d);
        const voltage = battery ? "" : this._batteryVoltage(d);
        const groupNames = Object.values(d.caseta_groups || d.caseta_shade_groups || {}).map((group) => group.name).join(" · ");
        return `<tr data-k="${esc(d.key)}" class="${this._sel === d.key ? "sel" : ""}"><td><span class="dot ${off ? "bad" : activity.at ? "ok" : ""}"></span></td>
          <td><div class="nm">${icon(d.kind)}<div><span>${esc(d.name)}</span><small${groupNames ? ` title="${esc(groupNames)}"` : ""}>${esc(id)}${groupNames ? " · " + esc(groupNames) : ""}</small></div></div></td>
          <td>${this._sysHtml(d)}</td><td class="hide-s">${esc(d.protocol === "lorawan" && d.esphome_sensors ? "ESPHome node" : d.kind_label)}${d.model ? ` · ${esc(d.model)}` : ""}</td><td class="hide-s">${this._deviceAreaHtml(d)}</td><td class="statecell">${this._stateHtml(d, now)}${voltage ? ` <span class="st" title="Battery voltage">${voltage}</span>` : ""}</td>
          <td>${this._lastActivityHtml(activity, now)}</td>
          <td>${this._linkStatus(d, battery)}</td>
          <td class="num">${this._rfPacketsHtml(d, now)}</td><td>${this._goHtml(d)}</td></tr>`;
      }).join("") : `<tr><td colspan="10" class="empty">${devs.length ? (this._hideUnadopted && devs.some((d) => !adoptedDev(d)) ? "Unadopted devices are hidden. Use “Show unadopted” to see and adopt them." : "Nothing matches.") : "No devices heard yet. Packets appear here as soon as a gateway reports them."}</td></tr>`;

      // Unadopted radios: heard in the clear (DevAddr visible) but with no keys, so not decrypted. Paste a config to adopt.
      const cand = this._candidates || [], candBox = $("lw-candidates");
      if (candBox) candBox.innerHTML = (!this._hideUnadopted && cand.length) ? `
        <div class="panel scroll lw-cand">
          <div class="lw-cand-head"><h3>Unadopted radios heard in the clear</h3>
            <span class="note">Not decrypted — no keys, so the maker is unknown. Click a row to see its signal and what it is sending; click Adopt to add it by its session keys.</span></div>
          <table><thead><tr><th>Address</th><th>Likely</th><th class="hide-s">Heard by</th><th>Signal</th><th class="num">Frames</th><th>Last activity</th><th>Adopt</th></tr></thead>
          <tbody>${cand.map((c) => `<tr class="lw-cand-row${this._selCand === c.dev_addr ? " sel" : ""}" data-cand-addr="${esc(c.dev_addr)}">
            <td><span class="mono">${esc(c.dev_addr)}</span> <span class="badge">NO KEY</span></td>
            <td>${c.vendor === "yolink"
              ? `<span class="tag likely-yolink" title="DevEUI OUI ${YOLINK_OUI} is registered to YoSmart (YoLink). Unverified.">YoLink Compatible (unverified)</span>`
              : `<span class="tag unverified">Unknown LoRaWAN</span>`}</td>
            <td class="hide-s">${c.gateways || 0} gateway${(c.gateways || 0) === 1 ? "" : "s"}</td>
            <td>${c.rssi != null ? esc(c.rssi) + " dBm" : "—"}</td>
            <td class="num">${esc(c.frames != null ? c.frames : (c.fcnt != null ? c.fcnt : "—"))}</td>
            <td>${ago(c.last_seen, now)}</td>
            <td class="lw-cand-act"><button class="chip" data-cand-details data-addr="${esc(c.dev_addr)}" aria-label="Details for ${esc(c.dev_addr)}">Details</button> <button class="chip" data-adopt-cand data-addr="${esc(c.dev_addr)}">Adopt…</button> <a class="chip" href="https://sweitzja.github.io/radioha/yolink/?ha=1" target="_blank" rel="noopener noreferrer">Get keys ↗</a></td></tr>`).join("")}</tbody></table>
        </div>` : "";

      // gateways
      const gwBox = $("gateways"), editing = r.activeElement && gwBox.contains(r.activeElement);
      if (this._gwForce || !editing) { this._gwForce = false; const slots = this._wtSlots(); const gwAdmin = this._hass?.user?.is_admin;
        const gwManage = (g) => g.lorawan && gwAdmin ? ` <button class="chip" data-gw-edit>Rename or change plan</button> <button class="chip" data-gw-remove>Remove</button>` : "";
        const gwTop = `<div class="gw-wide gw-top">${gwAdmin ? `<button class="btn" data-gw-add>Add a gateway</button>` : ""}${this._pendingGw.length ? `<span class="note">${this._pendingGw.length === 1 ? "One gateway is" : `${this._pendingGw.length} gateways are`} sending to Home Assistant and waiting to be added.</span>` : ""}</div>`;
        gwBox.innerHTML = gwTop + this._gwPendingHtml(now) + (gws.length ? gws.map((g) => {
        const on = this._gwOnline(g, now);
        const c = this._gwConfig(g), wt = c.protocol === "wirelesstag";
        const makerfabs = c.protocol === "makerfabs";
        const espnow = c.entities?.espnow_ready || g.radios?.espnow;
        const received = Object.entries(g.radios || {}).filter(([id, radio]) => id === "espnow" || radio.protocol === c.protocol)
          .sort(([, a], [, b]) => b.last_seen - a.last_seen);
        const last = received[0]?.[1].last_seen;
        // An ESPHome gateway that hears LoRaWAN nodes on ESP-NOW takes join approvals too.
        const link = !g.lorawan && g.radios?.espnow?.protocol === "lorawan";
        const pending = g.lorawan || link ? this._gatewayJoins(g.key).filter((j) => j.status === "pending").length : 0;
        const lastHtml = (rd) => `${ago(rd?.last_seen, now)}${rd?.last_seen && (rd.last_rssi ?? (rd.last_seen === g.last_seen ? g.last_rssi : null)) != null ? ` at ${rd.last_rssi ?? g.last_rssi} dBm` : ""}`;
        // A LoRaWAN packet forwarder that also hears nodes on ESP-NOW: the same two-section card as an ESPHome gateway.
        if (g.lorawan && g.radios?.espnow) {
          const main = g.radios.sx1302, air = g.radios.espnow;
          const channel = air.frequency ? Math.round((air.frequency / 1e6 - 2407) / 5) : null;
          const joins = `<button class="chip" data-gw-joins>LoRaWAN joins${pending ? ` (${pending} pending)` : ""}</button>`;
          return `<div class="gw" data-g="${esc(g.key)}"><div class="h">${icon("tower")}<b>${esc(g.name)}</b><div class="sp"></div><span class="pill ${on ? "" : "off"}"><b></b>${on ? "Online" : "Silent"}</span></div>
          <div class="kv"><span>Radios</span><span>SX1302 and ESP-NOW</span>
          <span>Packets</span><span>${g.packets.toLocaleString()}</span><span>Devices heard</span><span>${g.devices_heard} in the last ${g.devices_heard_hours > 1 ? esc(g.devices_heard_hours) + " hours" : "hour"}</span>
          <span>Gateway EUI</span><span class="mono">${esc(g.lorawan.eui)}</span>
          <span>Node name</span><span class="mono">${esc(g.key)}</span></div>
          <section class="rsec" aria-label="SX1302 radio"><div class="rsec-h"><b>SX1302</b><span>${esc(g.lorawan.channel_plan)}</span></div>
          <div class="kv"><span>System</span><span>${esc(g.protocols?.lorawan?.label || "LoRaWAN")}</span>
          <span>Reply power</span><span>${esc(g.lorawan.tx_power ?? 14)} dBm</span>
          <span>Last packet</span><span>${lastHtml(main)}</span>
          <span>Packets</span><span>${(main?.packets ?? 0).toLocaleString()}</span>${this._forwarderStats(g, now)}</div>
          <div class="wt-actions">${joins}${this._hass.user?.is_admin ? ` <button class="chip" data-gw-power title="Power this gateway is asked to transmit replies with">Change reply power</button>` : ""}${gwManage(g)}</div></section>
          <section class="rsec" aria-label="ESP-NOW radio"><div class="rsec-h"><b>ESP-NOW</b><span>${channel ? `Channel ${channel} · ${(air.frequency / 1e6).toFixed(0)} MHz` : "2.4 GHz"}</span></div>
          <div class="kv"><span>System</span><span>LoRaWAN over ESP-NOW</span>
          <span>Last packet</span><span>${lastHtml(air)}</span>
          <span>Packets</span><span>${(air.packets ?? 0).toLocaleString()}</span></div>
          <div class="wt-actions">${joins}</div></section>
          ${g.ha_device_id ? `<div style="margin-top:12px"><a href="/config/devices/device/${esc(g.ha_device_id)}">Open gateway device →</a></div>` : ""}</div>`;
        }
        // A gateway with a tunable radio and ESP-NOW: one section per radio, each with its own settings and actions.
        if (!g.lorawan && c.protocol && g.radios?.espnow) {
          const main = received.find(([id]) => id !== "espnow")?.[1], air = g.radios.espnow;
          const chip = (g.radio_types || []).find((name) => name !== "ESP-NOW") || "Radio";
          const airSystem = g.protocols?.[air.protocol]?.label || air.protocol || "ESPHome";
          const channel = air.frequency ? Math.round((air.frequency / 1e6 - 2407) / 5) : null;
          return `<div class="gw" data-g="${esc(g.key)}"><div class="h">${icon("tower")}<b>${esc(g.name)}</b><div class="sp"></div><span class="pill ${on ? "" : "off"}"><b></b>${on ? "Online" : "Silent"}</span></div>
          <div class="kv"><span>Radios</span><span>${esc(chip)} and ESP-NOW</span>
          <span>Packets</span><span>${g.packets.toLocaleString()}</span><span>Devices heard</span><span>${g.devices_heard} in the last ${g.devices_heard_hours > 1 ? esc(g.devices_heard_hours) + " hours" : "hour"}</span>
          <span>Node name</span><span class="mono">${esc(g.key)}</span></div>
          <section class="rsec" aria-label="${esc(chip)} radio"><div class="rsec-h"><b>${esc(chip)}</b><span>${c.frequency != null && Number.isFinite(Number(c.frequency)) ? `${Number(c.frequency).toFixed(4)} MHz` : "Sub-GHz radio"}</span></div>
          <div class="kv"><span>System</span><span>${esc(g.protocols?.[c.protocol]?.label || c.protocol)}</span>
          ${wt && c.sync ? `<span>Network sync</span><span class="mono">${esc(c.sync)}</span>` : ""}
          ${makerfabs ? `<span>Modulation</span><span>Raw LoRa · SF9 · 125 kHz · 4/7</span>` : ""}
          <span>Last packet</span><span>${lastHtml(main)}</span>
          <span>Packets</span><span>${(main?.packets ?? 0).toLocaleString()}</span></div>
          ${this._gwFormHtml(g)}${wt ? this._wtGatewayHtml(g, slots, now) : ""}${!makerfabs || this._scanSupported(g) ? this._scanHtml(g, now) : ""}</section>
          <section class="rsec" aria-label="ESP-NOW radio"><div class="rsec-h"><b>ESP-NOW</b><span>${channel ? `Channel ${channel} · ${(air.frequency / 1e6).toFixed(0)} MHz` : "2.4 GHz"}</span></div>
          <div class="kv"><span>System</span><span>${esc(airSystem)}${link ? " over ESP-NOW" : ""}</span>
          <span>Last packet</span><span>${lastHtml(air)}</span>
          <span>Packets</span><span>${(air.packets ?? 0).toLocaleString()}</span></div>
          ${link ? `<div class="wt-actions"><button class="chip" data-gw-joins>LoRaWAN joins${pending ? ` (${pending} pending)` : ""}</button></div>` : ""}
          ${this._wifiScanHtml(g, now)}</section>
          ${g.ha_device_id ? `<div style="margin-top:12px"><a href="/config/devices/device/${esc(g.ha_device_id)}">Open gateway device →</a></div>` : ""}</div>`;
        }
        return `<div class="gw" data-g="${esc(g.key)}"><div class="h">${icon("tower")}<b>${esc(g.name)}</b><div class="sp"></div><span class="pill ${on ? "" : "off"}"><b></b>${on ? "Online" : "Silent"}</span></div>
          <div class="kv"><span>System</span><span>${esc(g.protocols?.[c.protocol]?.label || c.protocol || (espnow ? "ESPHome" : "Unavailable"))}</span>
          ${g.lorawan ? `<span>Channel plan</span><span>${esc(g.lorawan.channel_plan)}</span><span>Concentrator</span><span>SX1302</span><span>Gateway EUI</span><span class="mono">${esc(g.lorawan.eui)}</span><span>Reply power</span><span>${esc(g.lorawan.tx_power ?? 14)} dBm</span>` : `<span>Operating frequency</span><span>${c.frequency != null && Number.isFinite(Number(c.frequency)) ? `${Number(c.frequency).toFixed(4)} MHz` : espnow ? "2.4 GHz Wi-Fi" : "Unavailable"}</span>`}
          ${wt && c.sync ? `<span>Network sync</span><span class="mono">${esc(c.sync)}</span>` : ""}
          ${makerfabs ? `<span>Radio</span><span>Raw LoRa · SF9 · 125 kHz · 4/7</span>` : ""}
          ${espnow ? `<span>Radio</span><span>ESP-NOW${c.frequency ? " · 2.4 GHz Wi-Fi" : ""}</span>` : ""}
          <span>Last packet</span><span>${ago(last, now)}${last && last === g.last_seen && g.last_rssi != null ? ` at ${g.last_rssi} dBm` : ""}</span>
          <span>Packets</span><span>${g.packets.toLocaleString()}</span><span>Devices heard</span><span>${g.devices_heard} in the last ${g.devices_heard_hours > 1 ? esc(g.devices_heard_hours) + " hours" : "hour"}</span>
          <span>Node name</span><span class="mono">${esc(g.key)}</span></div>
          ${received.length ? `<div class="note">Last reception by radio</div><div class="radio">${received.map(([id, rd]) => `<span class="tag">${esc(id)}${rd.frequency ? ` · ${(rd.frequency / 1e6).toFixed(4)} MHz` : ""} · ${ago(rd.last_seen, now)}</span>`).join("")}</div>` : ""}
          ${this._gwFormHtml(g)}${wt ? this._wtGatewayHtml(g, slots, now) : ""}${!g.lorawan && (!makerfabs || this._scanSupported(g)) ? this._scanHtml(g, now) : ""}
          ${link ? `<div class="wt-actions"><button class="chip" data-gw-joins>LoRaWAN joins${pending ? ` (${pending} pending)` : ""}</button></div>` : ""}
          ${g.lorawan ? `<div class="wt-actions"><button class="chip" data-gw-joins>LoRaWAN joins${pending ? ` (${pending} pending)` : ""}</button>${this._hass.user?.is_admin ? ` <button class="chip" data-gw-power title="Power this gateway is asked to transmit replies with">Change reply power</button>` : ""}${gwManage(g)}</div>` : ""}
          ${g.ha_device_id ? `<div style="margin-top:12px"><a href="/config/devices/device/${esc(g.ha_device_id)}">Open gateway device →</a></div>` : ""}</div>`;
      }).join("") : `<div class="empty gw-wide">No gateway has reported a packet yet.</div>`) + this._coverageHtml(gws, devs, now) + this._gwIgnoredHtml(); }

      // airtime
      this._renderAirtime(now);
      this._renderProtocols();

      // packets
      $("pause").textContent = this._paused ? "▶ Resume" : "❚❚ Pause"; $("pause").classList.toggle("on", this._paused);
      this._renderPackets();

      // drawer
      const dr = $("drawer");
      const selCand = this._selCand ? (this._candidates || []).find((c) => c.dev_addr === this._selCand) : null;
      if (this._selCand && !selCand) { this._selCand = null; this._candDrawerKey = null; }   // adopted or aged out
      const d = (!selCand && this._sel) ? this._devices.get(this._sel) : null;
      dr.classList.toggle("open", !!d || !!selCand);
      if (selCand) this._renderCandidateDrawer(selCand, now);
      if (d && this._drawerKey !== d.key) {            // build once per selection so typing is not interrupted
        this._drawerKey = d.key;
        this._deviceSignalHtml = null;
        this._loRaWANSettingsHtml = null;
        const editable = this._hass?.user?.is_admin !== false;
        const powerSource = d.power_source || "";
        dr.innerHTML = `<button type="button" class="x" title="Close" aria-label="Close device details">×</button>
          <div id="device-title" class="drawer-title"><h2 id="device-name">${esc(d.name)}</h2>${editable ? `<button type="button" class="edit-name" title="Edit friendly name" aria-label="Edit friendly name">${icon("pencil")}</button>` : ""}</div>
          ${editable ? `<form id="device-name-form" class="device-name-form" data-device-field="name" hidden>
            <label for="fn">Friendly name</label><input id="fn" name="name" data-saved-value required>
            <div class="device-form-actions"><button type="button" class="btn" data-device-field-save data-save-change hidden>Save</button><button type="button" class="chip cancel-name">Cancel</button></div>
            <div class="note" role="status"></div></form>` : ""}
          <div class="mono" style="margin-top:4px">${esc(d.key)}</div><div style="margin-top:8px">${this._sysHtml(d)} <span class="gwn">${esc(d.kind_label)}${d.model ? " · " + esc(d.model) : ""}</span></div>
          <div id="dyn"></div><div id="lw-settings"></div>${d.protocol === "lorawan" && d.esphome_sensors && this._hass?.user?.is_admin ? `<div id="fw-update"><h3>Firmware</h3><div id="fw-running" class="note">Reading…</div><div id="fw-state"></div>
            <div id="fw-pick"><div class="fw-row"><button type="button" class="btn" id="fw-builder">Get the build from Device Builder</button><span id="fw-build" class="note"></span></div>
            <div class="fw-row" id="fw-speed-row" hidden><label for="fw-speed">Speed</label><select id="fw-speed"></select><span id="fw-speed-note" class="note"></span></div>
            <div class="fw-row"><input id="fw-file" type="file" accept=".bin" aria-label="Firmware file"><button type="button" class="btn" id="fw-start" disabled>Send update</button></div>
            <div class="note">Device Builder: compile the node there first (Install → On the network just compiles), then get the build here. Or choose an <span class="mono">.ota.bin</span> file. The node keeps its old firmware until the new one has been checked, and goes back to it if the new one cannot reach RadioHA.</div></div>
            <div id="fw-error" class="note fw-err" role="alert"></div></div>` : ""}<h3>Signal by gateway</h3><div id="device-signal"></div><h3>Recent packets</h3><div id="device-packets"></div>
          ${editable ? `<form data-device-field="area_id"><h3>Area in RadioHA</h3>
            ${d.linked ? `<div class="note">RadioHA uses the linked Lutron device’s name and area by default. Changes made here apply in RadioHA.</div>` : ""}
            <label for="fa">Area</label><select id="fa" name="area_id" data-saved-value disabled><option>Loading Home Assistant areas…</option></select>
            <button type="button" class="btn" data-device-field-save data-save-change hidden disabled>Save area</button><div class="note" role="status"></div></form>` : ""}
          ${editable && Object.keys(this._powerOptions).length ? `<form data-device-field="power_source"><h3>Power</h3>
            <label for="device-power">Power source</label><select id="device-power" name="power_source" data-saved-value="${esc(powerSource)}">${Object.entries(this._powerOptions).map(([value, label]) => `<option value="${esc(value)}"${value === powerSource ? " selected" : ""}>${esc(label)}</option>`).join("")}</select>
            <button type="button" class="btn" data-device-field-save data-save-change hidden>Save power source</button><div class="note" role="status"></div></form>` : ""}
          <div style="margin-top:16px">${this._goHtml(d)}</div>`;
        this._firmwareSetup(d.key);
        for (const form of dr.querySelectorAll("form[data-device-field]")) {
          form.addEventListener("submit", (e) => { e.preventDefault(); this._saveDeviceField(form); });
          if (form.dataset.deviceField === "area_id") this._loadDeviceAreas(form, d);
        }
      }
      if (d) {
        $("device-name").textContent = d.name;
        const settingsBox = $("lw-settings"), settingsHtml = this._loRaWANSettings(d, this._hass?.user?.is_admin === true);
        const settingsEdited = settingsBox.querySelector("[data-save-change]:not([hidden])");
        if (settingsHtml !== this._loRaWANSettingsHtml &&
          (this._loRaWANSettingsHtml === null || (!settingsBox.contains(r.activeElement) && !settingsEdited))) {
          this._loRaWANSettingsHtml = settingsHtml;
          settingsBox.innerHTML = settingsHtml;
          this._paintFrames();
        }
        if (this._lwFrames?.open && this._lwFrames.key === d.key && d.last_seen !== this._lwFrames.seen) this._loadFrames(d.key);
        this._renderSyncStatus(settingsBox.querySelector("[data-interval-status]"), d.lorawan_app?.interval?.request);
        this._renderSyncStatus(settingsBox.querySelector("[data-configuration-status]"), d.lorawan_app?.configuration?.request);
        const battery = this._batteryGauge(d);
        const voltage = this._batteryVoltage(d);
        const batteryPowered = d.power_type && d.power_type !== "external";
        const radioPosition = d.caseta_cover_position && this._shadeRadioPositionHtml(d.state || {}, now);
        const room = d.caseta_room;
        dr.querySelector("#dyn").innerHTML = `${d.reset_seen ? `<div class="reset-banner" role="alert"><strong>⚠ This device re-joined on the open key.</strong><div>If you just reset or reflashed it, re-provision it so it can agree a new key — its history and entities are kept. <strong>If you did NOT reset it, do not re-provision:</strong> the open key is public, so this could be anyone who knows its DevEUI.</div><div class="gwn">Heard ${ago(d.reset_seen.at, now)} via ${esc(this._gwName(d.reset_seen.gateway))}.</div><button type="button" class="btn danger" data-lw-action="reprovision">Re-provision (I reset this device)</button></div>` : ""}<h3>Status</h3><div class="kv"><span>State</span><span>${this._stateHtml(d, now) || "—"}</span>${radioPosition ? `<span>Radio position</span><span>${radioPosition}</span>` : ""}<span>Last activity</span><span>${this._lastActivityHtml(this._lastActivity(d), now)}</span>
          ${battery || batteryPowered ? `<span>Best signal</span>${this._linkStatus(d, battery)}` : ""}
          ${room ? `<span>Caséta room</span><span>${esc(room.name)} · <span class="mono">/area/${esc(room.id)}</span></span>` : ""}
          <span>${d.caseta_groups ? "Individual RF packets / events" : "Packets / events"}</span><span>${d.packets} / ${d.events}</span>${d.state && d.state.last_checkin ? `<span>Last check-in</span><span>${ago(d.state.last_checkin, now)}</span>` : ""}${voltage ? `<span>Battery voltage</span><span>${voltage}</span>` : ""}${d.protocol !== "lorawan" && d.state && d.state.lux != null ? `<span>Light</span><span>${d.state.lux.toFixed(1)} lx</span>` : ""}</div>${this._deviceActionsHtml(d, now)}${this._casetaGroupsHtml(d, now)}`;
        const lm = d.link_margin;
        const marginLine = lm ? `<div class="mgline"><span class="mg ${marginQuality(lm.margin)}">${lm.margin} dB link margin</span><span class="gwn">${esc(marginWord(lm.margin))} · at ${esc(this._gwName(lm.gateway))} · ${lm.data_rate === "ESPNOW" ? `${lm.rssi} dBm against the ESP-NOW floor of ${lm.floor} dBm` : `SNR ${snrText(lm.snr)} against a floor of ${lm.floor} dB at ${esc(lm.data_rate)}`}</span></div>` : "";
        const signal = marginLine + (this._signalRows(d).map((row) => this._gatewaySignalHtml(row, now, d)).join("") || `<div class="note">No gateway has reported yet.</div>`);
        if (signal !== this._deviceSignalHtml) {
          const focusedGateway = r.activeElement?.dataset.compatGateway, signalBox = $("device-signal");
          this._deviceSignalHtml = signal;
          signalBox.innerHTML = signal;
          if (focusedGateway) [...signalBox.querySelectorAll("[data-compat-gateway]")]
            .find((item) => item.dataset.compatGateway === focusedGateway)?.focus({ preventScroll: true });
        }
        $("device-packets").innerHTML = this._packets.filter((p) => p.device === d.key || (p.group_targets || p.shade_targets)?.includes(d.key)).slice(0, 8).map((p) => `<div class="grow"><span>${esc(p.summary)}${p.relayed ? ` <span class="gwn">relayed</span>` : ""}</span><span class="gwn">${Object.values(p.heard || {}).join(" / ")} dBm</span><span class="mono">${clock(p.t).slice(0, 8)}</span></div>`).join("") || `<div class="note">None in the live buffer.</div>`;
      } else this._drawerKey = null;
      this._renderPair();
    }
  }
  if (!customElements.get("radioha-panel")) customElements.define("radioha-panel", RadioHAPanel);
})();
