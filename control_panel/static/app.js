(() => {
  const $ = (id) => document.getElementById(id);
  const toastEl = $("toast");
  let refreshTimer = null;
  let searchTimer = null;
  let activeIdx = -1;
  let currentHits = [];
  let secrets = { keys_ready: false };

  function toast(msg, isError = false) {
    toastEl.textContent = msg;
    toastEl.classList.toggle("error", !!isError);
    toastEl.classList.add("show");
    clearTimeout(toastEl._t);
    toastEl._t = setTimeout(() => toastEl.classList.remove("show"), 3400);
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
    document.querySelectorAll("#app button, #app input, #app select").forEach((el) => {
      if (el.id === "btn-logout") return;
      el.disabled = busy;
    });
    // Re-apply live button gate after busy ends
    if (!busy) updateLiveButton();
  }

  function updateLiveButton() {
    const btn = $("btn-live");
    btn.disabled = !secrets.keys_ready;
    btn.title = secrets.keys_ready
      ? "Switch to live trading (confirmation required)"
      : "Save API keys first";
  }

  function renderSecrets(s) {
    secrets = s || { keys_ready: false };
    const el = $("keys-status");
    if (secrets.keys_ready) {
      el.innerHTML = `Keys saved · <code>${secrets.api_key_hint || "••••"}</code> · secret masked`;
    } else if (secrets.has_api_key || secrets.has_api_secret) {
      el.textContent = "Incomplete — save both key and secret";
    } else {
      el.textContent = "Keys: not set";
    }
    updateLiveButton();
  }

  function renderStatus(s) {
    const running = !!(s.container_running ?? s.running);
    const halted = !!s.risk_halted || !!s.kill_switch;
    const mode = (s.mode || "paper").toString();
    const isLive = mode === "live";
    const isPaper = s.is_paper !== undefined ? !!s.is_paper : !isLive;

    const dot = $("live-dot");
    dot.classList.toggle("off", !running);
    dot.classList.toggle("warn", running && halted);
    $("run-label").textContent = running ? (halted ? "halted" : "running") : "stopped";

    const modePill = $("mode-pill");
    modePill.textContent = isPaper ? "paper · simulated" : "live";
    modePill.classList.toggle("live", isLive);
    modePill.classList.toggle("paper", !isLive);

    $("sim-banner").classList.toggle("hidden", !isPaper);

    const modeEl = $("m-mode");
    modeEl.textContent = isPaper ? "paper (sim)" : "live";
    modeEl.className = "value " + (isLive ? "mode-live" : "mode-paper");

    $("lbl-equity").textContent = s.equity_label || (isPaper ? "Paper equity" : "Equity");
    $("lbl-orders").textContent = s.orders_label || (isPaper ? "Paper orders" : "Open orders");

    $("m-symbol").textContent = s.symbol || "—";
    $("m-price").textContent = fmtNum(s.price, s.price < 1 ? 6 : 2);
    $("m-equity").textContent =
      fmtNum(s.equity_usdt, 2) + " USDT" + (isPaper ? " · sim" : "");
    $("m-orders").textContent =
      (s.open_orders ?? "—") + (isPaper ? " · simulated" : "");

    const pnl = Number(s.realized_pnl_usdt ?? 0);
    const pnlEl = $("m-pnl");
    pnlEl.textContent = fmtNum(pnl, 4) + " USDT" + (isPaper ? " · sim" : "");
    pnlEl.className = "value " + (pnl > 0 ? "pos" : pnl < 0 ? "neg" : "");

    // Live available balance
    const availEl = $("m-avail");
    const lblAvail = $("lbl-avail");
    const lb = s.live_balances;
    if (isLive && lb && !lb.error) {
      lblAvail.textContent = `Available ${lb.quote_asset || "USDT"}`;
      availEl.textContent = fmtNum(lb.quote_free, 4);
      if (lb.base_free > 0) {
        availEl.textContent += ` · ${fmtNum(lb.base_free, 6)} ${lb.base_asset}`;
      }
    } else if (isLive && lb && lb.error) {
      lblAvail.textContent = "Available";
      availEl.textContent = "—";
    } else {
      lblAvail.textContent = "Sim quote bal";
      availEl.textContent = fmtNum(s.quote, 2) + " USDT · sim";
    }

    $("m-range").textContent = `${fmtNum(s.lower, s.lower < 1 ? 6 : 0)} → ${fmtNum(
      s.upper,
      s.upper < 1 ? 6 : 0
    )}`;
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
    if (isPaper) {
      items.push(["simulation", "paper orders ≠ exchange", false]);
    }
    for (const [k, v, hot] of items) {
      const span = document.createElement("span");
      span.className = "flag" + (hot ? " on" : "") + (k === "simulation" ? " warn" : "");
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
    $("env-lower").value = v.GRID_LOWER || "";
    $("env-upper").value = v.GRID_UPPER || "";
    $("env-size").value = v.ORDER_SIZE || "";
    if (!$("pair-size").value) $("pair-size").value = v.ORDER_SIZE || "0.0001";
    if (!$("pair-input").value && v.SYMBOL) $("pair-input").value = v.SYMBOL;
    renderSecrets(data.secrets || (await api("/api/keys")));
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
      if (i === activeIdx) li.classList.add("active");
      const isAlpha = p.source === "binance_alpha" || p.alpha_id;
      const badge = isAlpha
        ? ` · ${p.alpha_id || "Alpha"}${p.listing_cex ? " · CEX" : ""}`
        : p.tradable === false
          ? ` · ${p.status || "halted"}`
          : "";
      const paperOnly = isAlpha || p.tradable === false;
      li.innerHTML = `<span>${p.symbol}${
        paperOnly ? ' <span class="muted">(paper)</span>' : ""
      }</span><span class="muted">${isAlpha ? p.name || p.base : p.base} · ${p.quote}${badge}</span>`;
      li.addEventListener("mousedown", (e) => {
        e.preventDefault();
        selectPair(p.symbol);
      });
      list.appendChild(li);
    });
    list.classList.remove("hidden");
    $("pair-input").setAttribute("aria-expanded", "true");
  }

  function marketSource() {
    return ($("pair-source") && $("pair-source").value) || "spot";
  }

  function syncAlphaHint() {
    const hint = $("alpha-hint");
    if (!hint) return;
    hint.classList.toggle("hidden", marketSource() !== "alpha");
  }

  async function searchPairs(q) {
    const params = new URLSearchParams({
      q: q || "",
      quote: $("pair-quote").value || "",
      limit: "40",
      source: marketSource(),
    });
    const data = await api(`/api/markets?${params}`);
    renderPairList(data.pairs || []);
  }

  async function loadTicker(symbol) {
    const data = await api(
      `/api/ticker?symbol=${encodeURIComponent(symbol)}&source=${encodeURIComponent(marketSource())}`
    );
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

  async function runAction(fn, okMsg) {
    setBusy(true);
    try {
      const data = await fn();
      if (data && data.ok === false) {
        throw new Error(data.stderr || data.stdout || "Action failed");
      }
      toast(okMsg);
      if (data?.secrets) renderSecrets(data.secrets);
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
      await loadEnv();
      toast("Refreshed");
    } catch (err) {
      toast(err.message, true);
    }
  });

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

  $("btn-paper").addEventListener("click", () =>
    runAction(
      () =>
        api("/api/mode", {
          method: "POST",
          body: JSON.stringify({ paper: true, restart: true }),
        }),
      "Paper mode"
    )
  );

  $("btn-live").addEventListener("click", async () => {
    if (!secrets.keys_ready) {
      toast("Save API keys first", true);
      return;
    }
    const ok = window.confirm(
      "Enable LIVE trading?\n\nReal spot funds will be used.\nAPI key must be spot-trade only (no withdraw).\n\nClick OK to confirm."
    );
    if (!ok) return;
    await runAction(
      () =>
        api("/api/mode", {
          method: "POST",
          body: JSON.stringify({ paper: false, confirm_live: true, restart: true }),
        }),
      "LIVE mode enabled"
    );
  });

  $("keys-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const apiKey = $("api-key").value.trim();
    const apiSecret = $("api-secret").value.trim();
    if (!apiKey || !apiSecret) {
      toast("Both key and secret required", true);
      return;
    }
    await runAction(
      () =>
        api("/api/keys", {
          method: "POST",
          body: JSON.stringify({
            api_key: apiKey,
            api_secret: apiSecret,
            restart: false,
          }),
        }),
      "API keys saved"
    );
    // Clear inputs — never leave secrets in the DOM fields
    $("api-key").value = "";
    $("api-secret").value = "";
  });

  $("btn-clear-keys").addEventListener("click", async () => {
    if (!window.confirm("Clear Binance API keys and force paper mode?")) return;
    await runAction(() => api("/api/keys", { method: "DELETE" }), "Keys cleared · paper");
    $("api-key").value = "";
    $("api-secret").value = "";
  });

  $("env-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await runAction(
      () =>
        api("/api/env", {
          method: "POST",
          body: JSON.stringify({
            GRID_LOWER: $("env-lower").value,
            GRID_UPPER: $("env-upper").value,
            ORDER_SIZE: $("env-size").value,
            restart: true,
          }),
        }),
      "Saved & restarted"
    );
  });

  $("pair-input").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      searchPairs($("pair-input").value.trim()).catch((err) => toast(err.message, true));
    }, 180);
  });
  $("pair-input").addEventListener("focus", () => {
    searchPairs($("pair-input").value.trim()).catch(() => {});
  });
  $("pair-input").addEventListener("blur", () => setTimeout(hidePairList, 120));
  $("pair-quote").addEventListener("change", () => {
    searchPairs($("pair-input").value.trim()).catch((err) => toast(err.message, true));
  });
  $("pair-source").addEventListener("change", () => {
    syncAlphaHint();
    hidePairList();
    $("pair-input").value = "";
    $("pair-price").value = "";
    searchPairs("").catch((err) => toast(err.message, true));
  });
  syncAlphaHint();
  $("pair-input").addEventListener("keydown", (e) => {
    if ($("pair-list").classList.contains("hidden") || !currentHits.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      activeIdx = Math.min(activeIdx + 1, currentHits.length - 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      activeIdx = Math.max(activeIdx - 1, 0);
    } else if (e.key === "Enter" && activeIdx >= 0) {
      e.preventDefault();
      selectPair(currentHits[activeIdx].symbol);
      return;
    } else if (e.key === "Escape") {
      hidePairList();
      return;
    } else {
      return;
    }
    [...$("pair-list").children].forEach((li, i) =>
      li.classList.toggle("active", i === activeIdx)
    );
  });

  $("btn-suggest").addEventListener("click", async () => {
    const sym = $("pair-input").value.trim();
    if (!sym) return toast("Pick a pair first", true);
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
    if (!symbol) return toast("Choose a Binance pair", true);
    const data = await runAction(
      () =>
        api("/api/bot/start-pair", {
          method: "POST",
          body: JSON.stringify({
            symbol,
            source: marketSource(),
            GRID_LOWER: $("pair-lower").value || null,
            GRID_UPPER: $("pair-upper").value || null,
            ORDER_SIZE: $("pair-size").value || null,
            auto_grid: !($("pair-lower").value && $("pair-upper").value),
          }),
        }),
      `Started ${symbol}`
    );
    if (data && data.note) toast(data.note);
  });

  (async () => {
    try {
      const me = await api("/api/me");
      if (me.authenticated) await showApp();
      else showLogin();
    } catch {
      showLogin();
    }
  })();
})();
