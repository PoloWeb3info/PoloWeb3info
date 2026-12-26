const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("tb_token") || "";
let selected = "BTCUSDT";
let chart, candleSeries, trendSeries, priceLines = [];
let lastZone = null;
let chartBusy = false;
let chartFitted = "";
let chartQueued = null;
let chartReq = 0;
let timeframe = "4h";
let signalFilter = "all";
let latestState = null;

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

function pendingZoneLabel(row) {
  const low = px(row && row.zone_low);
  const high = px(row && row.zone_high);
  if (low === "—" && high === "—") return "—";
  return low + " – " + high;
}

function signalKind(s, held) {
  if (held) return "live";
  const reason = String(s.reason || "");
  if (reason.indexOf("Closed already") === 0) return "closed";
  if (s.old_signal || reason.indexOf("Old signal") === 0) return "old";
  if (s.fresh && s.entry_ok !== false && (s.side === "LONG" || s.side === "SHORT")) return "new";
  return "wait";
}

function scanNow(held, signal) {
  const side = String((signal && signal.side) || "WAIT");
  const reason = String((signal && signal.reason) || "");
  if (side === held.side) return "Still " + held.side;
  if (side === "LONG" || side === "SHORT") {
    return side;
  }
  if (reason.indexOf("1h structure") >= 0) return "WAIT · 1h blocks";
  if (reason.indexOf("15m structure") >= 0) return "WAIT · 15m blocks";
  if (reason.indexOf("swing structure") >= 0) return "WAIT · no swing";
  if (reason.indexOf("too close") >= 0) return "WAIT · tight";
  if (reason.indexOf("Level is unclear") >= 0) return "WAIT · level unclear";
  if (reason.indexOf("Support is broken") >= 0) return "WAIT · support broken";
  if (reason.indexOf("Resistance is broken") >= 0) return "WAIT · resistance broken";
  if (reason.indexOf("Plan step 1 failed") >= 0) return "WAIT · structure";
  if (reason.indexOf("Plan step 2 failed") >= 0) return "WAIT · level unclear";
  if (reason.indexOf("Plan step 4 failed") >= 0) return "WAIT · no rejection";
  if (reason.indexOf("Plan step 5 failed") >= 0) return "WAIT · left the level";
  if (reason.indexOf("Plan step 6 failed") >= 0) return "WAIT · stop";
  if (reason.indexOf("Plan step 7 failed") >= 0) return "WAIT · target";
  if (reason.indexOf("Waiting for a closed pattern") >= 0) return "WAIT · confirm";
  if (reason.indexOf("not at the turn") >= 0) return "WAIT · not at the turn";
  if (reason.indexOf("moved back through") >= 0) return "WAIT · back through level";
  if (reason.indexOf("normal 15m noise") >= 0) return "WAIT · stop inside noise";
  if (reason.indexOf("left ") >= 0) return "WAIT · left the level";
  return "WAIT";
}

function setSignalHead(live) {
  const head = $("sigHead");
  if (!head) return;
  const table = head.closest("table");
  if (table) table.classList.toggle("live-table", live);
  head.innerHTML = live
    ? "<tr><th>Pair</th><th>Side</th><th>Entry</th><th>Mark</th><th>SL</th><th>TP</th><th>PnL</th><th>Scan now</th></tr>"
    : "<tr><th>Pair</th><th>24h</th><th>Signal</th><th>R:R</th><th>Why</th></tr>";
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
  chart.applyOptions({ width: box.clientWidth || 320, height: box.clientHeight || 420 });
  drawZoneBand(lastZone);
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
    timeScale: { borderColor: "#243049", rightOffset: 18 },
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
  chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } });
  chart.timeScale().subscribeVisibleLogicalRangeChange(() => drawZoneBand(lastZone));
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

function nearPrice(a, b) {
  if (!a || !b) return false;
  return Math.abs(a - b) / b < 0.0008;
}

const PLAN_STEPS = [
  [1, "structure"],
  [2, "level"],
  [3, "level state"],
  [4, "rejection"],
  [5, "location"],
  [6, "stop"],
  [7, "target"],
];

function planState(step) {
  const state = String((step && step.state) || "wait").toLowerCase();
  if (state === "pass") return "PASS";
  if (state === "fail") return "FAIL";
  return "WAIT";
}

function renderChartPlan(sig, overlays) {
  const box = $("chartPlan");
  if (!box) return;
  const steps = (sig && sig.plan_steps) || (overlays && overlays.plan_steps) || [];
  const byNumber = {};
  steps.forEach((step) => {
    if (step && step.n) byNumber[step.n] = step;
  });
  const rows = PLAN_STEPS.map(([number, name]) => {
    const step = byNumber[number];
    const state = planState(step);
    const klass = state === "PASS" ? "pass" : state === "FAIL" ? "fail" : "wait";
    return `<div class="plan-row"><span>${number} ${name}</span><span class="${klass}">${state}</span></div>`;
  }).join("");
  const reason = String((sig && sig.reason) || "No trade");
  box.innerHTML = `<div class="plan-title">Chart plan</div>${rows}<div class="plan-reason">${reason.replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[ch]))}</div>`;
}

function pendingForChart(symbol, chartPending) {
  if (chartPending && chartPending.symbol === symbol && Number(chartPending.zone_low) > 0 && Number(chartPending.zone_high) >= Number(chartPending.zone_low)) {
    return chartPending;
  }
  const rows = latestState && Array.isArray(latestState.pending_setups) ? latestState.pending_setups : [];
  return rows.find((row) => row && row.symbol === symbol && Number(row.zone_low) > 0 && Number(row.zone_high) >= Number(row.zone_low)) || null;
}

function drawZoneBand(zone) {
  lastZone = zone || null;
  const band = $("zoneBand");
  const highLabel = $("zoneHighLabel");
  const lowLabel = $("zoneLowLabel");
  if (!band || !candleSeries || !zone) {
    if (band) band.classList.add("hidden");
    return;
  }
  const high = Number(zone.zone_high);
  const low = Number(zone.zone_low);
  const yHigh = candleSeries.priceToCoordinate(high);
  const yLow = candleSeries.priceToCoordinate(low);
  if (yHigh == null || yLow == null) {
    band.classList.add("hidden");
    return;
  }
  const top = Math.min(yHigh, yLow);
  const span = Math.abs(yLow - yHigh);
  const height = Math.max(2, span);
  const thin = span < 28;
  band.style.top = top + "px";
  band.style.height = height + "px";
  band.classList.toggle("thin", thin);
  band.classList.toggle("thin-below", thin && top < 36);
  band.classList.remove("hidden");
  if (highLabel) highLabel.textContent = "Zone high " + px(high);
  if (lowLabel) lowLabel.textContent = "Zone low " + px(low);
}

function drawChartAnalysis(overlays, sig, pos, bars, livePrice, pending) {
  clearPriceLines();
  const ov = overlays || {};
  const price = Number(livePrice || (bars && bars.length ? bars[bars.length - 1].close : 0));
  addPriceLine(price, "#7dd3fc", "Price", true, true);
  const support = pending && Number(pending.support) > 0 ? Number(pending.support) : ov.support;
  const resistance = pending && Number(pending.resistance) > 0 ? Number(pending.resistance) : ov.resistance;
  addPriceLine(support, "#6ea8ff", ov.support_note ? "Support · " + ov.support_note : "Support", true);
  addPriceLine(resistance, "#f0c14b", ov.resistance_note ? "Resistance · " + ov.resistance_note : "Resistance", true);
  if (trendSeries) trendSeries.setData([]);
  const zone = pending || (Number(ov.zone_low) > 0 && Number(ov.zone_high) >= Number(ov.zone_low) ? ov : null);
  drawZoneBand(zone);
  // Entry, SL, and TP stay on the trade table. The chart keeps the used levels, zone, and price.
  const shortMark = {
    "break and retest": "retest",
    "bearish liquidity sweep": "sweep",
    "bullish liquidity sweep": "sweep",
    "bearish engulfing": "engulf",
    "bullish engulfing": "engulf",
    "inside bar break down": "inside break",
    "inside bar break up": "inside break",
    "shooting star": "star",
    hammer: "hammer",
    "evening star": "star",
    "morning star": "star",
    "morning doji star": "doji star",
    "evening doji star": "doji star",
    "three outside up": "outside",
    "three outside down": "outside",
    "three white soldiers": "soldiers",
    "three black crows": "crows",
    "head and shoulders bottom": "H&S",
    "head and shoulders top": "H&S",
    "double top": "double top",
    "double bottom": "double bottom",
  };
  const patternTimes = new Set(
    (ov.markers || []).filter((mark) => mark.text && mark.text !== "H" && mark.text !== "L").map((mark) => mark.time)
  );
  const confirmName = pending && pending.pattern ? pending.pattern : (pos && pos.pattern) || ((sig.side === "LONG" || sig.side === "SHORT") ? (sig.pattern || ov.pattern || "") : "");
  const markers = (ov.markers || [])
    .filter((mark) => mark.text && mark.text !== "H" && mark.text !== "L")
    .filter((mark) => !confirmName || mark.text === confirmName || mark.text === (shortMark[confirmName] || confirmName))
    .map((mark) => ({
      ...mark,
      text: "reject · " + (shortMark[mark.text] || mark.text),
    }));
  const side = pos ? pos.side : sig.side;
  const time = signalMarkerTime(bars || [], pos);
  if (time && (side === "LONG" || side === "SHORT") && pos && patternTimes.size === 0) {
    markers.push({
      time,
      position: side === "LONG" ? "belowBar" : "aboveBar",
      color: side === "LONG" ? "#3dd68c" : "#ff6b7a",
      shape: side === "LONG" ? "arrowUp" : "arrowDown",
      text: "Trade",
    });
  }
  markers.sort((a, b) => a.time - b.time);
  candleSeries.setMarkers(markers);
}

async function loadChart(symbol, fit) {
  selected = symbol;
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
    drawZoneBand(null);
    $("chartSig").textContent = "Loading · " + viewTf;
    $("levels").textContent = "Loading " + viewSymbol + " · " + viewTf;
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
    chart.priceScale("right").applyOptions({ autoScale: true });
    const sig = data.signal || {};
    const reason = sig.reason || viewTf;
    const pos = data.position;
    const head = pos
      ? "Open " + pos.side + " · scan " + scanNow(pos, sig)
      : (reason.startsWith(sig.side || "") ? reason : ((sig.side || "WAIT") + " · " + reason));
    $("chartSig").textContent = head + " · " + viewTf + " · live";
    $("chartSig").className = pos ? sideClass(pos.side) : (sig.old_signal ? "old-why" : "muted");
    const ov = data.overlays || {};
    const pending = pendingForChart(viewSymbol, data.pending);
    drawChartAnalysis(ov, sig, pos, bars, data.price, pending);
    renderChartPlan(sig, ov);
    const readName = "4h trade read";
    const bias = `Structure   closed 4h · ${sig.side || "WAIT"}`;
    const pendingLine = pending
      ? `Pending  ${pending.side || ""} · zone ${pendingZoneLabel(pending)} · ${pending.status || "WAITING"} · expires ${dhakaTime(pending.expires_at)} · ${pending.reason || ""}`
      : "Pending  none";
    const waitLine = (sig.side === "LONG" || sig.side === "SHORT")
      ? ""
      : `WAIT  ${sig.reason || "No trade"}`;
    const level = `Level  support ${px(sig.support)} · ${sig.support_note || ov.support_note || "unclear"} · resistance ${px(sig.resistance)} · ${sig.resistance_note || ov.resistance_note || "unclear"}`;
    const entryPattern = sig.entry_pattern || pos && pos.pattern || "";
    const entryTf = sig.entry_tf || pos && pos.pattern_tf || "";
    const entryTime = Number(sig.entry_pattern_time || pos && pos.pattern_time || 0);
    const entryClock = entryTime ? new Date(entryTime * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Dhaka" }) : "";
    const pendingPattern = pending && pending.pattern ? pending.pattern : "";
    const pendingTf = pending && pending.pattern_tf ? pending.pattern_tf : "";
    const pendingClock = pending && pending.pattern_time ? dhakaTime(pending.pattern_time) : "";
    const trigger = entryPattern
      ? `Entry  ${entryPattern}${entryTf ? " · " + entryTf : ""}${entryClock ? " candle " + entryClock : ""}`
      : (pendingPattern
        ? `Confirmation  ${pendingPattern}${pendingTf ? " · " + pendingTf : ""}${pendingClock ? " · " + pendingClock : ""}`
        : (sig.pattern ? `Trigger  ${sig.pattern}` : "Trigger  no rejection yet"));
    const planSteps = (sig.plan_steps || ov.plan_steps || []).map((step) => {
      const detail = step.detail ? " · " + step.detail : "";
      return `${step.n} ${step.name}  ${step.state}${detail}`;
    }).join("\n");
    const planBlock = planSteps ? `\n${planSteps}` : "";
    if (pos) {
      $("levels").textContent = `${readName}\n${bias}\n${level}\n${trigger}\n${pendingLine}${planBlock}\n${pos.reason || sig.reason || ""}`;
    } else if (sig.side === "LONG" || sig.side === "SHORT") {
      $("levels").textContent = `${readName}\n${bias}\n${level}\n${trigger}\n${pendingLine}${planBlock}\n${sig.reason || ""}`;
    } else {
      $("levels").textContent = `${readName}\n${bias}\n${level}\n${trigger}\n${pendingLine}\n${waitLine}${planBlock}\n${sig.reason || "No trade"}`;
    }
    if (fit || switched) {
      const scale = chart.timeScale();
      if (bars.length > 64) {
        scale.setVisibleLogicalRange({ from: bars.length - 64, to: bars.length + 8 });
      } else {
        scale.fitContent();
      }
      chartFitted = viewKey;
    }
  } catch (err) {
    if (String($("levels").textContent || "").indexOf("Loading") === 0) {
      $("chartSig").textContent = "Chart read failed";
      $("levels").textContent = "Chart read failed. The next refresh will try again.";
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
  count.textContent = String(rows.length);
  body.innerHTML = "";
  if (!rows.length) {
    const empty = document.createElement("tr");
    empty.innerHTML = '<td colspan="7">No pending entry zone.</td>';
    body.appendChild(empty);
    return;
  }
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    const pattern = [row.pattern_tf, row.pattern].filter(Boolean).join(" ");
    const confirm = pattern ? pattern + " · " + dhakaTime(row.pattern_time) : dhakaTime(row.pattern_time);
    tr.innerHTML = `<td>${escapeHtml(row.symbol)}</td>
      <td class="${sideClass(row.side)}">${escapeHtml(row.side)}</td>
      <td>${escapeHtml(pendingZoneLabel(row))}</td>
      <td>${escapeHtml(confirm)}</td>
      <td>${escapeHtml(dhakaTime(row.expires_at))}</td>
      <td>${escapeHtml(row.status || "WAITING")}</td>
      <td>${escapeHtml(row.reason || "")}</td>`;
    body.appendChild(tr);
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
  const age = state.scan_age_sec == null ? "—" : state.scan_age_sec + "s ago";
  $("scanMeta").textContent = "Last scan " + age;
  $("scanCounts").textContent = `  ${state.longs || 0} long · ${state.shorts || 0} short · top 50 gain + 50 loss · 20M+ vol`;
  const keys = state.keys || {};
  $("modeLine").textContent = state.live_orders ? "Binance USDT-M · live orders on" : "Binance USDT-M · live · waiting for API keys";
  $("keysStatus").textContent = keys.configured
    ? `Keys saved · ${keys.api_key_masked || "••••"} · wallet ${money(state.equity)}`
    : "No API keys saved. Live orders stay off until keys work.";
  if (state.error && (state.keys || {}).configured) $("keysErr").textContent = state.error;

  latestState = state;
  const rows = $("rows");
  const signals = state.signals || [];
  const openBySym = {};
  (state.open || []).forEach((p) => { openBySym[p.symbol] = p; });
  const signalBySym = {};
  (state.signals || []).forEach((s) => { signalBySym[s.symbol] = s; });
  const counts = { all: signals.length, new: 0, live: 0, old: 0, closed: 0 };
  signals.forEach((s) => {
    const kind = signalKind(s, openBySym[s.symbol]);
    if (counts[kind] != null) counts[kind] += 1;
  });
  $("countAll").textContent = String(counts.all);
  $("countNew").textContent = String(counts.new);
  $("countLive").textContent = String(counts.live);
  $("countOld").textContent = String(counts.old);
  $("countClosed").textContent = String(counts.closed);
  const visible = signals.filter((s) => signalFilter === "all" || signalKind(s, openBySym[s.symbol]) === signalFilter);
  const liveView = signalFilter === "live";
  setSignalHead(liveView);
  const symbols = visible.map((s) => s.symbol).join(",") + "|" + signalFilter;
  if (rows.dataset.symbols !== symbols) {
    rows.innerHTML = "";
    rows.dataset.symbols = symbols;
    if (!visible.length) {
      const tr = document.createElement("tr");
      tr.className = "empty-row";
      const label = { new: "No new signal right now.", live: "No live trade.", old: "No old signal.", closed: "No closed signal waiting." }[signalFilter] || "No pair.";
      tr.innerHTML = `<td colspan="${liveView ? 8 : 5}">${label}</td>`;
      rows.appendChild(tr);
    }
    visible.forEach((s) => {
      const tr = document.createElement("tr");
      tr.dataset.symbol = s.symbol;
      tr.innerHTML = liveView
        ? `<td>${pairHtml(s.symbol)}</td><td></td><td></td><td></td><td></td><td></td><td></td><td></td>`
        : `<td>${pairHtml(s.symbol)}<span class="open-tag"></span><span class="row-pnl"></span></td><td></td><td></td><td></td><td></td>`;
      rows.appendChild(tr);
    });
  }
  visible.forEach((s, i) => {
    const tr = rows.children[i];
    if (!tr || !tr.dataset.symbol) return;
    const held = openBySym[s.symbol];
    const kind = signalKind(s, held);
    tr.classList.toggle("gainer", !liveView && s.bucket === "GAINER");
    tr.classList.toggle("loser", !liveView && s.bucket === "LOSER");
    tr.classList.toggle("open-pair", Boolean(held) || s.bucket === "OPEN");
    if (liveView && held) {
      tr.children[1].className = sideClass(held.side);
      tr.children[1].innerHTML = `${held.side}<span class="type-tag live">LIVE</span>`;
      tr.children[2].textContent = px(held.entry);
      tr.children[3].textContent = px(held.mark);
      tr.children[4].className = "short";
      tr.children[4].textContent = px(held.stop);
      tr.children[5].className = "long";
      tr.children[5].textContent = px(held.take);
      tr.children[6].className = pnlClass(held.unrealized);
      tr.children[6].textContent = pnlMoney(held.unrealized);
      const scanSide = String(s.side || "WAIT");
      tr.children[7].className = "scan-now " + (scanSide === held.side ? "muted" : sideClass(scanSide));
      tr.children[7].textContent = scanNow(held, s);
      tr.children[7].title = s.reason || "";
      return;
    }
    const pct = Number(s.change_pct || 0);
    const tag = tr.querySelector(".open-tag");
    const rowPnl = tr.querySelector(".row-pnl");
    if (tag) tag.textContent = held || s.bucket === "OPEN" ? " OPEN" : "";
    if (rowPnl) {
      if (held) {
        rowPnl.className = "row-pnl " + pnlClass(held.unrealized);
        rowPnl.textContent = pnlMoney(held.unrealized);
      } else {
        rowPnl.className = "row-pnl";
        rowPnl.textContent = "";
      }
    }
    const arrow = pct > 0 ? "▲ " : pct < 0 ? "▼ " : "";
    tr.children[1].className = changeClass(pct);
    tr.children[1].textContent = arrow + pct.toFixed(2) + "%";
    const shownSide = held ? held.side : s.side;
    const kindClass = held ? "" : ({ old: "old-signal", closed: "closed-signal" }[kind] || "");
    tr.children[2].className = kindClass || sideClass(shownSide);
    tr.children[2].textContent = shownSide || "";
    if (kind === "new" || kind === "live" || kind === "old" || kind === "closed") {
      const typeTag = document.createElement("span");
      typeTag.className = kind === "old" ? "old-tag" : "type-tag " + kind;
      typeTag.textContent = { new: "NEW", live: "LIVE", old: "OLD", closed: "CLOSED" }[kind];
      tr.children[2].appendChild(typeTag);
    }
    const showRr = held ? s.side === held.side && s.rr : s.side !== "WAIT" && s.rr;
    tr.children[3].textContent = showRr ? "1:" + s.rr : "—";
    tr.children[4].className = kind === "old" ? "old-why" : kind === "closed" ? "closed-why" : "";
    tr.children[4].textContent = held
      ? `Open ${held.side} · SL ${px(held.stop)} · TP ${px(held.take)} · ${scanNow(held, s)}`
      : (s.reason || "");
  });

  const box = $("posBox");
  const openSyms = (state.open || []).map((p) => p.symbol).join(",");
  if (!(state.open || []).length) {
    box.dataset.symbols = "";
    box.className = "cards";
    box.innerHTML = '<div class="card">No open live positions. Waiting for a candle pattern at support or resistance.</div>';
  } else {
    box.className = "pos-board";
    if (box.dataset.symbols !== openSyms) {
      box.innerHTML = `<div class="pos-head"><span>Pair</span><span>Entry</span><span>Mark</span><span>SL</span><span>TP</span><span>PnL</span><span></span></div>`;
      box.dataset.symbols = openSyms;
      state.open.forEach((p) => {
        const el = document.createElement("div");
        el.className = "pos-row";
        el.dataset.symbol = p.symbol;
        el.innerHTML = `<div class="pos-id">${pairHtml(p.symbol)}<span class="${sideClass(p.side)} pos-side">${p.side}</span><span class="pos-hold"></span></div>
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
    tr.innerHTML = `<td>${pairHtml(t.symbol)}</td><td class="${sideClass(t.side)}">${t.side}</td>
      <td>${t.why || ""}</td><td class="${pnl >= 0 ? "long" : "short"}">${pnl.toFixed(2)}</td>
      <td>${t.r_multiple}</td>`;
    hist.appendChild(tr);
  });
}

function pickChartSymbol(state) {
  const symbols = (state.signals || []).map((s) => s.symbol);
  if (selected && symbols.includes(selected)) return selected;
  if (state.selected && symbols.includes(state.selected)) return state.selected;
  return symbols[0] || selected || "BTCUSDT";
}

async function refresh() {
  const state = await api("/api/state");
  render(state);
  if (!$("tab-market").classList.contains("hidden")) {
    await loadChart(pickChartSymbol(state), true);
  }
}

async function refreshState() {
  const state = await api("/api/state");
  render(state);
}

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
  const tr = ev.target.closest("tr");
  if (tr && tr.dataset.symbol) loadChart(tr.dataset.symbol, true);
};

$("sigTabs").onclick = (ev) => {
  const btn = ev.target.closest("button[data-filter]");
  if (!btn) return;
  signalFilter = btn.dataset.filter;
  document.querySelectorAll("#sigTabs .sig-tab").forEach((b) => b.classList.toggle("active", b === btn));
  if (latestState) render(latestState);
};

$("tfBox").onclick = (ev) => {
  const btn = ev.target.closest("button[data-tf]");
  if (!btn) return;
  timeframe = btn.dataset.tf;
  document.querySelectorAll("#tfBox button").forEach((b) => b.classList.toggle("active", b === btn));
  chartFitted = "";
  loadChart(selected, true);
};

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
    loadChart(selected, false).catch(() => {});
  }
}, 3000);

setInterval(() => {
  if (token && !$("app").classList.contains("hidden")) refreshState().catch(() => {});
}, 1000);
