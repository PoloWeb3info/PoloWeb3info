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
    const d = new Date((ts < 2e10 ? ts * 1000 : ts));
    return d.toLocaleString();
  }

  function renderSignals(rows) {
    const el = $("signals");
    el.innerHTML = (rows || [])
      .slice()
      .reverse()
      .map(
        (s) => `<div class="item">
        <div class="row"><strong class="${(s.side || "").toLowerCase()}">${s.side || "?"} ${s.symbol || ""}</strong><span>score ${s.score ?? "—"}</span></div>
        <div class="muted">${s.when || fmtTime(s.ts)} · ${s.reason || ""} · ${s.structure || ""} · ${s.tf || ""}</div>
      </div>`
      )
      .join("") || `<div class="muted">No signals yet</div>`;
  }

  function renderOpens(rows) {
    const el = $("opens");
    el.innerHTML = (rows || [])
      .map(
        (t) => `<div class="item">
        <div class="row"><strong class="${(t.side || "").toLowerCase()}">${t.side} ${t.symbol}</strong><span>${t.margin_type || ""} ${t.leverage || ""}x</span></div>
        <div>Entry ${Number(t.entry_price).toFixed(2)} · SL ${Number(t.sl).toFixed(2)} · TP ${Number(t.tp).toFixed(2)}</div>
        <div class="muted">${t.when || fmtTime(t.opened_at)} · margin $${t.margin_usdt} · score ${t.score}</div>
      </div>`
      )
      .join("") || `<div class="muted">No open trades</div>`;
  }

  function renderActivity(acts, closed) {
    const el = $("activity");
    const items = [];
    (closed || [])
      .slice()
      .reverse()
      .forEach((t) => {
        items.push({
          ts: t.closed_at,
          html: `<div class="item"><div class="row"><strong>Closed ${t.side} ${t.symbol}</strong><span>${t.exit_reason}</span></div>
            <div class="muted">exit ${Number(t.exit_price).toFixed(2)} · ${fmtTime(t.closed_at)}</div></div>`,
        });
      });
    (acts || [])
      .slice()
      .reverse()
      .forEach((a) => {
        items.push({
          ts: a.ts,
          html: `<div class="item"><div class="row"><strong>${a.level || "info"}</strong><span>${fmtTime(a.ts)}</span></div>
            <div>${a.text || ""}</div></div>`,
        });
      });
    items.sort((a, b) => (b.ts || 0) - (a.ts || 0));
    el.innerHTML = items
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
    $("mode-pill").textContent = c.mode || "paper";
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

  function drawChart(chart) {
    const canvas = $("chart");
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const cssW = canvas.clientWidth || 900;
    const cssH = 360;
    canvas.width = Math.floor(cssW * dpr);
    canvas.height = Math.floor(cssH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    ctx.fillStyle = "#0c1117";
    ctx.fillRect(0, 0, cssW, cssH);

    const candles = (chart && chart.candles) || [];
    const markers = (chart && chart.markers) || [];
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

    // grid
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

    // markers + SL/TP lines for open entries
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
      ctx.fillText(m.kind === "exit" ? `EXIT ${m.exit_reason || ""}` : `ENTRY ${m.side || ""}`, x + 8, py - 6);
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
      $("last-price").textContent = `${msg.controls?.symbol || ""} ${Number(msg.last_price).toFixed(2)}`;
      renderSignals(msg.signals);
      renderOpens(msg.open_trades);
      renderActivity(msg.activities, msg.closed_trades);
      drawChart(msg.chart);
      return;
    }
    if (msg.type === "price") {
      $("last-price").textContent = `${msg.symbol || ""} ${Number(msg.price).toFixed(2)}`;
      if (msg.chart) drawChart(msg.chart);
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
    // keepalive
    setInterval(() => {
      if (ws && ws.readyState === 1) ws.send("ping");
    }, 15000);
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").hidden = true;
    try {
      await api("/api/login", { method: "POST", body: JSON.stringify({ password: $("password").value }) });
      showApp(true);
      connectWs();
      const st = await api("/api/state");
      ingest(st);
    } catch (err) {
      $("login-error").hidden = false;
      $("login-error").textContent = String(err);
    }
  });

  $("logout").addEventListener("click", async () => {
    try {
      await api("/api/logout", { method: "POST", body: "{}" });
    } catch (_) {}
    if (ws) ws.close();
    showApp(false);
  });

  $("btn-start").addEventListener("click", async () => {
    const enabled = $("btn-start").textContent === "Start";
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({ trading_enabled: enabled }),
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
      }),
    });
    applyControls(st.controls);
  });

  // bootstrap session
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
