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
  if (reason.indexOf("before this process started") >= 0) return "WAIT · startup skip";
  if (reason.indexOf("retest window closed") >= 0) return "WAIT · window closed";
  if (reason.indexOf("not an issued signal") >= 0) return "WAIT · not issued";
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

function barAtOrBefore(bars, stamp) {
  let found = null;
  (bars || []).forEach((bar) => {
    if (Number(bar.time) <= stamp) found = bar;
  });
  return found;
}

function analysisBar(bars, stamp, viewTf) {
  if (!stamp) return null;
  if (viewTf === "4h") return (bars || []).find((bar) => Number(bar.time) === Number(stamp)) || null;
  return barAtOrBefore(bars, stamp);
}

function motherLevels(sig, overlays, bars, viewTf) {
  const mother = viewTf === "4h" ? analysisBar(bars, Number(sig && sig.mother_time || 0), "4h") : null;
  if (mother) return { high: Number(mother.high), low: Number(mother.low) };
  const highNote = String((sig && sig.resistance_note) || (overlays && overlays.resistance_note) || "");
  const lowNote = String((sig && sig.support_note) || (overlays && overlays.support_note) || "");
  const high = highNote.indexOf("mother high") >= 0 ? Number((sig && sig.resistance) || (overlays && overlays.resistance) || 0) : 0;
  const low = lowNote.indexOf("mother low") >= 0 ? Number((sig && sig.support) || (overlays && overlays.support) || 0) : 0;
  if (high > 0 && low > 0) return { high, low };
  return null;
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
  if (viewTf !== "4h" || stepState(sig, overlays, 3) !== "PASS") return null;
  const mother = analysisBar(bars, Number(sig && sig.mother_time || 0), "4h");
  const inside = analysisBar(bars, Number(sig && sig.inside_time || 0), "4h");
  const brk = analysisBar(bars, Number(sig && sig.breakout_time || 0), "4h");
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

function retestClock(sig, pending) {
  const breakoutTime = Number((pending && pending.pattern_time) || (sig && sig.breakout_time) || 0);
  if (!breakoutTime) return null;
  const confirmed = breakoutTime + 14400;
  const expires = pending && Number(pending.expires_at) > 0 ? Number(pending.expires_at) : confirmed + 1800;
  return { confirmed, opens: confirmed + 60, expires };
}

function planStatus(sig, pending, pos) {
  if (pos) return "FILL · open " + (pos.side || "");
  if (pending) return "PENDING · " + (pending.status || "WAITING") + " · not an open trade";
  if (sig && (sig.side === "LONG" || sig.side === "SHORT")) return sig.side + " · issued signal";
  return "WAIT · not a trade signal";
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

function renderChartPlan(sig, overlays, pending, pos, bars, viewTf) {
  const box = $("chartPlan");
  if (!box) return;
  const steps = (sig && sig.plan_steps) || (overlays && overlays.plan_steps) || [];
  const rows = steps.map((step) => {
    const state = planState(step);
    const klass = state === "PASS" ? "pass" : state === "FAIL" ? "fail" : "wait";
    const name = escapeHtml((step && step.name) || "");
    const detail = step && step.detail ? `<div class="plan-detail">${escapeHtml(step.detail)}</div>` : "";
    return `<div class="plan-row"><span>${Number(step && step.n) || ""} ${name}</span><span class="${klass}">${state}</span></div>${detail}`;
  }).join("");
  const mother = motherLevels(sig, overlays, bars, viewTf);
  const zone = analysisZone(sig, overlays, bars, viewTf, pending);
  const clock = (stepState(sig, overlays, 3) === "PASS" || pending) ? retestClock(sig, pending) : null;
  const now = Date.now() / 1000;
  let windowText = "Retest  not started · no confirmed breakout";
  if (clock) {
    const windowState = now < clock.opens ? "opens after 60s" : (now >= clock.expires ? "window closed" : "window open");
    windowText = `Retest  ${windowState} · from ${dhakaTime(clock.opens)} · expires ${dhakaTime(clock.expires)}`;
  }
  const zoneText = zone
    ? `${zone.kind === "pending" ? "Pending zone" : "Retest zone · not issued"}  ${px(zone.zone_low)} – ${px(zone.zone_high)}`
    : "Retest zone  none";
  const motherText = mother ? `Mother  high ${px(mother.high)} · low ${px(mother.low)}` : "Mother  not read";
  let levels = "Stop and target  not set · no issued plan or fill";
  if (pos) levels = riskLine(pos.side, pos.entry, pos.stop, pos.take) || "Stop and target  missing on the open trade";
  else if (pending && Number(sig.stop) > 0 && Number(sig.take) > 0) {
    levels = `Plan stop ${px(sig.stop)} · plan target ${px(sig.take)} · target resets to 4R from the fill`;
  }
  const reason = String((sig && sig.reason) || "No trade");
  const safe = (text) => String(text || "").replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[ch]));
  box.innerHTML = `<div class="plan-title">Chart plan</div><div class="plan-status">${safe(planStatus(sig, pending, pos))}</div>${rows}<div class="plan-detail">${safe(motherText)}</div><div class="plan-detail">${safe(zoneText)}</div><div class="plan-detail">${safe(windowText)}</div><div class="plan-detail">${safe(levels)}</div><div class="plan-reason">${safe(reason)}</div>`;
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
  band.classList.toggle("candidate", zone.kind === "candidate");
  band.classList.remove("hidden");
  const prefix = zone.kind === "pending" ? "Pending" : "Retest";
  if (highLabel) highLabel.textContent = prefix + " high " + px(high);
  if (lowLabel) lowLabel.textContent = prefix + " low " + px(low);
}

function drawChartAnalysis(overlays, sig, pos, bars, livePrice, pending, viewTf) {
  clearPriceLines();
  const ov = overlays || {};
  const price = Number(livePrice || (bars && bars.length ? bars[bars.length - 1].close : 0));
  addPriceLine(price, "#7dd3fc", "Price", true, true);
  const mother = motherLevels(sig, ov, bars, viewTf || timeframe);
  if (mother) {
    addPriceLine(mother.high, "#f0c14b", "Mother high", true);
    addPriceLine(mother.low, "#6ea8ff", "Mother low", true);
  }
  if (trendSeries) trendSeries.setData([]);
  const zone = analysisZone(sig, ov, bars, viewTf || timeframe, pending);
  drawZoneBand(zone);
  // Stop and target stay in the side panel. The chart keeps the 4h candles, mother levels, and retest zone.
  const markers = [];
  const place = (stamp, text, color, position) => {
    const bar = analysisBar(bars, Number(stamp || 0), viewTf || timeframe);
    if (!bar) return;
    markers.push({ time: bar.time, position, color, shape: "circle", text });
  };
  if (sig && sig.mother_time) place(sig.mother_time, "1 mother", "#f0c14b", "aboveBar");
  if (sig && sig.inside_time) {
    const insidePass = stepState(sig, ov, 2) === "PASS";
    place(sig.inside_time, insidePass ? "2 inside" : "2 not inside", insidePass ? "#7dd3fc" : "#94a3b8", "belowBar");
  }
  if (sig && sig.breakout_time) {
    const breakPass = stepState(sig, ov, 3) === "PASS";
    place(sig.breakout_time, breakPass ? "3 breakout" : "3 no break", breakPass ? "#3dd68c" : "#94a3b8", "aboveBar");
  }
  if (pos && (pos.side === "LONG" || pos.side === "SHORT")) {
    const time = signalMarkerTime(bars || [], pos);
    if (time) {
      markers.push({
        time,
        position: pos.side === "LONG" ? "belowBar" : "aboveBar",
        color: pos.side === "LONG" ? "#3dd68c" : "#ff6b7a",
        shape: pos.side === "LONG" ? "arrowUp" : "arrowDown",
        text: "Fill",
      });
    }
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
    drawChartAnalysis(ov, sig, pos, bars, data.price, pending, viewTf);
    renderChartPlan(sig, ov, pending, pos, bars, viewTf);
    const readName = "4h trade read";
    const bias = `Structure   closed 4h · ${planStatus(sig, pending, pos)}`;
    const pendingLine = pending
      ? `Pending  ${pending.side || ""} · zone ${pendingZoneLabel(pending)} · ${pending.status || "WAITING"} · expires ${dhakaTime(pending.expires_at)} · ${pending.reason || ""}`
      : "Pending  none";
    const rawReason = String(sig.reason || "No trade");
    const waitLine = (sig.side === "LONG" || sig.side === "SHORT")
      ? ""
      : (rawReason.indexOf("WAIT") === 0 ? rawReason : "WAIT  " + rawReason);
    const mother = motherLevels(sig, ov, bars, viewTf);
    const zone = analysisZone(sig, ov, bars, viewTf, pending);
    const level = mother
      ? `Mother  high ${px(mother.high)} · low ${px(mother.low)}${zone ? " · " + (zone.kind === "pending" ? "pending" : "retest") + " zone " + px(zone.zone_low) + "–" + px(zone.zone_high) : ""}`
      : `Mother  high ${px(sig.resistance)} · low ${px(sig.support)}`;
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
        : (sig.pattern
          ? `Trigger  ${sig.pattern}`
          : (["startup_skip", "expired", "unissued"].indexOf(sig.issue_state) >= 0
            ? "Trigger  4H breakout confirmed, not issued"
            : "Trigger  no 4h breakout")));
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
      $("levels").textContent = `${readName}\n${bias}\n${level}\n${trigger}\n${pendingLine}\n${waitLine}${planBlock}`;
    }
    if (fit || switched) {
      const scale = chart.timeScale();
      const shown = viewTf === "4h" ? 28 : 64;
      if (bars.length > shown) {
        scale.setVisibleLogicalRange({ from: bars.length - shown, to: bars.length + 6 });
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
  $("modeLine").textContent = (state.live_orders ? "Binance USDT-M · live orders on" : "Binance USDT-M · live · waiting for API keys") + (state.auto_trade ? " · auto on" : " · auto paused");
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
