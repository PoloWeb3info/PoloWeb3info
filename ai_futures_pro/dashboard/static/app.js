const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("afp_token") || "";
let pending2fa = "";
let tvWidget = null;
let tvSymbol = "";
const _liveCharts = {
  aa: { chart: null, series: null, lines: [], symbol: "", hostId: "aaLiveChart", hudId: "aaChartHud", metaId: "aaChartMeta", legendId: "aaChartLegend" },
  mkt: { chart: null, series: null, lines: [], symbol: "", hostId: "mktLiveChart", hudId: "mktChartHud", metaId: "mktChartMeta", legendId: "mktChartLegend" },
};
const PAGE_LABELS = {
  dashboard: "Dashboard",
  market: "Market",
  analysis: "Analysis",
  positions: "Positions",
  strategies: "Strategies",
  risk: "Risk",
  history: "History",
  security: "Security",
  system: "System",
};

function showPage(page) {
  const id = PAGE_LABELS[page] ? page : "dashboard";
  document.querySelectorAll(".page").forEach((el) => {
    el.classList.toggle("hidden", el.dataset.page !== id);
  });
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.page === id);
  });
  if ($("pageEyebrow")) $("pageEyebrow").textContent = PAGE_LABELS[id] || id;
  localStorage.setItem("afp_page", id);
  if (id === "market") {
    // TradingView needs visible container to size correctly
    const base = window.__afpSelected || fromTvSymbol(tvSymbol) || "BTCUSDT";
    setTimeout(() => mountTradingView(base), 40);
    setTimeout(() => _resizeLiveCharts(), 80);
  }
  if (id === "analysis") {
    // Force live analysis refresh (state poll skips heavy refresh)
    refreshAnalysisPage().catch(() => {});
    setTimeout(() => _resizeLiveCharts(), 80);
  }
}

function _analysisStateFromPage(page, sym) {
  const selected = sym || (page.header || {}).symbol || window.__afpSelected || "";
  const deep = page.deep_report || page.report || {};
  const ep = page.execution_plan || {};
  const risk = page.risk || null;
  return {
    selected,
    ai_analysis: page,
    detail: {
      report: deep,
      plan: page.plan || null,
      risk: risk,
      position_sizing:
        ep.position_sizing ||
        (risk && risk.sizing) ||
        null,
      multi_entry: ep.multi_entry || null,
      next_entry: ep.next_entry || null,
      multi_tp: ep.multi_tp || null,
      stop_mgmt: ep.stop_mgmt || null,
      execution_safety: ep.execution_safety || null,
      layers_present: true,
    },
  };
}

function _rememberAnalysisPage(page) {
  if (!page || page.ok === false) return;
  window.__afpAnalysisPage = page;
  const deep = page.deep_report || page.report || {};
  if (deep && (deep.anatomy || {}).open != null) {
    window.__afpLastDeepReport = {
      anatomy: deep.anatomy,
      patterns: deep.patterns,
      pattern_context: deep.pattern_context,
      market_structure: deep.market_structure,
      liquidity: deep.liquidity,
      smart_money: deep.smart_money,
      technical: deep.technical,
      multi_timeframe: deep.multi_timeframe,
      futures_intel: deep.futures_intel,
      futures_data: deep.futures_data,
      spot_trade_freq: deep.spot_trade_freq,
      special_signals: deep.special_signals,
      liquidation_heatmap: deep.liquidation_heatmap,
      data_quality: deep.data_quality,
      ai_score: deep.ai_score || deep.scoring,
      confirmations: deep.confirmations,
      decision: deep.decision,
      setup_score: deep.setup_score,
      classification: deep.classification,
      classification_label: deep.classification_label,
    };
  }
}

async function refreshAnalysisPage() {
  const sym = window.__afpSelected || "";
  const base = sym ? `symbol=${encodeURIComponent(sym)}&` : "";
  if ($("aaFindings")) {
    $("aaFindings").innerHTML = "<li>Loading analysis…</li>";
  }
  try {
    // Cached-first (fast) — fills all panels including Step 3.x / 4.x deep boxes
    const page = await api(`/api/analysis?${base}refresh=false`);
    _rememberAnalysisPage(page);
    const st = _analysisStateFromPage(page, sym);
    window.__afpSelected = st.selected;
    renderAiAnalysis(st);
    renderDetail(st);
    // Background recompute only when cache is stale / empty anatomy
    const empty = !(page.deep_report && (page.deep_report.anatomy || {}).open != null)
      && !(page.candle_inspector && (page.candle_inspector.ohlcv || {}).open != null);
    if (page.stale || empty || page.ok === false) {
      const page2 = await api(`/api/analysis?${base}refresh=true`);
      _rememberAnalysisPage(page2);
      const st2 = _analysisStateFromPage(page2, sym);
      renderAiAnalysis(st2);
      renderDetail(st2);
    }
  } catch (e) {
    if ($("aaFindings")) {
      $("aaFindings").innerHTML = `<li>Analysis failed · ${e.message || e}</li>`;
    }
  }
}

/** Normalize any coin / TV symbol → bare USDT-M pair e.g. BTCUSDT */
function toBinancePair(symbol) {
  let s = String(symbol || "BTCUSDT").trim().toUpperCase();
  // Strip TV forms: BINANCE:BTCUSDT.P · BINANCE:BTCUSDTPERP · already-converted garbage
  s = s.replace(/^BINANCE:/, "");
  s = s.replace(/\.P$/, "").replace(/PERP$/, "");
  s = s.replace(/[^A-Z0-9]/g, "");
  // Undo mangled remount: BINANCEBTCUSDTP / BINANCEBTCUSDTPUSDT
  s = s.replace(/^BINANCE/, "");
  s = s.replace(/PUSDT$/, "USDT"); // BTCUSDTPUSDT → BTCUSDT
  s = s.replace(/USDTP$/, "USDT"); // BTCUSDTP → BTCUSDT
  if (!s.endsWith("USDT")) s = `${s}USDT`;
  // Collapse accidental double USDT
  s = s.replace(/USDTUSDT$/, "USDT");
  if (!/^[A-Z0-9]+USDT$/.test(s) || s === "USDT") s = "BTCUSDT";
  return s;
}

function toTvSymbol(symbol) {
  return `BINANCE:${toBinancePair(symbol)}.P`;
}

function fromTvSymbol(symbol) {
  if (!symbol) return "";
  return toBinancePair(symbol);
}

function mountTradingView(symbol) {
  const host = $("tvChart");
  if (!host || typeof TradingView === "undefined") return;
  const pair = toBinancePair(symbol);
  const sym = `BINANCE:${pair}.P`;
  if (tvWidget && tvSymbol === sym && host.querySelector("iframe")) return;
  tvSymbol = sym;
  window.__afpSelected = pair;
  host.innerHTML = "";
  tvWidget = new TradingView.widget({
    container_id: "tvChart",
    symbol: sym,
    interval: "15",
    timezone: "Etc/UTC",
    theme: "light",
    style: "1",
    locale: "en",
    toolbar_bg: "#ffffff",
    enable_publishing: false,
    hide_top_toolbar: false,
    hide_legend: false,
    save_image: false,
    withdateranges: true,
    allow_symbol_change: true,
    details: true,
    calendar: false,
    studies: ["Volume@tv-basicstudies"],
    width: "100%",
    height: 520,
  });
}

async function api(path, opts = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  if (token) headers["X-Session-Token"] = token;
  const res = await fetch(path, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    if (detail && typeof detail === "object") {
      const err = new Error(detail.error || detail.detail || res.statusText);
      err.payload = detail;
      err.status = res.status;
      throw err;
    }
    throw new Error(typeof detail === "string" ? detail : res.statusText);
  }
  return data;
}

function drawChart(_klines, detail) {
  const sym =
    (detail && detail.report && detail.report.symbol) ||
    (window.__afpSelected || "") ||
    "BTCUSDT";
  mountTradingView(sym);
}

function _resizeLiveCharts() {
  Object.values(_liveCharts).forEach((slot) => {
    const host = $(slot.hostId);
    if (!slot.chart || !host) return;
    const w = host.clientWidth || host.offsetWidth || 640;
    if (w > 40) slot.chart.applyOptions({ width: w });
    try { slot.chart.timeScale().fitContent(); } catch (_) {}
  });
}

function _clearChartLines(slot) {
  if (!slot.series) return;
  (slot.lines || []).forEach((ln) => {
    try { slot.series.removePriceLine(ln); } catch (_) {}
  });
  slot.lines = [];
}

function _ensureLiveChart(slotKey) {
  const slot = _liveCharts[slotKey];
  if (!slot) return null;
  const host = $(slot.hostId);
  if (!host) return null;
  if (typeof LightweightCharts === "undefined") {
    host.innerHTML = "<p class='muted' style='padding:1rem'>Chart library failed to load</p>";
    return null;
  }
  if (slot.chart) return slot.chart;
  host.innerHTML = "";
  const w = Math.max(host.clientWidth || host.offsetWidth || 640, 320);
  slot.chart = LightweightCharts.createChart(host, {
    width: w,
    height: 420,
    layout: {
      background: { color: "#0f1419" },
      textColor: "#c7d0da",
    },
    grid: {
      vertLines: { color: "rgba(255,255,255,0.05)" },
      horzLines: { color: "rgba(255,255,255,0.05)" },
    },
    rightPriceScale: { borderColor: "rgba(255,255,255,0.12)" },
    timeScale: { borderColor: "rgba(255,255,255,0.12)", timeVisible: true, secondsVisible: false },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  });
  slot.series = slot.chart.addCandlestickSeries({
    upColor: "#26a69a",
    downColor: "#ef5350",
    borderVisible: false,
    wickUpColor: "#26a69a",
    wickDownColor: "#ef5350",
  });
  slot.lines = [];
  return slot.chart;
}

function _addChartLine(slot, price, color, title) {
  if (!slot.series || price == null || !Number.isFinite(Number(price))) return;
  const ln = slot.series.createPriceLine({
    price: Number(price),
    color,
    lineWidth: 2,
    lineStyle: LightweightCharts.LineStyle.Solid,
    axisLabelVisible: true,
    title,
  });
  slot.lines.push(ln);
}

function _renderChartHud(slot, page, ov) {
  const hud = $(slot.hudId);
  if (!hud) return;
  const sr = page.signal_ready || {};
  const decision = String(ov.decision || sr.decision || (page.header || {}).decision || "WAIT").toUpperCase();
  const ready = !!(sr.ready || ov.should_trade);
  const score = sr.setup_score ?? ov.setup_score ?? (page.header || {}).setup_score;
  const pills = [];
  pills.push(`<span class="hud-pill ${decision.toLowerCase()} ${ready ? "ready" : "wait"}">${ready ? "READY" : "WATCH"} · ${decision}</span>`);
  if (score != null) pills.push(`<span class="hud-pill muted">Score ${Number(score).toFixed(0)}</span>`);
  if (ov.structure_event) {
    pills.push(`<span class="hud-pill muted">${String(ov.structure_event).replace(/_/g, " ")}</span>`);
  }
  if (ov.zone && ov.zone !== "unknown") {
    pills.push(`<span class="hud-pill muted">Zone ${ov.zone}</span>`);
  }
  const gates = ov.gates || {};
  pills.push(
    `<span class="hud-pill muted">PB ${gates.pullback_zone ? "✓" : "○"} · Fade ${gates.pressure_fade ? "✓" : "○"} · Candle ${gates.candle_confirm ? "✓" : "○"}</span>`
  );
  (ov.findings || []).slice(0, 2).forEach((f) => {
    pills.push(`<span class="hud-pill muted">${String(f).slice(0, 48)}</span>`);
  });
  hud.innerHTML = pills.join("");
}

function _paintLiveChart(slotKey, page) {
  const slot = _liveCharts[slotKey];
  if (!slot || !$(slot.hostId)) return;
  if (!_ensureLiveChart(slotKey) || !slot.series) return;

  const live = page.live_chart || {};
  const bars = live.bars || [];
  const ov = live.overlays || {};
  const sym = live.symbol || (page.header || {}).symbol || "";
  slot.symbol = sym;
  _clearChartLines(slot);

  if (!bars.length) {
    slot.series.setData([]);
    try { slot.series.setMarkers([]); } catch (_) {}
    if ($(slot.metaId)) {
      $(slot.metaId).textContent = "No candle bars yet — select a coin / open Analysis";
    }
    if ($(slot.legendId)) $(slot.legendId).textContent = "";
    if ($(slot.hudId)) {
      $(slot.hudId).innerHTML = `<span class="hud-pill wait">No candles · refresh analysis</span>`;
    }
    return;
  }

  const data = bars.map((b) => ({
    time: b.time,
    open: Number(b.open),
    high: Number(b.high),
    low: Number(b.low),
    close: Number(b.close),
  }));
  slot.series.setData(data);

  const decision = String(
    ov.decision || (page.signal_ready || {}).decision || (page.header || {}).decision || "WAIT"
  ).toUpperCase();
  const entryColor = decision === "SHORT" ? "#ef5350" : decision === "LONG" ? "#26a69a" : "#9aa5b1";
  // Always show last price as reference analysis level
  const lastPx = ov.last_close != null ? ov.last_close : data[data.length - 1].close;
  if (ov.entry != null) _addChartLine(slot, ov.entry, entryColor, "Entry");
  else if (lastPx != null) _addChartLine(slot, lastPx, "#6b7785", "Last");
  if (ov.stop != null) _addChartLine(slot, ov.stop, "#f0b429", "SL");
  (ov.take_profits || []).forEach((tp) => {
    if (tp && tp.price != null) _addChartLine(slot, tp.price, "#4c8bf5", tp.label || "TP");
  });
  (ov.emas || []).slice(0, 2).forEach((e) => {
    if (e && e.price != null) _addChartLine(slot, e.price, "#9aa5b1", e.label || "EMA");
  });

  // Structure / decision marker on last candle
  const last = data[data.length - 1];
  const markerText = (ov.marker_text || decision || "AI").slice(0, 28);
  try {
    slot.series.setMarkers([
      {
        time: last.time,
        position: decision === "SHORT" ? "aboveBar" : "belowBar",
        color: entryColor,
        shape: decision === "SHORT" ? "arrowDown" : decision === "LONG" ? "arrowUp" : "circle",
        text: markerText,
      },
    ]);
  } catch (_) {}

  try { slot.chart.timeScale().fitContent(); } catch (_) {}
  _renderChartHud(slot, page, ov);

  const ready = (page.signal_ready || {}).ready || ov.should_trade;
  if ($(slot.metaId)) {
    $(slot.metaId).textContent =
      `${sym || "—"} · ${live.timeframe || "15m"} · ${bars.length} bars · ${live.source || "klines"}` +
      (ready ? " · SIGNAL READY" : " · watching");
  }
  if ($(slot.legendId)) {
    const bits = [];
    if (ov.entry != null) bits.push(`Entry ${ov.entry}`);
    else if (lastPx != null) bits.push(`Last ${lastPx}`);
    if (ov.stop != null) bits.push(`SL ${ov.stop}`);
    (ov.take_profits || []).forEach((tp) => bits.push(`${tp.label} ${tp.price}`));
    (ov.emas || []).slice(0, 1).forEach((e) => bits.push(`${e.label} ${e.price}`));
    if (ov.zone) bits.push(`zone ${ov.zone}`);
    if (ov.structure_event) bits.push(String(ov.structure_event).replace(/_/g, " "));
    if (ov.near_supply) bits.push("near supply");
    if (ov.near_demand) bits.push("near demand");
    $(slot.legendId).textContent = bits.join(" · ") || "Analysis levels loading…";
  }
}

function renderLiveAnalysisChart(page) {
  _paintLiveChart("aa", page);
  _paintLiveChart("mkt", page);
  setTimeout(() => _resizeLiveCharts(), 30);
}

window.addEventListener("resize", () => _resizeLiveCharts());

function renderSignalReady(page) {
  const sr = page.signal_ready || {};
  const steps = sr.steps || [];
  const summary = $("aaSignalReadySummary");
  const list = $("aaSignalReadySteps");
  const rule = $("aaSignalReadyRule");
  if (summary) {
    summary.textContent = sr.summary || "—";
    summary.className = `signal-ready-summary ${sr.ready ? "ready" : "wait"}`;
  }
  if (list) {
    list.innerHTML = steps.length
      ? steps
          .map(
            (s) =>
              `<li class="${s.ok ? "ok" : "fail"}"><span>${s.label}</span>` +
              (s.detail ? ` <span class="sr-detail">· ${s.detail}</span>` : "") +
              `</li>`
          )
          .join("")
      : "<li class='fail'>No pipeline data</li>";
  }
  if (rule) rule.textContent = sr.rule || "";

  const marketCard = $("marketSignalReady");
  if (marketCard) {
    const h = page.header || {};
    const sym = h.symbol || page.live_chart?.symbol || window.__afpSelected || "—";
    if (sr.ready) {
      marketCard.innerHTML =
        `<strong>${sym} signal READY · ${sr.decision}</strong><br/>` +
        `${sr.passed}/${sr.total} gates · score ${sr.setup_score ?? "—"} · open Analysis for live overlay chart`;
    } else {
      const missing = steps.filter((s) => !s.ok).slice(0, 4).map((s) => s.label);
      marketCard.innerHTML =
        `<strong>${sym} not ready</strong> · ${sr.passed || 0}/${sr.total || 0} gates<br/>` +
        (missing.length ? `Waiting: ${missing.join(" · ")}` : (sr.summary || "Select a coin")) +
        ` · <em>Analysis page = live chart + full checklist</em>`;
    }
  }
}

function renderWatch(list, selected) {
  const ul = $("watch");
  ul.innerHTML = "";
  // Top-100 volume universe stays intact; display order = highest setup score first
  const ordered = [...(list || [])].sort((a, b) => {
    const sa = Number(a.setup_score ?? a.score ?? 0);
    const sb = Number(b.setup_score ?? b.score ?? 0);
    if (sb !== sa) return sb - sa;
    const ta = a.should_trade || a.selected_for_trade ? 1 : 0;
    const tb = b.should_trade || b.selected_for_trade ? 1 : 0;
    if (tb !== ta) return tb - ta;
    return Number(b.quote_volume || 0) - Number(a.quote_volume || 0);
  });
  ordered.forEach((w) => {
    const li = document.createElement("li");
    if (w.symbol === selected) li.classList.add("active");
    // ★ only for deep-confirmed trade signals — never provisional light bias
    const realTrade = (w.selected_for_trade || w.should_trade) && !w.provisional_setup;
    const tradeTag = realTrade ? " ★" : "";
    const filt = w.filter_passed === false ? " · filt✗" : w.filter_passed ? " · filt✓" : "";
    const soft = w.watchlist_soft_fill ? " · soft" : w.provisional_setup ? " · bias" : "";
    // Show setup score (entry floor 70) — never priority, which was misread as "high score"
    const setup = Number(w.setup_score ?? w.score ?? 0);
    li.innerHTML = `<span>${w.symbol}${tradeTag}${filt}${soft}</span><span><span class="tag ${w.decision}">${w.decision}</span> ${setup.toFixed(0)}</span>`;
    li.onclick = async () => {
      window.__afpSelected = w.symbol;
      await api("/api/select", { method: "POST", body: JSON.stringify({ symbol: w.symbol }) });
      await refresh();
      // Load live chart + signal-ready checklist for this coin
      refreshAnalysisPage().catch(() => {});
    };
    ul.appendChild(li);
  });
}

function renderTradeCandidates(list, selected) {
  const ul = $("tradeList");
  if (!ul) return;
  ul.innerHTML = "";
  // Drop provisional light-scan fakes (score bias without pullback+confirm)
  const rows = (list || []).filter(
    (w) => w && !w.provisional_setup && (w.should_trade || w.selected_for_trade)
  );
  if (!rows.length) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "Idle — no confirmed trade signal (pullback+confirm required)";
    ul.appendChild(li);
    return;
  }
  rows.forEach((w) => {
    const li = document.createElement("li");
    if (w.symbol === selected) li.classList.add("active");
    const setup = Number(w.setup_score ?? w.score ?? 0);
    li.innerHTML = `<span>${w.symbol}</span><span><span class="tag ${w.decision}">${w.decision}</span> ${setup.toFixed(0)}</span>`;
    li.onclick = async () => {
      window.__afpSelected = w.symbol;
      await api("/api/select", { method: "POST", body: JSON.stringify({ symbol: w.symbol }) });
      await refresh();
      refreshAnalysisPage().catch(() => {});
    };
    ul.appendChild(li);
  });
}

function renderGateIntelligence(page, report, td, detail) {
  const gi =
    page.gate_intelligence
    || (td && td.gate_intelligence)
    || (report && report.gate_intelligence)
    || (detail && detail.gate_intelligence)
    || {};
  const board = gi.board || gi.gates || [];
  const sym = gi.symbol || (td && td.symbol) || (report && report.symbol) || "—";
  const side = gi.side || (td && td.decision) || "—";
  const score =
    gi.setup_score != null
      ? `${Number(gi.setup_score).toFixed(1)}/100`
      : "—";
  if ($("gateIntelHead")) {
    $("gateIntelHead").textContent =
      `${sym} — ${side} · ${score} · rule ${gi.rule_version || "—"}`;
  }
  if ($("gateIntelBoard")) {
    $("gateIntelBoard").innerHTML = board.length
      ? board
          .map((g) => {
            const st = String(g.status || "N/A").toUpperCase();
            const stCls =
              st === "PASS"
                ? "gate-pass"
                : st === "FAIL"
                  ? "gate-fail"
                  : st === "WAIT"
                    ? "gate-wait"
                    : "gate-na";
            const msg = g.message ? `<span class="gate-msg">${g.message}</span>` : "";
            const block = g.blocking ? " gate-blocking" : "";
            return `<div class="gate-row${block}">
              <span class="gate-label">${g.label || g.id}</span>
              <strong class="gate-status ${stCls}">${st}</strong>
              ${msg}
            </div>`;
          })
          .join("")
      : `<div class="gate-row"><span class="gate-label">No gate board yet</span><strong class="gate-status gate-na">—</strong></div>`;
  }
  if ($("gateIntelFinal")) {
    $("gateIntelFinal").textContent =
      gi.final_message
      || (gi.blocking_gate
        ? `WAIT — blocked by ${gi.blocking_gate}`
        : "");
  }
  if ($("gateIntelNote")) {
    $("gateIntelNote").textContent =
      gi.note
      || "Gate Intelligence · PASS/FAIL with data + rule version · never auto-changes thresholds";
  }
}

function renderDetail(state) {
  const d = state.detail;
  window.__afpSelected = state.selected || "";
  if ($("symTitle")) $("symTitle").textContent = state.selected || "Select a coin";
  if (!d) {
    if ($("decision")) $("decision").textContent = "Waiting for first scan…";
    if ($("confirms")) $("confirms").innerHTML = "";
    if ($("detail")) $("detail").textContent = "";
    mountTradingView(state.selected || "BTCUSDT");
    return;
  }
  // Prefer Analysis deep_report (full Step 3–5 fields). Slim /api/state.detail
  // alone was why OHLC/tech/MTF/futures showed "—". Keep last /api/analysis
  // page across state polls so panels stay filled.
  const page =
    state.ai_analysis ||
    window.__afpAnalysisPage ||
    {};
  const deep = page.deep_report || {};
  const slim = d.report || {};
  const cached = window.__afpLastDeepReport || {};
  const mappedAnatomy = () => {
    const o = (page.candle_inspector || {}).ohlcv || {};
    const bw = (page.candle_inspector || {}).body_wick_pct || {};
    if (o.open == null) return null;
    return {
      open: o.open,
      high: o.high,
      low: o.low,
      close: o.close,
      volume: o.volume,
      side: o.side,
      body: bw.body_pct,
      upper_wick: bw.upper_wick_pct,
      lower_wick: bw.lower_wick_pct,
      range: bw.range,
    };
  };
  const r = {
    ...slim,
    ...deep,
    anatomy: deep.anatomy || slim.anatomy || mappedAnatomy() || {},
    patterns:
      (deep.patterns && deep.patterns.length ? deep.patterns : null) ||
      slim.patterns ||
      ((page.candle_inspector || {}).pattern_detection || []).map((name) => ({
        name,
        side: "neutral",
      })),
    market_structure:
      deep.market_structure ||
      slim.market_structure ||
      ((page.market_structure_viewer || {}).bos_choch
        ? {
            bias: (page.market_structure_viewer.bos_choch || {}).bias,
            event: (page.market_structure_viewer.bos_choch || {}).event,
            flags: (page.market_structure_viewer.bos_choch || {}).flags,
            levels: {
              last_hh: (page.market_structure_viewer.swing_high_low || {}).swing_high,
              last_ll: (page.market_structure_viewer.swing_high_low || {}).swing_low,
            },
          }
        : {}),
    liquidity:
      deep.liquidity ||
      slim.liquidity ||
      {
        order_blocks: (page.market_structure_viewer || {}).order_blocks || [],
        fair_value_gaps: (page.market_structure_viewer || {}).fvg || [],
        buy_side_liquidity: ((page.market_structure_viewer || {}).liquidity_levels || {}).buy_side,
        sell_side_liquidity: ((page.market_structure_viewer || {}).liquidity_levels || {}).sell_side,
        premium_discount: ((page.market_structure_viewer || {}).liquidity_levels || {}).premium_discount,
        sweeps: ((page.market_structure_viewer || {}).liquidity_levels || {}).sweeps || [],
      },
    technical:
      (deep.technical && (deep.technical.indicators || {}).ema9 != null
        ? deep.technical
        : null) ||
      (slim.technical && (slim.technical.indicators || {}).ema9 != null
        ? slim.technical
        : null) ||
      cached.technical ||
      deep.technical ||
      slim.technical ||
      {},
    multi_timeframe:
      deep.multi_timeframe ||
      slim.multi_timeframe ||
      cached.multi_timeframe ||
      { classification: (page.multi_timeframe || {}).classification || {} },
    futures_intel:
      deep.futures_intel || slim.futures_intel || cached.futures_intel || {},
    futures_data:
      deep.futures_data || slim.futures_data || cached.futures_data || {},
    spot_trade_freq:
      deep.spot_trade_freq ||
      slim.spot_trade_freq ||
      cached.spot_trade_freq ||
      {},
    special_signals:
      deep.special_signals ||
      slim.special_signals ||
      cached.special_signals ||
      {},
    liquidation_heatmap:
      deep.liquidation_heatmap ||
      slim.liquidation_heatmap ||
      cached.liquidation_heatmap ||
      {},
    data_quality:
      deep.data_quality || slim.data_quality || cached.data_quality || {},
  };
  // Don't wipe filled deep panels with an empty slim poll
  const techOk = (r.technical && (r.technical.indicators || {}).ema9) != null;
  const futOk =
    (r.futures_data && (r.futures_data.open_interest || {}).open_interest) !=
      null ||
    (r.futures_intel && (r.futures_intel.oi || {}).open_interest) != null;
  if ((!techOk || !futOk || !(r.anatomy && r.anatomy.open != null)) && cached.anatomy) {
    Object.assign(r, {
      anatomy: r.anatomy && r.anatomy.open != null ? r.anatomy : cached.anatomy,
      patterns: (r.patterns && r.patterns.length ? r.patterns : null) || cached.patterns,
      pattern_context: r.pattern_context || cached.pattern_context,
      market_structure: r.market_structure || cached.market_structure,
      liquidity: r.liquidity || cached.liquidity,
      smart_money: r.smart_money || cached.smart_money,
      technical: techOk ? r.technical : cached.technical || r.technical,
      multi_timeframe: r.multi_timeframe || cached.multi_timeframe,
      futures_intel: r.futures_intel || cached.futures_intel,
      futures_data: futOk ? r.futures_data : cached.futures_data || r.futures_data,
      special_signals:
        Object.keys(r.special_signals || {}).length
          ? r.special_signals
          : cached.special_signals || r.special_signals,
      liquidation_heatmap:
        (r.liquidation_heatmap || {}).price != null
          ? r.liquidation_heatmap
          : cached.liquidation_heatmap || r.liquidation_heatmap,
      data_quality:
        Object.keys((r.data_quality || {}).sources || {}).length
          ? r.data_quality
          : cached.data_quality || r.data_quality,
    });
  }
  if (r.anatomy && r.anatomy.open != null) {
    window.__afpLastDeepReport = {
      anatomy: r.anatomy,
      patterns: r.patterns,
      pattern_context: r.pattern_context,
      market_structure: r.market_structure,
      liquidity: r.liquidity,
      technical: r.technical,
      multi_timeframe: r.multi_timeframe,
      futures_intel: r.futures_intel,
      futures_data: r.futures_data,
      special_signals: r.special_signals,
      liquidation_heatmap: r.liquidation_heatmap,
      data_quality: r.data_quality,
      smart_money: r.smart_money,
      ai_score: r.ai_score || r.scoring,
      confirmations: r.confirmations,
      decision: r.decision,
      setup_score: r.setup_score,
      classification: r.classification,
      classification_label: r.classification_label,
    };
  }
  const should = r.should_trade ? "SHOULD TRADE" : "watch/idle";
  const aiTot = r.setup_score ?? r.ai_score?.total ?? r.scoring?.total ?? r.score;
  const cls = r.classification_label || r.classification || "—";
  const rawP = r.raw_probability ?? r.model_prediction?.raw_probability;
  const calP = r.calibrated_probability ?? r.model_prediction?.calibrated_probability;
  const pBit =
    calP != null
      ? `calP ${(Number(calP) * 100).toFixed(0)}%`
      : rawP != null
        ? `rawP ${(Number(rawP) * 100).toFixed(0)}% (uncal)`
        : "P—";
  $("decision").textContent = `${r.decision} · ${cls} · AI ${Number(aiTot || 0).toFixed(1)} · ${pBit} · ${r.timeframe} · step ${r.step || "5.4"} · ${should}`;
  $("confirms").innerHTML = (r.confirmations || [])
    .map((c) => `<span class="${c.ok ? "ok" : ""}">${c.name}${c.ok ? " ✓" : ""}</span>`)
    .join("");
  const anatomy = r.anatomy || {};
  const patterns = r.patterns || [];
  const pc = r.pattern_context || {};
  if ($("anatomyBox")) {
    $("anatomyBox").innerHTML = _cells([
      ["Open", fmtPx(anatomy.open)],
      ["High", fmtPx(anatomy.high)],
      ["Low", fmtPx(anatomy.low)],
      ["Close", fmtPx(anatomy.close)],
      ["Body", fmtPx(anatomy.body, 8)],
      ["Upper Wick", fmtPx(anatomy.upper_wick, 8)],
      ["Lower Wick", fmtPx(anatomy.lower_wick, 8)],
      ["Range", fmtPx(anatomy.range, 8)],
      ["Volume", fmtVol(anatomy.volume)],
      ["Side", anatomy.side || "—", sideClass(anatomy.side)],
    ]);
  }
  if ($("patternBox")) {
    $("patternBox").innerHTML = patterns.length
      ? patterns
          .map(
            (p) =>
              `<span class="tag ${p.side === "bull" ? "LONG" : p.side === "bear" ? "SHORT" : "WAIT"}">${p.name}</span>`
          )
          .join(" ")
      : "<span class='muted'>No classic pattern on last closed candle</span>";
    if ($("patternNote")) {
      $("patternNote").textContent = pc.usable
        ? `Context OK · ${pc.bias} · score ${pc.score} · ${(pc.reasons || []).join(", ")}`
        : `Pattern alone never places · ${pc.reason || (pc.reasons || []).join(", ") || "waiting context"}`;
    }
  }
  const ms = r.market_structure || r.structure || {};
  const levels = ms.levels || {};
  const flags = ms.flags || {};
  if ($("structureBox")) {
    const ev =
      ms.event ||
      (flags.choch ? "CHoCH" : flags.bos ? "BOS" : null) ||
      "—";
    $("structureBox").innerHTML = _cells([
      ["Bias", ms.bias || "—", sideClass(ms.bias)],
      ["Regime", ms.regime || "—"],
      ["Event", String(ev).replace(/_/g, " "), sideClass(String(ev))],
      ["Trend", ms.trend_state || "—"],
      ["HH", fmtPx(levels.last_hh)],
      ["HL", fmtPx(levels.last_hl)],
      ["LH", fmtPx(levels.last_lh)],
      ["LL", fmtPx(levels.last_ll)],
      ["ATR", fmtPx(ms.atr, 8)],
      ["Labels", (ms.labels || []).slice(-6).join(" ") || "—"],
    ]);
  }
  if ($("structureNote")) {
    const bits = [];
    if (flags.bos) bits.push("BOS");
    if (flags.choch) bits.push("CHoCH");
    if (flags.trend_continuation) bits.push("continuation");
    if (flags.trend_reversal) bits.push("reversal");
    if (flags.range_market) bits.push("range");
    if (flags.consolidation) bits.push("consolidation");
    $("structureNote").textContent = bits.length
      ? `ATR-filtered · ${bits.join(" · ")}`
      : "ATR-filtered swings — waiting clear structure";
  }
  const liq = r.liquidity || (r.layers || {}).liquidity || {};
  const sm = r.smart_money || (r.layers || {}).smart_money || {};
  const sc = liq.structure_confirmation || sm.structure_confirmation || {};
  if ($("liqBox")) {
    $("liqBox").innerHTML = [
      ["BSL", (liq.buy_side_liquidity || sm.buy_side_liquidity || {}).level],
      ["SSL", (liq.sell_side_liquidity || sm.sell_side_liquidity || {}).level],
      ["EQH", (liq.equal_highs || []).slice(-2).join(", ") || "—"],
      ["EQL", (liq.equal_lows || []).slice(-2).join(", ") || "—"],
      ["Sweeps", (liq.sweeps || []).map((s) => s.side).join(", ") || "—"],
      ["OB", (liq.order_blocks || []).length],
      ["FVG", (liq.fair_value_gaps || []).filter((f) => f.unfilled).length],
      ["P/D", (liq.premium_discount || sm.premium_discount || {}).zone],
      ["Eligible", liq.entry_eligible ? "YES" : "NO"],
      ["Touch-only", liq.touch_only_blocked ? "BLOCKED" : "ok"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("liqNote")) {
    $("liqNote").textContent = sc.confirmed
      ? `Sweep + structure confirmed · ${(sc.reasons || []).join(", ")}`
      : `Level touch alone never places · ${(sc.reasons || ["waiting sweep+CHoCH/BOS"]).join(", ")}`;
  }
  const tech = r.technical || (r.layers || {}).technical || {};
  const ind = tech.indicators || {};
  const fs = tech.feature_selection || {};
  if ($("techBox")) {
    $("techBox").innerHTML = [
      ["EMA9", ind.ema9 != null ? Number(ind.ema9).toFixed(4) : "—"],
      ["EMA21", ind.ema21 != null ? Number(ind.ema21).toFixed(4) : "—"],
      ["EMA50", ind.ema50 != null ? Number(ind.ema50).toFixed(4) : "—"],
      ["EMA200", ind.ema200 != null ? Number(ind.ema200).toFixed(4) : "—"],
      ["RSI14", ind.rsi14 != null ? Number(ind.rsi14).toFixed(1) : "—"],
      ["MACD hist", ind.macd_hist != null ? Number(ind.macd_hist).toFixed(5) : "—"],
      ["ATR14", ind.atr14 != null ? Number(ind.atr14).toFixed(5) : "—"],
      ["VWAP", ind.vwap != null ? Number(ind.vwap).toFixed(4) : "—"],
      ["ADX", ind.adx != null ? Number(ind.adx).toFixed(1) : "—"],
      ["StochRSI", ind.stoch_rsi_k != null ? Number(ind.stoch_rsi_k).toFixed(1) : "—"],
      ["Vol MA", ind.rel_volume != null ? Number(ind.rel_volume).toFixed(2) + "x" : "—"],
      ["Tech bias", (tech.tech_score || {}).bias],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("techNote")) {
    const dropped = (fs.dropped_as_redundant || []).map((x) => x.feature).join(", ");
    $("techNote").textContent = dropped
      ? `Feature selection · kept ${(fs.selected || []).join(", ")} · dropped redundant: ${dropped}`
      : `Feature selection · kept ${(fs.selected || []).join(", ") || "—"} · correlated indicators count once`;
  }
  const mtf = r.multi_timeframe || (r.layers || {}).multi_timeframe || {};
  const mtfCls = mtf.classification || {};
  if ($("mtfBox")) {
    const rows = (mtf.readings || []).map((x) => [
      x.timeframe || "—",
      `${x.bias || "—"}${x.pullback ? " (pullback)" : ""}${x.structure_event ? " · " + x.structure_event : ""}`,
    ]);
    rows.push(["Opportunity", mtfCls.opportunity || "—"]);
    rows.push(["Alignment", mtfCls.alignment || "—"]);
    rows.push(["Risk class", mtfCls.risk_class || "—"]);
    rows.push(["Size mult", mtfCls.risk_size_mult != null ? mtfCls.risk_size_mult : "—"]);
    $("mtfBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("mtfNote")) {
    const narr = (mtfCls.narrative || []).join(" → ");
    $("mtfNote").textContent = mtfCls.counter_trend
      ? `Counter-trend · separate risk class · ${narr || "1D vs 4H conflict"}`
      : narr
        ? `MTF · ${narr}`
        : "Hierarchy 1D→4H→1H→15M→5M · aligned = standard · 1D≠4H = counter-trend risk";
  }
  if ($("risk") && mtfCls.risk_class) {
    $("risk").textContent =
      mtfCls.risk_class === "counter_trend_elevated"
        ? "Counter-Trend"
        : mtfCls.risk_class === "reduced_size"
          ? "Reduced"
          : mtfCls.risk_class === "standard"
            ? "Standard"
            : "Normal";
  }
  const fi = r.futures_intel || (r.layers || {}).futures_intel || {};
  const pageFi = page.futures_intelligence || {};
  const fd =
    r.futures_data ||
    (r.layers || {}).futures_data ||
    fi.fields ||
    {};
  if ($("futBox")) {
    const oi = fd.open_interest || fi.oi || {};
    const fund = fd.funding_rate || fi.funding || {};
    const ls = fd.long_short_ratio || fi.long_short_ratio || {};
    const taker = fd.taker_buy_sell || fi.taker_buy_sell || {};
    const cvd = fd.cvd || fi.cvd || {};
    const book = fd.order_book || fi.order_book || {};
    const basis = fd.basis || fi.basis || {};
    const liqs = fd.liquidations || fi.liquidations || {};
    const oiChart = pageFi.oi_chart || {};
    const fundHist = pageFi.funding_history || {};
    const lsPage = pageFi.long_short_ratio || {};
    const cvdPage = pageFi.cvd || {};
    const bookPage = pageFi.order_book_imbalance || {};
    const liqPage = ((pageFi.liquidation_data || {}).summary) || {};
    const oiVal =
      oi.open_interest != null
        ? oi.open_interest
        : oi.latest != null
          ? oi.latest
          : oiChart.latest;
    const oiDelta = oi.oi_change != null ? oi.oi_change : oiChart.change;
    const oiDir = oi.direction || oiChart.direction || "—";
    const fundPct =
      fund.last_funding_rate_pct != null
        ? fund.last_funding_rate_pct
        : fundHist.last_funding_rate != null
          ? Number(fundHist.last_funding_rate) * 100
          : fund.last_funding_rate != null
            ? Number(fund.last_funding_rate) * 100
            : null;
    const cvdVal =
      cvd.cvd != null ? cvd.cvd : cvd.value != null ? cvd.value : cvdPage.value;
    $("futBox").innerHTML = [
      ["OI", oiVal != null ? Number(oiVal).toFixed(2) : "—"],
      ["OI Δ", oiDelta != null ? Number(oiDelta).toFixed(2) : "—"],
      ["OI dir", oiDir],
      ["Funding %", fundPct != null ? Number(fundPct).toFixed(4) : "—"],
      ["Fund imb", fund.imbalance || "—"],
      ["L/S bias", ls.bias || lsPage.bias || "—"],
      [
        "L/S ratio",
        ((ls.global || {}).long_short_ratio) ??
          lsPage.ratio ??
          "—",
      ],
      ["Taker", taker.aggressor || "—"],
      ["CVD", cvdVal != null ? Number(cvdVal).toFixed(2) : "—"],
      ["Book", book.side || (bookPage.imbalance != null ? Number(bookPage.imbalance).toFixed(3) : "—")],
      ["Basis %", basis.basis_pct != null ? Number(basis.basis_pct).toFixed(4) : "—"],
      ["Liq", liqs.activity || liqs.status || liqPage.activity || liqPage.status || "—"],
      (() => {
        const stf = r.spot_trade_freq || (r.layers || {}).spot_trade_freq || {};
        const surge = stf.surge ? "SURGE" : "quiet";
        const ratio = stf.ratio != null ? `${Number(stf.ratio).toFixed(1)}x` : "—";
        const tps =
          stf.current_tps != null ? `${Number(stf.current_tps).toFixed(1)}/s` : "—";
        return ["Spot tape", `${surge} ${tps} (${ratio})`];
      })(),
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("futNote")) {
    const n = (fi.collected || []).length;
    $("futNote").textContent = n
      ? `Step 4.1 · collected ${n}/9 · ${fi.status || "ok"} · interval/select only`
      : "Step 4.1 Futures Data — OI · Funding · L/S · Taker · CVD · Book · Basis";
  }
  const sig =
    r.special_signals ||
    (r.layers || {}).special_signals ||
    fi.special_signals ||
    {};
  if ($("sigBox")) {
    const primary = sig.primary || {};
    const crowd = (sig.crowding_risks || []).join(", ") || "—";
    $("sigBox").innerHTML = [
      ["Price", sig.price_dir || primary.price_dir || "—"],
      ["OI", sig.oi_dir || primary.oi_dir || "—"],
      ["Condition", primary.condition || "—"],
      ["Read", primary.interpretation || "none"],
      ["Crowding", crowd],
      ["Places?", sig.places_trade || primary.places_trade ? "YES" : "NO (context only)"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("sigNote")) {
    $("sigNote").textContent = sig.note
      || "Step 4.2 · Price+OI / Funding crowding = context only · never alone LONG/SHORT";
  }
  const heat = r.liquidation_heatmap || (r.layers || {}).liquidation_heatmap || {};
  const heatEx = heat.example || {};
  const heatA = heat.assessment || {};
  const heatR = heat.reversal || {};
  if ($("heatBox")) {
    $("heatBox").innerHTML = [
      ["Price", heatEx.current_price ?? heat.price ?? "—"],
      ["Up zone", heatEx.upside_liquidity_zone ?? (heat.nearest_up || {}).price ?? "—"],
      ["Down zone", heatEx.downside_liquidity_zone ?? (heat.nearest_down || {}).price ?? "—"],
      ["Hunt dir", heatA.likely_direction || "—"],
      ["Sweep P", heatA.sweep_probability != null ? heatA.sweep_probability : "—"],
      ["Sweep seen", heatR.sweep_detected ? "YES" : "NO"],
      ["Reversal", heatR.reversal_ready ? "confirmed" : "waiting"],
      ["Real book?", (heat.data_quality || {}).is_real_exchange_liq_book ? "YES" : "NO (estimated)"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("heatNote")) {
    $("heatNote").textContent = heat.disclaimer
      || "Step 4.3 · Estimated/modelled heatmap ≠ full exchange liquidation order book";
  }
  const dq =
    r.data_quality ||
    (r.layers || {}).data_quality ||
    fi.data_quality ||
    {};
  if ($("dqBox")) {
    const srcs = dq.sources || {};
    const critical = dq.critical_sources || [];
    const srcVals = Object.keys(srcs).length
      ? Object.values(srcs)
      : Array.isArray(dq.source_list)
        ? dq.source_list
        : Object.values(dq.source_list || {});
    const upN = srcVals.filter(
      (s) => s && (s.api_availability === "up" || s.ok === true)
    ).length;
    const totalN =
      Object.keys(srcs).length ||
      (Array.isArray(dq.source_list)
        ? dq.source_list.length
        : Object.keys(dq.source_list || {}).length) ||
      0;
    const sample = critical[0]
      ? srcs[critical[0]] || {}
      : srcVals[0] || {};
    $("dqBox").innerHTML = [
      ["Cancel?", dq.cancel_signal || r.signal_cancelled ? "YES" : "NO"],
      ["Missing crit", (dq.missing_critical || []).join(", ") || "—"],
      ["Sources up", `${upN}/${totalN}`],
      ["Last upd", sample.last_updated_iso || "—"],
      ["API", sample.api_availability || (upN ? "up" : "—")],
      ["Delay s", sample.data_delay_sec != null ? sample.data_delay_sec : "—"],
      ["Reliability", sample.source_reliability != null ? sample.source_reliability : "—"],
      ["Fallback", sample.fallback_provider || sample.used_fallback || "—"],
      [
        "Invent fill?",
        dq.fills_missing_with_estimates || dq.fill_missing_with_estimates
          ? "YES"
          : "NO",
      ],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("dqNote")) {
    $("dqNote").textContent = dq.note
      || "Step 4.4 · Missing critical futures data → cancel signal · never invent fills";
  }
  const ai = r.ai_score || r.scoring || {};
  const cats = ai.categories || {};
  if ($("scoreBox")) {
    const rows = [
      ["AI Total", ai.total != null ? Number(ai.total).toFixed(1) : "—"],
      ["Confirm score", r.confirm_score != null ? Number(r.confirm_score).toFixed(1) : "—"],
      ["Weight type", ai.weight_type || "engineering_initial"],
      ["P&L proven?", ai.not_profitability_proven === false ? "YES" : "NO"],
    ];
    Object.values(cats).forEach((c) => {
      rows.push([
        `${c.label || "?"} (${c.weight})`,
        c.raw != null ? `${Number(c.raw).toFixed(0)} → ${Number(c.contribution).toFixed(1)}` : "—",
      ]);
    });
    $("scoreBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("scoreNote")) {
    $("scoreNote").textContent = ai.note
      || "Step 5.2 · Engineering weights (not profitability-proven) · trainable via OOS later";
  }
  const td = r.trade_decision || d.trade_decision || {};
  const tdOut = td.output || {
    symbol: td.symbol || r.symbol,
    decision: td.decision || r.decision,
    setup_score: td.setup_score ?? r.setup_score,
    market_trend: td.market_trend || r.market_trend,
    entry_confirmation: td.entry_confirmation ?? r.entry_confirmation,
    risk_reward: td.risk_reward ?? r.risk_reward,
    invalidation: td.invalidation ?? r.invalidation,
    reasons: td.reasons || r.reasons || [],
  };
  if ($("tdBox")) {
    $("tdBox").innerHTML = [
      ["Class", r.classification_label || td.classification_label || td.classification || "—"],
      ["Setup score", tdOut.setup_score != null ? Number(tdOut.setup_score).toFixed(1) : "—"],
      ["Trend", tdOut.market_trend || "—"],
      ["Entry conf", tdOut.entry_confirmation ? "YES" : "NO"],
      ["R:R", tdOut.risk_reward != null ? Number(tdOut.risk_reward).toFixed(2) : "—"],
      ["Invalidation", tdOut.invalidation != null ? tdOut.invalidation : "—"],
      ["Should trade", (td.should_trade ?? r.should_trade) ? "YES" : "NO"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("tdOutput")) {
    $("tdOutput").textContent = JSON.stringify(tdOut, null, 2);
  }
  if ($("tdNote")) {
    $("tdNote").textContent = td.note
      || "Step 5.3 · Initial thresholds pending backtest before live · output schema example shape";
  }
  renderGateIntelligence(page, r, td, d);
  const models = r.ai_models || {};
  const primary = r.model_prediction || models.primary || {};
  const mRule = (models.models || {}).rule_based || {};
  const mMl = (models.models || {}).machine_learning || {};
  const mEns = (models.models || {}).ensemble || {};
  if ($("modelBox")) {
    const calTxt =
      primary.calibrated_probability != null
        ? `${(Number(primary.calibrated_probability) * 100).toFixed(1)}%`
        : "unavailable (need history)";
    $("modelBox").innerHTML = [
      ["Rule raw P", mRule.raw_probability != null ? `${(Number(mRule.raw_probability) * 100).toFixed(1)}%` : "—"],
      ["ML raw P", mMl.raw_probability != null ? `${(Number(mMl.raw_probability) * 100).toFixed(1)}%` : "—"],
      ["Ensemble raw P", mEns.raw_probability != null ? `${(Number(mEns.raw_probability) * 100).toFixed(1)}%` : "—"],
      ["Calibrated P", calTxt],
      ["Calibrated?", primary.calibrated ? "YES" : "NO"],
      ["Win P = score?", "NO"],
      ["Ens decision", mEns.decision || primary.decision || "—"],
      ["ML trained?", mMl.trained ? "YES" : "engineering weights"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("modelNote")) {
    $("modelNote").textContent = models.note
      || "Step 5.4 · Rule + ML + Ensemble · calibrated P = historical bucket hit-rate · score ≠ win probability";
  }
  const ep = page.execution_plan || {};
  const sizing =
    d.position_sizing ||
    (d.risk || {}).sizing ||
    ep.position_sizing ||
    {};
  if ($("sizeBox")) {
    $("sizeBox").innerHTML = [
      ["Risk %", sizing.risk_per_trade_pct != null ? `${sizing.risk_per_trade_pct}%` : "—"],
      ["Risk $", sizing.risk_usdt != null ? `$${Number(sizing.risk_usdt).toFixed(2)}` : "—"],
      ["Stop dist", sizing.stop_distance != null ? sizing.stop_distance : "—"],
      ["Qty", sizing.qty != null ? sizing.qty : "—"],
      ["Notional", sizing.notional != null ? `$${Number(sizing.notional).toFixed(2)}` : "—"],
      ["Margin", sizing.margin_usdt != null ? `$${Number(sizing.margin_usdt).toFixed(2)}` : "—"],
      ["Leverage", sizing.leverage != null ? `${sizing.leverage}x` : "—"],
      ["Lev↑ risk?", sizing.leverage_increases_risk ? "YES" : "NO"],
    ]
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("sizeNote")) {
    $("sizeNote").textContent = sizing.note
      || "Step 6.1 · Paper default 0.5% risk/trade · size from stop-loss dollar risk · leverage does not raise risk";
  }
  const me = d.multi_entry || ep.multi_entry || {};
  const nextE = d.next_entry || ep.next_entry || {};
  if ($("meBox")) {
    const rows = [
      ["Budget $", me.total_risk_budget_usdt != null ? `$${Number(me.total_risk_budget_usdt).toFixed(2)}` : "—"],
      ["Committed $", me.committed_risk_usdt != null ? `$${Number(me.committed_risk_usdt).toFixed(2)}` : "—"],
      ["Remaining $", me.remaining_risk_usdt != null ? `$${Number(me.remaining_risk_usdt).toFixed(2)}` : "—"],
      ["Next leg", nextE.label || "—"],
      ["Next risk $", nextE.risk_usdt != null ? `$${Number(nextE.risk_usdt).toFixed(2)}` : "—"],
      ["Fills guaranteed?", me.fills_guaranteed ? "YES" : "NO"],
    ];
    (me.entries || []).forEach((e) => {
      rows.push([
        `${e.label} ${e.allocation_pct}%`,
        `${e.status || "pending"} @ ${e.filled_price ?? e.price ?? "—"}`,
      ]);
    });
    $("meBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("meNote")) {
    $("meNote").textContent = me.note
      || "Step 6.2 · E1 40% / E2 35% / E3 25% · remaining risk recalculated before each entry · fills not guaranteed";
  }
  const mtp = d.multi_tp || ep.multi_tp || {};
  if ($("mtpBox")) {
    const rows = [
      ["Entry", mtp.entry != null ? mtp.entry : "—"],
      ["Remaining qty", mtp.remaining_qty != null ? mtp.remaining_qty : "—"],
      ["Realized PnL", mtp.realized_pnl != null ? `$${Number(mtp.realized_pnl).toFixed(4)}` : "—"],
      ["Remaining risk $", mtp.remaining_risk_usdt != null ? `$${Number(mtp.remaining_risk_usdt).toFixed(2)}` : "—"],
      ["Stop", mtp.stop_loss != null ? mtp.stop_loss : "—"],
      ["Closed?", mtp.closed ? "YES" : "NO"],
    ];
    (mtp.targets || []).forEach((t) => {
      rows.push([
        `${t.label} ${t.exit_pct}%`,
        `${t.status || "pending"} @ ${t.filled_price ?? t.price ?? "—"}`,
      ]);
    });
    $("mtpBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("mtpNote")) {
    $("mtpNote").textContent = mtp.note
      || "Step 6.3 · TP hit → partial close · realized PnL · remaining risk recalc · SL adjust (BE after TP1, trail after)";
  }
  const slm = d.stop_mgmt || ep.stop_mgmt || {};
  const prot = slm.protective_order || {};
  if ($("slBox")) {
    const rows = [
      ["Effective SL", slm.effective_stop != null ? slm.effective_stop : "—"],
      ["Structural", slm.initial_structural_sl != null ? slm.initial_structural_sl : "—"],
      ["ATR validated", (slm.atr_validation || {}).validated_stop != null ? (slm.atr_validation || {}).validated_stop : "—"],
      ["BE armed?", slm.break_even_armed ? "YES" : "NO"],
      ["Trailing", slm.trailing_active ? (slm.trailing_stop ?? "on") : "off"],
      ["Emergency", slm.emergency_stop != null ? slm.emergency_stop : "—"],
      ["Protective order", prot.order_id || "—"],
      ["Sync qty", prot.quantity != null ? prot.quantity : "—"],
      ["Order sync?", slm.order_sync_required !== false ? "REQUIRED" : "no"],
    ];
    $("slBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("slNote")) {
    $("slNote").textContent = slm.note
      || "Step 6.4 · Multi-SL = management rules · single synced protective stop · no double-close";
  }
  const safe = d.execution_safety || ep.execution_safety || {};
  const safeChecks = safe.checks || safe.checks_passed || [];
  if ($("safeBox")) {
    const rows = [
      ["Confirm required?", safe.confirmation_required !== false ? "YES" : "no"],
      ["Assumed success?", safe.assumed_success ? "YES" : "NO"],
      ["Confirmed", safe.confirmed ? "YES" : (safe.confirmed === false ? "NO" : "—")],
      ["Preflight", safe.preflight_ok || safe.ok ? "ok" : (safe.failed ? "blocked" : "—")],
    ];
    const checkNames = Array.isArray(safeChecks)
      ? safeChecks
      : Object.keys(safe.checks || {});
    if (safe.checks && !Array.isArray(safe.checks)) {
      Object.entries(safe.checks).forEach(([k, v]) => {
        rows.push([k, v && v.ok ? "PASS" : (v && v.error) || "—"]);
      });
    } else {
      checkNames.forEach((k) => rows.push([k, "gated"]));
    }
    $("safeBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("safeNote")) {
    $("safeNote").textContent = safe.note
      || "Step 6.5 · Preflight 9 checks · no success without exchange confirmation";
  }
  const rec = d.position_recovery || state.position_recovery || {};
  if ($("recBox")) {
    const rows = [
      ["Ready?", rec.ready ? "YES" : "NO"],
      ["Recovering?", rec.recovering ? "YES" : "NO"],
      ["New trades", state.new_trades_allowed === false || rec.new_trades_blocked ? "BLOCKED" : "allowed"],
      ["Block reason", rec.block_reason || "—"],
      ["WS connected", rec.ws_connected === false ? "NO" : "yes"],
      ["Tracked order ids", rec.seen_client_order_ids != null ? rec.seen_client_order_ids : "—"],
    ];
    $("recBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("recNote")) {
    $("recNote").textContent = rec.note
      || "Step 6.6 · On restart/disconnect: reload positions · sync orders · missing protective · no duplicate · block until ready";
  }
  const cc = state.control_center || {};
  if ($("ccBox")) {
    const scan = cc.ai_scanner_status || {};
    const ws = cc.websocket_status || {};
    const api = cc.exchange_api_status || {};
    const risk = cc.current_risk_status || {};
    const rows = [
      ["Total balance", cc.total_account_balance],
      ["Available", cc.available_balance],
      ["Used margin", cc.used_margin],
      ["Unrealized", cc.unrealized_pnl],
      ["Realized", cc.realized_pnl],
      ["Daily P/L", cc.daily_profit_loss],
      ["Weekly P/L", cc.weekly_profit_loss],
      ["Monthly P/L", cc.monthly_profit_loss],
      ["Positions", cc.active_positions],
      ["Orders", cc.open_orders],
      ["Scanner", scan.status],
      ["WebSocket", ws.status],
      ["Exchange API", api.status],
      ["Risk", risk.status],
      ["Hidden from admin?", cc.hidden_from_admin ? "YES" : "NO"],
    ];
    $("ccBox").innerHTML = rows
      .map(([k, v]) => `<div><span>${k}</span><strong>${v ?? "—"}</strong></div>`)
      .join("");
  }
  if ($("ccPanelNote")) {
    $("ccPanelNote").textContent = cc.note
      || "Step 7.1 · Control Center KPIs always on first page · Analysis Engine decisions not hidden";
  }
  const aa = state.ai_analysis || {};
  if ($("aaBox") && !aa.header) {
    // keep renderAiAnalysis as source of truth when present
  }
  $("detail").textContent = JSON.stringify(
    {
      engine: d.engine,
      trigger: d.trigger,
      legacy: d.legacy,
      control_center: cc,
      ai_analysis: aa,
      live_trading: state.live_trading,
      strategy_management: state.strategy_management,
      strategy_match: d.strategy_match || r.strategy_match,
      layers: d.layers_present,
      anatomy,
      patterns,
      pattern_context: pc,
      market_structure: ms,
      liquidity: liq,
      smart_money: sm,
      technical: tech,
      multi_timeframe: mtf,
      futures_intel: fi,
      futures_data: fd,
      special_signals: sig,
      liquidation_heatmap: heat,
      data_quality: dq,
      ai_score: ai,
      trade_decision: tdOut,
      classification: r.classification,
      ai_models: {
        primary,
        rule: mRule,
        ml: mMl,
        ensemble: mEns,
        calibration: models.calibration,
      },
      confirm_score: r.confirm_score,
      signal_cancelled: r.signal_cancelled,
      risk_class: r.risk_class,
      reasons: r.reasons,
      structure: r.structure,
      momentum: r.momentum,
      volume: r.volume,
      order_flow: (r.layers || {}).order_flow,
      risk: d.risk,
      position_sizing: sizing,
      multi_entry: me,
      next_entry: nextE,
      multi_tp: mtp,
      stop_mgmt: slm,
      execution_safety: safe,
      position_recovery: rec,
      plan: d.plan,
      rules: r.rules,
    },
    null,
    2
  );
  drawChart(state.klines, d);
}

function money(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  const s = `$${n.toFixed(2)}`;
  return s;
}

function pnlClass(v) {
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return "";
  return n > 0 ? "pos" : "neg";
}

function setCcMoney(id, v) {
  const el = $(id);
  if (!el) return;
  el.textContent = money(v);
  el.className = pnlClass(v);
}

function fmtPx(v, maxDigits = 6) {
  if (v == null || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  const abs = Math.abs(n);
  if (abs === 0) return "0";
  let d = 4;
  if (abs >= 1000) d = 2;
  else if (abs >= 1) d = 4;
  else if (abs >= 0.01) d = 5;
  else d = Math.min(Math.max(maxDigits, 6), 8);
  return n.toFixed(d);
}

function fmtVol(v) {
  if (v == null || v === "") return "—";
  const n = Number(v);
  if (Number.isNaN(n)) return String(v);
  if (Math.abs(n) >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (Math.abs(n) >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(Math.round(n));
}

function sideClass(side) {
  const s = String(side || "").toLowerCase();
  if (s.includes("bull") || s === "long" || s === "up") return "bull";
  if (s.includes("bear") || s === "short" || s === "down") return "bear";
  return "neutral";
}

function _cells(rows) {
  return rows
    .map(([k, v, cls]) => {
      const val = v == null || v === "" ? "—" : v;
      const c = cls ? ` class="${cls}"` : "";
      return `<div class="aa-metric"><span>${k}</span><strong${c}>${val}</strong></div>`;
    })
    .join("");
}

function _listBlock(title, items) {
  const lis = (items || []).map((x) => `<li>${x}</li>`).join("") || "<li>—</li>";
  return `<article><h4>${title}</h4><ul>${lis}</ul></article>`;
}

function _structureItemCard(kind, item) {
  if (!item || typeof item !== "object") {
    return `<li class="aa-struct-item muted">${item ?? "—"}</li>`;
  }
  const side = item.side || item.bias || item.direction || "—";
  const sc = sideClass(side);
  const top = item.top ?? item.high ?? item.price;
  const bottom = item.bottom ?? item.low;
  const mid = item.mid;
  const idx = item.index != null ? `#${item.index}` : "";
  const fill =
    item.unfilled === true ? "unfilled" : item.unfilled === false ? "filled" : "";
  const bits = [];
  if (top != null && bottom != null) bits.push(`${fmtPx(bottom)} → ${fmtPx(top)}`);
  else if (top != null) bits.push(fmtPx(top));
  if (mid != null) bits.push(`mid ${fmtPx(mid)}`);
  if (item.kind) bits.push(item.kind);
  if (fill) bits.push(fill);
  if (idx) bits.push(idx);
  return `<li class="aa-struct-item ${sc}">
    <span class="aa-side ${sc}">${side}</span>
    <span class="aa-struct-meta">${bits.join(" · ") || "—"}</span>
  </li>`;
}

function _renderStructureColumn(title, rowsHtml, emptyText) {
  return `<div class="aa-struct-col">
    <div class="aa-struct-col-head">${title}</div>
    <ul class="aa-struct-list">${rowsHtml || `<li class="aa-struct-item muted">${emptyText || "None"}</li>`}</ul>
  </div>`;
}

async function ltClose(id) {
  if (!confirm(`Manual close position ${id}?`)) return;
  const r = await api("/api/live-trading/close", {
    method: "POST",
    body: JSON.stringify({ position_id: id }),
  });
  alert(r.ok ? `Closed @ mark ${r.mark_price}` : r.error || "close failed");
  await refresh();
}

async function ltPartial(id) {
  const pctEl = $(`ltPct-${id}`);
  const qtyEl = $(`ltQty-${id}`);
  const pct = pctEl && pctEl.value ? Number(pctEl.value) : null;
  const qty = qtyEl && qtyEl.value ? Number(qtyEl.value) : null;
  if ((pct == null || !Number.isFinite(pct)) && (qty == null || !Number.isFinite(qty))) {
    alert("Enter partial qty or %");
    return;
  }
  const body = { position_id: id };
  if (qty != null && Number.isFinite(qty) && qty > 0) body.qty = qty;
  else body.pct = pct;
  const r = await api("/api/live-trading/partial-close", {
    method: "POST",
    body: JSON.stringify(body),
  });
  alert(r.ok ? `Partial closed ${r.closed_qty} @ ${r.mark_price}` : r.error || "partial failed");
  await refresh();
}

async function ltModify(id) {
  const slEl = $(`ltSl-${id}`);
  const tpEl = $(`ltTp-${id}`);
  const stop = slEl && slEl.value ? Number(slEl.value) : null;
  const tpRaw = tpEl && tpEl.value ? tpEl.value.trim() : "";
  let take_profits = null;
  if (tpRaw) {
    take_profits = tpRaw.split(",").map((x, i) => {
      const price = Number(x.trim());
      return { label: `TP${i + 1}`, price, status: "pending" };
    }).filter((t) => Number.isFinite(t.price));
  }
  if (stop == null && !take_profits) {
    alert("Enter new SL and/or TP prices (comma-separated)");
    return;
  }
  const body = { position_id: id };
  if (stop != null && Number.isFinite(stop)) body.stop = stop;
  if (take_profits && take_profits.length) body.take_profits = take_profits;
  const r = await api("/api/live-trading/modify-sl-tp", {
    method: "POST",
    body: JSON.stringify(body),
  });
  alert(r.ok ? "SL/TP updated" : r.error || "modify failed");
  await refresh();
}

async function smToggle(id, enabled) {
  const r = await api("/api/strategies/toggle", {
    method: "POST",
    body: JSON.stringify({ strategy_id: id, enabled }),
  });
  if (!r.ok) alert(r.error || "toggle failed");
  await refresh();
}

const RC_FIELD_MAP = {
  maximum_risk_per_trade: "maximum_risk_per_trade_pct",
  maximum_daily_loss: "maximum_daily_loss_pct",
  maximum_open_positions: "maximum_open_positions",
  maximum_concurrent_exposure: "maximum_concurrent_exposure_pct",
  maximum_leverage: "maximum_leverage",
  maximum_spread: "maximum_spread_bps",
  maximum_slippage: "maximum_slippage_bps",
  maximum_consecutive_losses: "maximum_consecutive_losses",
  daily_trading_limit: "daily_trading_limit",
  emergency_stop: "emergency_stop",
};

async function rcSaveLimits() {
  const inputs = document.querySelectorAll("#rcTable input[data-rc-key]");
  const patch = {};
  inputs.forEach((inp) => {
    const key = inp.getAttribute("data-rc-key");
    if (!key) return;
    if (inp.type === "checkbox") {
      patch[key] = !!inp.checked;
    } else if (inp.value !== "") {
      const n = Number(inp.value);
      if (Number.isFinite(n)) patch[key] = n;
    }
  });
  const r = await api("/api/risk-controls/limits", {
    method: "POST",
    body: JSON.stringify(patch),
  });
  if ($("rcSaveMsg")) {
    $("rcSaveMsg").textContent = r.ok
      ? `Saved ${Object.keys(r.changed || {}).length} limit(s)`
      : r.error || "save failed";
  }
  if (!r.ok) alert(r.error || "save failed");
  await refresh();
}

async function rcBotTrading(enabled) {
  const r = await api("/api/risk-controls/bot-trading", {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
  if (!r.ok) alert(r.error || "bot trading toggle failed");
  await refresh();
}

async function rcEmergencyPause(paused) {
  const r = await api("/api/risk-controls/emergency-pause", {
    method: "POST",
    body: JSON.stringify({ paused }),
  });
  if (!r.ok) alert(r.error || "pause failed");
  else if (r.protective_orders_cancelled) {
    alert("Unexpected: protective orders flagged cancelled");
  }
  await refresh();
}

async function rcEmergencyStop(active) {
  const r = await api("/api/risk-controls/emergency-stop", {
    method: "POST",
    body: JSON.stringify({ active }),
  });
  if (!r.ok) alert(r.error || "emergency stop failed");
  await refresh();
}

function renderAdminAuth(state) {
  const page = state.admin_authentication || {};
  const sess = page.session || {};
  const two = page.two_factor || {};
  if ($("authHash")) $("authHash").textContent = page.hash_alg || "argon2id";
  if ($("auth2fa")) $("auth2fa").textContent = two.enabled ? "Enabled" : "Off";
  if ($("authSessions")) $("authSessions").textContent = String(sess.active_sessions ?? "—");
  if ($("authTtl")) {
    const ttl = sess.ttl_sec;
    if (ttl != null) {
      const days = ttl / 86400;
      $("authTtl").textContent =
        days >= 1 ? `${Math.round(days * 10) / 10}d` : `${Math.round(ttl / 3600)}h`;
    } else {
      $("authTtl").textContent = "—";
    }
  }
  if ($("authMeta")) {
    $("authMeta").textContent = page.note
      || "Argon2id · session TTL · 2FA · rate limit · login history";
  }
  const tbody = $("loginHistTable") && $("loginHistTable").querySelector("tbody");
  if (tbody) {
    const rows = page.login_history_tail || [];
    tbody.innerHTML = rows
      .map((e) => {
        const t = e.ts ? new Date(e.ts * 1000).toLocaleString() : "—";
        return `<tr>
          <td>${t}</td>
          <td>${e.username || "—"}</td>
          <td>${e.ip || "—"}</td>
          <td class="${e.success ? "out-win" : "out-loss"}">${e.success ? "yes" : "no"}</td>
          <td>${e.reason || "—"}</td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="5">No login events yet</td></tr>`;
  }
}

function renderProductionLaunch(state) {
  const page = state.production_launch || {};
  const cfg = page.conservative_300 || {};
  if ($("launchStage")) $("launchStage").textContent = page.stage || "—";
  if ($("launchLive")) {
    $("launchLive").textContent = page.live_trading_enabled ? "ON" : "Disabled";
  }
  if ($("launchRisk")) {
    $("launchRisk").textContent =
      cfg.maximum_risk_per_trade_usdt != null ? `$${cfg.maximum_risk_per_trade_usdt}` : "$1.50";
  }
  if ($("launchDaily")) {
    $("launchDaily").textContent =
      cfg.maximum_daily_loss_usdt != null ? `$${cfg.maximum_daily_loss_usdt}` : "$6";
  }
  if ($("launchLev")) $("launchLev").textContent = `${cfg.maximum_leverage ?? 3}x`;
  if ($("launchPos")) $("launchPos").textContent = String(cfg.maximum_open_positions ?? 2);
  if ($("launchMeta")) {
    $("launchMeta").textContent =
      `${(page.stage_meta || {}).label || page.stage || "—"} · live initially off · selective · no martingale`;
  }
  if ($("launchNote")) {
    $("launchNote").textContent =
      cfg.note ||
      "Proposed initial limits — not a profit guarantee. Daily loss hit blocks new trades.";
  }
  const tbody = $("launchTable") && $("launchTable").querySelector("tbody");
  if (tbody) {
    const rows = page.sequence || [];
    tbody.innerHTML = rows
      .map((r) => `<tr>
        <td>${r.order}</td>
        <td>${r.label}</td>
        <td class="${r.current ? "out-win" : ""}">${r.current ? "←" : r.completed ? "done" : "—"}</td>
        <td>${r.live_orders ? (r.requires_user_yes ? "needs yes" : "yes") : "no"}</td>
        <td>${r.description || "—"}</td>
      </tr>`)
      .join("") || `<tr><td colspan="5">—</td></tr>`;
  }
}

async function launchReapplyRisk() {
  try {
    const r = await api("/api/launch/conservative-risk", { method: "POST", body: "{}" });
    if ($("launchMsg")) {
      $("launchMsg").textContent = r.ok
        ? `Conservative $300 limits applied · lev ${((r.patch || {}).maximum_leverage) ?? 3}x`
        : r.error || "failed";
    }
  } catch (e) {
    if ($("launchMsg")) $("launchMsg").textContent = String(e.message || e);
  }
  await refresh();
}

function renderFreeArchitecture(state) {
  const page = state.free_architecture || {};
  const audit = page.import_audit || {};
  if ($("freePaidApi")) $("freePaidApi").textContent = page.paid_api_required ? "YES" : "None";
  if ($("freePaidAi")) $("freePaidAi").textContent = page.paid_ai_required ? "YES" : "None";
  if ($("freeCg")) {
    const cg = page.coinglass || {};
    $("freeCg").textContent = cg.paid_plan_required ? "PAID (bad)" : "Free/Unused";
  }
  if ($("freeFake")) $("freeFake").textContent = "Forbidden";
  if ($("freeMiss")) $("freeMiss").textContent = "Skip Trade";
  if ($("freeAudit")) {
    $("freeAudit").textContent = audit.compliant === false ? "VIOLATION" : "OK";
  }
  if ($("freeArchMeta")) {
    $("freeArchMeta").textContent =
      page.limitation ||
      "Binance free data · local ML · own indicators · skip on missing data";
  }
  if ($("freeArchNote")) {
    $("freeArchNote").textContent =
      "Exchange trading fee & funding fee allowed — not subscriptions. " +
      "Own liquidation intel ≠ CoinGlass paid heatmap.";
  }
  const ol = $("freePolicyList");
  if (ol) {
    const policy = page.policy || {};
    const keys = Object.keys(policy).sort((a, b) => Number(a) - Number(b));
    ol.innerHTML = keys.map((k) => `<li>${policy[k]}</li>`).join("") || "<li>—</li>";
  }
  const tbody = $("freeStackTable") && $("freeStackTable").querySelector("tbody");
  if (tbody) {
    const stack = page.free_stack || {};
    const rows = Object.entries(stack);
    tbody.innerHTML = rows
      .map(([svc, use]) => `<tr><td>${svc}</td><td>${use}</td></tr>`)
      .join("") || `<tr><td colspan="2">—</td></tr>`;
  }
}

function renderTesting(state) {
  const page = state.testing || {};
  const last = page.last_run || {};
  if ($("testPassed")) $("testPassed").textContent = last.passed != null ? String(last.passed) : "—";
  if ($("testTotal")) $("testTotal").textContent = last.total != null ? String(last.total) : "8";
  if ($("testLive")) {
    $("testLive").textContent = last.live_order_placed ? "PLACED" : "Blocked";
  }
  if ($("testMeta")) {
    $("testMeta").textContent =
      "Unit · backtest · walk-forward · stress · execution · recovery · paper · gated live (no auto live)";
  }
  const tbody = $("testTable") && $("testTable").querySelector("tbody");
  if (tbody) {
    const rows = last.results || [];
    tbody.innerHTML = rows.length
      ? rows
          .map((r) => {
            const detail =
              r.passed != null
                ? `${r.passed}/${r.total}`
                : r.status || r.error || (r.performance ? "sim ok" : "—");
            return `<tr>
              <td>${r.suite || "—"}</td>
              <td class="${r.ok ? "out-win" : "out-loss"}">${r.ok ? "yes" : "no"}</td>
              <td>${detail}</td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="3">No run yet — click Run all suites</td></tr>`;
  }
}

async function testingRunAll() {
  if ($("testMsg")) $("testMsg").textContent = "Running…";
  try {
    const r = await api("/api/testing/run", { method: "POST", body: "{}" });
    if ($("testMsg")) {
      $("testMsg").textContent = r.ok
        ? `Passed ${r.passed}/${r.total} · live orders placed: ${!!r.live_order_placed}`
        : `Finished with failures ${r.passed}/${r.total}`;
    }
  } catch (e) {
    if ($("testMsg")) $("testMsg").textContent = String(e.message || e);
  }
  await refresh();
}

function renderWsReliability(state) {
  const page = state.websocket_reliability || {};
  if ($("wsLink")) $("wsLink").textContent = page.connected ? "Connected" : "Down";
  if ($("wsHb")) $("wsHb").textContent = page.heartbeat_ok ? "OK" : "Stale";
  if ($("wsGaps")) $("wsGaps").textContent = String(page.gap_count ?? 0);
  if ($("wsDupes")) $("wsDupes").textContent = String(page.duplicate_filtered ?? 0);
  if ($("wsRe")) $("wsRe").textContent = String(page.reconnect_count ?? 0);
  if ($("wsTrade")) {
    $("wsTrade").textContent = page.trading_allowed ? "Allowed" : "Blocked";
    $("wsTrade").className = page.trading_allowed ? "out-win" : "out-loss";
  }
  if ($("wsMeta")) {
    const reason = page.block_reason ? ` · ${page.block_reason}` : "";
    $("wsMeta").textContent =
      `Reconnect · heartbeat · gap · dedupe · REST reconcile · private orders${reason}`;
  }
}

async function wsReconcile() {
  const r = await api("/api/ws/reconcile", { method: "POST", body: "{}" });
  if ($("wsMsg")) $("wsMsg").textContent = r.ok ? "REST reconcile + account recovery done" : (r.error || "failed");
  await refresh();
}

async function wsReconnect() {
  const r = await api("/api/ws/reconnect", { method: "POST", body: "{}" });
  if ($("wsMsg")) $("wsMsg").textContent = r.ok ? "Reconnected + recovered" : (r.error || "failed");
  await refresh();
}

async function wsDisconnectSim() {
  const r = await api("/api/recovery/ws-disconnect", { method: "POST", body: "{}" });
  if ($("wsMsg")) {
    $("wsMsg").textContent = r.ok
      ? "Disconnected — new trades blocked until recover"
      : (r.error || "failed");
  }
  await refresh();
}

function renderApiSecurity(state) {
  const page = state.api_security || {};
  const creds = page.credentials || {};
  const configured = Object.values(creds).filter((c) => c && c.configured).length;
  if ($("apiSecKeys")) {
    $("apiSecKeys").textContent = page.api_key_encrypted_at_rest
      ? `encrypted (${configured})`
      : `${configured} set`;
  }
  if ($("apiSecWithdraw")) {
    $("apiSecWithdraw").textContent = (page.withdrawal || {}).disabled ? "Disabled" : "ON";
  }
  if ($("apiSecHttps")) {
    const h = page.https || {};
    $("apiSecHttps").textContent = h.enforced ? "Enforced" : "Policy (paper)";
  }
  if ($("apiSecIp")) {
    const ip = page.ip_whitelist || {};
    $("apiSecIp").textContent = ip.enabled ? `On (${ip.entries || 0})` : "Off";
  }
  if ($("apiSecWs")) {
    $("apiSecWs").textContent = (page.websocket || {}).private_stream_authentication
      ? "Required"
      : "—";
  }
  if ($("apiSecDb")) {
    $("apiSecDb").textContent = (page.database || {}).restricted_access ? "Restricted" : "—";
  }
  if ($("apiSecMeta")) {
    $("apiSecMeta").textContent =
      "Encrypted at rest · secret never in browser · withdrawal disabled · futures-only · logs redacted · admin authz";
  }
  const tbody = $("apiCredTable") && $("apiCredTable").querySelector("tbody");
  if (tbody) {
    const names = ["binance_api_key", "binance_api_secret", "coinglass_api_key"];
    tbody.innerHTML = names
      .map((name) => {
        const c = creds[name] || {};
        return `<tr>
          <td>${name}</td>
          <td>${c.configured ? "yes" : "no"}</td>
          <td>${c.encrypted_at_rest ? "yes" : "—"}</td>
          <td>${c.fingerprint || "—"}</td>
          <td>${c.masked || "—"}</td>
        </tr>`;
      })
      .join("");
  }
}

function renderTradeHistory(state) {
  const page = state.trade_history || {};
  const perf = page.performance || {};
  const spa = page.strategy_performance_analysis || {};
  const headline = spa.headline || {};
  const lossEng = page.loss_analysis_engine || {};
  const learnEng = page.trade_outcome_learning || {};
  const lossRank = page.strategy_loss_ranking || learnEng.strategy_loss_ranking || {};
  const wr = (perf.win_rate || {}).value_pct;
  const pf = (headline.profit_factor || perf.profit_factor || {}).value;
  const exp = (headline.expectancy || perf.expectancy || {}).value;
  const dd =
    (headline.maximum_drawdown || {}).value_pct
    ?? (perf.maximum_drawdown || {}).maximum_drawdown_pct;
  if ($("thClosed")) $("thClosed").textContent = String(page.closed_count ?? 0);
  if ($("thOpen")) $("thOpen").textContent = String(page.open_count ?? 0);
  if ($("thNet")) {
    $("thNet").textContent = money(perf.net_pnl);
    $("thNet").className = pnlClass(perf.net_pnl);
  }
  if ($("thPF")) $("thPF").textContent = pf == null ? "—" : String(pf);
  if ($("thExp")) $("thExp").textContent = exp == null ? "—" : money(exp);
  if ($("thDD")) $("thDD").textContent = dd == null ? "—" : `${dd}%`;
  if ($("thWin")) $("thWin").textContent = wr != null ? `${wr}%` : "—";
  if ($("thMeta")) {
    $("thMeta").textContent = page.note
      || "Net Profit / PF / Expectancy / Max DD first · Win Rate secondary · not a profit promise";
  }
  if ($("thLearnMeta")) {
    $("thLearnMeta").textContent = learnEng.note
      || `Closes reviewed: ${learnEng.reviewed ?? 0} · clean: ${learnEng.clean_count ?? 0} · auto-mutation forbidden`;
  }
  if ($("thLearnCauses")) {
    const lessons = learnEng.lesson_frequency || [];
    $("thLearnCauses").innerHTML = lessons.length
      ? lessons
          .map((c) => {
            const n = c.flagged_count ?? 0;
            const share = c.share_of_closed_pct != null ? ` · ${c.share_of_closed_pct}%` : "";
            return `<div class="th-metric"><span>${c.label || c.question || c.id}</span><strong>${n}${share}</strong></div>`;
          })
          .join("")
      : `<div class="th-metric"><span>No closes reviewed yet</span><strong>—</strong></div>`;
  }
  if ($("thLearnWorst")) {
    const worst = lossRank.worst_strategy;
    $("thLearnWorst").textContent = worst
      ? `Highest gross loss: ${worst.strategy_name} · ${worst.gross_loss} USDT across ${worst.loss_count} losses · proposal only (Backtest + Paper required)`
      : (lossRank.note || "No strategy loss ranking yet — auto strategy change disabled.");
  }
  const gateLog = page.gate_intelligence_log || {};
  const gateEff = (gateLog.effectiveness || {}).gates || [];
  if ($("thGateMeta")) {
    $("thGateMeta").textContent = gateLog.note
      || `Gate events: ${gateLog.event_count ?? 0} · rule ${gateLog.rule_version || "—"} · auto-mutation forbidden`;
  }
  if ($("thGateEff")) {
    $("thGateEff").innerHTML = gateEff.length
      ? gateEff
          .slice(0, 8)
          .map((g) => {
            const blocked = g.blocked_count ?? 0;
            const wins = g.linked_wins ?? 0;
            const losses = g.linked_losses ?? 0;
            return `<div class="th-metric"><span>${g.label || g.gate_id}</span><strong>${blocked} block · W${wins}/L${losses}</strong></div>`;
          })
          .join("")
      : `<div class="th-metric"><span>No gate log yet</span><strong>—</strong></div>`;
  }
  if ($("thLossMeta")) {
    $("thLossMeta").textContent = lossEng.note
      || `Losses reviewed: ${lossEng.loss_count ?? 0} · unknown cause: ${lossEng.unknown_count ?? 0}`;
  }
  if ($("thDisclaimer")) {
    $("thDisclaimer").textContent =
      "Paper fees/slippage modelled · Outcome Learning / Loss Analysis are heuristic · lessons never auto-change strategy or thresholds · Win Rate is secondary · not a profitability promise.";
  }
  const metrics = page.metrics_table || [];
  if ($("thMetrics")) {
    $("thMetrics").innerHTML = metrics
      .map((m) => {
        const v = m.value == null ? "—" : m.value;
        const unit = m.unit && m.value != null ? ` ${m.unit}` : "";
        const pri = m.priority ? " th-metric-priority" : "";
        return `<div class="th-metric${pri}"><span>${m.label}</span><strong>${v}${unit}</strong></div>`;
      })
      .join("");
  }
  if ($("thLossCauses")) {
    const causes = lossEng.cause_frequency || [];
    $("thLossCauses").innerHTML = causes.length
      ? causes
          .map((c) => {
            const n = c.flagged_count ?? 0;
            const share = c.share_of_losses_pct != null ? ` · ${c.share_of_losses_pct}%` : "";
            return `<div class="th-metric"><span>${c.label || c.id}</span><strong>${n}${share}</strong></div>`;
          })
          .join("")
      : `<div class="th-metric"><span>No losses yet</span><strong>—</strong></div>`;
  }
  const stratBody = $("thStratTable") && $("thStratTable").querySelector("tbody");
  if (stratBody) {
    const rows = page.strategy_wise || [];
    stratBody.innerHTML = rows
      .map((r) => {
        const rec = r.recommendation || "insufficient_sample";
        const sigCls =
          rec === "review_keep" ? "sig-keep" : rec === "consider_disable" ? "sig-disable" : "sig-sample";
        const sigLabel =
          rec === "review_keep"
            ? "Review keep"
            : rec === "consider_disable"
              ? "Review candidate · backtest+paper"
              : "Need sample";
        const pf =
          r.profit_factor_undefined ? "∞*" : r.profit_factor != null ? r.profit_factor : "—";
        const net = r.net_profit != null ? r.net_profit : r.net_pnl;
        return `<tr>
          <td><b>${r.strategy_name || "—"}</b></td>
          <td>${r.trades ?? 0}</td>
          <td class="${pnlClass(net)}">${money(net)}</td>
          <td>${pf}</td>
          <td class="${pnlClass(r.expectancy)}">${r.expectancy != null ? money(r.expectancy) : "—"}</td>
          <td>${r.maximum_drawdown_pct != null ? r.maximum_drawdown_pct : "—"}</td>
          <td>${r.win_rate_pct != null ? r.win_rate_pct : "—"}</td>
          <td class="${sigCls}">${sigLabel}</td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="8">No closed trades yet — place &amp; close paper trades to populate.</td></tr>`;
  }
  const tradeBody = $("thTradeTable") && $("thTradeTable").querySelector("tbody");
  if (tradeBody) {
    const rows = page.table || [];
    tradeBody.innerHTML = rows
      .map((t) => {
        const out = t.trade_outcome || t.status || "—";
        const outCls =
          out === "win" ? "out-win" : out === "loss" ? "out-loss" : "";
        const cause =
          t.outcome_primary_label
          || t.outcome_primary_lesson
          || t.loss_primary_label
          || t.loss_primary_cause
          || (out === "loss" ? "review pending" : (out === "win" ? "clean/win" : "—"));
        return `<tr>
          <td><b>${t.symbol || "—"}</b></td>
          <td>${t.side || "—"}</td>
          <td>${t.entry_price ?? "—"}</td>
          <td>${t.exit_price ?? "—"}</td>
          <td class="${pnlClass(t.realized_pnl)}">${t.status === "open" ? money(t.realized_pnl) + "*" : money(t.realized_pnl)}</td>
          <td>${t.fees != null ? Number(t.fees).toFixed(4) : "—"}</td>
          <td>${t.strategy_name || "—"}</td>
          <td>${cause}</td>
          <td class="${outCls}">${out}</td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="9">No trades recorded</td></tr>`;
  }
}

function renderRiskControl(state) {
  const page = state.risk_control_center || {};
  const lim = page.limits || {};
  const table = page.limits_table || [];
  const runtime = page.runtime || {};
  const entries = runtime.new_entries || {};
  const ecc = page.emergency_control_center || {};

  if ($("rcEntries")) {
    $("rcEntries").textContent = entries.allowed === false ? "Blocked" : "Allowed";
    $("rcEntries").className = entries.allowed === false ? "status-off" : "status-on";
  }
  if ($("rcDayTrades")) {
    $("rcDayTrades").textContent = `${runtime.daily_trades ?? 0} / ${lim.daily_trading_limit ?? "—"}`;
  }
  if ($("rcConsec")) {
    $("rcConsec").textContent = `${runtime.consecutive_losses ?? 0} / ${lim.maximum_consecutive_losses ?? "—"}`;
  }
  if ($("rcMeta")) {
    $("rcMeta").textContent = page.note
      || "Admin-tunable gates · Emergency Pause blocks new entries only";
  }

  const tbody = $("rcTable") && $("rcTable").querySelector("tbody");
  if (tbody) {
    tbody.innerHTML = table
      .map((row) => {
        const apiKey = RC_FIELD_MAP[row.key] || row.key;
        const isBool = row.key === "emergency_stop";
        const val = lim[apiKey] != null ? lim[apiKey] : row.value;
        const input = isBool
          ? `<input type="checkbox" data-rc-key="${apiKey}" ${val ? "checked" : ""} />`
          : `<input type="number" step="any" data-rc-key="${apiKey}" value="${val ?? ""}" />`;
        return `<tr>
          <td><b>${row.label || row.key}</b></td>
          <td>${val ?? "—"}</td>
          <td>${row.unit || ""}</td>
          <td>${input}</td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="4">No risk controls</td></tr>`;
  }

  if ($("eccBot")) $("eccBot").textContent = ecc.bot_trading_label || ecc.bot_trading || "—";
  if ($("eccOrders")) {
    $("eccOrders").textContent = ecc.new_order_placement_label
      || (ecc.emergency_pause ? "Paused" : "Active (Can Pause)");
  }
  if ($("eccProtect")) $("eccProtect").textContent = ecc.existing_position_protection || "Always Protected";
  if ($("eccClose")) $("eccClose").textContent = ecc.emergency_close || "Admin Controlled";
  if ($("eccStop")) {
    const stopOn = !!(lim.emergency_stop);
    $("eccStop").textContent = stopOn ? "ACTIVE" : "Off";
    $("eccStop").className = stopOn ? "status-off" : "status-on";
  }
  if ($("eccNote")) {
    $("eccNote").textContent = ecc.note
      || "Emergency Pause নতুন Entry বন্ধ করবে; বিদ্যমান Position-এর Protective Orders অকারণে বাতিল করবে না";
  }
}

function renderStrategyManagement(state) {
  const page = state.strategy_management || {};
  const rows = page.strategies || [];
  if ($("smEnabled")) $("smEnabled").textContent = String(page.enabled_count ?? "—");
  if ($("smDisabled")) $("smDisabled").textContent = String(page.disabled_count ?? "—");
  if ($("smLive")) $("smLive").textContent = String(page.live_eligible_count ?? 0);
  if ($("smMeta")) {
    $("smMeta").textContent = page.note
      || "Live requires Historical + OOS + Walk-forward + Paper + baseline win";
  }
  if ($("smDisclaimer")) {
    $("smDisclaimer").textContent =
      "Strategy Validation Engine · no strategy is live-eligible without proof · strategy_not_proven_vs_baseline blocks Live · not a profitability promise.";
  }
  const tbody = $("smTable") && $("smTable").querySelector("tbody");
  if (tbody) {
    tbody.innerHTML = rows
      .map((s) => {
        const on = !!s.enabled;
        const status = on ? "Enabled" : "Disabled";
        const cls = on ? "status-on" : "status-off";
        const stage = s.validation_stage || (s.validation || {}).validation_stage || "pending_backtest";
        const proof = s.proof_pack_complete ? "COMPLETE" : "INCOMPLETE";
        const proofCls = s.proof_pack_complete ? "status-on" : "status-off";
        const base = s.beats_baseline ? "BEATS" : "NO";
        const live = s.live_eligible ? "YES" : "NO";
        const liveCls = s.live_eligible ? "status-on" : "status-off";
        const missing = (s.validation_missing || []).slice(0, 3).join(", ") || "—";
        return `<tr data-id="${s.id}">
          <td><b>${s.name || s.id}</b><div class="muted" style="font-size:.72rem">${s.family || s.description || ""}</div></td>
          <td class="${cls}">${status}</td>
          <td>${stage}</td>
          <td class="${proofCls}">${proof}</td>
          <td>${base}</td>
          <td class="${liveCls}">${live}</td>
          <td class="muted" style="font-size:.72rem">${missing}</td>
          <td><button class="${on ? "" : "off"}" data-sm-id="${s.id}" data-sm-on="${on ? "0" : "1"}">${on ? "Disable" : "Enable"}</button></td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="8">No strategies</td></tr>`;
    tbody.querySelectorAll("button[data-sm-id]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await smToggle(btn.getAttribute("data-sm-id"), btn.getAttribute("data-sm-on") === "1");
        } catch (e) {
          alert(String(e.message || e));
        }
      };
    });
  }
  if ($("smBox")) {
    $("smBox").innerHTML = _cells([
      ["Enabled", page.enabled_count],
      ["Disabled", page.disabled_count],
      ["Live-eligible", page.live_eligible_count ?? 0],
      ["Validation", page.validation_engine || "strategy_validation_engine_v1"],
      ["Profit promised?", page.profitability_promised ? "YES" : "NO"],
    ]);
  }
  if ($("smPanelNote")) {
    $("smPanelNote").textContent = page.note
      || "Step 7.4 · Strategy Validation · Live blocked without full proof pack";
  }
}

function renderLiveTrading(state) {
  const page = state.live_trading || {};
  const rows = page.open_positions || [];
  if ($("ltCount")) $("ltCount").textContent = String(page.position_count ?? rows.length);
  if ($("ltPnl")) {
    $("ltPnl").textContent = money(page.total_unrealized_pnl);
    $("ltPnl").className = pnlClass(page.total_unrealized_pnl);
  }
  if ($("ltMargin")) $("ltMargin").textContent = money(page.total_margin_used);
  if ($("ltMeta")) {
    $("ltMeta").textContent = page.note
      || "Paper · mark-price closes · liq modelled proxy · never invent fills";
  }
  const list = $("ltList");
  if (list) {
    if (!rows.length) {
      list.innerHTML = `<p class="lt-empty">No live open positions — paper place from a tradeable setup.</p>`;
    } else {
      list.innerHTML = rows
        .map((p) => {
          const tp = (p.active_tp || {}).next || {};
          const tpLabel = tp.price != null ? `${tp.label || "TP"} @ ${tp.price}` : "—";
          const pnlCls = pnlClass(p.current_pnl);
          return `<article class="lt-card" data-id="${p.id}">
            <div class="lt-card-head">
              <h3>${p.symbol} <span class="tag ${p.side}">${p.side}</span></h3>
              <strong class="${pnlCls}">${money(p.current_pnl)}</strong>
            </div>
            <div class="lt-grid">
              <div><span>Entry avg</span><strong>${p.entry_average_price ?? "—"}</strong></div>
              <div><span>Mark</span><strong>${p.mark_price ?? "—"}</strong></div>
              <div><span>Liq (est.)</span><strong>${p.liquidation_price ?? "—"}</strong></div>
              <div><span>Current SL</span><strong>${p.current_sl ?? "—"}</strong></div>
              <div><span>Active TP</span><strong>${tpLabel}</strong></div>
              <div><span>Remaining qty</span><strong>${p.remaining_quantity ?? "—"}</strong></div>
              <div><span>Leverage</span><strong>${p.leverage ?? "—"}x</strong></div>
              <div><span>Margin used</span><strong>${money(p.margin_used)}</strong></div>
            </div>
            <div class="lt-actions">
              <button class="danger" data-act="close" data-id="${p.id}">Manual Close</button>
              <input id="ltPct-${p.id}" type="number" min="1" max="100" step="1" placeholder="% close" />
              <input id="ltQty-${p.id}" type="number" min="0" step="any" placeholder="qty" />
              <button data-act="partial" data-id="${p.id}">Partial Close</button>
              <input id="ltSl-${p.id}" type="number" step="any" placeholder="new SL" value="${p.current_sl ?? ""}" />
              <input id="ltTp-${p.id}" type="text" placeholder="TP prices 1,2,3" />
              <button data-act="modify" data-id="${p.id}">Modify SL/TP</button>
            </div>
          </article>`;
        })
        .join("");
      list.querySelectorAll("button[data-act]").forEach((btn) => {
        btn.onclick = async () => {
          const id = btn.getAttribute("data-id");
          const act = btn.getAttribute("data-act");
          try {
            if (act === "close") await ltClose(id);
            else if (act === "partial") await ltPartial(id);
            else if (act === "modify") await ltModify(id);
          } catch (e) {
            alert(String(e.message || e));
          }
        };
      });
    }
  }
  if ($("ltBox")) {
    $("ltBox").innerHTML = _cells([
      ["Positions", page.position_count],
      ["Unrealized", page.total_unrealized_pnl],
      ["Margin used", page.total_margin_used],
      ["Paper?", page.paper_mode !== false ? "YES" : "NO"],
      ["Actions", (page.actions || []).join(", ") || "—"],
    ]);
  }
  if ($("ltPanelNote")) {
    $("ltPanelNote").textContent = page.note
      || "Step 7.3 · Live Trading Page · Manual/Partial close @ mark · Modify SL/TP · liq estimated";
  }
}

function renderAiAnalysis(state) {
  const page = state.ai_analysis || {};
  const h = page.header || {};
  const rep = page.report || ((state.detail || {}).report) || {};
  if ($("aaTitle")) $("aaTitle").textContent = h.title || `Coin Analysis — ${state.selected || "—"}`;
  if ($("aaPair")) $("aaPair").textContent = h.pair_label || (state.selected ? state.selected : "Select a coin");
  if ($("aaDecision")) {
    $("aaDecision").textContent = h.decision_label || h.decision || "—";
    $("aaDecision").className = h.decision || "";
  }
  if ($("aaSetup")) $("aaSetup").textContent = h.setup_score_label || (h.setup_score != null ? `${h.setup_score}/100` : "—");
  if ($("aaModelP")) {
    const mp = h.model_probability || {};
    $("aaModelP").textContent = mp.label || "—";
  }
  if ($("aaDisclaimer")) {
    const src = rep.candle_source || page.candle_source;
    const srcNote = src && src !== "fapi" ? ` · candles via ${src}` : "";
    $("aaDisclaimer").textContent =
      ((h.model_probability && h.model_probability.disclaimer) ||
        page.disclaimer ||
        "Model Probability উদাহরণটি Live Prediction নয়") + srcNote;
  }

  // Live candle chart + signal-ready checklist (Analysis + Market card)
  try {
    renderLiveAnalysisChart(page);
    renderSignalReady(page);
  } catch (err) {
    console.warn("live analysis chart", err);
  }

  const tbody = $("aaMtf") && $("aaMtf").querySelector("tbody");
  if (tbody) {
    const rows = (page.multi_timeframe || {}).rows || [];
    tbody.innerHTML = rows.length
      ? rows.map((r) => `<tr><td>${r.timeframe}</td><td>${r.direction}</td></tr>`).join("")
      : `<tr><td colspan="2">No MTF data</td></tr>`;
  }
  const findings = $("aaFindings");
  if (findings) {
    const list = page.analysis_findings || [];
    findings.innerHTML = list.length
      ? list.map((f) => `<li>${f}</li>`).join("")
      : "<li>No findings yet — select a coin</li>";
  }

  const ci = page.candle_inspector || {};
  const ohlcv = ci.ohlcv || {};
  const bw = ci.body_wick_pct || {};
  const vc = ci.volume_comparison || {};
  const rej = ci.rejection_strength || {};
  if ($("aaCandle")) {
    $("aaCandle").innerHTML = _cells([
      ["Open", fmtPx(ohlcv.open)],
      ["High", fmtPx(ohlcv.high)],
      ["Low", fmtPx(ohlcv.low)],
      ["Close", fmtPx(ohlcv.close)],
      ["Volume", fmtVol(ohlcv.volume)],
      ["Body %", bw.body_pct != null ? `${Number(bw.body_pct).toFixed(1)}%` : "—"],
      ["Upper wick %", bw.upper_wick_pct != null ? `${Number(bw.upper_wick_pct).toFixed(1)}%` : "—"],
      ["Lower wick %", bw.lower_wick_pct != null ? `${Number(bw.lower_wick_pct).toFixed(1)}%` : "—"],
      ["Rel volume", vc.rel_volume != null ? `${Number(vc.rel_volume).toFixed(2)}x` : "—"],
      ["Patterns", (ci.pattern_detection || []).join(", ") || "—"],
      ["Formation", ci.candle_formation_time || "—"],
      ["Rejection", rej.type === "none" ? "none" : `${rej.type} · ${rej.strength_pct ?? "—"}%`],
    ]);
  }

  const msv = page.market_structure_viewer || {};
  const bos = msv.bos_choch || {};
  const swings = msv.swing_high_low || {};
  const liq = msv.liquidity_levels || {};
  const bosLabel =
    bos.label ||
    (bos.event ? String(bos.event).replace(/_/g, " ") : null) ||
    (bos.kind ? bos.kind : null) ||
    "—";
  const bosCls =
    /choch/i.test(String(bosLabel)) || /bos/i.test(String(bosLabel))
      ? sideClass(bos.direction || bos.bias)
      : "";
  if ($("aaStructure")) {
    $("aaStructure").innerHTML = _cells([
      ["BOS/CHoCH", bosLabel, bosCls],
      ["Bias", bos.bias || "—", sideClass(bos.bias)],
      ["Swing high", fmtPx(swings.swing_high)],
      ["Swing low", fmtPx(swings.swing_low)],
      ["Order blocks", (msv.order_blocks || []).length],
      ["FVG", (msv.fvg || []).length],
      [
        "BSL",
        fmtPx((liq.buy_side && (liq.buy_side.price || liq.buy_side.level)) || null),
      ],
      [
        "SSL",
        fmtPx((liq.sell_side && (liq.sell_side.price || liq.sell_side.level)) || null),
      ],
    ]);
  }
  if ($("aaStructureLists")) {
    const obHtml = (msv.order_blocks || [])
      .slice(-4)
      .reverse()
      .map((x) => _structureItemCard("ob", x))
      .join("");
    const fvgHtml = (msv.fvg || [])
      .slice(-4)
      .reverse()
      .map((x) => _structureItemCard("fvg", x))
      .join("");
    const sweeps = liq.sweeps || [];
    const sweepHtml = sweeps.length
      ? sweeps
          .slice(-4)
          .reverse()
          .map((s) => {
            if (typeof s === "string") {
              return `<li class="aa-struct-item"><span class="aa-struct-meta">${s}</span></li>`;
            }
            const side = s.side || s.kind || "sweep";
            const px = s.price ?? s.level ?? s.swept_level;
            return `<li class="aa-struct-item ${sideClass(side)}">
              <span class="aa-side ${sideClass(side)}">${side}</span>
              <span class="aa-struct-meta">${fmtPx(px)}${s.confirmed ? " · confirmed" : ""}</span>
            </li>`;
          })
          .join("")
      : "";
    $("aaStructureLists").innerHTML = [
      _renderStructureColumn("Order Blocks", obHtml, "No order blocks"),
      _renderStructureColumn("FVG", fvgHtml, "No fair value gaps"),
      _renderStructureColumn(
        "Sweeps",
        sweepHtml,
        sweeps.length ? `${sweeps.length} events` : "0 events"
      ),
    ].join("");
  }

  const fi = page.futures_intelligence || {};
  if ($("aaFutures")) {
    $("aaFutures").innerHTML = _cells([
      ["OI", (fi.oi_chart || {}).latest],
      ["OI direction", (fi.oi_chart || {}).direction],
      ["Funding", (fi.funding_history || {}).last_funding_rate],
      ["L/S ratio", (fi.long_short_ratio || {}).ratio],
      ["CVD bias", (fi.cvd || {}).bias],
      ["CVD slope", (fi.cvd || {}).slope],
      ["Book imbalance", (fi.order_book_imbalance || {}).imbalance],
      ["Liq sweep P", ((fi.liquidation_data || {}).heatmap || {}).sweep_probability],
    ]);
  }

  const ex = page.ai_explanation || {};
  if ($("aaExplain")) {
    $("aaExplain").innerHTML = [
      _listBlock("কেন LONG?", ex.why_long),
      _listBlock("কেন SHORT?", ex.why_short),
      _listBlock("কেন WAIT?", ex.why_wait),
      _listBlock("Confirmations পাওয়া গেছে", ex.confirmations_got),
      _listBlock("Confirmations পাওয়া যায়নি", ex.confirmations_missing),
      _listBlock("Signal বাতিল শর্ত", ex.signal_cancel_conditions),
      `<article><h4>Invalidation Price</h4><div class="inv">${ex.invalidation_price ?? "—"}</div></article>`,
    ].join("");
  }

  if ($("aaBox")) {
    $("aaBox").innerHTML = _cells([
      ["Symbol", h.symbol],
      ["Decision", h.decision],
      ["Setup", h.setup_score_label],
      ["Model P", (h.model_probability || {}).label],
      ["Live prediction?", (h.model_probability || {}).live_prediction ? "YES" : "NO"],
      ["Findings", (page.analysis_findings || []).length],
      ["MTF rows", ((page.multi_timeframe || {}).rows || []).length],
      ["Hidden?", page.hidden_from_admin ? "YES" : "NO"],
    ]);
  }
  if ($("aaPanelNote")) {
    $("aaPanelNote").textContent = page.disclaimer
      || "Step 7.2 · Advanced AI Analysis · Model Probability is not a live prediction";
  }
}

function renderSignalBoard(state) {
  const board = state.signal_board || {};
  const sm = $("signalMeta");
  if (sm) {
    const by = board.by_decision || {};
    const parts = Object.keys(by)
      .sort()
      .map((k) => `${k} ${by[k]}`);
    sm.textContent = board.ok
      ? `Signals · pairs ${board.watchlist_n ?? 0}/${board.target_watchlist_size ?? 100} · trade-ready ${board.trade_candidates_n ?? 0}${parts.length ? ` · ${parts.join(" · ")}` : ""}`
      : board.error
        ? `Signals error · ${board.error}`
        : "Signals · waiting for first scan…";
  }
  const am = $("autoTradeMeta");
  if (am) {
    const live = state.live_status || {};
    const last = state.last_auto_place || live.last_auto_place || {};
    const on = state.auto_trade || live.auto_trade || (state.control_center || {}).auto_trade;
    if (!on) {
      am.textContent = "Auto trade · OFF (BOT_AUTO_TRADE)";
    } else if (last.skipped) {
      am.textContent = `Auto trade · ON · ${last.reason || "idle"}`;
    } else if (last.ok) {
      am.textContent = `Auto trade · placed ${last.symbol || "—"} · order ${((last.place || {}).order_id) || "ok"}`;
    } else if (last.error || (last.place && last.place.error)) {
      am.textContent = `Auto trade · blocked · ${last.error || (last.place || {}).error}`;
    } else {
      am.textContent = "Auto trade · ON · waiting for should_trade";
    }
  }
}

function renderControlCenter(state) {
  const cc = state.control_center || {};
  setCcMoney("ccTotalBal", cc.total_account_balance);
  setCcMoney("ccAvailBal", cc.available_balance);
  setCcMoney("ccUsedMargin", cc.used_margin);
  setCcMoney("ccUnreal", cc.unrealized_pnl);
  setCcMoney("ccReal", cc.realized_pnl);
  setCcMoney("ccDaily", cc.daily_profit_loss);
  setCcMoney("ccWeekly", cc.weekly_profit_loss);
  setCcMoney("ccMonthly", cc.monthly_profit_loss);
  if ($("ccPos")) $("ccPos").textContent = String(cc.active_positions ?? "—");
  if ($("ccOrders")) $("ccOrders").textContent = String(cc.open_orders ?? "—");

  const scan = cc.ai_scanner_status || {};
  const ws = cc.websocket_status || {};
  const api = cc.exchange_api_status || {};
  const risk = cc.current_risk_status || {};

  if ($("ccScanner")) {
    const age = scan.last_scan_age_sec != null ? ` · ${scan.last_scan_age_sec}s` : "";
    $("ccScanner").textContent = `${scan.status || "—"}${age}`;
    $("ccScanner").className = scan.status === "error" ? "neg" : scan.status === "ok" ? "pos" : "";
  }
  if ($("ccWs")) {
    $("ccWs").textContent = ws.status || "—";
    $("ccWs").className = ws.status === "connected" ? "pos" : "neg";
  }
  if ($("ccApi")) {
    const mode = api.mode ? ` · ${api.mode}` : "";
    $("ccApi").textContent = `${api.status || "—"}${mode}`;
    $("ccApi").className = api.status === "ok" || api.status === "paper_simulated" ? "pos" : api.status === "error" ? "neg" : "warn";
  }
  if ($("ccRisk")) {
    $("ccRisk").textContent = risk.status || "—";
    $("ccRisk").className = risk.status === "normal" ? "pos" : "neg";
  }
  if ($("ccNote")) {
    const src = cc.balance_source || (cc.live_account || {}).source || "";
    const base = cc.note || "Control Center — Analysis Engine decisions are not hidden from admin";
    $("ccNote").textContent = src ? `${base} · balance from ${src}` : base;
  }

  const box = $("ccAnalysis");
  if (box) {
    const a = cc.analysis_decision_visible;
    if (!a) {
      box.textContent = "Analysis decision: none selected yet — scanner/detail will appear here (never hidden).";
    } else {
      const reasons = Array.isArray(a.reasons) ? a.reasons.slice(0, 3).join(" · ") : "";
      box.innerHTML = `Analysis visible · <b>${a.symbol || "—"}</b> · ${a.classification || a.decision || "—"} · score ${a.setup_score ?? "—"} · trade ${a.should_trade ? "YES" : "no"} · risk ${a.risk_class || "—"} · cancelled ${a.signal_cancelled ? "YES" : "no"}${reasons ? ` · ${reasons}` : ""}`;
    }
  }
}

function renderArch(state) {
  const ul = $("archList");
  if (!ul) return;
  const map = state.architecture_map || {};
  ul.innerHTML = Object.entries(map)
    .map(([k, v]) => `<li><b>${k}</b><span>${v}</span></li>`)
    .join("");
  const sch = state.schedule || {};
  const meta = $("schedMeta");
  if (meta) {
    meta.textContent = `Schedule: ${sch.policy || "candle_close_event_interval"} · scan ${sch.scan_interval_sec || "—"}s · mark ${sch.position_mark_interval_sec || "—"}s · next candle close ~${Math.round(sch.seconds_to_next_candle_close || 0)}s`;
  }
  if ($("kpiSched")) $("kpiSched").textContent = `${sch.scan_interval_sec || 90}s`;
  if ($("kpiSchedLabel")) $("kpiSchedLabel").textContent = "Scan interval (not every tick)";
  if ($("kpiEngines")) $("kpiEngines").textContent = String(Object.keys(map).length || 15);
  if ($("kpiPhase")) $("kpiPhase").textContent = String(state.phase || 7);
}

async function refresh() {
  const state = await api("/api/state");
  const cc = state.control_center || {};
  const liveAcct = state.live_account || cc.live_account || {};
  const balVal =
    liveAcct.total_wallet_balance != null
      ? liveAcct.total_wallet_balance
      : cc.total_account_balance != null
        ? cc.total_account_balance
        : state.capital;
  $("bal").textContent = money(balVal);
  $("openN").textContent = String(cc.active_positions != null ? cc.active_positions : ((state.broker || {}).open_positions || []).length);
  $("mode").textContent = state.paper_mode ? "PAPER" : state.live_armed ? "LIVE" : "LIVE*";
  const riskSt = (cc.current_risk_status || {}).status;
  $("risk").textContent = riskSt || (state.trading_enabled ? "Armed" : "Safe");
  const ls = state.last_scan || {};
  const tc = state.trade_candidates || ls.trade_candidates || [];
  const wl = state.watchlist || [];
  $("scanMeta").textContent = ls.ts
    ? `5.1 · ${ls.trigger || "—"} · eligible ${ls.eligible_pairs ?? ls.universe_size} · light ${ls.scanned} · deep ${ls.deep_scanned ?? "—"} · out ${ls.filtered_out ?? "—"} · top ${ls.watchlist_size ?? wl.length} · trade ${tc.length}${ls.idle ? " · idle" : ""}`
    : "scanning…";
  const fm = $("filterMeta");
  if (fm) {
    const board = ls.filter_board || {};
    const passed = board.pairs_passed;
    fm.textContent =
      passed != null
        ? `Filters passed ${passed}/${board.pairs_evaluated ?? "—"} · Top ${wl.length || 50} pairs listed`
        : "10 filters: volume · book · spread · vol · trend · funding · OI · tech · MTF · R:R";
  }
  if ($("kpiWatch")) {
    $("kpiWatch").textContent = String(
      (state.live_status || {}).watchlist_size || wl.length || 100
    );
  }
  const fs = $("flowStatus");
  if (fs) {
    const auto = state.auto_trade ? "auto-trade ON" : "auto-trade off";
    fs.textContent = state.legacy_bot
      ? "Legacy stack detected — unexpected."
      : `Phase ${state.phase || 8} · v${state.version || "—"} · free-only · ${auto} · risk ${state.risk_per_trade_pct ?? 0.5}% · trades ${state.new_trades_allowed === false ? "blocked" : "ok"}`;
  }
  renderAdminAuth(state);
  renderApiSecurity(state);
  renderWsReliability(state);
  renderTesting(state);
  renderProductionLaunch(state);
  renderFreeArchitecture(state);
  renderControlCenter(state);
  renderSignalBoard(state);
  renderLiveTrading(state);
  renderStrategyManagement(state);
  renderRiskControl(state);
  renderTradeHistory(state);
  renderArch(state);
  renderTradeCandidates(tc, state.selected);
  renderWatch(wl, state.selected);
  // Keep last /api/analysis page so Step 3.x/4.x/6.x panels survive slim polls
  if (window.__afpAnalysisPage && !state.ai_analysis) {
    state.ai_analysis = window.__afpAnalysisPage;
  }
  renderDetail(state);
  renderAiAnalysis(state);
}

async function finishLogin(data) {
  token = data.token;
  localStorage.setItem("afp_token", token);
  pending2fa = "";
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  showPage(localStorage.getItem("afp_page") || "dashboard");
  await refresh();
  setInterval(() => refresh().catch(() => {}), 15000);
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => showPage(btn.dataset.page));
});
if ($("logoutBtn")) {
  $("logoutBtn").onclick = async () => {
    try {
      await api("/api/logout", { method: "POST", body: "{}" });
    } catch (_) {
      /* ignore */
    }
    token = "";
    localStorage.removeItem("afp_token");
    location.reload();
  };
}

$("loginBtn").onclick = async () => {
  try {
    $("loginErr").textContent = "";
    const totpEl = $("totp");
    const totpVal = totpEl && !totpEl.classList.contains("hidden") ? totpEl.value : "";
    if (pending2fa) {
      const data = await api("/api/login/2fa", {
        method: "POST",
        body: JSON.stringify({ pending_2fa_token: pending2fa, totp_code: totpVal || ($("totp") || {}).value }),
      });
      await finishLogin(data);
      return;
    }
    const body = {
      username: $("user").value || "admin",
      password: $("pass").value,
    };
    if (totpVal) body.totp_code = totpVal;
    const data = await api("/api/login", {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (data.requires_2fa && data.pending_2fa_token) {
      pending2fa = data.pending_2fa_token;
      if ($("totp")) {
        $("totp").classList.remove("hidden");
        $("totp").focus();
      }
      $("loginErr").textContent = "Enter 2FA code to continue";
      return;
    }
    await finishLogin(data);
  } catch (e) {
    const p = e.payload || {};
    if (p.error === "requires_2fa" && p.pending_2fa_token) {
      pending2fa = p.pending_2fa_token;
      if ($("totp")) {
        $("totp").classList.remove("hidden");
        $("totp").focus();
      }
      $("loginErr").textContent = "Enter 2FA code to continue";
      return;
    }
    if (p.error === "login_rate_limited") {
      $("loginErr").textContent = `Too many attempts — retry in ${p.retry_after_sec || "?"}s`;
      return;
    }
    $("loginErr").textContent = String(p.error || e.message || e);
  }
};

if ($("pwSave")) {
  $("pwSave").onclick = async () => {
    try {
      const r = await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: $("pwCur").value,
          new_password: $("pwNew").value,
        }),
      });
      $("pwMsg").textContent = r.ok
        ? `Password updated · env synced=${!!(r.env_sync || {}).synced} · sessions revoked`
        : r.error || "failed";
      $("pwCur").value = "";
      $("pwNew").value = "";
    } catch (e) {
      $("pwMsg").textContent = String((e.payload && e.payload.error) || e.message || e);
    }
  };
}
if ($("wsReconcileBtn")) $("wsReconcileBtn").onclick = () => wsReconcile();
if ($("wsReconnectBtn")) $("wsReconnectBtn").onclick = () => wsReconnect();
if ($("wsDisconnectBtn")) $("wsDisconnectBtn").onclick = () => wsDisconnectSim();
if ($("testRunAll")) $("testRunAll").onclick = () => testingRunAll();
if ($("launchReapply")) $("launchReapply").onclick = () => launchReapplyRisk();
if ($("totpSetup")) {
  $("totpSetup").onclick = async () => {
    try {
      const r = await api("/api/auth/2fa/setup", { method: "POST", body: "{}" });
      $("totpSecret").textContent = r.secret
        ? `Secret (save once): ${r.secret}`
        : "";
      $("totpMsg").textContent = "Scan/add secret, then enter a code to enable";
    } catch (e) {
      $("totpMsg").textContent = String(e.message || e);
    }
  };
}
if ($("totpEnableBtn")) {
  $("totpEnableBtn").onclick = async () => {
    try {
      const r = await api("/api/auth/2fa/enable", {
        method: "POST",
        body: JSON.stringify({ totp_code: $("totpEnable").value }),
      });
      $("totpMsg").textContent = r.ok ? "2FA enabled" : r.error || "failed";
      await refresh();
    } catch (e) {
      $("totpMsg").textContent = String((e.payload && e.payload.error) || e.message || e);
    }
  };
}
if ($("totpDisableBtn")) {
  $("totpDisableBtn").onclick = async () => {
    try {
      const r = await api("/api/auth/2fa/disable", {
        method: "POST",
        body: JSON.stringify({
          password: $("totpDisablePw").value,
          totp_code: $("totpDisableCode").value,
        }),
      });
      $("totpMsg").textContent = r.ok ? "2FA disabled" : r.error || "failed";
      await refresh();
    } catch (e) {
      $("totpMsg").textContent = String((e.payload && e.payload.error) || e.message || e);
    }
  };
}

$("scanBtn").onclick = async () => {
  const btn = $("scanBtn");
  const prev = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Scanning…";
  }
  if ($("scanMeta")) $("scanMeta").textContent = "Scan queued · keeping prior scores…";
  try {
    const scan = await api("/api/scan", { method: "POST", body: "{}" });
    if (scan && Array.isArray(scan.watchlist) && scan.watchlist.length) {
      renderWatch(scan.watchlist, window.__afpSelected || "");
      renderTradeCandidates(scan.trade_candidates || [], window.__afpSelected || "");
      if ($("scanMeta")) {
        const ls = scan.last_scan || {};
        const kept = ls.kept_analyzed != null ? ` · kept ${ls.kept_analyzed}` : "";
        const ref = ls.refreshing ? " · refreshing…" : "";
        $("scanMeta").textContent = `5.1 · ${ls.trigger || "manual"}${kept}${ref} · top ${scan.watchlist.length} · trade ${(scan.trade_candidates || []).length}`;
      }
    }
    await refresh();
    // Poll until background deep scan replaces the fast merge snapshot
    for (let i = 0; i < 12; i++) {
      await new Promise((r) => setTimeout(r, 1500));
      const st = await api("/api/state");
      const ls = (st && st.last_scan) || {};
      if (!ls.refreshing && !ls.seed_only && (ls.light_analyzed || 0) > 0) {
        renderWatch(st.watchlist || [], st.selected || "");
        renderTradeCandidates(st.trade_candidates || [], st.selected || "");
        renderSignalBoard(st);
        if ($("scanMeta")) {
          $("scanMeta").textContent = `5.1 · ${ls.trigger || "manual"} · light ${ls.light_analyzed || 0} · deep ${ls.deep_scanned || 0} · top ${(st.watchlist || []).length}`;
        }
        break;
      }
      if ($("scanMeta") && ls.refreshing) {
        $("scanMeta").textContent = `Deep scan running… light ${ls.light_analyzed || "—"} · deep ${ls.deep_scanned || "—"}`;
      }
    }
  } catch (e) {
    if ($("scanMeta")) $("scanMeta").textContent = `Scan failed · ${e.message || e}`;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prev || "Scan market";
    }
  }
};

$("paperBtn").onclick = async () => {
  const r = await api("/api/paper/place", { method: "POST", body: "{}" });
  if (r.ok) {
    const pos = r.position || {};
    alert(`Opened ${pos.symbol || ""} ${pos.side || ""} · ${pos.id || r.order_id || "ok"}`);
  } else {
    alert(r.error || ((r.place || {}).error) || "failed");
  }
  await refresh();
};

if ($("rcSaveLimits")) {
  $("rcSaveLimits").onclick = async () => {
    try {
      await rcSaveLimits();
    } catch (e) {
      alert(String(e.message || e));
    }
  };
}
if ($("eccBotOn")) $("eccBotOn").onclick = () => rcBotTrading(true).catch((e) => alert(String(e.message || e)));
if ($("eccBotOff")) $("eccBotOff").onclick = () => rcBotTrading(false).catch((e) => alert(String(e.message || e)));
if ($("eccPause")) $("eccPause").onclick = () => rcEmergencyPause(true).catch((e) => alert(String(e.message || e)));
if ($("eccResume")) $("eccResume").onclick = () => rcEmergencyPause(false).catch((e) => alert(String(e.message || e)));
if ($("eccStopOn")) $("eccStopOn").onclick = () => rcEmergencyStop(true).catch((e) => alert(String(e.message || e)));
if ($("eccStopOff")) $("eccStopOff").onclick = () => rcEmergencyStop(false).catch((e) => alert(String(e.message || e)));

if (token) {
  api("/api/state")
    .then(() => {
      $("login").classList.add("hidden");
      $("app").classList.remove("hidden");
      showPage(localStorage.getItem("afp_page") || "dashboard");
      refresh();
      setInterval(() => refresh().catch(() => {}), 15000);
    })
    .catch(() => {
      token = "";
      localStorage.removeItem("afp_token");
    });
}
