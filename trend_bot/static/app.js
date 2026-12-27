const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("tb_token") || "";
let selected = "BTCUSDT";
let picked = false;
let coinQuery = "";
let chart, candleSeries, trendSeries, priceLines = [];
let lastZone = null;
let lastZones = [];
let lastMotherTag = null;
let lastChartPrice = 0;
let viewLocked = false;
let savedLogical = null;
let savedPrice = null;
let applyingView = false;
const BREAK_MAX = 0.0025;
let lastMarks = [];
let lastMarkLines = [];
let chartBusy = false;
let chartFitted = "";
let chartQueued = null;
let chartReq = 0;
let timeframe = "4h";
let signalFilter = "all";
let latestState = null;
let linesOn = localStorage.getItem("tb_lines") !== "off";

function headers() {
  return { "Content-Type": "application/json", "X-Session-Token": token };
}

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { ...headers(), ...(opts.headers || {}) } });
  if (res.status === 401) {
    showLogin();
    throw new Error("login required");
  }
  return res.json();
}

function showLogin() {
  $("login").classList.remove("hidden");
  $("app").classList.add("hidden");
}

function showApp() {
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
}

function money(n) {
  const v = Number(n || 0);
  return "$" + v.toFixed(2);
}

function pnlMoney(n) {
  const v = Number(n || 0);
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  const digits = Math.abs(v) > 0 && Math.abs(v) < 0.01 ? 4 : 3;
  return sign + "$" + Math.abs(v).toFixed(digits);
}

function pnlClass(n) {
  const v = Number(n || 0);
  if (v > 0) return "long";
  if (v < 0) return "short";
  return "wait";
}

function px(n) {
  const v = Number(n || 0);
  if (!v) return "—";
  if (v >= 100) return v.toFixed(2);
  if (v >= 1) return v.toFixed(4);
  return v.toFixed(6);
}

function sideClass(side) {
  if (side === "LONG") return "long";
  if (side === "SHORT") return "short";
  return "wait";
}

function escapeHtml(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function dhakaTime(ts) {
  const stamp = Number(ts || 0);
  if (!stamp) return "—";
  return new Date(stamp * 1000).toLocaleString("en-GB", {
    timeZone: "Asia/Dhaka",
    hour12: false,
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function dhakaClock(ts) {
  const stamp = Number(ts || 0);
  if (!stamp) return "—";
  return new Date(stamp * 1000).toLocaleTimeString("en-GB", { timeZone: "Asia/Dhaka", hour12: false, hour: "2-digit", minute: "2-digit" });
}

function dhakaLabel(ts) {
  const text = dhakaTime(ts);
  return text === "—" ? text : text + " Dhaka";
}

function pendingZoneLabel(row) {
  const low = px(row && row.zone_low);
  const high = px(row && row.zone_high);
  if (low === "—" && high === "—") return "—";
  return low + " – " + high;
}

function stepOf(row, n) {
  return ((row && row.plan_steps) || []).find((step) => Number(step && step.n) === n) || {};
}

// Where the 4h rule stopped for one coin. Read from the server's own steps, never recalculated here.
function fourStage(row, held) {
  if (held) return "open";
  if (row.stale) return "stale";
  if (row.issue_state === "issued") return "signal";
  if (row.issue_state && row.issue_state !== "none") return "unissued";
  if (planState(stepOf(row, 1)) !== "PASS") return "short";
  if (planState(stepOf(row, 2)) !== "PASS") return "none";
  return planState(stepOf(row, 3)) === "FAIL" ? "failed" : "ready";
}

const STAGES = {
  signal: { rank: 1, tag: "Signal", chip: "4H signal" },
  open: { rank: 0, tag: "Open", chip: "Open trade" },
  unissued: { rank: 3, tag: "Not issued", chip: "Breakout, not issued" },
  ready: { rank: 4, tag: "Inside bar ready", chip: "Inside bar, waiting for the next close" },
  failed: { rank: 5, tag: "Breakout rejected", chip: "Inside bar, breakout rejected" },
  none: { rank: 6, tag: "No inside bar", chip: "No inside bar" },
  short: { rank: 7, tag: "Too few candles", chip: "Too few candles" },
  stale: { rank: 8, tag: "Not refreshed", chip: "Not refreshed" },
};

function twoStage(two) {
  if (!two) return "loading";
  if (two.state !== "wait") return two.state;
  return String(two.reason || "").indexOf("inside bar found") >= 0 ? "failed" : "none";
}

function twoTag(two) {
  const stage = twoStage(two);
  if (stage === "loading") return "Loading";
  if (stage === "failed" || stage === "none") return STAGES[stage].tag;
  return two.status_text;
}

function coinRank(stage, two) {
  const rank = STAGES[stage].rank;
  if (!two || !two.active) return rank;
  return Math.min(rank, two.state === "inside_ready" ? 4.5 : 2);
}

function untilText(stamp, now) {
  const minutes = Math.max(0, Math.ceil((stamp - now) / 60));
  const hours = Math.floor(minutes / 60);
  return `${dhakaClock(stamp)} Dhaka · ${hours ? hours + "h " : ""}${minutes % 60}m`;
}

function changeClass(pct) {
  const v = Number(pct || 0);
  if (v > 0) return "gain";
  if (v < 0) return "loss";
  return "wait";
}

function pairHtml(symbol) {
  const sym = String(symbol || "");
  return `<span class="pair"><img alt="" src="/api/logo/${encodeURIComponent(sym)}" /><span>${sym}</span></span>`;
}

function priceFormat(bars) {
  const px = Number((bars[bars.length - 1] || {}).close || 0);
  let precision = 2;
  if (px > 0 && px < 0.01) precision = 6;
  else if (px > 0 && px < 1) precision = 5;
  else if (px > 0 && px < 100) precision = 4;
  return { type: "price", precision, minMove: Number((10 ** -precision).toFixed(precision)) };
}

function sizeChart() {
  if (!chart) return;
  const box = $("chart");
  if (window.innerWidth <= 960) {
    const top = box.getBoundingClientRect().top;
    const fit = Math.floor(window.innerHeight - top - 8);
    if (fit >= 240) box.style.height = Math.min(fit, 520) + "px";
  } else {
    box.style.height = "";
  }
  chart.applyOptions({ width: box.clientWidth || 320, height: box.clientHeight || 420 });
  restoreChartView();
  drawZoneBands(lastZones);
  scheduleMarkPaint();
}

function ensureChart() {
  if (chart || !window.LightweightCharts) return;
  const box = $("chart");
  chart = LightweightCharts.createChart(box, {
    width: box.clientWidth || 320,
    height: box.clientHeight || 420,
    layout: { background: { color: "#121a2b" }, textColor: "#c9d4ee" },
    grid: { vertLines: { color: "#1d2940" }, horzLines: { color: "#1d2940" } },
    rightPriceScale: { borderColor: "#243049", autoScale: true },
    timeScale: { borderColor: "#243049", rightOffset: 10 },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: "#3dd68c", downColor: "#ff6b7a", borderVisible: false,
    wickUpColor: "#3dd68c", wickDownColor: "#ff6b7a",
    priceLineVisible: false,
    lastValueVisible: false,
  });
  trendSeries = chart.addLineSeries({
    color: "#c084fc",
    lineWidth: 1,
    priceLineVisible: false,
    lastValueVisible: false,
  });
  chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.16, bottom: 0.14 }, minimumWidth: 64 });
  chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
    if (viewLocked && !applyingView) rememberChartView();
    drawZoneBands(lastZones);
    scheduleMarkPaint();
  });
  lockChartView(box);
}

function rememberChartView() {
  if (!chart || !candleSeries) return;
  savedLogical = chart.timeScale().getVisibleLogicalRange();
  savedPrice = null;
  try {
    const range = chart.lw.Zm[0].Cp.Ii.Eh();
    if (range && range.Ch) savedPrice = range.Ch();
  } catch (err) {
    savedPrice = null;
  }
}

function restoreChartView() {
  if (!chart || !viewLocked) return;
  applyingView = true;
  try {
    if (savedLogical) chart.timeScale().setVisibleLogicalRange(savedLogical);
    // Keeping a manual price zoom needs autoscale off. This chart build has no public price-range setter.
    if (candleSeries) candleSeries.priceScale().applyOptions({ autoScale: false });
    try {
      if (savedPrice) chart.lw.Zm[0].Cp.Ii.Vo(savedPrice, true);
    } catch (err) {}
  } finally {
    applyingView = false;
  }
}

function unlockChartView() {
  viewLocked = false;
  savedLogical = null;
  savedPrice = null;
  if (candleSeries) candleSeries.priceScale().applyOptions({ autoScale: true });
}

function lockChartView(box) {
  if (!box || box.dataset.viewLock === "on") return;
  box.dataset.viewLock = "on";
  const mark = () => {
    viewLocked = true;
    if (candleSeries) candleSeries.priceScale().applyOptions({ autoScale: false });
    rememberChartView();
  };
  box.addEventListener("wheel", mark, { passive: true });
  box.addEventListener("pointerdown", mark);
  box.addEventListener("touchstart", mark, { passive: true });
  box.addEventListener("pointerup", () => { if (viewLocked) rememberChartView(); });
  box.addEventListener("touchend", () => { if (viewLocked) rememberChartView(); });
}

function signalMarkerTime(bars, pos) {
  if (!bars.length) return null;
  if (pos && pos.opened_at) {
    let found = bars[0].time;
    bars.forEach((bar) => {
      if (bar.time <= pos.opened_at) found = bar.time;
    });
    return found;
  }
  return bars.length > 1 ? bars[bars.length - 2].time : bars[bars.length - 1].time;
}

function clearPriceLines() {
  priceLines.forEach((line) => {
    try { candleSeries.removePriceLine(line); } catch (err) {}
  });
  priceLines = [];
}

function addPriceLine(price, color, title, label, solid) {
  if (!price || price <= 0) return;
  priceLines.push(candleSeries.createPriceLine({
    price,
    color,
    lineWidth: solid ? 2 : 1,
    lineStyle: solid ? 0 : 2,
    axisLabelVisible: label !== false,
    title,
  }));
}

const LEVEL_COLORS = {
  mother_high: "#f0c14b",
  mother_low: "#6ea8ff",
  long: "#3dd68c",
  short: "#ff8f9b",
  zone: "#c4b5fd",
};

function analysisLevels(sig) {
  return ((sig && sig.levels) || []).filter((row) => {
    if (!LEVEL_COLORS[row.key] || !(Number(row.price) > 0)) return false;
    // Long min/max and Short min/max repeat the entry-zone edges.
    return !/\s(min|max)$/i.test(String(row.title || ""));
  });
}

function nearPrice(a, b) {
  if (!a || !b) return false;
  return Math.abs(a - b) / b < 0.0008;
}

function planState(step) {
  const state = String((step && step.state) || "wait").toLowerCase();
  if (state === "pass") return "PASS";
  if (state === "fail") return "FAIL";
  return "WAIT";
}

function stepState(sig, overlays, n) {
  const steps = (sig && sig.plan_steps) || (overlays && overlays.plan_steps) || [];
  const step = steps.find((row) => Number(row && row.n) === n);
  return planState(step);
}

function analysisFrame(viewTf) {
  return viewTf === "2h" ? "2h" : "4h";
}

function frameSeconds(viewTf) {
  return analysisFrame(viewTf) === "2h" ? 7200 : 14400;
}

function isTwoHour(sig) {
  return Boolean(sig && sig.analysis_tf === "2h");
}

function twoHourClass(row) {
  if (!row || !row.active) return "wait";
  return row.setup_side ? sideClass(row.setup_side) : "ready";
}

function barAtOrBefore(bars, stamp) {
  let found = null;
  (bars || []).forEach((bar) => {
    if (Number(bar.time) <= stamp) found = bar;
  });
  return found;
}

function analysisBar(bars, stamp, viewTf) {
  if (!stamp) return null;
  if (viewTf === analysisFrame(viewTf)) return (bars || []).find((bar) => Number(bar.time) === Number(stamp)) || null;
  return barAtOrBefore(bars, stamp);
}

function motherLevels(sig, overlays, bars, viewTf) {
  const mother = viewTf === analysisFrame(viewTf) ? analysisBar(bars, Number(sig && sig.mother_time || 0), viewTf) : null;
  if (mother) return { high: Number(mother.high), low: Number(mother.low) };
  const highNote = String((sig && sig.resistance_note) || (overlays && overlays.resistance_note) || "");
  const lowNote = String((sig && sig.support_note) || (overlays && overlays.support_note) || "");
  const high = highNote.indexOf("mother high") >= 0 ? Number((sig && sig.resistance) || (overlays && overlays.resistance) || 0) : 0;
  const low = lowNote.indexOf("mother low") >= 0 ? Number((sig && sig.support) || (overlays && overlays.support) || 0) : 0;
  if (high > 0 && low > 0) return { high, low };
  return null;
}

// The rule's own candles. A lower timeframe view does not load them, so only the mother range is known there.
function possibleMother(sig, overlays, bars, viewTf) {
  if (viewTf !== analysisFrame(viewTf) || stepState(sig, overlays, 2) === "PASS") return null;
  const bar = analysisBar(bars, Number(sig && sig.inside_time || 0), viewTf);
  if (!bar) return null;
  return { time: bar.time, high: Number(bar.high), low: Number(bar.low) };
}

// The open candle is the last loaded bar only while its close time is still ahead.
function formingBar(bars, viewTf) {
  const step = frameSeconds(viewTf);
  const now = Math.floor(Date.now() / 1000);
  const last = (bars || [])[(bars || []).length - 1];
  if (!last || !(Number(last.time) > 0) || Number(last.time) + step <= now) return null;
  return last;
}

// Same strict inside rule as the live bot: high must stay below, low must stay above.
function rangeBreak(mother, forming) {
  if (!mother || !forming) return null;
  const highBroke = Number(forming.high) >= Number(mother.high);
  const lowBroke = Number(forming.low) <= Number(mother.low);
  if (!highBroke && !lowBroke) return null;
  return { highBroke, lowBroke, high: Number(forming.high), low: Number(forming.low) };
}

function rangeBreakText(mother, broke) {
  const sides = [];
  if (broke.highBroke) sides.push(`high ${px(broke.high)} is not below ${px(mother.high)}`);
  if (broke.lowBroke) sides.push(`low ${px(broke.low)} is not above ${px(mother.low)}`);
  return sides.join(" and ");
}

function candleFacts(sig, overlays, bars, viewTf) {
  const inside = stepState(sig, overlays, 2) === "PASS";
  const onFrame = viewTf === analysisFrame(viewTf);
  const span = (stamp) => `${dhakaClock(stamp)} to ${dhakaClock(Number(stamp) + frameSeconds(viewTf))}`;
  const cards = [];
  const possible = possibleMother(sig, overlays, bars, viewTf);
  if (possible) {
    const broke = rangeBreak(possible, formingBar(bars, viewTf));
    cards.push({ name: "Possible mother · not a signal", when: span(possible.time), rows: [["High", possible.high], ["· low", possible.low]] });
    cards.push({
      name: "Next candle",
      when: broke ? "Already outside · no inside bar at this close" : "Must stay inside",
      rows: broke ? [["Forming high", broke.high], ["· low", broke.low]] : [["High below", possible.high], ["· low above", possible.low]],
    });
    return cards;
  }
  const mother = motherLevels(sig, overlays, bars, viewTf);
  if (mother && sig.mother_time) {
    cards.push({ name: "Mother candle", when: span(sig.mother_time), rows: [["Mother high", mother.high], ["· low", mother.low]] });
  }
  const second = onFrame ? analysisBar(bars, Number(sig && sig.inside_time || 0), viewTf) : null;
  if (second) {
    cards.push({ name: "Inside candle", when: span(second.time), rows: [["High", second.high], ["· low", second.low]] });
  }
  const breakState = stepState(sig, overlays, 3);
  const judged = breakState === "PASS" || breakState === "FAIL";
  const third = judged && onFrame ? analysisBar(bars, Number(sig && sig.breakout_time || 0), viewTf) : null;
  if (third) {
    cards.push({ name: breakState === "PASS" ? "Breakout candle" : "Breakout candle · rejected", when: span(third.time), rows: [["Open", third.open], ["· close", third.close]] });
  } else if (inside && onFrame) {
    cards.push({ name: "Breakout candle", when: "Still open", rows: [] });
  }
  return cards;
}

function otherFrameLine(symbol, viewTf) {
  if (!latestState) return "";
  const frame = analysisFrame(viewTf) === "2h" ? "4h" : "2h";
  const row = frame === "2h"
    ? ((latestState.two_hour || {}).rows || {})[symbol]
    : (latestState.signals || []).find((item) => item.symbol === symbol);
  if (!row) return "";
  const text = String(row.reason || "").replace(/^WAIT\.\s*/, "");
  return `<button type="button" class="other-frame" data-tf="${frame}"><b>${frame.toUpperCase()}</b><span>${escapeHtml(text)}</span></button>`;
}

function analysisZone(sig, overlays, bars, viewTf, pending) {
  if (pending && Number(pending.zone_low) > 0 && Number(pending.zone_high) >= Number(pending.zone_low)) {
    return {
      zone_low: Number(pending.zone_low),
      zone_high: Number(pending.zone_high),
      kind: "pending",
      side: pending.side || "",
    };
  }
  if (viewTf !== analysisFrame(viewTf) || stepState(sig, overlays, 3) !== "PASS") return null;
  const mother = analysisBar(bars, Number(sig && sig.mother_time || 0), viewTf);
  const inside = analysisBar(bars, Number(sig && sig.inside_time || 0), viewTf);
  const brk = analysisBar(bars, Number(sig && sig.breakout_time || 0), viewTf);
  if (!mother || !inside || !brk) return null;
  if (!(Number(inside.low) > Number(mother.low) && Number(inside.high) < Number(mother.high))) return null;
  const close = Number(brk.close);
  if (close > Number(mother.high)) {
    return { zone_low: Number(mother.high), zone_high: close, kind: "candidate", side: "LONG" };
  }
  if (close < Number(mother.low)) {
    return { zone_low: close, zone_high: Number(mother.low), kind: "candidate", side: "SHORT" };
  }
  return null;
}

function tradeBlock(sig, pending, viewTf) {
  if (pending) return "";
  if (sig && sig.trade_block) return String(sig.trade_block);
  if (analysisFrame(viewTf) === "2h") {
    if (latestState && latestState.two_hour_trade === false) return "2H trading is off.";
    const state = String((sig && sig.state) || "");
    if (state === "startup_skip") return "This breakout closed before the bot started.";
    if (state === "low_volume") return String(sig.reason || "Prior 24h volume is below 10M.");
    if (sig && sig.four_hour_hold) return "A 4H plan on this coin comes first.";
    return "";
  }
  const state = String((sig && sig.issue_state) || "");
  if (state === "unissued" || state === "startup_skip" || state === "ended") {
    return String(sig.reason || "The bot will not trade this plan.").replace(/^WAIT\.\s*/, "");
  }
  return "";
}

function entryZones(sig, overlays, bars, viewTf, pending, pos) {
  if (viewTf !== analysisFrame(viewTf) || pos) return [];
  if (sig && sig.trade_block && !pending) return [];
  const twoState = String((sig && sig.state) || "");
  if (["breached", "target_passed", "expired"].includes(twoState)) return [];
  const issue = String((sig && sig.issue_state) || "");
  if (["expired", "ended"].includes(issue) && !pending) return [];
  const pendingZone = pending && Number(pending.zone_low) > 0 && Number(pending.zone_high) >= Number(pending.zone_low);
  const confirmed = pendingZone || stepState(sig, overlays, 3) === "PASS" || ["waiting", "retest", "startup_skip", "low_volume"].includes(twoState);
  if (confirmed) {
    const zone = pendingZone
      ? { zone_low: Number(pending.zone_low), zone_high: Number(pending.zone_high), side: pending.side || (sig && sig.setup_side) || "" }
      : analysisZone(sig, overlays, bars, viewTf, pending);
    if (!zone) return [];
    const clock = retestClock(sig, pending, viewTf);
    const now = Date.now() / 1000;
    if (clock && now >= clock.expires) return [];
    const minutes = clock ? Math.max(0, Math.ceil((clock.expires - now) / 60)) : null;
    return [{
      zone_low: zone.zone_low,
      zone_high: zone.zone_high,
      side: zone.side || (sig && (sig.setup_side || sig.candidate_side)) || "",
      kind: "active",
      minutes,
      trade_note: tradeBlock(sig, pending, viewTf),
      start_time: Number(sig && sig.mother_time || 0),
    }];
  }
  if (stepState(sig, overlays, 2) !== "PASS" || stepState(sig, overlays, 3) !== "WAIT") return [];
  const mother = motherLevels(sig, overlays, bars, viewTf);
  if (!mother) return [];
  const start = Number(sig && sig.mother_time || 0);
  return [
    { side: "LONG", kind: "possible", zone_low: mother.high, zone_high: mother.high * (1 + BREAK_MAX), start_time: start },
    { side: "SHORT", kind: "possible", zone_low: mother.low * (1 - BREAK_MAX), zone_high: mother.low, start_time: start },
  ];
}

function zoneRangeText(zone) {
  return px(zone.zone_low) + " – " + px(zone.zone_high);
}

function zoneLabel(zone) {
  const name = zone.side === "SHORT" ? "SHORT" : "LONG";
  if (zone.kind === "active") {
    const left = zone.minutes == null ? "" : " " + zone.minutes + "m";
    return "ACTIVE " + name + " entry " + zoneRangeText(zone) + left;
  }
  return "Possible " + name + " entry " + zoneRangeText(zone);
}

function zoneVerdict(zones, sig, overlays, pending, pos, viewTf) {
  if (pos) return "";
  if (zones.length && zones[0].kind === "possible") {
    return "Possible Long entry zone " + zoneRangeText(zones[0]) + " and Short entry zone " + zoneRangeText(zones[1]) + ". Entry needs a close 0.05% to 0.25% past the edge first, then a retest.";
  }
  if (zones.length && zones[0].kind === "active") {
    const zone = zones[0];
    const left = zone.minutes == null ? "" : " " + zone.minutes + " minutes left in the 30 minute window.";
    const block = zone.trade_note ? " The bot will not trade it: " + zone.trade_note : "";
    return "Active " + (zone.side === "SHORT" ? "Short" : "Long") + " entry zone " + zoneRangeText(zone) + "." + left + block;
  }
  if (viewTf !== analysisFrame(viewTf)) return "";
  if (stepState(sig, overlays, 3) === "FAIL") return "No entry zone now. The breakout close did not pass.";
  if (stepState(sig, overlays, 2) !== "PASS") return "No entry zone now. An inside bar must form first.";
  if (pending) return "";
  return "No entry zone now. A confirmed breakout close and an open retest window must come first.";
}

function retestClock(sig, pending, viewTf) {
  const breakoutTime = Number((pending && pending.pattern_time) || (sig && sig.breakout_time) || 0);
  if (!breakoutTime) return null;
  const confirmed = breakoutTime + frameSeconds(viewTf);
  const expires = pending && Number(pending.expires_at) > 0 ? Number(pending.expires_at) : confirmed + 1800;
  return { confirmed, opens: confirmed + 60, expires };
}

function planStatus(sig, pending, pos) {
  if (isTwoHour(sig)) return sig.status_text || "WAIT";
  if (pos) return "Fill · open " + (pos.side || "");
  if (pending && String(pending.status || "") === "EXPIRED") return "Expired · not an open trade";
  if (pending) return "Pending " + (pending.side || "") + " · actionable · not an open trade";
  if (sig && sig.issue_state === "ended") return "Plan ended";
  if (sig && sig.issue_state === "expired") return "Expired · not issued";
  if (sig && (sig.issue_state === "startup_skip" || sig.issue_state === "unissued")) return "Not issued";
  if (sig && (sig.side === "LONG" || sig.side === "SHORT")) return sig.side + " · issued";
  return "WAIT";
}

function conciseReason(sig, pending, pos) {
  if (isTwoHour(sig)) return String(sig.reason || "");
  if (pos) return "Open " + (pos.side || "") + " fill. Stop and target stay on this trade.";
  if (pending && String(pending.status || "") === "EXPIRED") return "Pending retest expired.";
  if (pending) return "Pending " + (pending.side || "") + " retest. Not an open trade.";
  const state = sig && sig.issue_state;
  if (state === "startup_skip") return "Breakout confirmed, not issued. It closed before this process started.";
  if (state === "expired") return "Retest window closed. Candidate was not issued.";
  if (state === "unissued") {
    const gate = String((sig && sig.reason) || "").split("not an issued signal.")[1] || "";
    return "Breakout confirmed, not issued." + gate;
  }
  const reason = String((sig && sig.reason) || "No closed 4h inside-bar breakout.");
  return reason.replace(/^WAIT\.\s*/, "");
}

function riskLine(side, entry, stop, take) {
  const pxEntry = Number(entry || 0);
  const pxStop = Number(stop || 0);
  const pxTake = Number(take || 0);
  if (!(pxEntry > 0 && pxStop > 0 && pxTake > 0)) return "";
  const risk = Math.abs(pxEntry - pxStop) / pxEntry;
  const reward = Math.abs(pxTake - pxEntry) / pxEntry;
  const multiple = risk > 0 ? (reward / risk) : 0;
  return `${side || ""} entry ${px(pxEntry)} · stop ${px(pxStop)} · target ${px(pxTake)} · risk ${(risk * 100).toFixed(2)}% · ${multiple.toFixed(2)}R`;
}

function planTone(sig, pending, pos, status) {
  if (isTwoHour(sig)) {
    if (sig.state === "retest") return "fill";
    if (sig.state === "waiting" || sig.state === "inside_ready") return "pending";
    return sig.state === "expired" || sig.state === "breached" || sig.state === "target_passed" ? "expired" : "wait";
  }
  if (pos) return "fill";
  if (pending) return pending.status === "EXPIRED" ? "expired" : "pending";
  if (sig && sig.issue_state === "expired") return "expired";
  return status === "Not issued" ? "held" : "wait";
}

function fourHourOrderText(order) {
  if (!order) return "";
  return order.kind === "open"
    ? `Separate 4H trade open: ${order.side || ""}`
    : `Separate 4H plan pending: ${order.side || ""}`;
}

function closedFrameBars(bars, step) {
  const now = Date.now() / 1000;
  return (bars || []).filter((bar) => Number(bar.time) > 0 && Number(bar.time) % step === 0 && Number(bar.time) + step <= now).slice(-30);
}

function closedFourHour(bars) {
  return closedFrameBars(bars, 14400);
}

function patternSwings(bars) {
  const highs = [];
  const lows = [];
  for (let i = 2; i < bars.length - 2; i += 1) {
    const hi = bars[i].high;
    const lo = bars[i].low;
    if ([1, 2].every((j) => hi > bars[i - j].high && hi > bars[i + j].high)) highs.push({ index: i, price: hi, time: bars[i].time });
    if ([1, 2].every((j) => lo < bars[i - j].low && lo < bars[i + j].low)) lows.push({ index: i, price: lo, time: bars[i].time });
  }
  return { highs, lows };
}

function patternPoint(point, role) {
  return { role, time: point.time, price: point.price, index: point.index };
}

function patternGeometry(bars) {
  if (bars.length < 12) return [];
  const { highs, lows } = patternSwings(bars);
  const found = [];
  if (highs.length >= 3) {
    const left = highs[highs.length - 3], head = highs[highs.length - 2], right = highs[highs.length - 1];
    const mids = lows.filter((low) => left.index < low.index && low.index < right.index);
    if (head.price > left.price && head.price > right.price && Math.abs(right.price - left.price) / right.price <= 0.006 && (head.price - left.price) / left.price >= 0.0015 && right.index - left.index >= 8 && bars.length - 1 - right.index <= 8 && mids.length >= 2) {
      found.push({ rank: 0, kind: "hs", side: "SHORT", neckline: Math.min(...mids.map((low) => low.price)), points: [patternPoint(left, "left"), patternPoint(head, "head"), patternPoint(right, "right")] });
    }
  }
  if (lows.length >= 3) {
    const left = lows[lows.length - 3], head = lows[lows.length - 2], right = lows[lows.length - 1];
    const mids = highs.filter((high) => left.index < high.index && high.index < right.index);
    if (head.price < left.price && head.price < right.price && Math.abs(right.price - left.price) / right.price <= 0.006 && (left.price - head.price) / left.price >= 0.0015 && right.index - left.index >= 8 && bars.length - 1 - right.index <= 8 && mids.length >= 2) {
      found.push({ rank: 0, kind: "hs", side: "LONG", neckline: Math.max(...mids.map((high) => high.price)), points: [patternPoint(left, "left"), patternPoint(head, "head"), patternPoint(right, "right")] });
    }
  }
  if (highs.length >= 2) {
    const first = highs[highs.length - 2], second = highs[highs.length - 1];
    const mids = lows.filter((low) => first.index < low.index && low.index < second.index);
    if (second.index - first.index >= 4 && Math.abs(second.price - first.price) / second.price <= 0.0035 && mids.length && bars.length - 1 - second.index <= 8) {
      found.push({ rank: 1, kind: "double", side: "SHORT", neckline: Math.min(...mids.map((low) => low.price)), points: [patternPoint(first, "first"), patternPoint(second, "second")] });
    }
  }
  if (lows.length >= 2) {
    const first = lows[lows.length - 2], second = lows[lows.length - 1];
    const mids = highs.filter((high) => first.index < high.index && high.index < second.index);
    if (second.index - first.index >= 4 && Math.abs(second.price - first.price) / second.price <= 0.0035 && mids.length && bars.length - 1 - second.index <= 8) {
      found.push({ rank: 1, kind: "double", side: "LONG", neckline: Math.max(...mids.map((high) => high.price)), points: [patternPoint(first, "first"), patternPoint(second, "second")] });
    }
  }
  return found;
}

function patternBreak(bars, item) {
  if (bars.length < 2) return false;
  const d = item.side === "LONG" ? 1 : -1;
  const close = bars[bars.length - 1].close;
  const prev = bars[bars.length - 2].close;
  const open = bars[bars.length - 1].open;
  const crossed = d === 1 ? prev <= item.neckline && item.neckline < close : prev >= item.neckline && item.neckline > close;
  return crossed && d * (close - open) > 0 && close !== item.neckline;
}

function patternSignal(bars) {
  const found = patternGeometry(bars).filter((item) => patternBreak(bars, item));
  if (!found.length || new Set(found.map((item) => item.side)).size !== 1) return null;
  return found.sort((a, b) => a.rank - b.rank)[0];
}

function patternPick(items) {
  if (!items.length || new Set(items.map((item) => item.side)).size !== 1) return null;
  return items.slice().sort((a, b) => a.rank - b.rank)[0];
}

function patternExtreme(item) {
  if (item.kind === "hs") return item.points.find((point) => point.role === "head").price;
  const prices = item.points.map((point) => point.price);
  return item.side === "SHORT" ? Math.max(...prices) : Math.min(...prices);
}

function patternFailed(item, bars) {
  const extreme = patternExtreme(item);
  const last = item.points[item.points.length - 1].index;
  return bars.slice(last + 1).some((bar) => (item.side === "SHORT" ? bar.close > extreme : bar.close < extreme));
}

function patternName(item) {
  if (item.kind === "double") return item.side === "SHORT" ? "Double top" : "Double bottom";
  return item.side === "SHORT" ? "Head and shoulders" : "Inverse head and shoulders";
}

function patternFailReason(item, label) {
  const frame = label || "4H";
  if (item.kind === "hs") return item.side === "SHORT" ? `A later closed ${frame} candle closed above the head.` : `A later closed ${frame} candle closed below the head.`;
  return item.side === "SHORT" ? `A later closed ${frame} candle closed above the higher peak.` : `A later closed ${frame} candle closed below the lower trough.`;
}

function patternPublic(item, state, missing) {
  const show = state === "forming" || state === "waiting for retest";
  return {
    name: patternName(item),
    state,
    neckline: show ? item.neckline : 0,
    points: show ? item.points : [],
    side: item.side,
    line: `${patternName(item)} · ${state}. ${missing} Analysis only, no orders.`,
  };
}

function readChartPattern(bars, viewTf) {
  const frame = analysisFrame(viewTf || "4h");
  const step = frame === "2h" ? 7200 : 14400;
  const label = frame === "2h" ? "2H" : "4H";
  const closed = closedFrameBars(bars, step);
  const none = { state: "none", neckline: 0, points: [], line: `No chart pattern on the closed ${label} candles. Analysis only, no orders.` };
  if (closed.length < 12) return none;
  const current = patternSignal(closed);
  if (current && !patternFailed(current, closed)) {
    const confirmed = closed[closed.length - 1].time + step;
    if (Date.now() / 1000 < confirmed + 1800) return patternPublic(current, "waiting for retest", "Neckline broken. The tested retest lasts 30 minutes and needs 1-minute prices, which this chart does not follow.");
    return patternPublic(current, "expired", "Neckline broken, and the 30 minute retest window has closed.");
  }
  for (let end = closed.length - 1; end > 11; end -= 1) {
    const past = patternSignal(closed.slice(0, end).slice(-30));
    if (past && !patternFailed(past, closed)) return patternPublic(past, "expired", `This pattern already had its neckline break on an earlier closed ${label} candle.`);
  }
  const forming = patternPick(patternGeometry(closed).filter((item) => !patternFailed(item, closed)));
  if (forming) {
    const last = closed[closed.length - 1].close;
    const inside = forming.side === "SHORT" ? last >= forming.neckline : last <= forming.neckline;
    if (inside) {
      const open = formingBar(bars, viewTf);
      const beyond = open && (forming.side === "SHORT" ? Number(open.close) < forming.neckline : Number(open.close) > forming.neckline);
      if (beyond) {
        return patternPublic(forming, "forming", `The forming candle is beyond the neckline ${forming.neckline}. A pattern break still needs this candle to close in the trade direction.`);
      }
      const need = forming.side === "SHORT" ? "a close below" : "a close above";
      return patternPublic(forming, "forming", `Needs ${need} the neckline ${forming.neckline}, and that candle must close in the trade direction.`);
    }
    return patternPublic(forming, "expired", "The neckline was crossed, but the break candle did not meet the tested close rule.");
  }
  const failed = patternPick(patternGeometry(closed).filter((item) => patternFailed(item, closed))) || (current && patternFailed(current, closed) ? current : null);
  if (failed) return patternPublic(failed, "failed", patternFailReason(failed, label));
  return none;
}

function paintPatternLine(bars, viewTf) {
  const box = $("patternLine");
  if (!box) return;
  if (viewTf !== "4h" && viewTf !== "2h") {
    box.textContent = "Chart patterns are read on the 2H and 4H charts only. Analysis only, no orders.";
    return;
  }
  box.textContent = readChartPattern(bars, viewTf).line;
}

function nextCloseText(sig, overlays, viewTf) {
  const steps = (sig && sig.plan_steps) || (overlays && overlays.plan_steps) || [];
  const detail = String((steps.find((row) => Number(row && row.n) === 1) || {}).detail || "");
  const match = detail.match(/next ([0-9:]+) Dhaka/);
  if (match) return match[1] + " Dhaka";
  const step = frameSeconds(viewTf);
  const now = Math.floor(Date.now() / 1000);
  return dhakaClock(now - (now % step) + step) + " Dhaka";
}

function verdictReason(sig, overlays, pending, pos, bars, viewTf, price) {
  const possible = possibleMother(sig, overlays, bars, viewTf);
  const next = nextCloseText(sig, overlays, viewTf);
  if (possible) {
    const broke = rangeBreak(possible, formingBar(bars, viewTf));
    if (broke) {
      return `The forming candle ${rangeBreakText(possible, broke)}. No inside bar can form at the ${next} close.`;
    }
    return `Possible setup, not a signal. The next candle must stay inside ${px(possible.high)} and ${px(possible.low)}.`;
  }
  const insideReady = !pending && !pos && stepState(sig, overlays, 2) === "PASS" && stepState(sig, overlays, 3) === "WAIT";
  if (insideReady) {
    const mother = motherLevels(sig, overlays, bars, viewTf);
    const broke = rangeBreak(mother, formingBar(bars, viewTf));
    const base = conciseReason(sig, pending, pos);
    if (broke) {
      const side = broke.highBroke && broke.lowBroke ? "high and low" : broke.highBroke ? "high" : "low";
      return `${base} The forming candle has traded past the mother ${side}. A breakout still needs a closed candle.`;
    }
    return `${base} The forming candle is still open and is not a breakout.`;
  }
  if (pending && !pos) {
    const low = Number(pending.zone_low || 0);
    const high = Number(pending.zone_high || 0);
    const nowPrice = Number(price || 0);
    const base = conciseReason(sig, pending, pos);
    if (nowPrice > 0 && low > 0 && high >= low) {
      const inside = nowPrice >= low && nowPrice <= high;
      return `${base} ${inside ? "Price is inside the entry zone." : "Price is outside the entry zone."}`;
    }
    return base;
  }
  return conciseReason(sig, pending, pos);
}

function renderChartVerdict(sig, overlays, pending, pos, bars, viewTf, price) {
  const box = $("chartVerdict");
  if (!box) return;
  const frame = analysisFrame(viewTf).toUpperCase();
  const status = planStatus(sig, pending, pos);
  const reason = verdictReason(sig, overlays, pending, pos, bars, viewTf, price);
  const zones = entryZones(sig, overlays, bars, viewTf, pending, pos);
  const zoneLine = zoneVerdict(zones, sig, overlays, pending, pos, viewTf);
  box.innerHTML = `<strong>${escapeHtml(frame)} · ${escapeHtml(status)}</strong><span class="verdict-reason">${escapeHtml(reason)}</span>${zoneLine ? `<span class="verdict-zone">${escapeHtml(zoneLine)}</span>` : ""}<span class="verdict-next">Next close ${escapeHtml(nextCloseText(sig, overlays, viewTf))}</span>`;
}

function renderChartPlan(sig, overlays, pending, pos, bars, viewTf, fourHourOrder) {
  const box = $("chartPlan");
  if (!box) return;
  const steps = (sig && sig.plan_steps) || (overlays && overlays.plan_steps) || [];
  const rows = steps.map((step) => {
    const state = planState(step);
    const klass = state === "PASS" ? "pass" : state === "FAIL" ? "fail" : "wait";
    const name = escapeHtml((step && step.name) || "");
    return `<div class="plan-step"><span>${Number(step && step.n) || ""} ${name}</span><b class="${klass}">${state}</b><small>${escapeHtml((step && step.detail) || "")}</small></div>`;
  }).join("");
  const zone = analysisZone(sig, overlays, bars, viewTf, pending);
  const clock = (stepState(sig, overlays, 3) === "PASS" || pending) ? retestClock(sig, pending, viewTf) : null;
  const now = Date.now() / 1000;
  let windowText = "";
  if (clock) {
    const windowState = now < clock.opens ? "Opens after 60s" : (now >= clock.expires ? "Window closed" : "Window open");
    windowText = `${windowState} · ${dhakaLabel(clock.opens)} to ${dhakaLabel(clock.expires)}`;
  }
  const zoneKind = zone ? (zone.kind === "pending" ? "Pending zone" : (isTwoHour(sig) ? "2H zone · analysis only" : (pending ? "Retest zone" : "Retest zone · not issued"))) : "";
  const zoneText = zone ? `${zoneKind} ${px(zone.zone_low)} – ${px(zone.zone_high)}` : zoneKind;
  const candles = candleFacts(sig, overlays, bars, viewTf).map((card) => `<div class="candle-card"><span>${escapeHtml(card.name)}</span><small>${escapeHtml(card.when)}</small><b>${card.rows.map(([name, value]) => `${name} ${px(value)}`).join(" ")}</b></div>`).join("");
  let risk = "";
  if (pos) risk = riskLine(pos.side, pos.entry, pos.stop, pos.take) || "Stop and target missing on the open trade";
  else if (pending && Number(sig && sig.stop) > 0 && Number(sig && sig.take) > 0) {
    risk = `Plan stop ${px(sig.stop)} · plan target ${px(sig.take)} · target resets to 4R from the fill`;
  }
  const status = planStatus(sig, pending, pos);
  const tone = planTone(sig, pending, pos, status);
  const frame = analysisFrame(viewTf);
  const pendingTf = pending ? String(pending.pattern_tf || "4h") : "";
  const scope = pendingTf === "2h" ? "2H rule" : frame === "2h" ? ((latestState && latestState.two_hour_trade) ? "2H rule" : "2H analysis only · no orders") : "4H rule";
  const orderText = fourHourOrderText(fourHourOrder);
  const facts = [zoneText, windowText, risk].filter(Boolean).map((text) => `<span>${escapeHtml(text)}</span>`).join("")
    + (orderText ? `<span class="order-note">${escapeHtml(orderText)}</span>` : "");
  box.innerHTML = `<div class="plan-top"><span class="frame-chip f${frame}">${scope}</span><span class="plan-chip ${tone}">${escapeHtml(status)}</span><p class="plan-reason">${escapeHtml(conciseReason(sig, pending, pos))}</p></div><div class="plan-steps">${rows}</div>${candles ? `<div class="candle-cards">${candles}</div>` : ""}${facts ? `<div class="plan-facts">${facts}</div>` : ""}${otherFrameLine(selected, viewTf)}`;
}

function pendingForChart(symbol, chartPending) {
  if (chartPending && chartPending.symbol === symbol && Number(chartPending.zone_low) > 0 && Number(chartPending.zone_high) >= Number(chartPending.zone_low)) {
    return chartPending;
  }
  const rows = latestState && Array.isArray(latestState.pending_setups) ? latestState.pending_setups : [];
  return rows.find((row) => row && row.symbol === symbol && Number(row.zone_low) > 0 && Number(row.zone_high) >= Number(row.zone_low)) || null;
}

function clearAnalysisMarks() {
  lastMarks = [];
  lastMarkLines = [];
  const box = $("analysisMarks");
  if (box) box.innerHTML = "";
}

function paintAnalysisMarks() {
  const box = $("analysisMarks");
  if (!box || !chart || !candleSeries) return;
  box.innerHTML = "";
  if (!lastMarks.length) return;
  const height = $("chart").clientHeight || 420;
  const width = $("chart").clientWidth || 320;
  const placed = [];
  const lineYs = lastMarkLines
    .map((price) => candleSeries.priceToCoordinate(Number(price)))
    .filter((value) => value != null);
  lastMarks.forEach((mark) => {
    const x = chart.timeScale().timeToCoordinate(mark.time);
    const anchor = candleSeries.priceToCoordinate(mark.price);
    if (x == null || anchor == null || x < 10 || x > width - 68) return;
    let y = anchor + (mark.side === "above" ? -20 : 20);
    const nearby = lineYs.filter((lineY) => Math.abs(lineY - anchor) < 42);
    if (nearby.length) {
      y = mark.side === "above" ? Math.min(y, Math.min(...nearby) - 18) : Math.max(y, Math.max(...nearby) + 18);
    }
    for (let step = 0; step < 3; step += 1) {
      const hitMark = placed.find((other) => Math.abs(other.x - x) < 22 && Math.abs(other.y - y) < 18);
      if (!hitMark) break;
      y += mark.side === "above" ? -16 : 16;
    }
    y = Math.max(12, Math.min(height - 18, y));
    placed.push({ x, y });
    const el = document.createElement("span");
    el.className = "analysis-mark" + (mark.kind ? " " + mark.kind : "");
    el.textContent = mark.text;
    el.style.left = x + "px";
    el.style.top = y + "px";
    el.style.color = mark.color;
    box.appendChild(el);
  });
}

function refreshChartOverlays() {
  drawZoneBands(lastZones);
  paintMotherTags(lastMotherTag);
  paintAnalysisMarks();
  placeZoneLabels();
}

function scheduleMarkPaint() {
  refreshChartOverlays();
  requestAnimationFrame(() => {
    refreshChartOverlays();
    requestAnimationFrame(refreshChartOverlays);
  });
  clearTimeout(scheduleMarkPaint.timer);
  clearTimeout(scheduleMarkPaint.later);
  clearTimeout(scheduleMarkPaint.settled);
  scheduleMarkPaint.timer = setTimeout(refreshChartOverlays, 80);
  scheduleMarkPaint.later = setTimeout(refreshChartOverlays, 240);
  scheduleMarkPaint.settled = setTimeout(refreshChartOverlays, 500);
}

function drawZoneBand(zone) {
  drawZoneBands(zone ? [zone] : []);
}

function drawZoneBands(zones) {
  lastZones = zones || [];
  lastZone = lastZones[0] || null;
  const host = $("zoneBands") || $("chart") && $("chart").parentElement;
  if (!host || !candleSeries) return;
  host.querySelectorAll(".zone-band, .zone-side-label, .mother-tag").forEach((node) => node.remove());
  lastZones.forEach((zone) => {
    const high = Number(zone.zone_high);
    const low = Number(zone.zone_low);
    const yHigh = candleSeries.priceToCoordinate(high);
    const yLow = candleSeries.priceToCoordinate(low);
    if (yHigh == null || yLow == null) return;
    const band = document.createElement("div");
    band.className = "zone-band " + (zone.side === "SHORT" ? "short" : "long") + (zone.kind === "active" ? " active" : " possible");
    const top = Math.min(yHigh, yLow);
    const span = Math.max(2, Math.abs(yLow - yHigh));
    const startX = zone.start_time ? chart.timeScale().timeToCoordinate(zone.start_time) : 0;
    const left = startX == null ? 0 : Math.max(0, startX);
    band.style.left = left + "px";
    band.style.right = "64px";
    band.style.top = top + "px";
    band.style.height = span + "px";
    const label = document.createElement("span");
    label.className = "zone-side-label " + (zone.side === "SHORT" ? "short" : "long");
    label.textContent = zoneLabel(zone);
    label.dataset.side = zone.side === "SHORT" ? "short" : "long";
    label.dataset.edge = String(zone.side === "SHORT" ? top + span : top);
    host.appendChild(band);
    host.appendChild(label);
  });
}

function placeZoneLabels() {
  const host = $("zoneBands") || $("chart") && $("chart").parentElement;
  if (!host) return;
  const width = host.clientWidth || 320;
  const height = host.clientHeight || 420;
  const marks = [...document.querySelectorAll(".analysis-mark")].map((node) => node.getBoundingClientRect());
  const hostBox = host.getBoundingClientRect();
  const blockers = marks.concat([...document.querySelectorAll(".mother-tag")].map((node) => node.getBoundingClientRect()));
  const logo = { left: hostBox.left, right: hostBox.left + 130, top: hostBox.bottom - 56, bottom: hostBox.bottom };
  const hits = (box) => blockers.some((other) => !(box.right < other.left || other.right < box.left || box.bottom < other.top || other.bottom < box.top))
    || !(box.right < logo.left || logo.right < box.left || box.bottom < logo.top || logo.bottom < box.top);
  host.querySelectorAll(".zone-side-label").forEach((label) => {
    const edge = Number(label.dataset.edge || 0);
    const short = label.dataset.side === "short";
    label.style.left = "auto";
    label.style.right = "68px";
    let top = short ? edge + 6 : edge - 22;
    for (let step = 0; step < 8; step += 1) {
      top = Math.max(4, Math.min(height - 22, top));
      label.style.top = top + "px";
      const box = label.getBoundingClientRect();
      if (!hits(box)) break;
      // A long short label can reach the logo. Lift it above the zone before giving up.
      if (short && !(box.right < logo.left || logo.right < box.left || box.bottom < logo.top || logo.bottom < box.top)) {
        top = edge - 22;
      } else {
        top += short ? 18 : -18;
      }
    }
  });
}

function paintMotherTags(mother) {
  lastMotherTag = mother || null;
  const host = $("zoneBands") || $("chart") && $("chart").parentElement;
  if (!host) return;
  host.querySelectorAll(".mother-tag").forEach((node) => node.remove());
  if (!mother || !candleSeries) return;
  const highName = mother.possible ? "Possible mother high" : "Mother high";
  const lowName = mother.possible ? "Possible mother low" : "Mother low";
  [[highName, mother.high, "high"], [lowName, mother.low, "low"]].forEach(([text, price, kind]) => {
    const y = candleSeries.priceToCoordinate(Number(price));
    if (y == null) return;
    const tag = document.createElement("span");
    tag.className = "mother-tag " + kind;
    tag.textContent = text;
    let tagTop = kind === "high" ? y - 18 : y + 3;
    const priceY = candleSeries.priceToCoordinate(Number(lastChartPrice || 0));
    if (priceY != null && Math.abs((tagTop + 8) - priceY) < 14) tagTop = kind === "high" ? y + 3 : y - 18;
    tag.style.top = Math.max(2, tagTop) + "px";
    host.appendChild(tag);
  });
}

function drawChartAnalysis(overlays, sig, pos, bars, livePrice, pending, viewTf) {
  clearPriceLines();
  const ov = overlays || {};
  const price = Number(livePrice || (bars && bars.length ? bars[bars.length - 1].close : 0));
  lastChartPrice = price;
  addPriceLine(price, "#7dd3fc", "", true, true);
  const mother = motherLevels(sig, ov, bars, viewTf || timeframe);
  const possible = possibleMother(sig, ov, bars, viewTf || timeframe);
  const levels = linesOn && !possible ? analysisLevels(sig) : [];
  if (linesOn && possible) {
    addPriceLine(possible.high, LEVEL_COLORS.mother_high, "", true, false);
    addPriceLine(possible.low, LEVEL_COLORS.mother_low, "", true, false);
  }
  levels.forEach((row) => {
    const motherLine = row.key === "mother_high" || row.key === "mother_low";
    addPriceLine(row.price, LEVEL_COLORS[row.key], motherLine ? "" : row.title, true, false);
  });
  const patternTf = viewTf || timeframe;
  const pattern = linesOn && (patternTf === "4h" || patternTf === "2h") ? readChartPattern(bars, patternTf) : null;
  if (pattern && (pattern.state === "forming" || pattern.state === "waiting for retest") && Number(pattern.neckline) > 0) {
    addPriceLine(pattern.neckline, "#e879f9", "Neckline", true, false);
  }
  if (trendSeries) trendSeries.setData([]);
  const zones = entryZones(sig, ov, bars, viewTf || timeframe, pending, pos);
  drawZoneBands(zones);
  paintMotherTags(linesOn ? (possible ? { high: possible.high, low: possible.low, possible: true } : mother) : null);
  const zone = zones[0] || null;
  // Stop and target stay in the side panel. The chart keeps the candles, mother levels, and retest zone.
  candleSeries.setMarkers([]);
  lastMarkLines = [price, ...zones.flatMap((row) => [row.zone_low, row.zone_high]), pattern && pattern.neckline, possible && possible.high, possible && possible.low, ...levels.map((row) => row.price)]
    .filter((value) => Number(value) > 0)
    .map((value) => Number(value));
  lastMarks = [];
  const place = (stamp, text, color, side, price, kind) => {
    const bar = analysisBar(bars, Number(stamp || 0), viewTf || timeframe);
    if (!bar) return;
    lastMarks.push({ time: bar.time, text, color, side, price, kind: kind || "" });
  };
  if (possible) {
    place(possible.time, "1", "#f0c14b", "above", possible.high);
  } else if (sig && sig.mother_time) {
    const motherBar = analysisBar(bars, Number(sig.mother_time), viewTf || timeframe);
    place(sig.mother_time, "1", "#f0c14b", "above", motherBar ? motherBar.high : (mother && mother.high));
  }
  if (!possible && sig && sig.inside_time) {
    const insidePass = stepState(sig, ov, 2) === "PASS";
    const insideBar = analysisBar(bars, Number(sig.inside_time), viewTf || timeframe);
    place(sig.inside_time, insidePass ? "2" : "2×", insidePass ? "#7dd3fc" : "#94a3b8", "below", insideBar ? insideBar.low : (mother && mother.low));
  }
  const breakState = stepState(sig, ov, 3);
  // A waiting breakout is not a failed one. Mark 3 only after that candle has closed and been judged.
  if (sig && sig.breakout_time && (breakState === "PASS" || breakState === "FAIL")) {
    const breakBar = analysisBar(bars, Number(sig.breakout_time), viewTf || timeframe);
    place(sig.breakout_time, breakState === "PASS" ? "3" : "3×", breakState === "PASS" ? "#3dd68c" : "#94a3b8", "above", breakBar ? breakBar.high : price);
  }
  if (pattern && (pattern.state === "forming" || pattern.state === "waiting for retest") && Array.isArray(pattern.points)) {
    const labels = { first: "A", second: "B", left: "L", head: "H", right: "R" };
    pattern.points.forEach((point) => {
      const above = pattern.side === "SHORT";
      place(point.time, labels[point.role] || "P", "#e879f9", above ? "above" : "below", point.price, "pattern");
    });
  }
  if (pos && (pos.side === "LONG" || pos.side === "SHORT")) {
    const time = signalMarkerTime(bars || [], pos);
    const fillBar = (bars || []).find((bar) => bar.time === time) || (bars || [])[bars.length - 1];
    if (time && fillBar) {
      lastMarks.push({
        time,
        text: "Fill",
        color: pos.side === "LONG" ? "#3dd68c" : "#ff6b7a",
        side: pos.side === "LONG" ? "below" : "above",
        price: pos.side === "LONG" ? fillBar.low : fillBar.high,
        kind: "fill",
      });
    }
  }
  lastMarks.sort((a, b) => a.time - b.time);
  scheduleMarkPaint();
}

async function loadChart(symbol, fit) {
  selected = symbol;
  markSelected();
  if (chartBusy) {
    chartQueued = { symbol, fit: !!fit };
    $("chartSym").innerHTML = pairHtml(symbol);
    if (chartFitted !== symbol + ":" + timeframe) {
      $("chartSig").textContent = "Loading · " + timeframe;
      $("levels").textContent = "Loading " + symbol + " · " + timeframe;
    }
    return;
  }
  chartBusy = true;
  const viewSymbol = symbol;
  const viewTf = timeframe;
  $("chartSym").innerHTML = pairHtml(viewSymbol);
  ensureChart();
  sizeChart();
  const viewKey = viewSymbol + ":" + viewTf;
  const switched = chartFitted !== viewKey;
  if (switched) {
    candleSeries.setData([]);
    candleSeries.setMarkers([]);
    if (trendSeries) trendSeries.setData([]);
    clearPriceLines();
    drawZoneBands([]);
    clearAnalysisMarks();
    unlockChartView();
    $("chartSig").textContent = "Loading · " + viewTf;
    $("levels").textContent = "Loading " + viewSymbol + " · " + viewTf;
    $("chartPlan").textContent = "Loading " + viewSymbol + " · " + viewTf;
    if ($("chartVerdict")) $("chartVerdict").textContent = "Loading " + viewSymbol + " · " + viewTf;
  }
  try {
    const data = await api("/api/chart?symbol=" + encodeURIComponent(viewSymbol) + "&interval=" + encodeURIComponent(viewTf));
    if (selected !== viewSymbol || timeframe !== viewTf) return;
    if (data.stale && !switched && chartFitted === viewKey) return;
    const bars = (data.bars || []).map((b) => ({
      time: b.time, open: b.open, high: b.high, low: b.low, close: b.close,
    }));
    const fmt = priceFormat(bars);
    candleSeries.applyOptions({ priceFormat: fmt });
    candleSeries.setData(bars);
    if (!viewLocked) chart.priceScale("right").applyOptions({ autoScale: true });
    const sig = data.signal || {};
    const pos = data.position;
    const ov = data.overlays || {};
    const pending = viewTf === "2h" && String((data.pending || {}).pattern_tf || "") !== "2h" ? null : pendingForChart(viewSymbol, data.pending);
    const tag = pending ? String(pending.pattern_tf || "4h").toUpperCase() : (pos ? String(pos.pattern_tf || "4h").toUpperCase() : analysisFrame(viewTf).toUpperCase());
    $("chartSig").textContent = tag + " " + planStatus(sig, pending, pos) + (viewTf === analysisFrame(viewTf) ? "" : " · " + viewTf + " view");
    $("chartSig").className = pos ? sideClass(pos.side) : (pending ? "pending-sig" : "muted");
    drawChartAnalysis(ov, sig, pos, bars, data.price, pending, viewTf);
    renderChartVerdict(sig, ov, pending, pos, bars, viewTf, data.price);
    renderChartPlan(sig, ov, pending, pos, bars, viewTf, data.four_hour_order);
    paintPatternLine(bars, viewTf);
    sizeChart();
    if (viewLocked) restoreChartView();
    $("levels").textContent = conciseReason(sig, pending, pos);
    if ((fit || switched) && !viewLocked) {
      const scale = chart.timeScale();
      const narrow = window.innerWidth < 760;
      const shown = viewTf === analysisFrame(viewTf) ? (narrow ? 22 : 42) : (narrow ? 36 : 64);
      if (bars.length > shown) {
        scale.setVisibleLogicalRange({ from: bars.length - shown, to: bars.length + (narrow ? 13 : 8) });
      } else {
        scale.fitContent();
      }
      chartFitted = viewKey;
    }
    scheduleMarkPaint();
  } catch (err) {
    if (String($("levels").textContent || "").indexOf("Loading") === 0) {
      $("chartSig").textContent = "Chart read failed";
      $("levels").textContent = "Chart read failed. The next refresh will try again.";
      $("chartPlan").textContent = "Chart read failed. The next refresh will try again.";
      if ($("chartVerdict")) $("chartVerdict").textContent = "Chart read failed. The next refresh will try again.";
    }
  } finally {
    chartBusy = false;
    if (chartQueued) {
      const next = chartQueued;
      chartQueued = null;
      loadChart(next.symbol, next.fit);
    }
  }
}

function renderPending(state) {
  const body = $("pendingRows");
  const count = $("countPending");
  if (!body || !count) return;
  const rows = Array.isArray(state.pending_setups) ? state.pending_setups : [];
  const panel = $("pendingPanel");
  const empty = $("pendingEmpty");
  const cards = $("pendingCards");
  count.textContent = String(rows.length);
  body.innerHTML = "";
  if (cards) cards.innerHTML = "";
  if (panel) panel.classList.toggle("is-empty", !rows.length);
  if (empty) empty.hidden = !!rows.length;
  if (!rows.length) {
    const blank = document.createElement("tr");
    blank.innerHTML = '<td colspan="7">No pending entry zone.</td>';
    body.appendChild(blank);
    return;
  }
  rows.forEach((row) => {
    const pattern = [row.pattern_tf, row.pattern].filter(Boolean).join(" ");
    const confirm = pattern ? pattern + " · " + dhakaLabel(row.pattern_time) : dhakaLabel(row.pattern_time);
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${escapeHtml(row.symbol)}</td>
      <td class="${sideClass(row.side)}">${escapeHtml(row.side)}</td>
      <td>${escapeHtml(pendingZoneLabel(row))}</td>
      <td>${escapeHtml(confirm)}</td>
      <td>${escapeHtml(dhakaLabel(row.expires_at))}</td>
      <td>${escapeHtml(row.status || "WAITING")}</td>
      <td>${escapeHtml(row.reason || "")}</td>`;
    body.appendChild(tr);
    if (cards) {
      const card = document.createElement("article");
      card.className = "pending-card";
      card.innerHTML = `<div class="pending-card-top"><strong>${escapeHtml(row.symbol)}</strong><span class="${sideClass(row.side)}">${escapeHtml(row.side)}</span><span>${escapeHtml(row.status || "WAITING")}</span></div>
        <div>Zone ${escapeHtml(pendingZoneLabel(row))}</div>
        <div>${escapeHtml(confirm)}</div>
        <div>Expires ${escapeHtml(dhakaLabel(row.expires_at))}</div>
        <div>${escapeHtml(row.reason || "")}</div>`;
      cards.appendChild(card);
    }
  });
}

function render(state) {
  $("eq").textContent = money(state.equity);
  $("openN").textContent = String((state.open || []).length);
  renderPending(state);
  const openPnl = Number(state.unrealized || 0);
  $("openPnl").textContent = pnlMoney(openPnl);
  $("openPnl").className = pnlClass(openPnl);
  $("posPnl").textContent = (state.open || []).length ? "· live " + pnlMoney(openPnl) : "";
  $("posPnl").className = "muted " + pnlClass(openPnl);
  const st = state.stats || {};
  $("wr").textContent = (st.win_rate || 0) + "%";
  $("pf").textContent = String(st.profit_factor || 0);
  $("avgR").textContent = String(st.avg_r || 0);
  $("sizeRule").textContent = "$" + (state.margin_usdt || 3) + " · " + (state.leverage || 10) + "x · max " + (state.max_open || 8);
  $("plansN").textContent = `${state.issued_today || 0} / 2`;
  if ($("plansTwoN")) $("plansTwoN").textContent = `${state.issued_2h_today || 0} / ${(state.two_hour_limits || {}).max_issued_per_day || 2}`;
  if ($("twoTradeN")) $("twoTradeN").textContent = state.two_hour_trade ? "on" : "off";
  if ($("twoTradeOn") && document.activeElement !== $("twoTradeOn")) $("twoTradeOn").checked = !!state.two_hour_trade;
  if ($("twoLimitMode") && document.activeElement !== $("twoLimitMode")) $("twoLimitMode").value = state.daily_limit_mode || "separate";
  if ($("returnUnfilledSlot") && document.activeElement !== $("returnUnfilledSlot")) $("returnUnfilledSlot").checked = !!state.return_unfilled_slot;
  const lim = state.two_hour_limits || {};
  [["twoBreakMin", "break_min"], ["twoBreakMax", "break_max"], ["twoStopGap", "stop_gap"], ["twoRetestDelay", "retest_delay"], ["twoRetestWindow", "retest_window"], ["twoDayCap", "max_issued_per_day"], ["twoCancelR", "cancel_r"]].forEach(([id, key]) => {
    if ($(id) && document.activeElement !== $(id) && lim[key] != null) $(id).value = lim[key];
  });
  if ($("twoTradeNote")) $("twoTradeNote").textContent = state.two_hour_trade
    ? "2H trading is on. 4H still wins when both signal the same coin."
    : "2H is analysis only. Trading stays off until this setting is turned on.";
  const keys = state.keys || {};
  $("modeLine").textContent = (state.live_orders ? "Live orders on" : "Waiting for API keys") + (state.auto_trade ? " · auto on" : " · auto paused");
  $("modeLine").classList.toggle("paused", !(state.live_orders && state.auto_trade));
  $("keysStatus").textContent = keys.configured
    ? `Keys saved · ${keys.api_key_masked || "••••"} · wallet ${money(state.equity)}`
    : "No API keys saved. Live orders stay off until keys work.";
  if ((state.binance_pause || state.error) && (state.keys || {}).configured) $("keysErr").textContent = state.binance_pause || state.error;

  latestState = state;
  const signalBySym = {};
  (state.signals || []).forEach((s) => { signalBySym[s.symbol] = s; });
  const coins = coinRows(state);
  renderScan(state, coins);
  renderCoins(state, coins);

  const box = $("posBox");
  const openSyms = (state.open || []).map((p) => p.symbol).join(",");
  if (!(state.open || []).length) {
    box.dataset.symbols = "";
    box.className = "cards";
    box.innerHTML = '<div class="card">No open live positions. Waiting for a closed 4h inside-bar breakout and retest.</div>';
  } else {
    box.className = "pos-board";
    if (box.dataset.symbols !== openSyms) {
      box.innerHTML = `<div class="pos-head"><span>Pair</span><span>Entry</span><span>Mark</span><span>SL</span><span>TP</span><span>PnL</span><span></span></div>`;
      box.dataset.symbols = openSyms;
      state.open.forEach((p) => {
        const el = document.createElement("div");
        el.className = "pos-row";
        el.dataset.symbol = p.symbol;
        el.innerHTML = `<div class="pos-id">${pairHtml(p.symbol)}<span class="pos-tf">${String(p.pattern_tf || "4h").toUpperCase()}</span><span class="${sideClass(p.side)} pos-side">${p.side}</span><span class="pos-hold"></span></div>
          <div class="pos-cell"><span>Entry</span><b class="pos-entry"></b></div>
          <div class="pos-cell"><span>Mark</span><b class="pos-mark"></b></div>
          <div class="pos-cell"><span>SL</span><b class="pos-sl"></b></div>
          <div class="pos-cell"><span>TP</span><b class="pos-tp"></b></div>
          <div class="pos-pnl-wrap"><span>PnL</span><div class="pos-pnl"></div></div>
          <button data-close="${p.symbol}">Close</button>`;
        box.appendChild(el);
      });
      box.querySelectorAll("button[data-close]").forEach((btn) => {
        btn.onclick = async () => {
          await api("/api/close", { method: "POST", body: JSON.stringify({ symbol: btn.dataset.close }) });
          refresh();
        };
      });
    }
    state.open.forEach((p) => {
      const el = box.querySelector(`.pos-row[data-symbol="${p.symbol}"]`);
      if (!el) return;
      const side = el.querySelector(".pos-side");
      if (side) {
        side.className = sideClass(p.side) + " pos-side";
        side.textContent = p.side;
      }
      const hold = el.querySelector(".pos-hold");
      const sig = signalBySym[p.symbol] || {};
      if (hold) {
        const label = sig.hold || "HOLD";
        hold.textContent = label;
        hold.className = "pos-hold " + (label === "EXIT" ? "exit" : "hold");
        hold.title = sig.hold_reason || "";
      }
      const set = (sel, value) => {
        const node = el.querySelector(sel);
        if (node) node.textContent = value;
      };
      set(".pos-entry", px(p.entry));
      set(".pos-mark", px(p.mark));
      set(".pos-sl", px(p.stop));
      set(".pos-tp", px(p.take));
      const pnlEl = el.querySelector(".pos-pnl");
      if (pnlEl) {
        const u = Number(p.unrealized || 0);
        const lev = Number(p.leverage || state.leverage || 10) || 10;
        const basis = Math.abs(Number(p.entry || 0) * Number(p.qty || 0)) / lev;
        const margin = basis || Number(p.margin || state.margin_usdt || 3) || 3;
        const roe = (u / margin) * 100;
        const roeSign = roe > 0 ? "+" : "";
        pnlEl.className = "pos-pnl " + pnlClass(u);
        pnlEl.innerHTML = `${pnlMoney(u)}<small>${roeSign}${roe.toFixed(1)}%</small>`;
      }
    });
  }

  const hist = $("histRows");
  hist.innerHTML = "";
  const seenClosed = new Set();
  (state.closed || []).slice().reverse().forEach((t) => {
    if (t.id) {
      if (seenClosed.has(t.id)) return;
      seenClosed.add(t.id);
    }
    const tr = document.createElement("tr");
    const pnl = Number(t.pnl || 0);
    tr.innerHTML = `<td>${pairHtml(t.symbol)}</td><td>${String(t.pattern_tf || "4h").toUpperCase()}</td><td class="${sideClass(t.side)}">${t.side}</td>
      <td>${t.why || ""}</td><td class="${pnl >= 0 ? "long" : "short"}">${pnl.toFixed(2)}</td>
      <td>${t.r_multiple}</td>`;
    hist.appendChild(tr);
  });
}

function coinRows(state) {
  const held = {};
  (state.open || []).forEach((p) => { held[p.symbol] = p; });
  const two = (state.two_hour || {}).rows || {};
  return (state.signals || []).map((signal, order) => {
    const stage = fourStage(signal, held[signal.symbol]);
    return { signal, order, stage, held: held[signal.symbol], two: two[signal.symbol], rank: coinRank(stage, two[signal.symbol]) };
  }).sort((a, b) => a.rank - b.rank || a.order - b.order);
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function renderScan(state, coins) {
  const age = state.scan_age_sec;
  const now = state.last_scan_at ? Number(state.last_scan_at) + Number(age || 0) : Date.now() / 1000;
  const tally = {};
  coins.forEach((coin) => { tally[coin.stage] = (tally[coin.stage] || 0) + 1; });
  const signals = Number(state.longs || 0) + Number(state.shorts || 0);
  let head = signals ? `${plural(signals, "4H signal")} · ${state.longs || 0} long, ${state.shorts || 0} short` : "No 4H signal right now";
  if (!coins.length) head = age == null ? "Waiting for the first scan" : "No coin passed the 10M volume list";
  const late = age != null && age > 30;
  $("scanHead").textContent = late ? "Scan is late" : head;
  $("scanHead").className = late ? "short" : signals ? "long" : "";
  $("scanMeta").textContent = age == null ? "Scanner starting" : `${plural(coins.length, "coin")} checked · last scan ${age}s ago`;
  const order = ["signal", "open", "unissued", "ready", "failed", "none", "short", "stale"];
  const chips = order.filter((key) => tally[key]).map((key) =>
    `<button type="button" class="why-chip ${key}${signalFilter === "stage:" + key ? " active" : ""}" data-filter="stage:${key}" aria-pressed="${signalFilter === "stage:" + key}"><b>${tally[key]}</b> ${STAGES[key].chip}</button>`).join("");
  const pause = state.binance_pause || state.error;
  const why = chips + (pause ? `<span class="scan-error">${escapeHtml(pause)}</span>` : "");
  if (renderScan.last !== why) {
    $("scanWhy").innerHTML = why;
    renderScan.last = why;
  }
  const twoHour = state.two_hour || {};
  const count = (key) => coins.filter((coin) => twoStage(coin.two) === key).length;
  $("twoMeta").textContent = twoHour.error
    ? twoHour.error
    : (state.two_hour_trade ? "2H trading on: " : "2H analysis, no orders: ") + `${twoHour.covered || 0}/${twoHour.total || 0} coins read · ${plural(twoHour.active || 0, "setup")} · ${count("failed")} breakout rejected · ${count("none")} no inside bar`;
  $("nextFour").textContent = untilText((Math.floor(now / 14400) + 1) * 14400, now);
  $("nextTwo").textContent = untilText((Math.floor(now / 7200) + 1) * 7200, now);
}

function coinMatches(coin) {
  if (coinQuery && coin.signal.symbol.indexOf(coinQuery) < 0) return false;
  if (signalFilter === "signal") return coin.stage === "signal";
  if (signalFilter === "two") return Boolean(coin.two && coin.two.active);
  if (signalFilter === "open") return Boolean(coin.held);
  if (signalFilter.indexOf("stage:") === 0) return coin.stage === signalFilter.slice(6);
  return true;
}

function emptyCoins() {
  if (coinQuery) return `No scanned coin matches "${coinQuery}".`;
  return { signal: "No 4H signal right now.", two: "No active 2H setup right now.", open: "No open trade." }[signalFilter] || "No coin here right now.";
}

function renderCoins(state, coins) {
  $("countAll").textContent = String(coins.length);
  $("countNew").textContent = String(coins.filter((coin) => coin.stage === "signal").length);
  $("countTwo").textContent = String((state.two_hour || {}).active || 0);
  $("countLive").textContent = String((state.open || []).length);
  document.querySelectorAll("#sigTabs .sig-tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.filter === signalFilter));
  const list = $("rows");
  const visible = coins.filter(coinMatches);
  const symbols = visible.map((coin) => coin.signal.symbol).join(",");
  if (list.dataset.symbols !== symbols || !visible.length) {
    list.dataset.symbols = symbols;
    list.innerHTML = visible.length ? visible.map((coin) => `<button type="button" class="coin" data-symbol="${escapeHtml(coin.signal.symbol)}">
      ${pairHtml(coin.signal.symbol)}<span class="coin-price"></span><span class="coin-pct"></span>
      <span class="coin-tags"><span class="coin-four"></span><span class="coin-two"></span></span></button>`).join("") : `<p class="coin-empty">${escapeHtml(emptyCoins())}</p>`;
  }
  visible.forEach((coin, i) => {
    const el = list.children[i];
    const { signal, held, two, stage } = coin;
    const missingChange = signal.change_pct == null || signal.change_pct === "";
    const pct = missingChange ? 0 : Number(signal.change_pct);
    el.querySelector(".coin-price").textContent = px(signal.price);
    const pctEl = el.querySelector(".coin-pct");
    pctEl.className = "coin-pct " + (missingChange ? "" : changeClass(pct));
    pctEl.textContent = missingChange ? "—" : (pct > 0 ? "+" : "") + pct.toFixed(2) + "%";
    const four = el.querySelector(".coin-four");
    const side = held ? held.side : signal.side;
    four.className = "coin-four " + (stage === "open" || stage === "signal" ? sideClass(side) : stage);
    const tf = String((held && held.pattern_tf) || signal.pattern_tf || "4h").toUpperCase();
    four.textContent = tf + " " + (held ? `Open ${held.side} ${pnlMoney(held.unrealized)}` : stage === "signal" ? `${side} signal` : STAGES[stage].tag);
    const twoEl = el.querySelector(".coin-two");
    twoEl.className = "coin-two " + twoHourClass(two);
    twoEl.textContent = "2H " + twoTag(two);
    el.title = [signal.reason, two && "2H: " + two.reason].filter(Boolean).join("\n");
  });
  markSelected();
}

function markSelected() {
  document.querySelectorAll("#rows .coin").forEach((el) => {
    const on = el.dataset.symbol === selected;
    el.classList.toggle("active", on);
    if (on) el.setAttribute("aria-current", "true");
    else el.removeAttribute("aria-current");
  });
}

function pickChartSymbol(state) {
  if (picked) return selected;
  const coins = coinRows(state);
  if (!coins.length) return selected;
  // The coin furthest through the rule opens first. After that the choice stays put.
  picked = true;
  return coins[0].signal.symbol;
}

function setFilter(value) {
  signalFilter = value;
  if (latestState) render(latestState);
}

function openCoins(open) {
  $("coinPanel").classList.toggle("open", open);
  document.body.classList.toggle("coins-open", open);
  $("coinsBtn").setAttribute("aria-expanded", String(open));
  (open ? $("coinsClose") : $("coinsBtn")).focus({ preventScroll: true });
}

function setTimeframe(value) {
  timeframe = value;
  document.querySelectorAll("#tfBox button").forEach((b) => b.classList.toggle("active", b.dataset.tf === value));
  chartFitted = "";
  loadChart(selected, true);
}

async function refresh() {
  const chartFirst = !$("tab-market").classList.contains("hidden")
    ? loadChart(selected, true).catch(() => {})
    : Promise.resolve();
  const state = await api("/api/state");
  render(state);
  if (!$("tab-market").classList.contains("hidden")) {
    const want = pickChartSymbol(state);
    if (want !== selected) await loadChart(want, true);
    else await chartFirst;
  }
}

async function refreshState() {
  const state = await api("/api/state");
  render(state);
}

if ($("saveTwoBtn")) $("saveTwoBtn").onclick = async () => {
  $("twoSetErr").textContent = "";
  try {
    await api("/api/two-hour-settings", { method: "POST", body: JSON.stringify({
      two_hour_trade: $("twoTradeOn").checked,
      daily_limit_mode: $("twoLimitMode").value,
      return_unfilled_slot: $("returnUnfilledSlot") ? $("returnUnfilledSlot").checked : false,
      two_hour_limits: {
        break_min: Number($("twoBreakMin").value),
        break_max: Number($("twoBreakMax").value),
        stop_gap: Number($("twoStopGap").value),
        retest_delay: Number($("twoRetestDelay").value),
        retest_window: Number($("twoRetestWindow").value),
        max_issued_per_day: Number($("twoDayCap").value),
        cancel_r: Number($("twoCancelR").value),
      },
    }) });
    refresh();
  } catch (err) {
    $("twoSetErr").textContent = err.message || "Could not save 2H settings";
  }
};

$("loginBtn").onclick = async () => {
  $("loginErr").textContent = "";
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: $("user").value || "admin", password: $("pass").value }),
  });
  const data = await res.json();
  if (!data.ok) {
    $("loginErr").textContent = data.error || "Login failed";
    return;
  }
  token = data.token;
  localStorage.setItem("tb_token", token);
  showApp();
  await refresh();
};

$("logoutBtn").onclick = async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  token = "";
  localStorage.removeItem("tb_token");
  showLogin();
};

$("scanBtn").onclick = async () => {
  $("scanBtn").disabled = true;
  try {
    const state = await api("/api/scan", { method: "POST" });
    render(state);
    await loadChart(selected, true);
  } finally {
    $("scanBtn").disabled = false;
  }
};

$("rows").onclick = (ev) => {
  const row = ev.target.closest(".coin");
  if (!row) return;
  picked = true;
  if ($("coinPanel").classList.contains("open")) openCoins(false);
  loadChart(row.dataset.symbol, true);
};

$("sigTabs").onclick = (ev) => {
  const btn = ev.target.closest("button[data-filter]");
  if (btn) setFilter(btn.dataset.filter);
};

$("scanWhy").onclick = (ev) => {
  const btn = ev.target.closest("button[data-filter]");
  if (!btn) return;
  const off = signalFilter === btn.dataset.filter;
  setFilter(off ? "all" : btn.dataset.filter);
  if (!off && getComputedStyle($("coinsClose")).display !== "none") openCoins(true);
};

$("coinSearch").oninput = (ev) => {
  coinQuery = ev.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (latestState) render(latestState);
};

$("coinSearch").onkeydown = (ev) => {
  const first = document.querySelector("#rows .coin");
  if (ev.key !== "Enter" || !first) return;
  // Picking a coin moves focus to a button, and this same key press would then press it.
  ev.preventDefault();
  first.click();
};

$("coinsBtn").onclick = () => openCoins(true);
$("coinsClose").onclick = () => openCoins(false);
window.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("coinPanel").classList.contains("open")) openCoins(false);
});

$("tfBox").onclick = (ev) => {
  const btn = ev.target.closest("button[data-tf]");
  if (btn) setTimeframe(btn.dataset.tf);
};

$("chartPlan").onclick = (ev) => {
  const btn = ev.target.closest(".other-frame");
  if (btn) setTimeframe(btn.dataset.tf);
};

function paintLinesButton() {
  $("linesBtn").classList.toggle("active", linesOn);
  $("linesBtn").setAttribute("aria-pressed", String(linesOn));
}

$("linesBtn").onclick = () => {
  linesOn = !linesOn;
  localStorage.setItem("tb_lines", linesOn ? "on" : "off");
  paintLinesButton();
  loadChart(selected, false);
};
paintLinesButton();

window.addEventListener("resize", sizeChart);

document.querySelectorAll(".tab").forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    ["market", "positions", "history", "settings"].forEach((name) => {
      $("tab-" + name).classList.toggle("hidden", name !== btn.dataset.tab);
    });
  };
});

$("saveKeysBtn").onclick = async () => {
  $("keysErr").textContent = "";
  $("saveKeysBtn").disabled = true;
  try {
    const res = await fetch("/api/keys", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ api_key: $("apiKey").value, api_secret: $("apiSecret").value }),
    });
    const data = await res.json();
    if (!data.ok) {
      $("keysErr").textContent = data.error || "Could not save keys";
      return;
    }
    $("apiKey").value = "";
    $("apiSecret").value = "";
    await refresh();
  } finally {
    $("saveKeysBtn").disabled = false;
  }
};

$("clearKeysBtn").onclick = async () => {
  await api("/api/keys/clear", { method: "POST" });
  $("keysErr").textContent = "";
  await refresh();
};

if (token) {
  showApp();
  refresh().catch(showLogin);
} else {
  showLogin();
}

setInterval(() => {
  if (token && !$("app").classList.contains("hidden") && !$("tab-market").classList.contains("hidden")) {
    loadChart(latestState ? pickChartSymbol(latestState) : selected, false).catch(() => {});
  }
}, 3000);

setInterval(() => {
  if (token && !$("app").classList.contains("hidden")) refreshState().catch(() => {});
}, 1000);
