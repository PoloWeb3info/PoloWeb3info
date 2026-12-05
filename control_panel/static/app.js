(() => {
  const $ = (id) => document.getElementById(id);
  const toastEl = $("toast");
  let refreshTimer = null;
  let bookTimer = null;
  let searchTimer = null;
  let activeIdx = -1;
  let currentHits = [];
  let secrets = { keys_ready: false };
  let watchSymbol = "";
  let watchSource = "spot";
  let tradeSource = "auto";
  let tradesTimer = null;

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
      // Session dies on panel restart — bounce back to login instead of blank polls
      if (
        res.status === 401 &&
        path !== "/api/login" &&
        path !== "/api/me" &&
        !$("app").classList.contains("hidden")
      ) {
        showLogin();
        toast("Session expired — please log in again", true);
      }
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

  function priceDigits(p) {
    const n = Number(p);
    if (!n || Number.isNaN(n)) return 2;
    if (n < 0.01) return 8;
    if (n < 1) return 6;
    if (n < 100) return 4;
    return 2;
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
    const kp = $("keys-pill");
    if (secrets.keys_ready) {
      el.innerHTML = `Keys saved · <code>${secrets.api_key_hint || "••••"}</code> · secret masked`;
      if (kp) {
        kp.textContent = "keys on";
        kp.className = "status-chip ok";
      }
    } else if (secrets.has_api_key || secrets.has_api_secret) {
      el.textContent = "Incomplete — save both key and secret";
      if (kp) {
        kp.textContent = "keys incomplete";
        kp.className = "status-chip muted";
      }
    } else {
      el.textContent = "Keys: not set";
      if (kp) {
        kp.textContent = "keys off";
        kp.className = "status-chip muted";
      }
    }
    updateLiveButton();
  }

  function fmtTradeTime(ts) {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function renderLastTrade(t) {
    const card = $("last-trade-card");
    if (!t) {
      card.classList.add("empty");
      $("lt-side").textContent = "—";
      $("lt-side").className = "lt-side";
      $("lt-symbol").textContent = "No trades yet";
      $("lt-detail").textContent = "Fills appear here after the bot executes.";
      $("lt-price").textContent = "—";
      $("lt-fee").textContent = "—";
      $("last-trade-meta").textContent = "—";
      return;
    }
    card.classList.remove("empty");
    const side = (t.side || "").toLowerCase();
    $("lt-side").textContent = side || "—";
    $("lt-side").className = "lt-side " + (side === "buy" || side === "sell" ? side : "");
    $("lt-symbol").textContent = t.symbol || "—";
    const sim = t.simulated ? " · simulated" : "";
    $("lt-detail").textContent = `${fmtTradeTime(t.ts)} · ${t.source || "—"}${sim} · ${
      t.strategy || ""
    }`;
    $("lt-price").textContent = fmtNum(t.price, priceDigits(t.price));
    $("lt-fee").textContent =
      t.fee != null ? `fee ${fmtNum(t.fee, 6)} ${t.fee_asset || ""}` : "fee —";
    $("last-trade-meta").textContent = t.simulated ? "paper / sim" : "exchange";
  }

  function renderTradesTable(trades) {
    const body = $("trades-body");
    body.innerHTML = "";
    if (!trades || !trades.length) {
      body.innerHTML = `<tr class="empty-row"><td colspan="8">No trades yet</td></tr>`;
      return;
    }
    for (const t of trades) {
      const tr = document.createElement("tr");
      const side = (t.side || "").toLowerCase();
      tr.innerHTML = `
        <td>${fmtTradeTime(t.ts)}</td>
        <td class="side-${side}">${side.toUpperCase()}</td>
        <td>${t.symbol || "—"}</td>
        <td>${fmtNum(t.price, priceDigits(t.price))}</td>
        <td>${fmtNum(t.amount, 6)}</td>
        <td>${fmtNum(t.notional, 4)}</td>
        <td>${fmtNum(t.fee, 6)} ${t.fee_asset || ""}</td>
        <td>${t.simulated ? "sim" : t.source || "—"}</td>`;
      body.appendChild(tr);
    }
  }

  function renderFees(summary, account) {
    const s = summary || {};
    $("f-count").textContent = s.count != null ? String(s.count) : "—";
    $("f-volume").textContent = fmtNum(s.volume_quote, 2) + " USDT";
    $("f-fees").textContent = fmtNum(s.fees_total, 6);
    $("f-sides").textContent = `${s.buys ?? 0} / ${s.sells ?? 0}`;
    const by = s.fees_by_asset || {};
    const parts = Object.entries(by).map(([a, v]) => `${fmtNum(v, 6)} ${a}`);
    $("fees-breakdown").textContent = parts.length
      ? "By asset: " + parts.join(" · ")
      : "Fee assets appear after fills.";
    if (account && account.ok) {
      $("lbl-api-quote").textContent = `API ${account.quote_asset || "USDT"} free`;
      $("lbl-api-base").textContent = `API ${account.base_asset || "BASE"} free`;
      $("f-api-quote").textContent = fmtNum(account.quote_free, 4);
      $("f-api-base").textContent = fmtNum(account.base_free, 6);
      $("fees-meta").textContent = "Includes live API balance when keys saved";
    } else {
      $("lbl-api-quote").textContent = "API quote free";
      $("lbl-api-base").textContent = "API base free";
      $("f-api-quote").textContent = "—";
      $("f-api-base").textContent = "—";
      $("fees-meta").textContent = account?.detail || "Save API keys to load exchange balance";
    }
  }

  async function refreshTrades() {
    const data = await api(`/api/trades?limit=80&source=${encodeURIComponent(tradeSource)}`);
    renderLastTrade(data.last_trade);
    renderTradesTable(data.trades || []);
    let account = null;
    try {
      account = await api("/api/account");
    } catch {
      account = null;
    }
    renderFees(data.summary, account);
    const hint = $("trades-hint");
    if (data.is_paper) {
      hint.textContent =
        "PAPER: showing bot ledger (simulated). API tab loads Binance myTrades when keys are saved — separate from paper fills.";
    } else {
      const syms = Array.isArray(data.symbols) ? data.symbols.join(", ") : data.symbol;
      hint.textContent =
        `LIVE Auto: Binance myTrades for hot pairs (${syms || "—"}). Old XPL rows = past fills; new pairs appear after grid fills. Bot ledger tab = all strategies.`;
    }
    if (data.api_error && tradeSource === "binance") {
      toast(data.api_error, true);
    }
    return data;
  }

  function renderBookRows(el, levels, side) {
    el.innerHTML = "";
    const maxQty = Math.max(...levels.map((l) => l.qty), 1e-12);
    const rows = side === "asks" ? [...levels].reverse() : levels;
    for (const lvl of rows) {
      const row = document.createElement("div");
      row.className = "book-row";
      const depth = document.createElement("div");
      depth.className = "depth";
      depth.style.width = `${Math.min(100, (lvl.qty / maxQty) * 100)}%`;
      depth.style.marginLeft = "auto";
      const d = priceDigits(lvl.price);
      row.innerHTML = `<span class="px">${fmtNum(lvl.price, d)}</span><span>${fmtNum(
        lvl.qty,
        4
      )}</span><span>${fmtNum(lvl.price * lvl.qty, 2)}</span>`;
      row.prepend(depth);
      el.appendChild(row);
    }
  }

  function renderOrderbook(book) {
    if (!book) return;
    const d = priceDigits(book.mid || book.best_ask || book.best_bid);
    $("book-meta").textContent = `${book.symbol || watchSymbol} · ${book.source || watchSource}`;
    $("book-mid").textContent = book.mid != null ? fmtNum(book.mid, d) : "—";
    const sp = book.spread_pct;
    $("book-spread-val").textContent =
      sp == null ? "—" : `${fmtNum(sp, 6)}% (${fmtNum(book.spread, d + 2)})`;
    const pill = $("book-spread-pill");
    if (sp == null) {
      pill.textContent = "n/a";
      pill.className = "pill";
    } else if (book.within_volume_gen_spread) {
      pill.textContent = "≤ 0.001%";
      pill.className = "pill ok";
    } else {
      pill.textContent = "wide";
      pill.className = "pill wide";
    }
    renderBookRows($("book-asks"), (book.asks || []).slice(0, 14), "asks");
    renderBookRows($("book-bids"), (book.bids || []).slice(0, 14), "bids");
    $("book-foot").textContent =
      book.source === "alpha"
        ? `Alpha fullDepth · ${book.alpha_trade_symbol || ""} · updated live`
        : "Spot depth · updated live";
  }

  async function refreshOrderbook() {
    if (!watchSymbol) return;
    const params = new URLSearchParams({
      symbol: watchSymbol,
      source: watchSource,
      limit: "20",
    });
    const book = await api(`/api/orderbook?${params}`);
    renderOrderbook(book);
    return book;
  }

  function setWatch(symbol, source) {
    watchSymbol = symbol || "";
    watchSource = source || marketSource();
    clearInterval(bookTimer);
    if (!watchSymbol) {
      $("book-meta").textContent = "Select a pair";
      return;
    }
    refreshOrderbook().catch((err) => {
      $("book-meta").textContent = err.message;
    });
    bookTimer = setInterval(() => {
      refreshOrderbook().catch(() => {});
    }, 1500);
  }

  function renderStrategyStatus(s) {
    const mm = s.market_maker;
    const vg = s.volume_gen;
    const mom = s.momentum;
    const strat =
      s.strategy ||
      (mom ? "momentum" : mm ? "market_maker" : vg ? "volume_gen" : "grid");
    $("m-strategy").textContent = strat;
    const pill = $("strategy-pill");
    pill.textContent =
      strat === "smart_grid"
        ? "smart grid"
        : strat === "momentum"
          ? "momentum IOC"
          : strat === "market_maker"
            ? "market maker"
            : strat === "volume_gen"
              ? "volume gen"
              : "grid";
    pill.className = "status-chip strategy";

    const title = $("strategy-panel-title");
    const blurb = $("strategy-panel-blurb");
    if (title) {
      title.textContent =
        strat === "smart_grid"
          ? "Smart grid"
          : strat === "momentum"
            ? "Momentum"
            : strat === "market_maker"
              ? "Market maker"
              : "Strategy";
    }
    if (blurb && strat === "smart_grid") {
      blurb.innerHTML =
        "Multi-pair hot grids: +50% vol (30m/1h) + ~2% gain → concurrent 20/10/6 USDT ladders (3–5 rungs). Fine-tick only.";
    } else if (blurb && strat === "momentum") {
      blurb.innerHTML =
        "Multi-venue IOC (local pump off by default). Session PnL = equity − start; realized nets fees.";
    }
    const sg = s.smart_grid;
    const mmBoxEarly = $("mm-status");
    if (mmBoxEarly && strat === "smart_grid" && sg) {
      if (sg.multi && Array.isArray(sg.pairs) && sg.pairs.length) {
        const rows = sg.pairs
          .map((p) => {
            const tag = p.cold ? "cold" : `R${p.rank || "?"}`;
            return `<div class="mm-line"><strong>${p.symbol || "—"}</strong> · ${tag} · $${fmtNum(
              p.budget_usdt,
              0
            )} · ${p.levels || "?"} lvl · placed ${p.placed || 0} · ${p.last_reason || ""}</div>`;
          })
          .join("");
        mmBoxEarly.innerHTML = `<strong>Multi smart grid</strong> · ${sg.last_reason || "—"} ${rows}`;
      } else {
        mmBoxEarly.innerHTML = `
          <strong>Smart grid</strong> · ${sg.last_reason || "—"} ·
          step ${fmtNum(sg.step_bps, 0)} bps · tick ${fmtNum(sg.tick_bps, 1)} bps ·
          range ${fmtNum(sg.lower, priceDigits(sg.lower))} → ${fmtNum(sg.upper, priceDigits(sg.upper))} ·
          inv ${fmtNum(sg.inventory, 4)}
        `;
      }
    }

    const momBox = $("mom-status");
    if (momBox) {
      if (strat === "momentum" && mom) {
        momBox.classList.remove("hidden");
        const u = Number(mom.unrealized_bps ?? s.unrealized_bps ?? 0);
        const uCls = u > 0 ? "pos" : u < 0 ? "neg" : "";
        const hot = s.hot_scanner;
        let hotHtml = "";
        if (hot && hot.enabled) {
          const top = Array.isArray(hot.top) ? hot.top.slice(0, 5) : [];
          const tops = top
            .map(
              (p) =>
                `${p.symbol} (30m×${fmtNum(p.vol_ratio_30m ?? p.vol_ratio_5m, 2)}·${fmtNum(
                  (p.change_15m_bps ?? p.change_5m_bps ?? 0) / 100,
                  1
                )}%)`
            )
            .join(" · ");
          hotHtml = `<div style="margin-top:0.35rem"><strong>Hot auto-pair</strong> · ${
            hot.last_reason || "—"
          }${tops ? ` · top: ${tops}` : ""}</div>`;
        }
        momBox.innerHTML = `
          <strong>Momentum</strong> · ${mom.last_reason || "—"} ·
          score ${fmtNum(mom.score, 2)} ·
          venues buy ${mom.venue_votes_buy ?? 0}/sell ${mom.venue_votes_sell ?? 0}
          (${mom.venues_ok ?? 0} ok) ·
          entry ${mom.entry_px ? fmtNum(mom.entry_px, priceDigits(mom.entry_px)) : "—"} ·
          uPnL <span class="${uCls}">${fmtNum(u, 1)} bps</span> ·
          trades ${mom.trades ?? 0} · wins ${mom.wins ?? 0} ·
          realized ${fmtNum(mom.realized_pnl, 4)} USDT
          ${hotHtml}
        `;
      } else if (strat === "smart_grid") {
        const hot = s.hot_scanner;
        if (hot && hot.enabled) {
          momBox.classList.remove("hidden");
          const top = Array.isArray(hot.top) ? hot.top.slice(0, 5) : [];
          const tops = top
            .map(
              (p) =>
                `${p.symbol} (30m×${fmtNum(p.vol_ratio_30m ?? p.vol_ratio_5m, 2)}·${fmtNum(
                  (p.change_15m_bps ?? p.change_5m_bps ?? 0) / 100,
                  1
                )}%)`
            )
            .join(" · ");
          momBox.innerHTML = `<strong>Hot multi-pair</strong> · ${
            hot.last_reason || "—"
          }${tops ? ` · ${tops}` : ""}`;
        } else {
          momBox.classList.add("hidden");
          momBox.innerHTML = "";
        }
      } else {
        momBox.classList.add("hidden");
        momBox.innerHTML = "";
      }
    }

    const mmBox = $("mm-status");
    if (mmBox) {
      if (strat === "market_maker" && mm) {
        mmBox.classList.remove("hidden");
        mmBox.innerHTML = `
          <strong>Fee-aware MM</strong> · floor ${fmtNum(mm.half_spread_floor_bps, 1)} bps ·
          fee ${fmtNum(mm.maker_fee_bps, 1)} + edge ${fmtNum(mm.min_edge_bps, 1)} ·
          σ ${fmtNum((mm.sigma || 0) * 1e4, 2)} bps · inv ${fmtNum(mm.inventory, 2)} /
          ${fmtNum(mm.max_inventory, 0)} ·
          bid ${mm.best_bid == null ? "—" : fmtNum(mm.best_bid, priceDigits(mm.best_bid))} ·
          ask ${mm.best_ask == null ? "—" : fmtNum(mm.best_ask, priceDigits(mm.best_ask))} ·
          fills ${mm.maker_fills ?? 0} · ${mm.last_skip || "quoting"}
        `;
      } else {
        mmBox.innerHTML = "";
      }
    }

    const box = $("vg-status");
    if (!box) return;
    if (strat !== "volume_gen" || !vg) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = `<strong>Legacy volume gen</strong> · ${vg.last_skip_reason || "—"}`;
  }

  function renderOpenOrders(s) {
    const body = $("open-orders-body");
    const meta = $("open-orders-meta");
    const hint = $("open-orders-hint");
    if (!body || !meta) return;
    const isPaper = s.is_paper !== undefined ? !!s.is_paper : (s.mode || "paper") !== "live";
    const err = s.exchange_open_orders_error;
    const orders = Array.isArray(s.exchange_open_orders) ? s.exchange_open_orders : [];
    if (err) {
      meta.textContent = "exchange error";
      if (hint) hint.textContent = String(err);
      body.innerHTML = `<tr class="empty-row"><td colspan="7">Could not load open orders</td></tr>`;
      return;
    }
    if (isPaper && !orders.length) {
      meta.textContent = `${s.open_orders ?? 0} paper · sim`;
      if (hint) {
        hint.textContent =
          "Paper mode — open orders are simulated locally. Switch to live to see Binance orders here.";
      }
      body.innerHTML = `<tr class="empty-row"><td colspan="7">No exchange open orders in paper mode</td></tr>`;
      return;
    }
    const multiSyms = Array.isArray(s.exchange_open_orders_symbols)
      ? s.exchange_open_orders_symbols
      : [];
    meta.textContent = multiSyms.length
      ? `${orders.length} open · ${multiSyms.join(" · ")}`
      : `${orders.length} open · ${s.symbol || ""}`;
    if (hint) {
      hint.textContent = orders.length
        ? "Live Binance open orders across hot multi-pair slots (refreshes with status)."
        : "No resting orders on the exchange for active hot pairs.";
    }
    if (!orders.length) {
      body.innerHTML = `<tr class="empty-row"><td colspan="8">No open orders</td></tr>`;
      return;
    }
    body.innerHTML = orders
      .map((o) => {
        const side = (o.side || "").toLowerCase();
        const sideCls = side === "buy" ? "side-buy" : side === "sell" ? "side-sell" : "";
        return `<tr>
          <td>${o.symbol || "—"}</td>
          <td class="${sideCls}">${side || "—"}</td>
          <td>${fmtNum(o.price, priceDigits(o.price))}</td>
          <td>${fmtNum(o.amount, 4)}</td>
          <td>${fmtNum(o.filled, 4)}</td>
          <td>${fmtNum(o.notional, 4)}</td>
          <td>${o.status || "—"}</td>
          <td><code>${o.id || "—"}</code></td>
        </tr>`;
      })
      .join("");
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
    syncRunToggle(running);

    const modePill = $("mode-pill");
    modePill.textContent = isPaper ? "paper · simulated" : "live · real funds";
    modePill.classList.toggle("live", isLive);
    modePill.classList.toggle("paper", !isLive);

    $("sim-banner").classList.toggle("hidden", !isPaper);
    if (s.last_trade) renderLastTrade(s.last_trade);

    const modeEl = $("m-mode");
    modeEl.textContent = isPaper ? "paper (sim)" : "live";
    modeEl.className = "value " + (isLive ? "mode-live" : "mode-paper");

    $("lbl-equity").textContent = s.equity_label || (isPaper ? "Paper equity" : "Equity");
    $("lbl-orders").textContent = s.orders_label || (isPaper ? "Paper orders" : "Open orders");

    $("m-symbol").textContent = s.symbol || "—";
    $("m-price").textContent = fmtNum(s.price, priceDigits(s.price));
    $("m-equity").textContent =
      fmtNum(s.equity_usdt, 2) + " USDT" + (isPaper ? " · sim" : "");
    const liveOrderCount =
      s.exchange_open_orders_count != null
        ? s.exchange_open_orders_count
        : s.open_orders;
    $("m-orders").textContent =
      (liveOrderCount ?? "—") + (isPaper ? " · simulated" : " · exchange");
    renderOpenOrders(s);

    const sessionPnl = Number(
      s.session_pnl_usdt ??
        (s.starting_equity_usdt
          ? Number(s.equity_usdt ?? 0) - Number(s.starting_equity_usdt)
          : s.realized_pnl_usdt ?? 0)
    );
    const realized = Number(
      s.momentum?.realized_pnl ?? s.realized_pnl_usdt ?? 0
    );
    const fees = Number(s.fees_usdt ?? s.trade_summary?.fees_total ?? 0);
    const pnlEl = $("m-pnl");
    pnlEl.textContent = fmtNum(sessionPnl, 4) + " USDT" + (isPaper ? " · sim" : "");
    pnlEl.className = "value " + (sessionPnl > 0 ? "pos" : sessionPnl < 0 ? "neg" : "");
    const realizedEl = $("m-realized");
    if (realizedEl) {
      realizedEl.textContent =
        fmtNum(realized, 4) + " USDT" + (isPaper ? " · sim" : "");
      realizedEl.className =
        "value " + (realized > 0 ? "pos" : realized < 0 ? "neg" : "");
    }
    const feesEl = $("m-fees");
    if (feesEl) {
      feesEl.textContent = fmtNum(fees, 4) + " USDT";
      feesEl.className = "value " + (fees > 0 ? "neg" : "");
    }

    const availEl = $("m-avail");
    const lblAvail = $("lbl-avail");
    const lb = s.live_balances;
    if (lb && !lb.error && lb.from_api) {
      lblAvail.textContent = `API ${lb.quote_asset || "USDT"} free`;
      availEl.textContent = fmtNum(lb.quote_free, 4);
      if (lb.base_free > 0) {
        availEl.textContent += ` · ${fmtNum(lb.base_free, 6)} ${lb.base_asset}`;
      }
      if (isPaper) availEl.textContent += " · live wallet";
    } else if (lb && lb.error) {
      lblAvail.textContent = "API balance";
      availEl.textContent = "error";
    } else if (isPaper) {
      lblAvail.textContent = "Sim quote bal";
      availEl.textContent = fmtNum(s.quote, 2) + " USDT · sim";
    } else {
      // Live bot status often has base/quote even without separate API block
      lblAvail.textContent = "Balance";
      const q = Number(s.quote ?? 0);
      const b = Number(s.base ?? 0);
      availEl.textContent =
        fmtNum(q, 2) +
        " USDT" +
        (b > 0 ? ` · ${fmtNum(b, 2)} base` : "");
    }

    const strat =
      s.strategy ||
      (s.momentum ? "momentum" : s.market_maker ? "market_maker" : "grid");
    const lblRange = $("lbl-range");
    if (strat === "momentum") {
      if (lblRange) lblRange.textContent = "Entry / uPnL";
      const entry = s.entry_px ?? s.momentum?.entry_px;
      const ubps = s.unrealized_bps ?? s.momentum?.unrealized_bps;
      $("m-range").textContent = entry
        ? `${fmtNum(entry, priceDigits(entry))} · ${fmtNum(ubps, 1)} bps`
        : "flat · live mid";
    } else {
      if (lblRange) lblRange.textContent = "Grid range";
      $("m-range").textContent = `${fmtNum(s.lower, priceDigits(s.lower))} → ${fmtNum(
        s.upper,
        priceDigits(s.upper)
      )}`;
    }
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

    renderStrategyStatus(s);

    // Hot multi-grid: always follow bot primary pair (don't stick on old XPL)
    if (s.symbol) {
      const src = s.market_source || watchSource || "spot";
      const followBot =
        s.strategy === "smart_grid" ||
        s.strategy === "momentum" ||
        !watchSymbol ||
        watchSymbol === s.symbol;
      if (followBot && (watchSymbol !== s.symbol || watchSource !== src)) {
        const inp = $("pair-input");
        if (inp) inp.value = s.symbol;
        setWatch(s.symbol, src);
      }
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
    if ($("env-lower")) $("env-lower").value = v.GRID_LOWER || "";
    if ($("env-upper")) $("env-upper").value = v.GRID_UPPER || "";
    if ($("env-size")) $("env-size").value = v.MM_ORDER_SIZE || v.ORDER_SIZE || "";
    if ($("env-max-pos")) $("env-max-pos").value = v.MM_MAX_INVENTORY || v.MAX_POSITION || "";
    if ($("env-max-loss")) $("env-max-loss").value = v.MAX_DAILY_LOSS_USDT || "";
    if (!$("pair-size").value) $("pair-size").value = v.MM_ORDER_SIZE || v.ORDER_SIZE || "500";
    if (!$("pair-input").value && v.SYMBOL) $("pair-input").value = v.SYMBOL;
    if (v.MARKET_SOURCE && $("pair-source")) {
      $("pair-source").value = v.MARKET_SOURCE;
      syncAlphaHint();
    }
    if (v.SYMBOL) setWatch(v.SYMBOL, v.MARKET_SOURCE || "spot");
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
    setWatch(symbol, marketSource());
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
    await Promise.all([refreshStatus(), loadEnv(), refreshTrades().catch(() => {})]);
    clearInterval(refreshTimer);
    clearInterval(tradesTimer);
    refreshTimer = setInterval(() => {
      refreshStatus().catch(() => {});
    }, 5000);
    tradesTimer = setInterval(() => {
      refreshTrades().catch(() => {});
    }, 8000);
  }

  function showLogin() {
    clearInterval(refreshTimer);
    clearInterval(bookTimer);
    clearInterval(tradesTimer);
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
      if (data?.warning) toast(data.warning);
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
      await refreshTrades().catch(() => {});
      await refreshOrderbook().catch(() => {});
      toast("Refreshed");
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.querySelectorAll("[data-trade-src]").forEach((btn) => {
    btn.addEventListener("click", () => {
      tradeSource = btn.getAttribute("data-trade-src") || "auto";
      document.querySelectorAll("[data-trade-src]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      refreshTrades().catch((err) => toast(err.message, true));
    });
  });

  function syncRunToggle(running) {
    const btn = $("btn-run-toggle");
    if (!btn) return;
    if (running) {
      btn.textContent = "Stop";
      btn.className = "btn btn-danger";
      btn.dataset.running = "1";
      btn.title = "Stop the bot container";
    } else {
      btn.textContent = "Start";
      btn.className = "btn btn-primary";
      btn.dataset.running = "0";
      btn.title = "Start the bot container";
    }
  }

  $("btn-run-toggle").addEventListener("click", async () => {
    const running = $("btn-run-toggle").dataset.running === "1";
    if (running) {
      await runAction(() => api("/api/bot/stop", { method: "POST" }), "Bot stopped");
    } else {
      await runAction(() => api("/api/bot/start", { method: "POST" }), "Bot starting");
    }
  });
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

  if ($("btn-paper")) {
    $("btn-paper").addEventListener("click", () =>
      toast("Paper mode removed from default path — live MM only", true)
    );
  }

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
    $("api-key").value = "";
    $("api-secret").value = "";
  });

  $("btn-clear-keys").addEventListener("click", async () => {
    if (!window.confirm("Clear Binance API keys? Live trading will stop until keys are saved again.")) return;
    await runAction(() => api("/api/keys", { method: "DELETE" }), "Keys cleared");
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
            ORDER_SIZE: $("env-size").value,
            MM_ORDER_SIZE: $("env-size").value,
            MAX_POSITION: $("env-max-pos") ? $("env-max-pos").value : undefined,
            MM_MAX_INVENTORY: $("env-max-pos") ? $("env-max-pos").value : undefined,
            MAX_DAILY_LOSS_USDT: $("env-max-loss") ? $("env-max-loss").value : undefined,
            STRATEGY: "market_maker",
            PAPER: "false",
            confirm_live: true,
            restart: true,
          }),
        }),
      "Saved & restarted"
    );
  });

  // Legacy volume-gen UI removed — no-op if nodes absent
  if ($("vg-form")) {
    $("vg-form").addEventListener("submit", (e) => {
      e.preventDefault();
      toast("Volume generator removed — using live market maker", true);
    });
  }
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
      toast("Suggested ±2% band");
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
            source: "spot",
            ORDER_SIZE: $("pair-size").value || null,
            MAX_POSITION: $("env-max-pos") ? $("env-max-pos").value : null,
            auto_grid: true,
            strategy: "market_maker",
            confirm_live: true,
          }),
        }),
      `Started live MM ${symbol}`
    );
    if (data && data.note) toast(data.note);
    setWatch(symbol, marketSource());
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
