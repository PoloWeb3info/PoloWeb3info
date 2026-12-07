(() => {
  const $ = (id) => document.getElementById(id);
  const loginView = $("login-view");
  const appView = $("app-view");
  let ws = null;
  let state = null;

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = data.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : Array.isArray(detail)
            ? detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
            : res.statusText || "request_failed";
      throw new Error(msg === "invalid_password" ? "Wrong password" : msg);
    }
    return data;
  }

  function showApp(on) {
    loginView.hidden = on;
    appView.hidden = !on;
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts < 2e10 ? ts * 1000 : ts);
    return d.toLocaleString();
  }

  function fmtNum(n, d = 2) {
    const x = Number(n);
    if (!Number.isFinite(x)) return "—";
    return x.toLocaleString(undefined, { maximumFractionDigits: d });
  }

  function fundingEta(ms) {
    if (!ms) return "—";
    const left = Math.max(0, ms - Date.now());
    const s = Math.floor(left / 1000);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  }

  function renderTicker(m, account) {
    m = m || {};
    $("t-last").textContent = fmtNum(m.last ?? state?.last_price, 4);
    $("t-mark").textContent = fmtNum(m.mark ?? state?.mark_price, 4);
    const chg = Number(m.change_pct_24h);
    const el = $("t-chg");
    el.textContent = Number.isFinite(chg) ? `${chg.toFixed(2)}%` : "—";
    el.className = chg >= 0 ? "buy" : "sell";
    const fr = Number(m.funding_rate);
    $("t-fund").textContent = Number.isFinite(fr) ? `${(fr * 100).toFixed(4)}%` : "—";
    $("t-fund-eta").textContent = fundingEta(m.next_funding_time);
    const w = account?.available_balance ?? account?.wallet_balance;
    $("t-wallet").textContent = w != null ? fmtNum(w, 2) : account?.configured ? "…" : "no API";
  }

  function renderAnalysis(a) {
    const el = $("analysis");
    const whyEl = $("why");
    const banner = $("chart-why");
    if (!a || !Object.keys(a).length) {
      el.innerHTML = `<div class="muted">Waiting for live analysis…</div>`;
      whyEl.innerHTML = `<div class="muted">—</div>`;
      return;
    }
    const d = a.decision || {};
    el.innerHTML = `<div class="item">
      <div class="row"><strong>${a.symbol || ""}</strong><span>${a.status || ""}</span></div>
      <div>Bias <b>${a.bias || "—"}</b> · MTF ${a.mtf_agreed ? "aligned" : "not aligned"} (${a.mtf_reason || ""})</div>
      <div class="muted">${a.direction_tf}: ${a.direction_character || "—"} · ${a.confirmation_tf}: ${a.confirmation_character || "—"}</div>
      <div>Decision: <span class="${(d.side || "").toLowerCase()}">${d.ok ? d.side : "NO TRADE"}</span> · score ${fmtNum(d.score, 1)} · ${d.reason || ""}</div>
      <div class="muted">Vol ratio ${a.volume_ratio ?? "—"} · mark ${fmtNum(a.mark, 2)}</div>
    </div>`;
    const whyText = a.why_place || a.why_reject || a.why || "—";
    whyEl.innerHTML = `<div class="item"><div class="row"><strong>${d.ok ? "WHY PLACE" : "WHY REJECT"}</strong><span>${fmtTime(a.ts)}</span></div><div>${whyText}</div>
      <div class="muted">rejects: ${(d.rejects || []).join(", ") || "none"}</div></div>`;
    banner.textContent = whyText;
    banner.className = "why-banner " + (d.ok ? "ok" : "no");
  }

  function renderSignals(rows) {
    $("signals").innerHTML =
      (rows || [])
        .slice()
        .reverse()
        .map(
          (s) => `<div class="item">
        <div class="row"><strong class="${(s.side || "").toLowerCase()}">${s.side || "?"} ${s.symbol || ""}</strong><span>score ${s.score ?? "—"}</span></div>
        <div>${s.why || s.reason || ""}</div>
        <div class="muted">${s.when || fmtTime(s.ts)} · ${s.structure || ""} · ${s.tf || ""}</div>
      </div>`
        )
        .join("") || `<div class="muted">No signals yet</div>`;
  }

  function renderOpens(rows) {
    $("opens").innerHTML =
      (rows || [])
        .map(
          (t) => `<div class="item">
        <div class="row"><strong class="${(t.side || "").toLowerCase()}">${t.side} ${t.symbol}</strong><span>${t.margin_type || ""} ${t.leverage || ""}x</span></div>
        <div>Entry ${fmtNum(t.entry_price, 4)} · SL ${fmtNum(t.sl, 4)} · TP ${fmtNum(t.tp, 4)}</div>
        <div><b>Why:</b> ${t.why || t.reason || "—"}</div>
        <div class="muted">${t.when || fmtTime(t.opened_at)} · margin $${t.margin_usdt} · score ${t.score} · ${t.structure_type || ""}</div>
      </div>`
        )
        .join("") || `<div class="muted">No paper positions</div>`;
  }

  function renderExPos(rows) {
    $("ex-pos").innerHTML =
      (rows || [])
        .map(
          (t) => `<div class="item">
        <div class="row"><strong class="${(t.side || "").toLowerCase()}">${t.side} ${t.symbol}</strong><span>${t.margin_type || ""} ${t.leverage || ""}x</span></div>
        <div>Size ${fmtNum(t.size, 6)} · Entry ${fmtNum(t.entry_price, 4)} · Mark ${fmtNum(t.mark_price, 4)}</div>
        <div class="muted">uPnL ${fmtNum(t.unrealized_pnl, 4)} · Liq ${fmtNum(t.liquidation_price, 4)}</div>
      </div>`
        )
        .join("") || `<div class="muted">No exchange positions (needs API key)</div>`;
  }

  function renderOrders(rows) {
    $("orders").innerHTML =
      (rows || [])
        .map(
          (o) => `<div class="item">
        <div class="row"><strong>${o.side || "?"} ${o.symbol || ""}</strong><span>${o.type || ""} ${o.kind || ""}</span></div>
        <div class="muted">px ${o.price ?? "—"} · qty ${o.orig_qty ?? "—"} · ${o.status || ""}</div>
      </div>`
        )
        .join("") || `<div class="muted">No open orders</div>`;
  }

  function renderActivity(acts, closed) {
    const items = [];
    (closed || []).slice().reverse().forEach((t) => {
      items.push({
        ts: t.closed_at,
        html: `<div class="item"><div class="row"><strong>Closed ${t.side} ${t.symbol}</strong><span>${t.exit_reason}</span></div>
          <div class="muted">exit ${fmtNum(t.exit_price, 4)} · ${fmtTime(t.closed_at)}</div></div>`,
      });
    });
    (acts || []).slice().reverse().forEach((a) => {
      items.push({
        ts: a.ts,
        html: `<div class="item"><div class="row"><strong>${a.level || "info"}</strong><span>${fmtTime(a.ts)}</span></div>
          <div>${a.text || ""}</div></div>`,
      });
    });
    items.sort((a, b) => (b.ts || 0) - (a.ts || 0));
    $("activity").innerHTML =
      items
        .slice(0, 40)
        .map((i) => i.html)
        .join("") || `<div class="muted">No activity</div>`;
  }

  function applyControls(c) {
    if (!c) return;
    $("amount").value = c.margin_per_trade_usdt;
    $("leverage").value = c.leverage;
    $("margin-type").value = c.margin_type === "ISOLATED" ? "ISOLATED" : "CROSSED";
    $("symbol").value = c.symbol || "BTCUSDT";
    $("interval").value = c.interval || "15m";
    $("chart-source").value = c.chart_source || "live";
    $("sl-pct").value = c.stop_loss_pct ?? 1;
    $("tp-pct").value = c.take_profit_pct ?? 1.5;
    $("trigger-type").value = c.trigger_type || "MARK_PRICE";
    $("trade-mode").value = c.mode || "paper";
    $("mode-pill").textContent = c.mode || "paper";
    const kill = !!c.kill_switch;
    $("kill-pill").hidden = !kill;
    if (kill) $("kill-pill").classList.add("kill");
    $("btn-kill").textContent = kill ? "Clear kill" : "Arm kill";
    const btn = $("btn-start");
    if (c.trading_enabled) {
      btn.textContent = "Stop";
      btn.classList.add("danger");
      btn.classList.remove("primary");
    } else {
      btn.textContent = "Start";
      btn.classList.add("primary");
      btn.classList.remove("danger");
    }
  }

  function renderApiStatus(api) {
    if (!api) return;
    $("api-status").textContent = api.configured
      ? `configured · ${api.api_key_hint}`
      : "not configured";
  }

  function drawChart(chart) {
    const canvas = $("chart");
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const cssW = canvas.clientWidth || 900;
    const cssH = 380;
    canvas.width = Math.floor(cssW * dpr);
    canvas.height = Math.floor(cssH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    ctx.fillStyle = "#0c1117";
    ctx.fillRect(0, 0, cssW, cssH);

    const candles = (chart && chart.candles) || [];
    const markers = (chart && chart.markers) || [];
    $("chart-meta").textContent = `${chart?.source || "—"} · ${chart?.interval || ""} · SL/TP marks`;
    if (!candles.length) {
      ctx.fillStyle = "#8b9bb0";
      ctx.fillText("Waiting for candles…", 16, 24);
      return;
    }
    const pad = 16;
    const w = cssW - pad * 2;
    const h = cssH - pad * 2;
    let min = Math.min(...candles.map((c) => c.low));
    let max = Math.max(...candles.map((c) => c.high));
    markers.forEach((m) => {
      if (m.price) {
        min = Math.min(min, m.price, m.sl || m.price, m.tp || m.price);
        max = Math.max(max, m.price, m.sl || m.price, m.tp || m.price);
      }
    });
    if (max === min) max = min + 1;
    const xStep = w / Math.max(candles.length - 1, 1);
    const y = (p) => pad + ((max - p) / (max - min)) * h;

    ctx.strokeStyle = "#2a3542";
    ctx.lineWidth = 1;
    for (let i = 0; i < 4; i++) {
      const gy = pad + (h * i) / 3;
      ctx.beginPath();
      ctx.moveTo(pad, gy);
      ctx.lineTo(pad + w, gy);
      ctx.stroke();
    }

    candles.forEach((c, i) => {
      const x = pad + i * xStep;
      const up = c.close >= c.open;
      ctx.strokeStyle = up ? "#3ecf8e" : "#f07178";
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath();
      ctx.moveTo(x, y(c.high));
      ctx.lineTo(x, y(c.low));
      ctx.stroke();
      const bodyTop = y(Math.max(c.open, c.close));
      const bodyBot = y(Math.min(c.open, c.close));
      ctx.fillRect(x - Math.max(xStep * 0.25, 1), bodyTop, Math.max(xStep * 0.5, 2), Math.max(bodyBot - bodyTop, 1));
    });

    markers.forEach((m) => {
      if (!m.price) return;
      const t0 = candles[0].time;
      const t1 = candles[candles.length - 1].time;
      let x = pad + w;
      if (t1 > t0 && m.time) {
        const tt = m.time < 2e10 ? m.time : m.time / 1000;
        x = pad + ((tt - t0) / (t1 - t0)) * w;
        x = Math.min(pad + w, Math.max(pad, x));
      }
      const py = y(m.price);
      ctx.fillStyle = m.side === "SELL" ? "#f07178" : "#3ecf8e";
      ctx.beginPath();
      ctx.arc(x, py, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#e7eef7";
      ctx.font = "11px sans-serif";
      const label =
        m.label ||
        (m.kind === "exit"
          ? `EXIT ${m.exit_reason || ""}`
          : m.kind === "structure"
            ? m.reason || "structure"
            : m.kind === "reject"
              ? `NO TRADE · ${m.reason || ""}`
              : m.kind === "signal"
                ? `SIGNAL ${m.side || ""} · ${m.reason || ""}`
                : `ENTRY ${m.side || ""} · ${m.reason || ""}`);
      ctx.fillText(String(label).slice(0, 48), x + 8, py - 6);
      if (m.kind === "entry") {
        if (m.sl) {
          ctx.strokeStyle = "#f07178";
          ctx.setLineDash([4, 4]);
          ctx.beginPath();
          ctx.moveTo(pad, y(m.sl));
          ctx.lineTo(pad + w, y(m.sl));
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = "#f07178";
          ctx.fillText("SL", pad + 4, y(m.sl) - 4);
        }
        if (m.tp) {
          ctx.strokeStyle = "#3ecf8e";
          ctx.setLineDash([4, 4]);
          ctx.beginPath();
          ctx.moveTo(pad, y(m.tp));
          ctx.lineTo(pad + w, y(m.tp));
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = "#3ecf8e";
          ctx.fillText("TP", pad + 4, y(m.tp) - 4);
        }
      }
    });
  }

  function ingest(msg) {
    if (!msg) return;
    if (msg.type === "state") {
      state = msg;
      applyControls(msg.controls);
      renderApiStatus(msg.api_keys);
      renderTicker(msg.market, msg.account);
      renderAnalysis(msg.analysis);
      renderSignals(msg.signals);
      renderOpens(msg.open_trades);
      renderExPos(msg.exchange_positions);
      renderOrders(msg.open_orders);
      renderActivity(msg.activities, msg.closed_trades);
      drawChart(msg.chart);
      return;
    }
    if (msg.type === "analysis") {
      if (!state) state = {};
      state.analysis = msg.analysis;
      renderAnalysis(msg.analysis);
      if (state.chart) drawChart({ ...state.chart, markers: state.chart.markers });
      return;
    }
    if (msg.type === "price") {
      if (!state) state = {};
      state.last_price = msg.price;
      state.mark_price = msg.mark_price;
      state.market = msg.market;
      state.account = msg.account || state.account;
      state.analysis = msg.analysis || state.analysis;
      state.exchange_positions = msg.exchange_positions || state.exchange_positions;
      state.open_orders = msg.open_orders || state.open_orders;
      renderTicker(msg.market, state.account);
      if (msg.analysis) renderAnalysis(msg.analysis);
      if (msg.exchange_positions) renderExPos(msg.exchange_positions);
      if (msg.open_orders) renderOrders(msg.open_orders);
      if (msg.chart) {
        state.chart = { ...(state.chart || {}), ...msg.chart };
        drawChart(state.chart);
      }
      return;
    }
    if (msg.type === "controls") {
      applyControls(msg.controls);
      return;
    }
    if (msg.type === "signal") {
      if (!state) state = { signals: [] };
      state.signals = [...(state.signals || []), msg.signal].slice(-30);
      renderSignals(state.signals);
      return;
    }
    if (msg.type === "trade") {
      if (!state) state = { open_trades: [], closed_trades: [] };
      if (msg.event === "opened") {
        state.open_trades = [...(state.open_trades || []), msg.trade];
      } else if (msg.event === "closed") {
        state.open_trades = (state.open_trades || []).filter((t) => t.position_id !== msg.trade.position_id);
        state.closed_trades = [...(state.closed_trades || []), msg.trade].slice(-30);
      }
      renderOpens(state.open_trades);
      renderActivity(state.activities, state.closed_trades);
      return;
    }
    if (msg.type === "activity") {
      if (!state) state = { activities: [] };
      state.activities = [...(state.activities || []), msg.activity].slice(-50);
      renderActivity(state.activities, state.closed_trades);
    }
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    const pill = $("conn");
    ws.onopen = () => {
      pill.textContent = "WS live";
      pill.classList.add("on");
      pill.classList.remove("off");
    };
    ws.onclose = () => {
      pill.textContent = "WS offline";
      pill.classList.add("off");
      pill.classList.remove("on");
      setTimeout(connectWs, 1500);
    };
    ws.onmessage = (ev) => {
      try {
        ingest(JSON.parse(ev.data));
      } catch (_) {}
    };
    setInterval(() => {
      if (ws && ws.readyState === 1) ws.send("ping");
    }, 15000);
  }

  function showTab(which) {
    const trade = which === "trade";
    $("trade-view").hidden = !trade;
    $("settings-view").hidden = trade;
    $("btn-tab-trade").classList.toggle("active-tab", trade);
    $("btn-tab-settings").classList.toggle("active-tab", !trade);
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").hidden = true;
    try {
      await api("/api/login", { method: "POST", body: JSON.stringify({ password: $("password").value }) });
      showApp(true);
      connectWs();
      ingest(await api("/api/state"));
    } catch (err) {
      $("login-error").hidden = false;
      $("login-error").textContent = String(err.message || err);
    }
  });

  $("logout").addEventListener("click", async () => {
    try {
      await api("/api/logout", { method: "POST", body: "{}" });
    } catch (_) {}
    if (ws) ws.close();
    showApp(false);
  });

  $("btn-tab-trade").addEventListener("click", () => showTab("trade"));
  $("btn-tab-settings").addEventListener("click", () => showTab("settings"));

  $("btn-start").addEventListener("click", async () => {
    const enabled = $("btn-start").textContent === "Start";
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({ trading_enabled: enabled }),
    });
    applyControls(st.controls);
  });

  $("btn-kill").addEventListener("click", async () => {
    const arm = $("btn-kill").textContent === "Arm kill";
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({ kill_switch: arm, trading_enabled: arm ? false : undefined }),
    });
    applyControls(st.controls);
  });

  $("btn-apply").addEventListener("click", async () => {
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({
        margin_per_trade_usdt: Number($("amount").value),
        leverage: Number($("leverage").value),
        margin_type: $("margin-type").value,
        symbol: $("symbol").value,
        interval: $("interval").value,
        chart_source: $("chart-source").value,
        stop_loss_pct: Number($("sl-pct").value),
        take_profit_pct: Number($("tp-pct").value),
        trigger_type: $("trigger-type").value,
        mode: $("trade-mode").value,
      }),
    });
    applyControls(st.controls);
  });

  async function manual(side) {
    await api("/api/manual-trade", { method: "POST", body: JSON.stringify({ side }) });
  }
  $("btn-long").addEventListener("click", () => manual("BUY"));
  $("btn-short").addEventListener("click", () => manual("SELL"));

  $("btn-save-keys").addEventListener("click", async () => {
    $("api-msg").textContent = "Saving…";
    try {
      const res = await api("/api/settings/api-keys", {
        method: "POST",
        body: JSON.stringify({ api_key: $("api-key").value, api_secret: $("api-secret").value }),
      });
      $("api-secret").value = "";
      $("api-key").value = "";
      renderApiStatus(res);
      $("api-msg").textContent = `Saved ${res.api_key_hint}. Keep Withdrawals OFF.`;
    } catch (err) {
      $("api-msg").textContent = String(err.message || err);
    }
  });

  $("btn-test-keys").addEventListener("click", async () => {
    $("api-msg").textContent = "Testing…";
    try {
      const res = await api("/api/settings/api-keys/test", { method: "POST", body: "{}" });
      const warn = (res.warnings || []).join("; ");
      $("api-msg").textContent = `OK · wallet ${res.wallet_balance} · avail ${res.available_balance}${warn ? " · " + warn : ""}`;
    } catch (err) {
      $("api-msg").textContent = String(err.message || err);
    }
  });

  $("btn-clear-keys").addEventListener("click", async () => {
    if (!confirm("Clear stored API keys from this server?")) return;
    const res = await api("/api/settings/api-keys", { method: "DELETE" });
    renderApiStatus(res);
    $("api-msg").textContent = "Keys cleared";
  });

  api("/api/session")
    .then((s) => {
      if (s.authenticated) {
        showApp(true);
        connectWs();
        return api("/api/state").then(ingest);
      }
      showApp(false);
    })
    .catch(() => showApp(false));

  window.addEventListener("resize", () => {
    if (state && state.chart) drawChart(state.chart);
  });
})();
