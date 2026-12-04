(() => {
  const $ = (id) => document.getElementById(id);
  const toastEl = $("toast");
  let refreshTimer = null;
  let searchTimer = null;
  let activeIdx = -1;
  let currentHits = [];

  function toast(msg, isError = false) {
    toastEl.textContent = msg;
    toastEl.classList.toggle("error", !!isError);
    toastEl.classList.add("show");
    clearTimeout(toastEl._t);
    toastEl._t = setTimeout(() => toastEl.classList.remove("show"), 3200);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers: {
        ...(options.body && !(options.body instanceof FormData)
          ? { "Content-Type": "application/json" }
          : {}),
        ...(options.headers || {}),
      },
    });
    let data = null;
    const text = await res.text();
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { detail: text };
    }
    if (!res.ok) {
      const detail = data?.detail || res.statusText || "Request failed";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  function fmtNum(n, digits = 2) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
    return Number(n).toLocaleString(undefined, {
      maximumFractionDigits: digits,
      minimumFractionDigits: 0,
    });
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      month: "short",
      day: "numeric",
    });
  }

  function setBusy(busy) {
    const ids = [
      "btn-start",
      "btn-stop",
      "btn-kill-on",
      "btn-kill-off",
      "btn-refresh",
      "btn-suggest",
      "env-form",
      "pair-form",
    ];
    for (const id of ids) {
      const el = $(id);
      if (!el) continue;
      if (el.tagName === "FORM") {
        el.querySelectorAll("button,input,select").forEach((n) => {
          n.disabled = busy;
        });
      } else {
        el.disabled = busy;
      }
    }
  }

  function renderStatus(s) {
    const running = !!(s.container_running ?? s.running);
    const halted = !!s.risk_halted || !!s.kill_switch;
    const dot = $("live-dot");
    dot.classList.toggle("off", !running);
    dot.classList.toggle("warn", running && halted);
    $("status-label").textContent = running
      ? halted
        ? "Halted"
        : "Live status"
      : "Stopped";

    const mode = (s.mode || "—").toString();
    const modeEl = $("m-mode");
    modeEl.textContent = mode;
    modeEl.className = "value " + (mode === "live" ? "mode-live" : "mode-paper");

    $("m-symbol").textContent = s.symbol || "—";
    $("m-price").textContent = fmtNum(s.price, 2);
    $("m-equity").textContent = fmtNum(s.equity_usdt, 2) + " USDT";
    $("m-orders").textContent = s.open_orders ?? "—";

    const pnl = Number(s.realized_pnl_usdt ?? 0);
    const pnlEl = $("m-pnl");
    pnlEl.textContent = fmtNum(pnl, 4) + " USDT";
    pnlEl.className = "value " + (pnl > 0 ? "pos" : pnl < 0 ? "neg" : "");

    const lower = s.lower ?? "—";
    const upper = s.upper ?? "—";
    $("m-range").textContent = `${fmtNum(lower, 0)} → ${fmtNum(upper, 0)}`;

    $("updated-meta").textContent =
      s.available === false
        ? s.error || "status unavailable"
        : `updated ${fmtTime(s.updated_at)} · cycle ${s.cycle ?? "—"}`;

    const flags = $("flags");
    flags.innerHTML = "";
    const items = [
      ["container", running ? "up" : "down", !running],
      ["kill_switch", s.kill_switch ? "on" : "off", !!s.kill_switch],
      ["risk_halted", s.risk_halted ? "yes" : "no", !!s.risk_halted],
    ];
    for (const [k, v, hot] of items) {
      const span = document.createElement("span");
      span.className = "flag" + (hot ? " on" : "");
      span.textContent = `${k}: ${v}`;
      flags.appendChild(span);
    }
    if (s.halt_reason) {
      const span = document.createElement("span");
      span.className = "flag warn";
      span.textContent = s.halt_reason;
      flags.appendChild(span);
    }
  }

  async function refreshStatus() {
    const s = await api("/api/status");
    renderStatus(s);
    return s;
  }

  async function loadEnv() {
    const data = await api("/api/env");
    const v = data.values || {};
    $("env-paper").value = (v.PAPER || "true").toLowerCase() === "false" ? "false" : "true";
    $("env-lower").value = v.GRID_LOWER || "";
    $("env-upper").value = v.GRID_UPPER || "";
    $("env-size").value = v.ORDER_SIZE || "";
    if (!$("pair-size").value) $("pair-size").value = v.ORDER_SIZE || "0.0001";
    if (!$("pair-input").value && v.SYMBOL) $("pair-input").value = v.SYMBOL;
  }

  function hidePairList() {
    const list = $("pair-list");
    list.classList.add("hidden");
    list.innerHTML = "";
    $("pair-input").setAttribute("aria-expanded", "false");
    activeIdx = -1;
    currentHits = [];
  }

  function renderPairList(pairs) {
    const list = $("pair-list");
    currentHits = pairs;
    activeIdx = pairs.length ? 0 : -1;
    if (!pairs.length) {
      hidePairList();
      return;
    }
    list.innerHTML = "";
    pairs.forEach((p, i) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.dataset.symbol = p.symbol;
      if (i === activeIdx) li.classList.add("active");
      li.innerHTML = `<span>${p.symbol}</span><span class="muted">${p.base} · ${p.quote}</span>`;
      li.addEventListener("mousedown", (e) => {
        e.preventDefault();
        selectPair(p.symbol);
      });
      list.appendChild(li);
    });
    list.classList.remove("hidden");
    $("pair-input").setAttribute("aria-expanded", "true");
  }

  async function searchPairs(q) {
    const quote = $("pair-quote").value;
    const params = new URLSearchParams({
      q: q || "",
      quote: quote || "",
      limit: "40",
    });
    const data = await api(`/api/markets?${params}`);
    renderPairList(data.pairs || []);
  }

  async function loadTicker(symbol) {
    const data = await api(`/api/ticker?symbol=${encodeURIComponent(symbol)}`);
    $("pair-price").value = String(data.price);
    $("pair-lower").value = String(data.suggest_lower);
    $("pair-upper").value = String(data.suggest_upper);
    return data;
  }

  async function selectPair(symbol) {
    $("pair-input").value = symbol;
    hidePairList();
    try {
      await loadTicker(symbol);
      toast(`Loaded ${symbol}`);
    } catch (err) {
      toast(err.message, true);
    }
  }

  async function showApp() {
    $("login-gate").classList.add("hidden");
    $("app").classList.remove("hidden");
    await Promise.all([refreshStatus(), loadEnv()]);
    clearInterval(refreshTimer);
    refreshTimer = setInterval(() => {
      refreshStatus().catch(() => {});
    }, 5000);
  }

  function showLogin() {
    clearInterval(refreshTimer);
    $("app").classList.add("hidden");
    $("login-gate").classList.remove("hidden");
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api("/api/login", { method: "POST", body: fd });
      toast("Welcome");
      await showApp();
    } catch (err) {
      toast(err.message || "Login failed", true);
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    showLogin();
  });

  $("btn-refresh").addEventListener("click", async () => {
    try {
      await refreshStatus();
      toast("Status refreshed");
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function runAction(fn, okMsg) {
    setBusy(true);
    try {
      const data = await fn();
      if (data && data.ok === false) {
        throw new Error(data.stderr || data.stdout || "Action failed");
      }
      toast(okMsg);
      await refreshStatus();
      await loadEnv();
      return data;
    } catch (err) {
      toast(err.message, true);
      return null;
    } finally {
      setBusy(false);
    }
  }

  $("btn-start").addEventListener("click", () =>
    runAction(() => api("/api/bot/start", { method: "POST" }), "Bot starting")
  );
  $("btn-stop").addEventListener("click", () =>
    runAction(() => api("/api/bot/stop", { method: "POST" }), "Bot stopped")
  );
  $("btn-kill-on").addEventListener("click", () =>
    runAction(
      () =>
        api("/api/kill-switch", {
          method: "POST",
          body: JSON.stringify({ enabled: true, restart: true }),
        }),
      "Kill switch ON"
    )
  );
  $("btn-kill-off").addEventListener("click", () =>
    runAction(
      () =>
        api("/api/kill-switch", {
          method: "POST",
          body: JSON.stringify({ enabled: false, restart: true }),
        }),
      "Kill switch OFF"
    )
  );

  $("env-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      PAPER: $("env-paper").value,
      GRID_LOWER: $("env-lower").value,
      GRID_UPPER: $("env-upper").value,
      ORDER_SIZE: $("env-size").value,
      restart: true,
    };
    await runAction(
      () => api("/api/env", { method: "POST", body: JSON.stringify(body) }),
      "Saved & restarted"
    );
  });

  // Pair finder
  $("pair-input").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("pair-input").value.trim();
    searchTimer = setTimeout(() => {
      searchPairs(q).catch((err) => toast(err.message, true));
    }, 180);
  });

  $("pair-input").addEventListener("focus", () => {
    const q = $("pair-input").value.trim();
    searchPairs(q).catch(() => {});
  });

  $("pair-input").addEventListener("blur", () => {
    setTimeout(hidePairList, 120);
  });

  $("pair-quote").addEventListener("change", () => {
    searchPairs($("pair-input").value.trim()).catch((err) => toast(err.message, true));
  });

  $("pair-input").addEventListener("keydown", (e) => {
    if ($("pair-list").classList.contains("hidden") || !currentHits.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      activeIdx = Math.min(activeIdx + 1, currentHits.length - 1);
      [...$("pair-list").children].forEach((li, i) =>
        li.classList.toggle("active", i === activeIdx)
      );
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      activeIdx = Math.max(activeIdx - 1, 0);
      [...$("pair-list").children].forEach((li, i) =>
        li.classList.toggle("active", i === activeIdx)
      );
    } else if (e.key === "Enter" && activeIdx >= 0) {
      e.preventDefault();
      selectPair(currentHits[activeIdx].symbol);
    } else if (e.key === "Escape") {
      hidePairList();
    }
  });

  $("btn-suggest").addEventListener("click", async () => {
    const sym = $("pair-input").value.trim();
    if (!sym) {
      toast("Pick a pair first", true);
      return;
    }
    try {
      await loadTicker(sym);
      toast("Suggested ±10% grid");
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("pair-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const symbol = $("pair-input").value.trim();
    if (!symbol) {
      toast("Choose a Binance pair", true);
      return;
    }
    const body = {
      symbol,
      GRID_LOWER: $("pair-lower").value || null,
      GRID_UPPER: $("pair-upper").value || null,
      ORDER_SIZE: $("pair-size").value || null,
      auto_grid: !($("pair-lower").value && $("pair-upper").value),
    };
    await runAction(
      () => api("/api/bot/start-pair", { method: "POST", body: JSON.stringify(body) }),
      `Started ${symbol}`
    );
  });

  (async () => {
    try {
      const me = await api("/api/me");
      if (me.authenticated) {
        await showApp();
      } else {
        showLogin();
      }
    } catch {
      showLogin();
    }
  })();
})();
