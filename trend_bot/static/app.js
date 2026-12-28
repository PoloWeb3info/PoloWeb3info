const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("tb_token") || "";
let selected = "BTCUSDT";
let picked = false;
let coinQuery = "";
let chart, candleSeries, volumeSeries;
let chartMarks = [];
let chartBars = [];
let viewLocked = false;
let savedLogical = null;
let savedPrice = null;
let applyingView = false;
let chartKey = "";
let chartData = null;
let chartRequest = null;
let moved = false;
const chartStore = new Map();
const STORE_LIMIT = 24;
let timeframe = "4h";
const TABS = ["all", "open", "last", "old"];
const LAST_SEC = 15 * 60;
const DAY_SEC = 24 * 3600;
let coinFilter = TABS.includes(localStorage.getItem("tb_list_tab")) ? localStorage.getItem("tb_list_tab") : "all";
let latestState = null;
const coinMap = new Map();
let liveEpoch = "";
let liveRev = 0;
let pollBusy = false;
let fastServer = true;
let trueUpAt = 0;
const TRUE_UP_SEC = 10;
let tradeReady = false;
let tradeDirty = false;
let tradeHold = 0;
let pollTimer = 0;
const POLL_MS = 2000;
const SPANS = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "2h": 7200, "4h": 14400 };
let clockOffset = 0;
let focusTarget = null;
let pickedRow = "";

function headers() {
  return { "Content-Type": "application/json", "X-Session-Token": token };
}

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { ...headers(), ...(opts.headers || {}) }, credentials: "same-origin" });
  if (res.status === 401) {
    showLogin();
    throw new Error("login required");
  }
  const data = await res.json();
  if (!res.ok) throw Object.assign(new Error(data.error || "request failed"), { status: res.status });
  return data;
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
  return "$" + Number(n || 0).toFixed(2);
}

function pnlMoney(n) {
  const v = Number(n || 0);
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return sign + "$" + Math.abs(v).toFixed(3);
}

function pnlClass(n) {
  const v = Number(n || 0);
  if (v > 0) return "long";
  if (v < 0) return "short";
  return "";
}

function px(n) {
  const v = Number(n || 0);
  if (!v) return "—";
  if (v >= 100) return v.toFixed(2);
  if (v >= 1) return v.toFixed(4);
  return v.toFixed(6);
}

function sideWord(side) {
  if (side === "LONG") return "BUY";
  if (side === "SHORT") return "SELL";
  return "";
}

function sideText(text) {
  return String(text || "").replace(/\bLONG\b/g, "BUY").replace(/\bSHORT\b/g, "SELL");
}

function sideClass(side) {
  if (side === "LONG") return "long";
  if (side === "SHORT") return "short";
  return "wait";
}

function escapeHtml(value) {
  return String(value || "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function dhakaTime(stamp) {
  const value = Number(stamp || 0);
  if (!value) return "";
  return new Date(value * 1000).toLocaleTimeString("en-GB", { timeZone: "Asia/Dhaka", hour: "2-digit", minute: "2-digit" });
}

function pctText(value) {
  const moveValue = Number(value || 0) * 100;
  return (moveValue > 0 ? "+" : "") + moveValue.toFixed(2) + "%";
}

function windowText(label, reading) {
  if (!reading || !reading.ready) return (reading && reading.reason === "waiting" ? "waiting for data" : "ইতিহাস লোড হচ্ছে");
  if (reading.note) return reading.note;
  if (!reading.signal) return "সিগন্যাল নেই";
  const multiple = Number(reading.volume_multiple).toFixed(2) + "x";
  const when = reading.start_time ? dhakaTime(reading.start_time) : "";
  return "24h change " + pctText(reading.day_change) + " · " + sideWord(reading.signal) + " · " + label + " " + multiple + " · " + px(reading.start_price) + " · " + when + " · " + pctText(reading.change);
}

function ruleText(coin) {
  return windowText("15m", coin || {});
}

function changeClass(pct) {
  if (pct > 0) return "long";
  if (pct < 0) return "short";
  return "";
}

function pairInner(symbol) {
  const sym = String(symbol || "");
  return `<img alt="" loading="lazy" decoding="async" src="/api/logo/${encodeURIComponent(sym)}" /><span>${sym}</span>`;
}

function pairHtml(symbol) {
  return `<span class="pair">${pairInner(symbol)}</span>`;
}

function tickPrecision(tick, bars) {
  const text = String(tick || "").trim();
  if (text) {
    if (!text.includes(".")) return 0;
    return text.split(".")[1].replace(/0+$/, "").length;
  }
  const pxNow = Number((bars[bars.length - 1] || {}).close || 0);
  if (pxNow > 0 && pxNow < 0.01) return 6;
  if (pxNow > 0 && pxNow < 1) return 5;
  if (pxNow > 0 && pxNow < 100) return 4;
  return 2;
}

function priceFormat(bars, tick) {
  const precision = tickPrecision(tick, bars);
  const minMove = precision > 0 ? Number((10 ** -precision).toFixed(precision)) : 1;
  return { type: "price", precision, minMove };
}

function formatTick(price, tick, bars) {
  return Number(price || 0).toFixed(tickPrecision(tick, bars || []));
}

function sizeChart() {
  if (!chart) return;
  const box = $("chart");
  chart.applyOptions({ width: box.clientWidth || 320, height: box.clientHeight || 420 });
  restoreChartView();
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
  volumeSeries = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "volume",
    lastValueVisible: false,
    priceLineVisible: false,
  });
  chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });
  chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.12, bottom: 0.26 }, minimumWidth: 64 });
  chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
    if (viewLocked && !applyingView) rememberChartView();
    drawSignalLevels();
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

function dhakaStamp(ts) {
  if (!ts) return "—";
  return new Date(Number(ts) * 1000).toLocaleString("en-GB", {
    timeZone: "Asia/Dhaka", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function renderSignalList() {
  const box = $("signalList");
  if (!box || !chartData) return;
  const rows = chartSignals();
  const html = rows.map((row, index) => {
    const flip = row.flip ? " · উল্টো" : "";
    return `<button type="button" data-signal="${index}"><span class="${sideClass(row.side)}">${sideWord(row.side)}</span>${flip} · ${dhakaStamp(signalAt(row))} · দাম ${signalPrice(row, chartData.price_tick)} · 24h ${pctText(row.day_change)} · 15m ${Number(row.volume_multiple || 0).toFixed(2)}x</button>`;
  }).join("");
  setHtml(box, html || (chartData.history_ready ? "গত ২৪ ঘণ্টায় এই কয়েনে কোনো সিগন্যাল নেই" : "২৪ ঘণ্টার ইতিহাস লোড হচ্ছে"));
}

$("signalList").onclick = (ev) => {
  const button = ev.target.closest("button[data-signal]");
  const row = button && chartSignals()[Number(button.dataset.signal)];
  if (!row) return;
  focusTarget = { symbol: selected, start: Number(row.start_time), side: row.side };
  unlockChartView();
  focusSignal();
};

/* Center the candle that holds the signal. The view stays unlocked, so the price scale follows the arrow. */
function focusSignal() {
  if (!chart || !focusTarget || focusTarget.symbol !== selected) return false;
  const span = SPANS[timeframe];
  const index = chartBars.findIndex((bar) => bar.time <= focusTarget.start && focusTarget.start < bar.time + span);
  if (index < 0) return false;
  const half = window.innerWidth <= 960 ? 18 : 35;
  chart.timeScale().setVisibleLogicalRange({ from: index - half, to: index + half });
  drawSignalLevels();
  return true;
}

function lockChartView(box) {
  if (!box || box.dataset.viewLock === "on") return;
  box.dataset.viewLock = "on";
  const mark = () => {
    viewLocked = true;
    moved = true;
    if (candleSeries) candleSeries.priceScale().applyOptions({ autoScale: false });
    rememberChartView();
  };
  box.addEventListener("wheel", mark, { passive: true });
  box.addEventListener("pointerdown", mark);
  box.addEventListener("touchstart", mark, { passive: true });
  box.addEventListener("pointerup", () => { if (viewLocked) rememberChartView(); });
  box.addEventListener("touchend", () => { if (viewLocked) rememberChartView(); });
}

function drawSignalLevels() {
  const layer = $("signalLevels");
  if (!layer) return;
  layer.innerHTML = "";
  if (!chart || !candleSeries) return;
  chartMarks.forEach((mark) => {
    const x = chart.timeScale().timeToCoordinate(mark.time);
    const y = candleSeries.priceToCoordinate(Number(mark.price));
    if (x == null || y == null || mark.price == null) return;
    const side = mark.shape === "arrowUp" ? "long" : "short";
    const tick = document.createElement("div");
    tick.className = "signal-level " + side;
    tick.style.left = Math.round(x - 11) + "px";
    tick.style.top = Math.round(y) + "px";
    layer.appendChild(tick);
    if (mark.text) {
      const label = document.createElement("div");
      label.className = "signal-price " + side;
      label.textContent = mark.text;
      layer.appendChild(label);
      const width = label.offsetWidth || 52;
      const plot = layer.clientWidth || 320;
      let left = Math.round(x + 8);
      if (left + width > plot - 68) left = Math.round(x - width - 8);
      if (left < 2) left = 2;
      label.style.left = left + "px";
      label.style.top = Math.round(side === "long" ? y + 8 : y - 18) + "px";
    }
  });
}

/* Oldest first. The tabs and the arrows read the same list. */
function chartSignals() {
  const now = serverNow();
  if (!latestState) return (chartData.signals || []).filter((row) => signalTab(row, now));
  return (latestState.signals || []).filter((row) => row.symbol === selected && signalTab(row, now)).reverse();
}

function toCandle(row) {
  return { time: row[0], open: row[1], high: row[2], low: row[3], close: row[4] };
}

function toVolume(row) {
  return { time: row[0], value: row[5], color: row[4] >= row[1] ? "rgba(61,214,140,0.45)" : "rgba(255,107,122,0.45)" };
}

/* One arrow on the candle that holds the signal. */
function drawMarks() {
  if (!candleSeries || !chartData) return;
  const span = SPANS[timeframe];
  const times = new Set(chartBars.map((bar) => bar.time));
  const marks = [];
  chartSignals().forEach((row) => {
    const time = row.start_time - (row.start_time % span);
    if (!times.has(time)) return;
    const up = row.side === "LONG";
    marks.push({
      time, price: row.price, text: formatTick(row.price, chartData.price_tick, chartBars),
      position: up ? "belowBar" : "aboveBar", color: up ? "#3dd68c" : "#ff6b7a", shape: up ? "arrowUp" : "arrowDown",
    });
  });
  const key = chartKey + JSON.stringify(marks);
  if (key !== drawMarks.key) {
    drawMarks.key = key;
    chartMarks = marks;
    candleSeries.setMarkers(marks.map((mark) => ({ ...mark, price: undefined, text: "", size: 2 })));
  }
  drawSignalLevels();
}

function drawChartHead() {
  if (!chartData) return;
  $("chartSig").textContent = sideWord(chartData.signal) || (chartData.history_ready ? "no signal" : "waiting for data");
  $("chartSig").className = sideClass(chartData.signal);
  $("signalNote").textContent = sideText(chartData.analysis) || "সিগন্যাল নেই";
  renderSignalList();
}

/* A full draw happens only for another coin, another timeframe, or older candles. Updates touch the last candle. */
function drawChart() {
  chartBars = chartData.bars.map(toCandle);
  candleSeries.applyOptions({ priceFormat: priceFormat(chartBars, chartData.price_tick) });
  candleSeries.setData(chartBars);
  volumeSeries.setData(chartData.bars.map(toVolume));
  drawMarks.key = "";
}

function fitChart() {
  if (!focusSignal()) chart.timeScale().fitContent();
  drawSignalLevels();
}

function keepChart(data) {
  const key = data.symbol + ":" + data.interval;
  chartStore.delete(key);
  chartStore.set(key, data);
  if (chartStore.size > STORE_LIMIT) chartStore.delete(chartStore.keys().next().value);
}

function showChart(data) {
  chartData = data;
  chartKey = data.symbol + ":" + data.interval;
  moved = false;
  keepChart(data);
  unlockChartView();
  drawChart();
  drawMarks();
  drawChartHead();
  fitChart();
  if (data.more) loadOlder(data);
}

async function loadOlder(data) {
  data.more = false;
  const older = await api(`/api/bars?symbol=${encodeURIComponent(data.symbol)}&interval=${data.interval}&before=${data.bars[0][0]}`).catch(() => null);
  const rows = older ? older.bars.filter((row) => row[0] < data.bars[0][0]) : [];
  if (!rows.length) return;
  data.bars = rows.concat(data.bars);
  if (chartData !== data) return;
  const range = chart.timeScale().getVisibleLogicalRange();
  applyingView = true;
  drawChart();
  if (range && (moved || focusTarget)) {
    chart.timeScale().setVisibleLogicalRange({ from: range.from + rows.length, to: range.to + rows.length });
  } else {
    chart.timeScale().fitContent();
  }
  applyingView = false;
  if (viewLocked) rememberChartView();
  drawMarks();
}

function updateChart(tail) {
  if (!chartData || tail.symbol !== selected || tail.interval !== timeframe || chartKey !== tail.symbol + ":" + tail.interval) return;
  if (tail.reload) {
    chartStore.delete(chartKey);
    loadChart(selected);
    return;
  }
  const { bars, ...info } = tail;
  Object.assign(chartData, info);
  bars.forEach((row) => {
    const last = chartData.bars[chartData.bars.length - 1];
    if (last && row[0] < last[0]) return;
    if (last && row[0] === last[0]) {
      if (row.every((value, index) => value === last[index])) return;
      chartData.bars[chartData.bars.length - 1] = row;
      chartBars[chartBars.length - 1] = toCandle(row);
    } else {
      chartData.bars.push(row);
      chartBars.push(toCandle(row));
    }
    candleSeries.update(toCandle(row));
    volumeSeries.update(toVolume(row));
  });
  drawMarks();
  drawChartHead();
}

/* A server that was not restarted yet has only /api/state and /api/chart. These give the same shapes. */
function fromState(state) {
  const { coins, ...rest } = state;
  return {
    ...rest, full: true, epoch: "", rev: 0, now: state.now || Date.now() / 1000,
    coins: (coins || []).map((coin) => {
      const spike = coin.spike || {};
      return {
        symbol: coin.symbol, price: coin.price, change_pct: coin.change_pct, volume: Number(coin.quote_volume || 0) / 1e6,
        ready: spike.ready, reason: spike.reason, note: spike.note,
      };
    }),
  };
}

function fromChart(data) {
  return { ...data, bars: (data.bars || []).map((b) => [b.time, b.open, b.high, b.low, b.close, Number(b.quote_volume || b.volume || 0)]) };
}

async function fetchChart(symbol, opts) {
  const query = `?symbol=${encodeURIComponent(symbol)}&interval=${timeframe}`;
  return fastServer ? api("/api/bars" + query, opts) : fromChart(await api("/api/chart" + query, opts));
}

/* Without /api/live the last candle follows the list price, and the real candles are read every 10 seconds. */
async function pollChart() {
  const data = chartData;
  if (!data) return;
  const span = SPANS[data.interval];
  const now = serverNow();
  const last = data.bars[data.bars.length - 1];
  if (now - trueUpAt >= TRUE_UP_SEC || now >= last[0] + span) {
    trueUpAt = now;
    const fresh = fromChart(await api(`/api/chart?symbol=${encodeURIComponent(data.symbol)}&interval=${data.interval}`));
    if (!fresh.stale && fresh.bars.length) updateChart({ ...fresh, bars: fresh.bars.filter((row) => row[0] >= last[0]) });
  }
  if (chartData !== data) return;
  const [time, open, high, low, , volume] = data.bars[data.bars.length - 1];
  const price = Number((coinMap.get(data.symbol) || {}).price || 0);
  if (price && serverNow() < time + span) {
    updateChart({ symbol: data.symbol, interval: data.interval, bars: [[time, open, Math.max(high, price), Math.min(low, price), price, volume]] });
  }
}

async function loadChart(symbol) {
  selected = symbol;
  localStorage.setItem("tb_symbol", symbol);
  markSelected();
  ensureChart();
  if (!chart) return;
  setHtml($("chartSym"), pairInner(symbol));
  const key = symbol + ":" + timeframe;
  if (chartRequest) chartRequest.abort();
  chartRequest = null;
  const known = chartStore.get(key);
  if (known) {
    showChart(known);
    poll();
    return;
  }
  chartKey = "";
  chartData = null;
  chartBars = [];
  chartMarks = [];
  candleSeries.setData([]);
  volumeSeries.setData([]);
  candleSeries.setMarkers([]);
  drawSignalLevels();
  $("chartSig").textContent = "Loading · " + timeframe;
  $("chartSig").className = "muted";
  $("signalNote").textContent = "লোড হচ্ছে";
  setHtml($("signalList"), "লোড হচ্ছে");
  const request = new AbortController();
  chartRequest = request;
  try {
    const data = await fetchChart(symbol, { signal: request.signal });
    if (chartRequest !== request) return;
    if (!data.bars.length) throw new Error("no candles");
    showChart(data);
  } catch (err) {
    if (chartRequest === request) $("chartSig").textContent = "Chart read failed";
  } finally {
    if (chartRequest === request) chartRequest = null;
  }
}

/* The first answer holds everything. Later answers hold only what changed. */
function mergeLive(live) {
  const next = { ...(live.full ? {} : latestState), ...live, ...(live.meta || {}) };
  if (live.full) coinMap.clear();
  (live.coins || []).forEach((coin) => coinMap.set(coin.symbol, coin));
  (live.gone || []).forEach((symbol) => coinMap.delete(symbol));
  next.coins = [...coinMap.values()].sort((a, b) => b.volume - a.volume);
  liveEpoch = live.epoch;
  liveRev = live.rev;
  clockOffset = Number(live.now) - Date.now() / 1000;
  latestState = next;
  render(next, live);
}

function render(state, changed) {
  $("eq").textContent = money(state.equity);
  $("openN").textContent = String((state.open || []).length);
  const openPnl = Number(state.unrealized || 0);
  $("openPnl").textContent = pnlMoney(openPnl);
  $("openPnl").className = pnlClass(openPnl);
  $("posPnl").textContent = (state.open || []).length ? "· live " + pnlMoney(openPnl) : "";
  $("posPnl").className = "muted " + pnlClass(openPnl);
  $("sizeRule").textContent = "$" + (state.margin_usdt || 3) + " · " + (state.leverage || 10) + "x · max " + (state.max_open || 8);
  const keys = state.keys || {};
  $("modeLine").textContent = state.live_orders
    ? (state.signal_display_only ? "Signals on · orders from this signal off" : (state.signal_enabled ? "Live orders on · volume spike on" : "Live orders on · volume spike off"))
    : "Waiting for API keys";
  $("modeLine").classList.toggle("paused", !state.live_orders);
  fillTradeForm(state);
  $("keysStatus").textContent = keys.configured
    ? `Keys saved · ${keys.api_key_masked || "••••"} · wallet ${money(state.equity)}`
    : "No API keys saved. Live orders stay off until keys work.";
  if ((state.binance_pause || state.error) && keys.configured) $("keysErr").textContent = state.binance_pause || state.error;
  renderScan(state);
  renderCoins();
  renderPositions(state);
  if (changed.stats || changed.closed) renderHistory(state);
}

/* An edit that is not saved yet must survive the live updates. */
function fillTradeForm(state) {
  if (tradeDirty || Date.now() < tradeHold || state.trade_switch === undefined) return;
  $("setLive").checked = !!state.trade_switch;
  $("setBuy").checked = !!state.buy_trades;
  $("setSell").checked = !!state.sell_trades;
  $("setStop").value = state.stop_usd;
  $("setTake").value = state.take_usd;
  tradeReady = true;
  $("saveTradeBtn").disabled = false;
}

function renderPositions(state) {
  const box = $("posBox");
  const openSyms = (state.open || []).map((p) => p.symbol).join(",");
  if (!(state.open || []).length) {
    box.dataset.symbols = "";
    box.className = "cards";
    box.innerHTML = '<div class="card">No open positions.</div>';
  } else {
    box.className = "pos-board";
    if (box.dataset.symbols !== openSyms) {
      box.innerHTML = `<div class="pos-head"><span>Pair</span><span>Entry</span><span>Mark</span><span>SL</span><span>TP</span><span>PnL</span><span></span></div>`;
      box.dataset.symbols = openSyms;
      state.open.forEach((p) => {
        const el = document.createElement("div");
        el.className = "pos-row";
        el.dataset.symbol = p.symbol;
        el.innerHTML = `<div class="pos-id">${pairHtml(p.symbol)}<span class="${sideClass(p.side)} pos-side">${sideWord(p.side) || p.side}</span></div>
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
          poll();
        };
      });
    }
    state.open.forEach((p) => {
      const el = box.querySelector(`.pos-row[data-symbol="${p.symbol}"]`);
      if (!el) return;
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
}

function renderHistory(state) {
  const st = state.stats || {};
  $("wr").textContent = (st.win_rate || 0) + "%";
  $("pf").textContent = String(st.profit_factor || 0);
  $("avgR").textContent = String(st.avg_r || 0);
  const key = JSON.stringify((state.closed || []).map((t) => [t.id, t.symbol, t.closed_at, t.pnl]));
  const hist = $("histRows");
  if (hist.dataset.key === key) return;
  hist.dataset.key = key;
  hist.innerHTML = "";
  const seenClosed = new Set();
  (state.closed || []).slice().reverse().forEach((t) => {
    if (t.id) {
      if (seenClosed.has(t.id)) return;
      seenClosed.add(t.id);
    }
    const tr = document.createElement("tr");
    const pnl = Number(t.pnl || 0);
    tr.innerHTML = `<td>${pairHtml(t.symbol)}</td><td class="${sideClass(t.side)}">${sideWord(t.side) || t.side}</td>
      <td>${t.why || ""}</td><td class="${pnl >= 0 ? "long" : "short"}">${pnl.toFixed(2)}</td>
      <td>${t.r_multiple == null || t.r_multiple === "" ? "—" : t.r_multiple}</td>`;
    hist.appendChild(tr);
  });
}

function renderScan(state) {
  const coins = state.coins || [];
  const age = state.last_scan_at ? Math.max(0, Math.round(serverNow() - state.last_scan_at)) : null;
  $("scanHead").textContent = coins.length ? `${coins.length} coins` : (age == null ? "Waiting for the coin list" : "No coin passed the 10M volume list");
  $("scanHead").className = "";
  $("scanMeta").textContent = age == null ? "List starting" : `last refresh ${age}s ago · 10M+ volume`;
  const pause = state.binance_pause || state.error;
  $("scanWhy").innerHTML = pause ? `<span class="scan-error">${escapeHtml(pause)}</span>` : "";
}

function serverNow() {
  return Date.now() / 1000 + clockOffset;
}

function signalAt(row) {
  return Number(row.at || row.trigger_time || row.start_time || 0);
}

/* last below 15 minutes, old from 15 minutes up to 24 hours, then gone. Same rule as signal_board.py. */
function signalTab(row, now) {
  const age = now - signalAt(row);
  if (age < LAST_SEC) return "last";
  return age < DAY_SEC ? "old" : "";
}

function agoText(seconds) {
  const minutes = Math.max(0, Math.floor(seconds / 60));
  if (minutes < 1) return "এইমাত্র";
  if (minutes < 60) return minutes + "m আগে";
  return Math.floor(minutes / 60) + "h " + (minutes % 60) + "m আগে";
}

function signalPrice(row, tick) {
  const known = row.tick || tick;
  return known ? formatTick(row.price, known) : px(row.price);
}

function rowKey(symbol, signal) {
  return signal ? symbol + ":" + signal.start_time + ":" + signal.side : symbol;
}

function listRows(now) {
  const state = latestState || {};
  const coins = {};
  (state.coins || []).forEach((coin) => { coins[coin.symbol] = coin; });
  const signals = (state.signals || []).filter((row) => signalTab(row, now));
  const latest = {};
  signals.forEach((row) => { if (!latest[row.symbol]) latest[row.symbol] = row; });
  const open = (state.open || []).map((pos) => ({
    key: "open:" + pos.symbol,
    symbol: pos.symbol,
    pos,
    coin: coins[pos.symbol],
    signal: signals.find((row) => row.symbol === pos.symbol && row.side === pos.side && signalAt(row) <= Number(pos.opened_at || now) + 60),
  }));
  const held = new Set(open.map((row) => row.symbol));
  const signalRow = (signal) => ({ key: rowKey(signal.symbol, signal), symbol: signal.symbol, coin: coins[signal.symbol], signal, held: held.has(signal.symbol) });
  return {
    all: (state.coins || [])
      .map((coin) => ({ key: "all:" + coin.symbol, symbol: coin.symbol, coin, signal: latest[coin.symbol], held: held.has(coin.symbol) }))
      .sort((a, b) => (a.signal ? 0 : 1) - (b.signal ? 0 : 1)),
    open,
    last: signals.filter((row) => signalTab(row, now) === "last").map(signalRow),
    old: signals.filter((row) => signalTab(row, now) === "old").map(signalRow),
  };
}

function sinceHtml(from, coin) {
  const price = Number((coin || {}).price || 0);
  if (!price || !Number(from || 0)) return "";
  const move = price / Number(from) - 1;
  return `<span class="since ${changeClass(move)}">${pctText(move)}</span>`;
}

function pnlHtml(pos) {
  const pnl = Number(pos.unrealized || 0);
  return `<span class="since ${pnlClass(pnl)}">${pnlMoney(pnl)}</span>`;
}

function rowHead(row) {
  const side = (row.pos || row.signal || {}).side;
  const badge = side ? `<span class="side-tag ${sideClass(side)}">${sideWord(side)}</span>` : "";
  const flip = row.signal && row.signal.flip && !row.pos ? '<span class="tag">উল্টো</span>' : "";
  const held = row.held ? '<span class="tag">Open</span>' : "";
  const side2 = row.pos ? pnlHtml(row.pos) : row.signal ? sinceHtml(row.signal.price, row.coin) : `<span class="since">${px(row.coin.price)}</span>`;
  return badge + flip + held + side2;
}

function rowBody(row, now) {
  const signal = row.signal;
  const lines = [];
  if (row.pos) lines.push(`Entry ${px(row.pos.entry)} · Mark ${px(row.pos.mark)}`);
  if (signal) {
    const at = signalAt(signal);
    const when = now - at < DAY_SEC / 2 ? dhakaTime(at) : dhakaStamp(at);
    lines.push(`দাম ${signalPrice(signal)} · ${when} · ${agoText(now - at)}`);
    lines.push(`24h ${pctText(signal.day_change)} · 15m ${Number(signal.volume_multiple || 0).toFixed(2)}x` + (row.pos ? ` · ${"পরিবর্তন"} ${sinceHtml(signal.price, row.coin)}` : ""));
  } else if (row.pos) {
    lines.push(`খোলা ${dhakaStamp(row.pos.opened_at)} · ${agoText(now - Number(row.pos.opened_at || now))}`);
  } else {
    const change = Number(row.coin.change_pct || 0);
    lines.push(`24h ${change > 0 ? "+" : ""}${change.toFixed(2)}%`);
    lines.push(sideText(ruleText(row.coin)));
  }
  return lines.map((line) => `<span>${line}</span>`).join("");
}

const EMPTY_TEXT = {
  all: "এখন তালিকায় কোনো কয়েন নেই",
  open: "এখন কোনো খোলা ট্রেড নেই",
  last: "গত ১৫ মিনিটে কোনো নতুন সিগন্যাল আসেনি",
  old: "১৫ মিনিট থেকে ২৪ ঘণ্টা আগের কোনো সিগন্যাল নেই",
};

const rowNodes = new Map();
let shownRows = [];

function setHtml(node, html) {
  if (node.dataset.html === html) return;
  node.dataset.html = html;
  node.innerHTML = html;
}

function renderCoins() {
  document.querySelectorAll("#sigTabs .sig-tab").forEach((btn) => {
    const on = btn.dataset.filter === coinFilter;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", String(on));
  });
  if (!latestState) return;
  const now = serverNow();
  const tabs = listRows(now);
  TABS.forEach((name) => { $("count-" + name).textContent = String(tabs[name].length); });
  const list = $("rows");
  shownRows = tabs[coinFilter].filter((row) => !coinQuery || row.symbol.includes(coinQuery));
  const keys = new Set(shownRows.map((row) => row.key));
  rowNodes.forEach((node, key) => {
    if (keys.has(key)) return;
    node.remove();
    rowNodes.delete(key);
  });
  const note = $("listEmpty");
  note.classList.toggle("hidden", shownRows.length > 0);
  note.textContent = coinQuery ? "এই নামে কোনো কয়েন নেই" : EMPTY_TEXT[coinFilter];
  shownRows.forEach((row, index) => {
    let node = rowNodes.get(row.key);
    if (!node) {
      node = document.createElement("button");
      node.type = "button";
      node.className = "coin";
      node.dataset.symbol = row.symbol;
      node.dataset.key = row.key;
      node.innerHTML = `${pairHtml(row.symbol)}<span class="coin-head"></span><span class="coin-tags"></span>`;
      rowNodes.set(row.key, node);
    }
    if (list.children[index] !== node) list.insertBefore(node, list.children[index] || null);
    setHtml(node.children[1], rowHead(row));
    setHtml(node.children[2], rowBody(row, now));
  });
  markSelected();
}

function markSelected() {
  const exact = shownRows.some((row) => row.key === pickedRow && row.symbol === selected);
  rowNodes.forEach((node, key) => {
    const on = exact ? key === pickedRow : node.dataset.symbol === selected;
    node.classList.toggle("active", on);
    if (on) node.setAttribute("aria-current", "true");
    else node.removeAttribute("aria-current");
  });
}

function openRow(row) {
  picked = true;
  pickedRow = row.key;
  focusTarget = row.signal ? { symbol: row.symbol, start: Number(row.signal.start_time), side: row.signal.side } : null;
  if (chartKey === row.symbol + ":" + timeframe) {
    moved = false;
    unlockChartView();
    fitChart();
    markSelected();
  } else {
    loadChart(row.symbol);
  }
  if (window.innerWidth <= 960) $("chartCard").scrollIntoView({ behavior: "smooth", block: "start" });
}

function setFilter(value) {
  if (!TABS.includes(value)) return;
  coinFilter = value;
  localStorage.setItem("tb_list_tab", value);
  $("rows").scrollTop = 0;
  renderCoins();
}

function setTimeframe(value) {
  timeframe = value;
  document.querySelectorAll("#tfBox button").forEach((b) => b.classList.toggle("active", b.dataset.tf === value));
  loadChart(selected);
}

/* The page head may already have asked. The last viewed coin opens first, or the first coin of the list. */
async function boot() {
  const early = window.early || {};
  window.early = null;
  const ask = (path) => fetch(path, { headers: headers(), credentials: "same-origin" });
  const last = localStorage.getItem("tb_symbol") || "";
  const query = `interval=${timeframe}` + (last ? "&symbol=" + encodeURIComponent(last) : "");
  const answer = await (early.boot || ask("/api/boot?" + query));
  if (answer.status === 401) {
    showLogin();
    return;
  }
  fastServer = answer.status !== 404;
  localStorage.setItem("tb_fast", fastServer ? "1" : "0");
  if (fastServer) {
    if (!answer.ok) throw new Error("request failed");
    const data = await answer.json();
    mergeLive(data.live);
    openFirst(data.chart);
  } else {
    if (last) {
      (early.chart || ask("/api/chart?" + query)).then((res) => res.json()).then((data) => openFirst(fromChart(data))).catch(() => {});
    }
    const res = await (early.state || ask("/api/state"));
    if (!res.ok) throw new Error("request failed");
    mergeLive(fromState(await res.json()));
    if (chartData) {
      drawMarks();
      drawChartHead();
    } else if (!last && !picked) {
      firstChart();
    }
  }
  schedule(POLL_MS);
}

function openFirst(data) {
  if (picked || chartData || timeframe !== data.interval || !data.bars.length) return;
  selected = data.symbol;
  setHtml($("chartSym"), pairInner(selected));
  ensureChart();
  showChart(data);
  markSelected();
}

function firstChart() {
  const rows = listRows(serverNow()).all;
  if (picked || rows.length) loadChart(picked ? selected : rows[0].symbol);
}

function schedule(wait) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, wait);
}

async function poll() {
  if (pollBusy) return;
  if (!token || document.hidden || $("app").classList.contains("hidden")) return;
  pollBusy = true;
  const started = Date.now();
  try {
    const showing = !$("tab-market").classList.contains("hidden");
    if (fastServer) {
      let path = `/api/live?since=${liveRev}&epoch=${liveEpoch}`;
      if (chartData && showing) {
        path += `&symbol=${encodeURIComponent(chartData.symbol)}&interval=${chartData.interval}&bar=${chartData.bars[chartData.bars.length - 1][0]}`;
      }
      const live = await api(path);
      mergeLive(live);
      if (live.chart) updateChart(live.chart);
    } else {
      mergeLive(fromState(await api("/api/state")));
      if (showing) await pollChart();
    }
    if (!chartData && !chartRequest) firstChart();
  } catch (err) {
    // The next poll asks again from the same point.
    if (err.status === 404) fastServer = false;
  } finally {
    pollBusy = false;
    schedule(Math.max(250, POLL_MS - (Date.now() - started)));
  }
}

document.addEventListener("visibilitychange", () => { if (!document.hidden && latestState) poll(); });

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
  await boot();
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
    await api("/api/scan", { method: "POST" });
    await poll();
  } finally {
    $("scanBtn").disabled = false;
  }
};

$("rows").onclick = (ev) => {
  const node = ev.target.closest(".coin");
  const row = node && shownRows.find((item) => item.key === node.dataset.key);
  if (row) openRow(row);
};

$("sigTabs").onclick = (ev) => {
  const btn = ev.target.closest("button[data-filter]");
  if (btn) setFilter(btn.dataset.filter);
};

$("coinSearch").oninput = (ev) => {
  coinQuery = ev.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  renderCoins();
};

$("coinSearch").onkeydown = (ev) => {
  const first = document.querySelector("#rows .coin");
  if (ev.key !== "Enter" || !first) return;
  ev.preventDefault();
  first.click();
};

$("coinsBtn").onclick = () => $("coinPanel").scrollIntoView({ behavior: "smooth", block: "start" });

$("tfBox").onclick = (ev) => {
  const btn = ev.target.closest("button[data-tf]");
  if (btn) setTimeframe(btn.dataset.tf);
};

window.addEventListener("resize", sizeChart);

document.querySelectorAll(".tab").forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    ["market", "positions", "history", "settings"].forEach((name) => {
      $("tab-" + name).classList.toggle("hidden", name !== btn.dataset.tab);
    });
    if (btn.dataset.tab === "market") sizeChart();
  };
});

$("tradeForm").oninput = () => {
  if (!tradeReady) return;
  tradeDirty = true;
  $("tradeSettingsStatus").textContent = "Not saved yet.";
};

$("saveTradeBtn").onclick = async () => {
  $("tradeSettingsErr").textContent = "";
  $("saveTradeBtn").disabled = true;
  try {
    const res = await fetch("/api/trade-settings", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({
        live: $("setLive").checked,
        buy: $("setBuy").checked,
        sell: $("setSell").checked,
        stop_usd: Number($("setStop").value),
        take_usd: Number($("setTake").value),
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      $("tradeSettingsErr").textContent = data.error || "Could not save trade settings";
      return;
    }
    $("tradeSettingsStatus").textContent = "Saved. New trades use these settings.";
    tradeDirty = false;
    tradeHold = 0;
    fillTradeForm({ trade_switch: data.live, buy_trades: data.buy, sell_trades: data.sell, stop_usd: data.stop_usd, take_usd: data.take_usd });
    tradeHold = Date.now() + 5000; // An update that left the server before the save still holds the old values.
    await poll();
  } finally {
    $("saveTradeBtn").disabled = false;
  }
};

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
    await poll();
  } finally {
    $("saveKeysBtn").disabled = false;
  }
};

$("clearKeysBtn").onclick = async () => {
  await api("/api/keys/clear", { method: "POST" });
  $("keysErr").textContent = "";
  await poll();
};

if (token) {
  showApp();
  boot().catch(() => { $("scanWhy").textContent = "সার্ভারের উত্তর আসেনি, আবার চেষ্টা হচ্ছে"; schedule(POLL_MS); });
} else {
  showLogin();
}

renderCoins();
/* Ages and the 15 minute and 24 hour edges move on the clock, even when no update arrives. */
setInterval(() => {
  if (!latestState || document.hidden || $("app").classList.contains("hidden")) return;
  renderCoins();
  renderScan(latestState);
}, 1000);
