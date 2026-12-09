(() => {
  const $ = (id) => document.getElementById(id);
  const loginView = $("login-view");
  const appView = $("app-view");
  let ws = null;
  let state = null;
  let tvChart = null;
  let candleSeries = null;
  let volumeSeries = null;
  let regBaseSeries = null;
  let regUpSeries = null;
  let regDownSeries = null;
  let reg30BaseSeries = null;
  let reg30UpSeries = null;
  let reg30DownSeries = null;
  let stochKSeries = null;
  let stochDSeries = null;
  let priceLines = [];
  let hudEntryLine = null;
  let hudSlLine = null;
  let hudTpLine = null;
  let analysisExtLine = null;
  let analysisGuard15Line = null;
  let analysisGuard30Line = null;
  let analysisZoneHiLine = null;
  let analysisZoneLoLine = null;
  let lastHudSig = "";
  let lastChartAnalysisSig = "";
  let userPinnedView = false; // true after manual pan/zoom — stop auto fitContent
  let ignoreRangeEvent = false;
  let chartBootstrapped = false;
  // Manual pair lock: picking a pair must not be overwritten by WS state/controls
  let manualPairLock = false;
  let lockedPair = null;
  let lockResyncAt = 0;
  let pairSwitchGen = 0; // drop stale switchChartPair HTTP responses on rapid clicks
  let lastChartInterval = null;
  let lastChartSymbol = null;
  let lastCandleSig = "";
  let lastMarkerSig = "";
  let lastRegSig = "";
  let lastStochSig = "";
  let historyTab = "live"; // live | tp | sl | all
  let gateTab = "live"; // open | live | vbr | vol | miss | fail | rate
  let appTab = "trade"; // trade | opens | settings
  let pairSearch = "";
  let pairIconCache = new Map(); // SYMBOL -> { src } | { letter, base }
  let lastPairStripSig = "";
  let markPriceLine = null;
  // TradingView Stoch defaults — signal + overlay use settings TF (default 30m)
  const STOCH_K_LEN = 10;
  const STOCH_K_SMOOTH = 4;
  const STOCH_D_SMOOTH = 4;
  let wsRetryTimer = null;
  let pingTimer = null;
  const TF_OPTIONS = ["1m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"];
  // Fallback only — live watchlist comes from server (Binance top 100)
  const PAIR_OPTIONS = [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "DOTUSDT",
  ];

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
    if (on) {
      requestAnimationFrame(() => {
        ensureTvChart();
        if (tvChart) {
          const el = $("tv-chart");
          tvChart.applyOptions({ width: el.clientWidth, height: el.clientHeight || 480 });
        }
        if (state && state.chart) drawChart(state.chart);
      });
    }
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
    const lead = account?.lead || {};
    const labelEl = $("t-wallet-label");
    if (labelEl) {
      labelEl.textContent = account?.wallet_label || (lead.is_lead_trader ? "Lead Wallet" : "Wallet");
    }
    if (account?.configured && lead.checked && !lead.is_lead_trader && (state?.controls?.mode === "public_lead" || state?.controls?.mode === "live")) {
      $("t-wallet").textContent = "need Lead API";
      $("t-wallet").title = lead.note || "Save Copy Trading Lead portfolio API key to show Lead Wallet";
    } else {
      $("t-wallet").textContent = w != null ? fmtNum(w, 2) : account?.configured ? "…" : "no API";
      $("t-wallet").title = account?.wallet_label || "";
    }
    updateSizeHint();
  }

  function reasonMeta(code) {
    const map = {
      structure_score_ok: { icon: "✓", cls: "ok", text: "Structure + score OK — trade allowed" },
      vbr_retest_hold: { icon: "VB", cls: "ok", text: "Breakout retest hold — trade allowed" },
      regression_signal_ok: { icon: "R", cls: "ok", text: "Legacy Reg (disabled)" },
      reg_stoch_confirmed: { icon: "RS", cls: "ok", text: "Legacy Reg+Stoch (disabled)" },
      reg_mtf_stoch_confirmed: { icon: "RS", cls: "ok", text: "Legacy path (disabled)" },
      reg_arm_confirmed: {
        icon: "RS",
        cls: "ok",
        text: "1h armed + 30m Stoch + cool-down — place",
      },
      reg_arm_30m_confirmed: { icon: "R", cls: "ok", text: "1h armed + 30m Stoch — place" },
      reg_arm_confirm_ok: { icon: "R", cls: "ok", text: "1h armed + 30m Stoch — place" },
      reg_mtf_confirmed: { icon: "R", cls: "ok", text: "1h Reg arm confirmed — trade allowed" },
      bos_choch_regression_aligned: { icon: "☰", cls: "ok", text: "Legacy triple align (disabled)" },
      mtf_structure_aligned: { icon: "⇅", cls: "ok", text: "Structure clear (optional)" },
      tf_not_aligned: { icon: "≠", cls: "wait", text: "Structure unclear — wait" },
      reg_tf_not_aligned: { icon: "≠", cls: "wait", text: "Legacy Reg TF disagree (unused)" },
      reg_tf_not_ready: { icon: "R", cls: "wait", text: "Legacy 1h confirm wait (unused)" },
      waiting_30m_confirm: { icon: "R", cls: "wait", text: "Legacy confirm-Reg wait (unused)" },
      waiting_reg_confirm: {
        icon: "R",
        cls: "wait",
        text: "Legacy zone wait (removed — 1h Reg → 30m Stoch)",
      },
      waiting_cool_down: {
        icon: "❄",
        cls: "wait",
        text: "Reg+Stoch OK — waiting momentum cool-down (anti-chase)",
      },
      anti_chase: {
        icon: "❄",
        cls: "wait",
        text: "Anti-chase — mid-pump/dump, wait pullback",
      },
      signal_confirm_timeout: { icon: "⏱", cls: "skip", text: "Confirm window expired — signal discarded" },
      signal_already_placed: {
        icon: "1",
        cls: "skip",
        text: "Already placed on this 1h signal_id — wait for a new arm",
      },
      signal_discarded: {
        icon: "⊘",
        cls: "skip",
        text: "Already placed on this 1h signal_id — wait for a new arm",
      },
      waiting_recheck: {
        icon: "↻",
        cls: "wait",
        text: "Legacy soft recheck (off when hard one-place is on)",
      },
      one_place_per_signal: {
        icon: "1",
        cls: "skip",
        text: "Hard one-place per 1h signal_id (no soft re-entry)",
      },
      structure_sl_too_wide: {
        icon: "SL",
        cls: "skip",
        text: "Structure SL too wide vs $0.50 cap — skip extreme clamp",
      },
      no_usable_structure_sl: {
        icon: "SL",
        cls: "skip",
        text: "No usable Reg/swing SL on protective side — skip",
      },
      no_clear_structure: { icon: "⬚", cls: "wait", text: "No clear structure — wait" },
      confirmation_unclear: { icon: "?", cls: "wait", text: "Confirmation unclear — wait" },
      direction_unclear: { icon: "?", cls: "wait", text: "Direction unclear — wait" },
      triple_not_aligned: { icon: "↯", cls: "wait", text: "Triple not aligned (disabled path)" },
      missing_bos: { icon: "B", cls: "wait", text: "BOS unused — Reg + Stoch" },
      missing_choch: { icon: "C", cls: "wait", text: "CHoCH unused — Reg + Stoch" },
      regression_not_ready: { icon: "R", cls: "wait", text: "1h Regression not ready" },
      regression_no_channel_hit: {
        icon: "R",
        cls: "wait",
        text: "Waiting 1h Reg Up/Down break or same-bar Base BO/BD",
      },
      reg_base_breakout: { icon: "R", cls: "ok", text: "1h uptrend Base BO + green — BUY arm" },
      reg_base_breakdown: { icon: "R", cls: "ok", text: "1h downtrend Base BD + red — SELL arm" },
      reg_base_touch_buy: {
        icon: "R",
        cls: "skip",
        text: "Legacy Base touch→next BUY (disabled)",
      },
      reg_base_touch_sell: {
        icon: "R",
        cls: "skip",
        text: "Legacy Base touch→next SELL (disabled)",
      },
      regression_only: { icon: "R", cls: "ok", text: "Regression path" },
      regression_stoch: { icon: "RS", cls: "ok", text: "1h Reg + 30m Stoch path" },
      regression_mtf_stoch: { icon: "RS", cls: "ok", text: "1h arm + 30m Stoch path" },
      regression_arm_confirm: { icon: "RS", cls: "ok", text: "1h arm → 30m Stoch (no time limit)" },
      regression_arm_stoch: { icon: "RS", cls: "ok", text: "Legacy Reg path (disabled)" },
      vbr_breakout_retest: { icon: "VB", cls: "ok", text: "VBR: 1h HH/LL+vol → 1m confirm → place" },
      vbr_strong_break_1m: {
        icon: "1m",
        cls: "ok",
        text: "Strong break + 1m confirm at VBR level — place",
      },
      vbr_strong_break_5m: {
        icon: "1m",
        cls: "ok",
        text: "Legacy 5m break (use 1m)",
      },
      vbr_retest_hold_1m: {
        icon: "1m",
        cls: "ok",
        text: "Retest hold + 1m confirm at VBR level — place",
      },
      vbr_retest_hold_5m: {
        icon: "1m",
        cls: "ok",
        text: "Legacy 5m retest (use 1m)",
      },
      vbr_1m_retouch: {
        icon: "1m",
        cls: "ok",
        text: "Level retouch + 1m confirm at VBR ±0.05% — place",
      },
      vbr_5m_retouch: {
        icon: "1m",
        cls: "ok",
        text: "Legacy 5m retouch (use 1m)",
      },
      waiting_1m_strong: {
        icon: "1m",
        cls: "wait",
        text: "Waiting strong 1m candle at VBR level",
      },
      waiting_1m_strong_candle: {
        icon: "1m",
        cls: "wait",
        text: "Need strong 1m bull/bear at VBR ±0.05%",
      },
      waiting_5m_confirm: {
        icon: "1m",
        cls: "wait",
        text: "Setup ok — waiting 1m confirm",
      },
      waiting_5m_confirm_candle: {
        icon: "1m",
        cls: "wait",
        text: "Need strong 1m confirm at level",
      },
      need_1m_or_retouch: {
        icon: "1m",
        cls: "wait",
        text: "Waiting 1m break or retouch at level",
      },
      need_5m_retouch: {
        icon: "1m",
        cls: "wait",
        text: "Waiting 1m retouch at VBR level",
      },
      need_1m_retouch: {
        icon: "1m",
        cls: "wait",
        text: "Waiting 1m retouch at VBR level",
      },
      need_vbr_level_price: {
        icon: "EZ",
        cls: "wait",
        text: "Waiting mark inside VBR ±0.05% to place",
      },
      vbr_level_price_miss: {
        icon: "EZ",
        cls: "wait",
        text: "Signal ok — place when price returns to VBR ±0.05%",
      },
      wait_place_in_band: {
        icon: "EZ",
        cls: "wait",
        text: "Waiting place zone VBR ±0.05%",
      },
      waiting_place_zone: {
        icon: "EZ",
        cls: "wait",
        text: "1m signal ok — waiting mark in VBR ±0.05% to place",
      },
      mtf_trend_aligned: {
        icon: "T",
        cls: "ok",
        text: "15m ∧ 30m sticky HH/HL trend aligned — place with trend",
      },
      mtf_trend_against: {
        icon: "T",
        cls: "wait",
        text: "Counter-trend — no place (15m/30m structure against)",
      },
      mtf_trend_unclear: {
        icon: "T",
        cls: "wait",
        text: "15m/30m structure unclear — wait (no place)",
      },
      mtf_trend_block: {
        icon: "T",
        cls: "wait",
        text: "Trend gate blocked place",
      },
      chase_past_hh: {
        icon: "H",
        cls: "wait",
        text: "Too far above HH — wait pullback (no tip chase)",
      },
      chase_past_ll: {
        icon: "H",
        cls: "wait",
        text: "Too far below LL — wait bounce (no tip chase)",
      },
      buy_at_range_high: {
        icon: "H",
        cls: "wait",
        text: "Buy at 5m range high — wait pullback",
      },
      sell_at_range_low: {
        icon: "H",
        cls: "wait",
        text: "Sell at 5m range low — wait bounce",
      },
      rsi_hot_at_high: {
        icon: "H",
        cls: "wait",
        text: "RSI hot at highs — exhaustion, wait cool",
      },
      rsi_cold_at_low: {
        icon: "H",
        cls: "wait",
        text: "RSI cold at lows — exhaustion, wait cool",
      },
      waiting_cool_down: {
        icon: "H",
        cls: "wait",
        text: "Extended chase — wait pullback cool-down",
      },
      high_reversal_block: {
        icon: "H",
        cls: "wait",
        text: "High-reversal filter blocked tip entry",
      },
      waiting_pullback_to_level: {
        icon: "P",
        cls: "wait",
        text: "Wait pullback to HH/LL zone (human entry)",
      },
      vbr_1m_human_zone: {
        icon: "P",
        cls: "ok",
        text: "1m confirm in human zone — place",
      },
      need_human_zone: {
        icon: "P",
        cls: "wait",
        text: "Price still away from HH/LL zone",
      },
      need_1m_in_zone: {
        icon: "1m",
        cls: "wait",
        text: "In zone — waiting strong 1m candle",
      },
      smart_pullback_1m: {
        icon: "S",
        cls: "ok",
        text: "Smart pullback + 1m — place",
      },
      smart_waiting_trend: {
        icon: "S",
        cls: "wait",
        text: "Smart — waiting 15m HH/HL trend",
      },
      smart_waiting_pullback: {
        icon: "S",
        cls: "wait",
        text: "Smart — wait pullback to EMA/swing",
      },
      smart_waiting_dip: {
        icon: "S",
        cls: "wait",
        text: "Smart — need deeper dip from tip",
      },
      smart_waiting_1m_strong: {
        icon: "S",
        cls: "wait",
        text: "Smart — in zone, wait strong 1m",
      },
      smart_1m_expired: {
        icon: "S",
        cls: "wait",
        text: "Smart — 1m confirm expired",
      },
      smart_rsi_hot: {
        icon: "S",
        cls: "wait",
        text: "Smart — RSI hot, no tip buy",
      },
      smart_rsi_cold: {
        icon: "S",
        cls: "wait",
        text: "Smart — RSI cold, no tip sell",
      },
      smart_warming: {
        icon: "S",
        cls: "wait",
        text: "Smart — warming candles",
      },
      waiting_pullback_from_high: {
        icon: "P",
        cls: "wait",
        text: "Wait dip from swing high — no tip buy",
      },
      waiting_pullback_from_low: {
        icon: "P",
        cls: "wait",
        text: "Wait bounce from swing low — no tip sell",
      },
      human_pullback_ok: {
        icon: "P",
        cls: "ok",
        text: "Human pullback OK — near level",
      },
      human_pullback_wait: {
        icon: "P",
        cls: "wait",
        text: "Human entry waiting pullback",
      },
      signal_side_inverted: {
        icon: "↕",
        cls: "ok",
        text: "Signal inverted — BUY↔SELL (SL%/TP% same)",
      },
      signal_inverted_from_BUY: {
        icon: "↕",
        cls: "ok",
        text: "Raw BUY → place SELL",
      },
      signal_inverted_from_SELL: {
        icon: "↕",
        cls: "ok",
        text: "Raw SELL → place BUY",
      },
      wait_pullback_to_level: {
        icon: "H",
        cls: "wait",
        text: "Wait pullback toward HH/LL",
      },
      no_counter_trend_place: {
        icon: "T",
        cls: "wait",
        text: "No counter-trend place",
      },
      need_15m_30m_trend: {
        icon: "T",
        cls: "wait",
        text: "Need clear 15m ∧ 30m trend",
      },
      with_trend: { icon: "T", cls: "ok", text: "With-trend place path" },
      counter_trend_block: {
        icon: "T",
        cls: "wait",
        text: "Blocked — against 15m/30m trend",
      },
      "wait_place_zone_0.05pct": {
        icon: "EZ",
        cls: "wait",
        text: "Break armed — place only inside ±0.05%",
      },
      signal_1m_ok: {
        icon: "1m",
        cls: "ok",
        text: "1m strong confirm — signal ready",
      },
      "place_when_in_0.05pct_band": {
        icon: "EZ",
        cls: "wait",
        text: "Place only when mark is in VBR ±0.05%",
      },
      vbr_choch_and: { icon: "VC", cls: "wait", text: "CHoCH removed — unused" },
      vbr_choch_confirmed: { icon: "VC", cls: "wait", text: "CHoCH removed — unused" },
      missing_choch_confirm: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      choch_against_side: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      choch_confirm_stale: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      choch_chart_only: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      choch_level_confirmed: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      choch_level_not_hh: {
        icon: "HH",
        cls: "wait",
        text: "CHoCH removed — unused",
      },
      choch_level_not_ll: {
        icon: "LL",
        cls: "wait",
        text: "CHoCH removed — unused",
      },
      vbr_ok_waiting_choch: { icon: "C", cls: "wait", text: "CHoCH removed — unused" },
      vbr_waiting_break: { icon: "VB", cls: "wait", text: "Waiting volume breakout" },
      vbr_waiting_retest: { icon: "VB", cls: "wait", text: "Break ok — waiting retest" },
      vbr_retest_disabled: {
        icon: "VB",
        cls: "skip",
        text: "Retouch/retest place OFF — strong-break only",
      },
      retest_disabled: { icon: "VB", cls: "skip", text: "Retest entry disabled" },
      retest_entry_off: { icon: "VB", cls: "skip", text: "No retouch trades" },
      strong_break_only: { icon: "VB", cls: "ok", text: "Place path: strong-break only" },
      vbr_strong_break: {
        icon: "VB",
        cls: "ok",
        text: "Strong volume break — entry (no retest)",
      },
      vbr_strong_break_choch: {
        icon: "VC",
        cls: "wait",
        text: "CHoCH removed — unused",
      },
      vbr_level_not_hh: {
        icon: "HH",
        cls: "bad",
        text: "Break was not prior HH — no BUY place",
      },
      vbr_level_not_ll: {
        icon: "LL",
        cls: "bad",
        text: "Break was not prior LL — no SELL place",
      },
      level_not_hh: { icon: "HH", cls: "bad", text: "Need HH resistance break for BUY" },
      level_not_ll: { icon: "LL", cls: "bad", text: "Need LL support break for SELL" },
      vbr_waiting_hh_ll: {
        icon: "HH",
        cls: "wait",
        text: "Waiting HH (buy) or LL (sell) structure level",
      },
      no_hh_resistance: { icon: "HH", cls: "wait", text: "No prior HH in lookback" },
      no_ll_support: { icon: "LL", cls: "wait", text: "No prior LL in lookback" },
      hh_ll_gate: { icon: "HH", cls: "ok", text: "HH/LL structure gate on" },
      hh_ll_ok: { icon: "HH", cls: "ok", text: "Broke prior HH/LL — place path ok" },
      no_hh_wait_extreme_chart_only: {
        icon: "HH",
        cls: "wait",
        text: "No HH — wait (LH/extreme not a BUY place)",
      },
      no_ll_wait_extreme_chart_only: {
        icon: "LL",
        cls: "wait",
        text: "No LL — wait (HL/extreme not a SELL place)",
      },
      hh_fallback_extreme: {
        icon: "HH",
        cls: "wait",
        text: "Legacy LH fallback removed — need real HH",
      },
      ll_fallback_extreme: {
        icon: "LL",
        cls: "wait",
        text: "Legacy HL fallback removed — need real LL",
      },
      strong_break_entry: { icon: "VB", cls: "ok", text: "Break entry path (tight SL)" },
      same_candle_only: {
        icon: "VB",
        cls: "ok",
        text: "Signal only on breakout candle (not next bar)",
      },
      one_signal_one_trade: {
        icon: "1",
        cls: "ok",
        text: "One signal → one trade (no re-place)",
      },
      entry_zone_ok: {
        icon: "EZ",
        cls: "ok",
        text: "Price still inside small breakout entry zone",
      },
      entry_zone_miss: {
        icon: "EZ",
        cls: "wait",
        text: "Outside place band — waiting return to ±0.05%",
      },
      vbr_entry_zone_missed: {
        icon: "EZ",
        cls: "wait",
        text: "Outside ±0.05% — wait place zone (not a hard miss)",
      },
      left_entry_zone: {
        icon: "EZ",
        cls: "wait",
        text: "Price left place band — waiting re-entry",
      },
      trade_missed: { icon: "MS", cls: "bad", text: "Trade missed for this signal" },
      no_retest: { icon: "VB", cls: "ok", text: "Placed without retest (strong break)" },
      tight_sl: { icon: "SL", cls: "ok", text: "Tight SL at level + ATR risk cap" },
      vbr_waiting_hold: { icon: "VB", cls: "wait", text: "Retest touch — waiting hold" },
      vbr_late_pump: { icon: "VB", cls: "wait", text: "Late pump — no chase" },
      vbr_htf_against: { icon: "VB", cls: "wait", text: "1h trend against break" },
      vbr_retest_failed: { icon: "VB", cls: "wait", text: "Retest failed — cancelled" },
      vbr_setup_invalidated: {
        icon: "VB",
        cls: "wait",
        text: "Price reclaimed zone — old signal cancelled (need new retest)",
      },
      vbr_retest_timeout: { icon: "VB", cls: "wait", text: "Retest timeout" },
      zone_reclaimed_after_signal: {
        icon: "VB",
        cls: "wait",
        text: "Breakout ran through zone — no place without new retest",
      },
      no_new_retest: { icon: "VB", cls: "wait", text: "No retouch yet — wait" },
      stoch_not_ready: { icon: "S", cls: "wait", text: "Legacy Stoch (disabled)" },
      stoch_not_confirming: { icon: "S", cls: "wait", text: "Legacy Stoch (disabled)" },
      htf_conflict: { icon: "TF", cls: "wait", text: "Higher TF conflict — wait" },
      htf_unclear: { icon: "TF", cls: "wait", text: "Higher TF unclear — wait" },
      htf_against_entry: { icon: "TF", cls: "wait", text: "Higher TF against entry — wait" },
      score_below_floor: { icon: "↓", cls: "skip", text: "Score under 80 — skip" },
      signal_stale: { icon: "⏱", cls: "skip", text: "1m signal expired (>60s) — skip" },
      signal_1m_expired: {
        icon: "⏱",
        cls: "skip",
        text: "1m candle window over — signal dead",
      },
      signal_1m_only: {
        icon: "1m",
        cls: "ok",
        text: "Place only inside that same 1m candle",
      },
      place_same_1m_candle: {
        icon: "1m",
        cls: "ok",
        text: "1m confirm → place this minute only",
      },
      need_1m_confirm_time: {
        icon: "1m",
        cls: "wait",
        text: "Need 1m confirm timestamp",
      },
      signal_1m_live: {
        icon: "1m",
        cls: "ok",
        text: "1m signal live — place now",
      },
      side_disabled: { icon: "⊘", cls: "skip", text: "This side is disabled" },
      volume_ratio_below: { icon: "░", cls: "skip", text: "Volume too weak — skip" },
      live_not_armed: { icon: "🔒", cls: "skip", text: "Live / Public Lead lock still ON" },
      missing_credentials: { icon: "🔑", cls: "skip", text: "API key missing" },
      public_lead_not_ready: { icon: "L", cls: "skip", text: "Public Lead key/status not ready" },
      public_lead_check_failed: { icon: "L", cls: "skip", text: "Public Lead status check failed" },
      qty_below_exchange_filters: { icon: "▭", cls: "skip", text: "Size too small for this symbol" },
      protection_failed_flattened: { icon: "⚠", cls: "skip", text: "SL/TP failed — position flattened" },
      live_opened_protected: { icon: "🛡", cls: "ok", text: "Live entry + SL + TP 1.5% (flip still on)" },
      signal_flip: { icon: "⇄", cls: "ok", text: "Closed on opposite direction signal" },
      manual_live: { icon: "▶", cls: "ok", text: "Manual live order" },
      manual: { icon: "▶", cls: "ok", text: "Manual order" },
    };
    return map[code] || { icon: "•", cls: "wait", text: code || "—" };
  }

  function humanReason(code) {
    return reasonMeta(code).text;
  }

  function reasonChip(code) {
    const m = reasonMeta(code);
    return `<span class="reason-chip ${m.cls}"><span class="reason-ico">${m.icon}</span>${m.text}</span>`;
  }

  function sideBadge(side) {
    const s = String(side || "").toUpperCase();
    if (s === "BUY" || s === "LONG") {
      return `<span class="badge badge-long"><span class="icon-tri up"></span> LONG</span>`;
    }
    if (s === "SELL" || s === "SHORT") {
      return `<span class="badge badge-short"><span class="icon-tri down"></span> SHORT</span>`;
    }
    return `<span class="badge badge-wait"><span class="icon-pause"></span> WAIT</span>`;
  }

  function gateBucketMeta(code) {
    const map = {
      place_ready: { label: "Place ready", mean: "সব confirm মিলেছে — place হতে পারে", cls: "ok" },
      waiting_30m_confirm: {
        label: "waiting_reg_confirm",
        mean: "Legacy 1h wait (removed from place path)",
        cls: "wait",
      },
      waiting_reg_confirm: {
        label: "waiting_reg_confirm",
        mean: "Legacy — zone gate removed; place is 1h Reg → 30m Stoch → cool-down",
        cls: "wait",
      },
      waiting_cool_down: {
        label: "waiting_cool_down",
        mean: "Momentum Cool-Down (Option A) — Reg+Stoch OK but stretch/RSI/volume still extended; wait pullback",
        cls: "wait",
      },
      anti_chase: {
        label: "waiting_cool_down",
        mean: "Momentum Cool-Down (Option A) — Reg+Stoch OK but stretch/RSI/volume still extended; wait pullback",
        cls: "wait",
      },
      cool_down_ok: {
        label: "cool_down_ok",
        mean: "Momentum Cool-Down cleared (not extended / pullback+RSI ok)",
        cls: "ok",
      },
      stoch_not_confirming: {
        label: "stoch_not_confirming",
        mean: "1h arm আছে, 30m Stoch opposite",
        cls: "wait",
      },
      stoch_not_ready: {
        label: "stoch_not_ready",
        mean: "30m Stochastic ready না",
        cls: "wait",
      },
      score_below_floor: {
        label: "score_below_floor",
        mean: "প্রায় ready, score 80-এর নিচে",
        cls: "skip",
      },
      regression_no_channel_hit: {
        label: "regression_no_channel_hit",
        mean: "1h Reg up/down/base BO-BD নেই → arm হয় না",
        cls: "mute",
      },
      signal_already_placed: {
        label: "signal_already_placed",
        mean: "এই 1h signal_id-তে place হয়েছে — নতুন arm ছাড়া আর place নয় (hard one-place)",
        cls: "skip",
      },
      signal_discarded: {
        label: "signal_already_placed",
        mean: "এই 1h signal_id-তে place হয়েছে — নতুন arm ছাড়া আর place নয় (hard one-place)",
        cls: "skip",
      },
      waiting_recheck: {
        label: "waiting_recheck",
        mean: "Removed — one signal one trade (no 10m soft recheck)",
        cls: "skip",
      },
      one_place_per_signal: {
        label: "one_place_per_signal",
        mean: "One signal → one trade only (no timed re-place)",
        cls: "skip",
      },
      structure_sl_too_wide: {
        label: "structure_sl_too_wide",
        mean: "Structure SL >> $0.50 cap (clamp ratio high) → place skip",
        cls: "skip",
      },
      no_usable_structure_sl: {
        label: "no_usable_structure_sl",
        mean: "Protective Reg/swing SL নেই → place skip",
        cls: "skip",
      },
      warming: { label: "warming", mean: "candle কম / analysis চলছে", cls: "mute" },
      error: { label: "error", mean: "analysis error", cls: "bad" },
    };
    return (
      map[code] || {
        label: code || "other",
        mean: humanReason(code),
        cls: "wait",
      }
    );
  }

  function shortPair(sym) {
    return String(sym || "").replace(/USDT$/i, "");
  }

  function coolDownPayload(a) {
    return a?.cool_down || a?.decision?.cool_down || {};
  }

  /** Option A flags: stretch / RSI / volume climax — for gate chips + tooltips */
  function coolDownSummary(a) {
    const cool = coolDownPayload(a);
    if (!cool || (!cool.reason && !(cool.metrics && Object.keys(cool.metrics).length))) return "";
    const m = cool.metrics || {};
    const bits = [];
    if (cool.reason) bits.push(String(cool.reason));
    if (m.stretch != null && Number.isFinite(Number(m.stretch))) {
      bits.push(`stretch=${Number(m.stretch).toFixed(2)}`);
    }
    if (m.stretch_up != null && Number.isFinite(Number(m.stretch_up))) {
      bits.push(`up=${Number(m.stretch_up).toFixed(2)}`);
    }
    if (m.stretch_down != null && Number.isFinite(Number(m.stretch_down))) {
      bits.push(`dn=${Number(m.stretch_down).toFixed(2)}`);
    }
    if (m.rsi != null && Number.isFinite(Number(m.rsi))) {
      bits.push(`RSI=${Number(m.rsi).toFixed(0)}`);
    }
    if (m.rsi_extreme) bits.push("RSI_ext");
    if (m.adverse_stretch) bits.push("adverse");
    if (m.consecutive) bits.push(`consec=${m.consecutive}`);
    if (m.climax_follow_through) bits.push("vol_climax");
    else if (m.extended && cool.ok === false) bits.push("extended");
    if (m.pullback_ok === true) bits.push("pullback_ok");
    else if (m.pullback_ok === false && cool.ok === false) bits.push("no_pullback");
    if (m.rsi_cool_ok === true) bits.push("RSI_cool");
    else if (m.rsi_cool_ok === false && cool.ok === false && m.extended) bits.push("RSI_hot");
    if (m.near_extreme_ok === true) bits.push("near_ext");
    if (m.adverse_chase && m.pullback_ok && cool.ok === false) bits.push("need_rsi_cool");
    (cool.rejects || []).forEach((r) => {
      const s = String(r || "");
      if (!s || s === "anti_chase" || s === "waiting_cool_down") return;
      if (bits.some((b) => b.includes(s.split("=")[0]))) return;
      if (
        /stretch|consecutive|volume|still_extended|climax|adverse_need|rsi_extreme/i.test(s)
      ) {
        bits.push(s);
      }
    });
    return bits.slice(0, 7).join(" · ");
  }

  function normalizeGateReason(reason) {
    const r = String(reason || "");
    if (r === "anti_chase") return "waiting_cool_down";
    return r || "unknown";
  }

  function classifyPipelineStep(a) {
    const d = a?.decision || {};
    const v = a?.vbr || {};
    const reason = normalizeGateReason(d.reason || v.reason);
    const vReason = String(v.reason || "");
    const state = String(v.state || "");
    const side = d.side || v.side || "";
    const vol =
      v.break_volume_ratio != null && Number.isFinite(Number(v.break_volume_ratio))
        ? Number(v.break_volume_ratio)
        : null;
    const volTxt = vol != null ? `vol×${vol.toFixed(2)}` : "";
    const note = (...parts) => parts.filter(Boolean).join(" · ");

    if (a?.status === "error") {
      const why = String(a.why || "error");
      if (/http_418|binance_ip_ban|-1003|too many requests/i.test(why)) {
        return { step: "rate", side: "", note: why.slice(0, 80) };
      }
      return { step: "fail", side: "", note: why };
    }
    if (!a || !Object.keys(a).length || a.status === "warming") {
      return { step: "vol", side: "", note: "warming" };
    }
    if (d.ok || a?.place_ready) {
      return { step: "live", side, note: note(side, reason || "place ready") };
    }

    // 1m signal ready (Signal feed) — Live until mark re-enters ±0.05% to place
    const signalArmedReasons = new Set([
      "waiting_place_zone",
      "wait_place_in_band",
      "vbr_level_price_miss",
      "need_vbr_level_price",
    ]);
    if (
      a?.signal_ready ||
      signalArmedReasons.has(reason) ||
      signalArmedReasons.has(vReason)
    ) {
      return {
        step: "live",
        side,
        note: note(side, volTxt, "1m signal · place now"),
      };
    }

    // Trend place-gate wait is NOT a hard miss
    const placeWaitReasons = new Set([
      "vbr_entry_zone_missed",
      "left_entry_zone",
      "wait_retouch_at_level",
      "mtf_trend_against",
      "mtf_trend_unclear",
      "smart_waiting_pullback",
      "smart_waiting_dip",
      "smart_waiting_1m_strong",
      "smart_waiting_1m",
      "smart_rsi_hot",
      "smart_rsi_cold",
      "smart_1m_expired",
    ]);
    if (placeWaitReasons.has(reason) || placeWaitReasons.has(vReason)) {
      const trendWait =
        reason === "mtf_trend_against" || reason === "mtf_trend_unclear"
          ? "wait 15m/30m trend"
          : reason.startsWith("smart_")
            ? humanReason(reason)
            : "wait next gate";
      return { step: "vbr", side, note: note(side, volTxt, trendWait) };
    }
    if (
      reason === "smart_waiting_trend" ||
      reason === "smart_warming" ||
      reason === "smart_need_level"
    ) {
      return { step: "vol", side, note: note(side, humanReason(reason)) };
    }

    const missReasons = new Set([
      "no_chase_past_hh_ll",
      "trade_missed",
      "signal_already_placed",
      "signal_discarded",
      "waiting_recheck",
      "one_place_per_signal",
      "signal_1m_expired",
      "signal_stale",
      "vbr_level_not_hh",
      "vbr_level_not_ll",
      "level_not_hh",
      "level_not_ll",
    ]);
    if (missReasons.has(reason) || missReasons.has(vReason)) {
      return { step: "miss", side, note: note(side, volTxt, reason || vReason) };
    }

    const failReasons = new Set([
      "vbr_retest_failed",
      "vbr_setup_invalidated",
      "vbr_retest_timeout",
      "vbr_htf_against",
      "vbr_sl_invalid",
      "vbr_late_pump",
    ]);
    // HH/LL miss uses INVALID state but must stay on Miss (not Fail)
    if (
      (failReasons.has(reason) || failReasons.has(vReason) || state === "INVALID") &&
      !missReasons.has(reason) &&
      !missReasons.has(vReason)
    ) {
      return { step: "fail", side, note: note(side, volTxt, reason || vReason || state) };
    }

    const breakActive = new Set([
      "vbr_waiting_retest",
      "vbr_retest_disabled",
      "vbr_waiting_hold",
      "vbr_strong_break",
      "vbr_retest_hold",
      "vbr_strong_break_1m",
      "vbr_retest_hold_1m",
      "waiting_1m_strong",
      "waiting_1m_strong_candle",
      "waiting_5m_confirm",
      "waiting_5m_confirm_candle",
      "need_1m_or_retouch",
      "need_5m_retouch",
      "need_1m_retouch",
      "vbr_5m_retouch",
      "vbr_1m_retouch",
      "missing_choch_confirm",
      "choch_against_side",
      "choch_confirm_stale",
      "vbr_ok_waiting_choch",
      "choch_level_not_hh",
      "choch_level_not_ll",
    ]);
    const breakStates = new Set(["BREAK_WATCH", "RETEST_TOUCH", "ENTRY_SIGNAL"]);
    if (
      breakActive.has(reason) ||
      breakActive.has(vReason) ||
      breakStates.has(state) ||
      (v.break_time != null && reason !== "vbr_waiting_break" && vReason !== "vbr_waiting_break")
    ) {
      return { step: "vbr", side, note: note(side, volTxt, reason || vReason || state) };
    }

    return {
      step: "vol",
      side,
      note: note(side, reason || vReason || "need vol≥1.5× break"),
    };
  }

  function renderGateMeter() {
    const el = $("gate-meter");
    if (!el) return;
    const pairs = state?.controls?.watchlist || PAIR_OPTIONS;
    const analyses = state?.analyses || {};
    let opens = realPositions(state?.open_trades || []);
    if (!opens.length) opens = realPositions(state?.exchange_positions || []);
    const openBySym = new Map();
    opens.forEach((t) => {
      const sym = String(t.symbol || "").toUpperCase();
      if (sym && !openBySym.has(sym)) openBySym.set(sym, t);
    });
    const openSyms = new Set(openBySym.keys());

    const tabs = {
      open: {
        id: "open",
        ico: "◆",
        label: "Open",
        mean: "Live positions only — not listed in Miss/Fail/pipeline tabs",
        rows: [],
        group: "book",
      },
      live: {
        id: "live",
        ico: "●",
        label: "Live",
        mean: "1m candle live (≤60s) → place now · sticky 15m∧30m HH/HL",
        rows: [],
        group: "action",
      },
      vbr: {
        id: "vbr",
        ico: "▲",
        label: "Break",
        mean: "Volume break seen — next gate still pending",
        rows: [],
        group: "action",
      },
      vol: {
        id: "vol",
        ico: "▣",
        label: "Watch",
        mean: "Waiting HH (buy) / LL (sell) break with volume ≥1.5×",
        rows: [],
        group: "action",
      },
      miss: {
        id: "miss",
        ico: "∅",
        label: "Miss",
        mean: "Missed (HL/LH break, zone left, or consumed) — no place",
        rows: [],
        group: "status",
      },
      fail: {
        id: "fail",
        ico: "✕",
        label: "Fail",
        mean: "Setup dead this cycle (invalid / retest fail / timeout)",
        rows: [],
        group: "status",
      },
      rate: {
        id: "rate",
        ico: "⏳",
        label: "Rate",
        mean: "Binance REST cool-down — auto resumes",
        rows: [],
        group: "status",
      },
    };

    // 1) Open book — exclusive (never also Miss / Fail / Live…)
    openBySym.forEach((t, sym) => {
      const side = String(t.side || "").toUpperCase();
      const pnl = tradePnlUsdt(t);
      tabs.open.rows.push({
        sym,
        side,
        pnl,
        status: t.trail_status || "OPEN",
        extra: [
          side,
          t.trail_status || "OPEN",
          pnl != null ? `uPnL $${fmtNum(pnl, 2)}` : "",
          t.sl != null ? `SL ${fmtNum(t.sl, 6)}` : "",
          t.tp != null ? `TP ${fmtNum(t.tp, 6)}` : "",
        ]
          .filter(Boolean)
          .join(" · "),
      });
    });
    tabs.open.rows.sort((a, b) => (Number(b.pnl) || 0) - (Number(a.pnl) || 0));

    // 2) Pipeline for pairs WITHOUT an open position
    pairs.forEach((sym) => {
      const key = String(sym || "").toUpperCase();
      if (openSyms.has(key)) return;
      const hit = classifyPipelineStep(analyses[sym] || analyses[key]);
      const bucket = tabs[hit.step] || tabs.vol;
      // signal_already_placed without open book → Miss is fine (consumed / flattened)
      bucket.rows.push({
        sym: key,
        side: hit.side || "",
        extra: hit.note || "",
      });
    });

    // Hide empty status tabs unless selected; always show action + open
    const primary = ["open", "live", "vbr", "vol"];
    const secondary = ["miss", "fail", "rate"].filter(
      (id) => tabs[id].rows.length > 0 || gateTab === id
    );
    const order = [...primary, ...secondary];
    if (!order.includes(gateTab)) gateTab = tabs.live.rows.length ? "live" : "open";
    const active = tabs[gateTab] || tabs.live;

    const tabBtn = (id) => {
      const t = tabs[id];
      const on = id === gateTab ? " active-tab" : "";
      const empty = t.rows.length === 0 ? " gate-tab-empty" : "";
      const hot = id === "live" && t.rows.length ? " gate-tab-hot" : "";
      const book = id === "open" && t.rows.length ? " gate-tab-book" : "";
      return `<button type="button" class="ghost history-tab gate-tab${on}${empty}${hot}${book}" data-gate="${id}">
        <span class="gate-ico" aria-hidden="true">${t.ico}</span> ${t.label}
        <b>${t.rows.length}</b>
      </button>`;
    };

    const chips = active.rows
      .map((r) => {
        const tip = r.extra ? ` title="${String(r.extra).replace(/"/g, "&quot;")}"` : "";
        const sideCls =
          r.side === "BUY" ? " buy" : r.side === "SELL" ? " sell" : "";
        const side = r.side ? `<span class="gate-extra${sideCls}">${r.side}</span>` : "";
        const pnl =
          r.pnl != null
            ? `<span class="gate-pnl ${r.pnl >= 0 ? "pos" : "neg"}">${r.pnl >= 0 ? "+" : ""}${fmtNum(r.pnl, 2)}</span>`
            : "";
        return `<button type="button" class="gate-pair${sideCls}" data-pair="${r.sym}"${tip}>
          <span class="gate-sym">${shortPair(r.sym)}</span>${side}${pnl}
        </button>`;
      })
      .join("");

    const emptyHint =
      active.id === "open"
        ? "No open trades — Live tab shows place-ready signals"
        : `No pairs in ${active.label}`;

    el.innerHTML = `
      <div class="gate-pipe-head">
        <div class="history-tabs gate-tabs gate-tabs-primary" role="tablist" aria-label="Action steps">
          ${primary.map(tabBtn).join("")}
        </div>
        ${
          secondary.length
            ? `<div class="history-tabs gate-tabs gate-tabs-status" role="tablist" aria-label="Status">${secondary
                .map(tabBtn)
                .join("")}</div>`
            : ""
        }
        <div class="gate-mean"><b>${active.label}</b> · ${active.mean}</div>
      </div>
      <div class="gate-pairs gate-pairs-panel">${chips || `<span class="muted">${emptyHint}</span>`}</div>`;

    el.querySelectorAll("button.gate-tab[data-gate]").forEach((btn) => {
      btn.onclick = () => {
        gateTab = btn.getAttribute("data-gate") || "live";
        renderGateMeter();
      };
    });
    el.querySelectorAll("button[data-pair]").forEach((btn) => {
      btn.onclick = () => {
        const sym = btn.getAttribute("data-pair");
        if (gateTab === "open") {
          // Jump to chart for that open position
          showTab("trade");
        }
        switchChartPair(sym);
      };
    });
  }

  function baseAssetFromSym(sym) {
    let s = String(sym || "")
      .toUpperCase()
      .replace(/[:/]/g, "")
      .replace(/(USDT|BUSD|USDC|FDUSD|USD)$/i, "");
    if (s.startsWith("1000000")) s = s.slice(7);
    else if (s.startsWith("1000")) s = s.slice(4);
    return s || "BTC";
  }

  function iconBaseCandidates(sym) {
    const raw = String(sym || "")
      .toUpperCase()
      .replace(/[:/]/g, "")
      .replace(/(USDT|BUSD|USDC|FDUSD|USD)$/i, "");
    const base = baseAssetFromSym(sym);
    const out = [];
    const push = (x) => {
      const v = String(x || "").toUpperCase();
      if (v && !out.includes(v)) out.push(v);
    };
    push(base);
    push(raw);
    if (raw.startsWith("1000")) push(raw.slice(4));
    if (raw.startsWith("1000000")) push(raw.slice(7));
    // e.g. BEAMX → BEAM
    if (/X$/.test(base) && base.length > 3) push(base.slice(0, -1));
    return out;
  }

  function binanceIconChain(sym) {
    const bases = iconBaseCandidates(sym);
    const chain = [];
    const add = (u) => {
      if (u && !chain.includes(u)) chain.push(u);
    };
    bases.forEach((b) => {
      // Browser often can load official Binance logos even when server GETs 403
      add(`https://bin.bnbstatic.com/static/assets/logos/${b}.png`);
      add(`https://cdn.jsdelivr.net/gh/lindomar-oliveira/binance-data-plus/assets/img/${b}.png`);
      add(`https://cdn.jsdelivr.net/gh/prasangapokharel/crypto-icons@v1.0.0/binance/${b}.png`);
      add(`https://assets.coincap.io/assets/icons/${b.toLowerCase()}@2x.png`);
      add(`https://cdn.jsdelivr.net/gh/vadimmalykhin/binance-icons/crypto/${b.toLowerCase()}.svg`);
      add(
        `https://cdn.jsdelivr.net/gh/spothq/cryptocurrency-icons@master/32/color/${b.toLowerCase()}.png`
      );
    });
    return { chain, letter: (bases[0] || "?").slice(0, 1), base: bases[0] || "TOKEN" };
  }

  function makePairLetterAvatar(letter, base) {
    const el = document.createElement("span");
    el.className = "pair-ico-letter";
    el.textContent = letter || "?";
    // stable soft hue from symbol
    let h = 0;
    const s = String(base || letter || "X");
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360;
    el.style.background = `linear-gradient(145deg, hsl(${h} 42% 28%), hsl(${(h + 40) % 360} 38% 18%))`;
    el.title = `${base} (no logo)`;
    return el;
  }

  function bindPairIcon(img, sym) {
    if (!img) return;
    const key = String(sym || img.closest("[data-pair]")?.getAttribute("data-pair") || "").toUpperCase();
    const cached = key ? pairIconCache.get(key) : null;
    if (cached?.src) {
      img.onload = null;
      img.onerror = null;
      if (img.src !== cached.src) img.src = cached.src;
      return;
    }
    if (cached?.letter) {
      img.replaceWith(makePairLetterAvatar(cached.letter, cached.base || cached.letter));
      return;
    }
    let chain = [];
    try {
      chain = JSON.parse(img.getAttribute("data-chain") || "[]");
    } catch (_) {
      chain = [];
    }
    let i = 0;
    const letter = img.getAttribute("data-letter") || "?";
    const base = img.getAttribute("data-base") || letter;
    img.onload = () => {
      if (key) pairIconCache.set(key, { src: img.currentSrc || img.src });
    };
    img.onerror = () => {
      i += 1;
      if (i < chain.length) {
        img.src = chain[i];
        return;
      }
      img.onerror = null;
      img.onload = null;
      if (key) pairIconCache.set(key, { letter, base });
      img.replaceWith(makePairLetterAvatar(letter, base));
    };
  }

  function stepBadge(step) {
    const map = {
      live: { t: "Live", cls: "live" },
      vbr: { t: "Break", cls: "break" },
      vol: { t: "Vol", cls: "vol" },
      miss: { t: "Miss", cls: "miss" },
      fail: { t: "Fail", cls: "fail" },
      rate: { t: "Rate", cls: "rate" },
    };
    return map[step] || map.vol;
  }

  function pairCardModel(sym, analyses, focus) {
    const a = analyses[sym] || {};
    const d = a.decision || {};
    const hit = classifyPipelineStep(a);
    const badge = stepBadge(hit.step);
    const ok = !!d.ok;
    const side = hit.side || d.side || "";
    const coolWait = !ok && normalizeGateReason(d.reason) === "waiting_cool_down";
    const cls = [
      "pair-card",
      ok ? "on" : a.status === "error" || hit.step === "fail" ? "off" : coolWait ? "cool" : "warn",
      sym === focus ? "active" : "",
      hit.step === "miss" ? "missed" : "",
    ]
      .filter(Boolean)
      .join(" ");
    const tip = String(hit.note || coolDownSummary(a) || "");
    return { sym, a, hit, badge, side, cls, tip };
  }

  function ensurePairIcon(wrap, sym) {
    if (!wrap) return;
    const cached = pairIconCache.get(String(sym).toUpperCase());
    if (wrap.querySelector("img.pair-ico, .pair-ico-letter")) {
      // keep existing icon node — no blink
      return;
    }
    if (cached?.letter) {
      wrap.appendChild(makePairLetterAvatar(cached.letter, cached.base || cached.letter));
      return;
    }
    const ico = binanceIconChain(sym);
    const img = document.createElement("img");
    img.className = "pair-ico";
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    img.setAttribute("data-letter", ico.letter);
    img.setAttribute("data-base", ico.base);
    img.setAttribute("data-chain", JSON.stringify(ico.chain));
    img.src = cached?.src || ico.chain[0] || "";
    wrap.appendChild(img);
    bindPairIcon(img, sym);
  }

  function renderPairStrip(opts = {}) {
    const el = $("pair-strip");
    if (!el) return;
    const force = !!opts.force;
    const pairs = state?.controls?.watchlist || PAIR_OPTIONS;
    const analyses = state?.analyses || {};
    const focus = String(
      lockedPair || state?.controls?.symbol || $("symbol")?.value || "BTCUSDT"
    ).toUpperCase();
    const q = String(pairSearch || "")
      .trim()
      .toUpperCase()
      .replace(/[^A-Z0-9]/g, "");
    const filtered = pairs.filter((sym) => {
      if (!q) return true;
      const s = String(sym || "").toUpperCase();
      const base = baseAssetFromSym(s);
      return s.includes(q) || base.includes(q) || s.replace("USDT", "").includes(q);
    });
    const countEl = $("pair-count");
    if (countEl) countEl.textContent = `${filtered.length}/${pairs.length}`;

    // Skip no-op rebuilds (price ticks used to redraw icons every second)
    const sig = filtered
      .map((sym) => {
        const m = pairCardModel(sym, analyses, focus);
        return `${sym}|${m.cls}|${m.side}|${m.badge.t}|${m.hit.step}`;
      })
      .join(";");
    const listSig = `${q}|${focus}|${filtered.length}|${sig}`;
    if (!force && listSig === lastPairStripSig && el.querySelector(".pair-card")) {
      renderGateMeter();
      return;
    }
    lastPairStripSig = listSig;

    if (!filtered.length) {
      el.innerHTML = `<div class="muted pair-empty">No pair match “${pairSearch}”</div>`;
      renderPairTabs(focus);
      renderGateMeter();
      return;
    }

    const want = new Set(filtered.map((s) => String(s).toUpperCase()));
    // Remove cards no longer visible
    [...el.querySelectorAll("button.pair-card[data-pair]")].forEach((btn) => {
      const sym = String(btn.getAttribute("data-pair") || "").toUpperCase();
      if (!want.has(sym)) btn.remove();
    });
    el.querySelectorAll(".pair-empty").forEach((n) => n.remove());

    const existing = new Map(
      [...el.querySelectorAll("button.pair-card[data-pair]")].map((btn) => [
        String(btn.getAttribute("data-pair") || "").toUpperCase(),
        btn,
      ])
    );

    filtered.forEach((sym) => {
      const key = String(sym).toUpperCase();
      const m = pairCardModel(sym, analyses, focus);
      const sideCls = m.side === "BUY" ? "buy" : m.side === "SELL" ? "sell" : "";
      let btn = existing.get(key);
      if (!btn) {
        btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("data-pair", sym);
        btn.innerHTML = `<span class="pair-ico-wrap"></span>
          <span class="pair-meta">
            <span class="pair-sym">${shortPair(sym)}</span>
            <span class="pair-sub"><span class="pair-side"></span><span class="pair-step"></span></span>
          </span>`;
        btn.onclick = () => switchChartPair(btn.getAttribute("data-pair"));
        el.appendChild(btn);
        ensurePairIcon(btn.querySelector(".pair-ico-wrap"), sym);
      }
      btn.className = m.cls;
      btn.title = m.tip;
      const sideEl = btn.querySelector(".pair-side");
      const stepEl = btn.querySelector(".pair-step");
      if (sideEl) {
        sideEl.className = `pair-side ${sideCls}${m.side ? "" : " muted"}`.trim();
        sideEl.textContent = m.side || "—";
      }
      if (stepEl) {
        stepEl.className = `pair-step ${m.badge.cls}`;
        stepEl.textContent = m.badge.t;
      }
      // Keep DOM order aligned with filtered list
      el.appendChild(btn);
    });

    renderPairTabs(focus);
    renderGateMeter();
  }

  function renderPairTabs(active) {
    const el = $("pair-tabs");
    if (!el) return;
    const pairs = state?.controls?.watchlist || PAIR_OPTIONS;
    const cur = active || $("symbol")?.value || "BTCUSDT";
    el.innerHTML = pairs
      .map(
        (sym) =>
          `<button type="button" data-pair="${sym}" class="${sym === cur ? "active" : ""}">${sym.replace("USDT", "")}</button>`
      )
      .join("");
    el.querySelectorAll("button[data-pair]").forEach((btn) => {
      btn.onclick = () => switchChartPair(btn.getAttribute("data-pair"));
    });
  }

  function chartSymbol() {
    return String($("symbol")?.value || state?.controls?.symbol || "BTCUSDT").toUpperCase();
  }

  function forChartSymbol(rows) {
    const sym = chartSymbol();
    return (rows || []).filter((r) => String(r?.symbol || "").toUpperCase() === sym);
  }

  function realPositions(rows) {
    return (rows || []).filter((r) => {
      const size = Number(r.size ?? r.quantity ?? 0);
      const entry = Number(r.entry_price ?? 0);
      return Number.isFinite(size) && size > 0 && Number.isFinite(entry) && entry > 0;
    });
  }

  function clearChartSeries() {
    try {
      if (candleSeries) {
        candleSeries.setData([]);
        candleSeries.setMarkers([]);
      }
      if (volumeSeries) volumeSeries.setData([]);
      if (stochKSeries) stochKSeries.setData([]);
      if (stochDSeries) stochDSeries.setData([]);
      [regBaseSeries, regUpSeries, regDownSeries, reg30BaseSeries, reg30UpSeries, reg30DownSeries].forEach(
        (s) => {
          try {
            if (s) s.setData([]);
          } catch (_) {}
        }
      );
      const legend = $("tv-legend");
      if (legend) legend.textContent = "Loading…";
      const why = $("chart-why");
      if (why) why.textContent = "";
    } catch (_) {}
  }

  function lockChartPair(sym) {
    const s = String(sym || "").replace("/", "").toUpperCase();
    if (!s) return;
    manualPairLock = true;
    lockedPair = s;
  }

  function focusPairOrLocked() {
    if (manualPairLock && lockedPair) return lockedPair;
    return String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
  }

  async function resyncLockedPairIfDrifted(serverSym) {
    if (!manualPairLock || !lockedPair) return;
    const srv = String(serverSym || "").toUpperCase();
    if (!srv || srv === lockedPair) return;
    const now = Date.now();
    if (now - lockResyncAt < 2500) return;
    lockResyncAt = now;
    try {
      await api("/api/controls", {
        method: "POST",
        body: JSON.stringify({
          symbol: lockedPair,
          interval: $("interval").value || "1h",
          chart_source: $("chart-source").value || "live",
        }),
      });
    } catch (_) {}
  }

  async function switchChartPair(symbol) {
    if (!symbol) return;
    const sym = String(symbol).replace("/", "").toUpperCase();
    const gen = ++pairSwitchGen;
    lockChartPair(sym);
    $("symbol").value = sym;
    // Optimistic focus — reject WS ticks for the prior pair while /api/controls is in flight
    if (!state) state = {};
    state.controls = { ...(state.controls || {}), symbol: sym };
    state.chart = {
      symbol: sym,
      interval: state.controls.interval || $("interval")?.value || "1h",
      source: "live",
      candles: [],
      markers: [],
    };
    userPinnedView = false;
    chartBootstrapped = false;
    // Force next drawChart to treat this as a new context (same 4h times ≠ same pair)
    lastChartSymbol = null;
    lastChartInterval = null;
    lastCandleSig = "";
    lastMarkerSig = "";
    lastRegSig = "";
    lastStochSig = "";
    updateFollowBtn();
    clearPriceLines();
    clearChartSeries();
    const title = $("chart-title");
    if (title) title.textContent = `Chart · ${sym}`;
    renderPairTabs(sym);
    const body = {
      symbol: sym,
      interval: $("interval").value || "1h",
      chart_source: $("chart-source").value || "live",
    };
    try {
      let st = await api("/api/controls", { method: "POST", body: JSON.stringify(body) });
      // Rapid clicks: a slower prior POST must not re-lock / redraw the old pair
      if (gen !== pairSwitchGen || lockedPair !== sym) return;
      let chartSym = String(st?.chart?.symbol || st?.controls?.symbol || "").toUpperCase();
      let candles = st?.chart?.candles;
      // Server race / empty buffer — one hard retry for THIS pair only
      if (chartSym !== sym || !Array.isArray(candles) || !candles.length) {
        st = await api("/api/controls", { method: "POST", body: JSON.stringify(body) });
        if (gen !== pairSwitchGen || lockedPair !== sym) return;
        chartSym = String(st?.chart?.symbol || st?.controls?.symbol || "").toUpperCase();
        candles = st?.chart?.candles;
      }
      if (chartSym && chartSym !== sym) {
        console.warn("switchChartPair: server returned", chartSym, "wanted", sym);
        return;
      }
      applyControls(st.controls, { allowSymbol: true });
      if (st.analyses) state.analyses = st.analyses;
      state.controls = { ...(st.controls || state.controls || {}), symbol: sym };
      if (Array.isArray(candles) && candles.length) {
        state.chart = { ...st.chart, symbol: sym };
        drawChart(state.chart);
      }
      if (gen !== pairSwitchGen || lockedPair !== sym) return;
      const snap = await api("/api/state");
      if (gen !== pairSwitchGen || lockedPair !== sym) return;
      // Apply state lists, but never let a drifted focus chart overwrite this pair
      const keepChart = state.chart;
      ingest(snap);
      if (gen !== pairSwitchGen || lockedPair !== sym) return;
      state.controls = { ...(state.controls || {}), symbol: sym };
      $("symbol").value = sym;
      const snapChartSym = String(snap?.chart?.symbol || "").toUpperCase();
      if (
        snapChartSym === sym &&
        Array.isArray(snap?.chart?.candles) &&
        snap.chart.candles.length
      ) {
        state.chart = { ...snap.chart, symbol: sym };
        drawChart(state.chart);
      } else if (keepChart && Array.isArray(keepChart.candles) && keepChart.candles.length) {
        state.chart = { ...keepChart, symbol: sym };
        drawChart(state.chart);
      }
      renderOpens(realPositions(forChartSymbol(state.open_trades || snap.open_trades)));
      renderExPos(realPositions(forChartSymbol(state.exchange_positions || snap.exchange_positions)));
      renderOrders(forChartSymbol(state.open_orders || snap.open_orders));
    } catch (err) {
      if (gen === pairSwitchGen) console.warn("switchChartPair", err);
    }
  }

  function renderBotStatus() {
    const el = $("bot-status");
    if (!el) return;
    const c = state?.controls || {};
    const a = state?.account || {};
    const d = state?.analysis?.decision || {};
    const live = c.mode === "live" || c.mode === "public_lead";
    const started = !!c.trading_enabled;
    const armedHint = live ? "Public Lead" : "Paper mode";
    const startHint = started ? "AUTO ON" : "AUTO OFF";
    const sigHint = d.ok
      ? `Signal ${d.side || ""} score ${fmtNum(d.score, 0)}`
      : `Wait (${humanReason(d.reason)})`;
    const bal = a.available_balance ?? a.wallet_balance;
    const lead = a.lead || {};
    const walletChip =
      live && lead.checked && !lead.is_lead_trader
        ? "Lead Wallet · need Lead API key"
        : `${a.wallet_label || (live ? "Lead Wallet" : "Wallet")} ${bal != null ? fmtNum(bal, 2) : "—"} USDT`;
    el.innerHTML = `
      <span class="status-chip ${live ? "on" : "warn"}"><span class="dot"></span>${armedHint}</span>
      <span class="status-chip ${started ? "on" : "off"}"><span class="dot"></span>${startHint}</span>
      <span class="status-chip ${d.ok ? "on" : "warn"}"><span class="dot"></span>${sigHint}</span>
      <span class="status-chip on"><span class="dot"></span>VBR + VIP HUD · BE@1R · ATR trail · max 3</span>
      <span class="status-chip ${live && lead.checked && !lead.is_lead_trader ? "warn" : ""}"><span class="dot"></span>${walletChip}</span>
    `;
    renderPairStrip();
  }

  function renderAnalysis(a) {
    const el = $("analysis");
    const whyEl = $("why");
    const banner = $("chart-why");
    renderBotStatus();
    // Keep chart on structure TF so Level/BREAK/RETEST align with candles
    const hint = a && a.chart_hint_interval;
    if (hint && $("interval") && $("interval").value !== hint) {
      $("interval").value = hint;
      if (state && state.controls) state.controls.interval = hint;
    }
    if (!a || !Object.keys(a).length) {
      el.innerHTML = `<div class="muted">Waiting for live analysis…</div>`;
      whyEl.innerHTML = `<div class="muted">—</div>`;
      return;
    }
    const focus = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
    const aSym = String(a.symbol || "").toUpperCase();
    if (aSym && focus && aSym !== focus) {
      // Stale analysis for another pair — keep UI scoped to the chart focus
      return;
    }
    const d = a.decision || {};
    const place = !!d.ok;
    const vbr = a.vbr || {};
    const level = vbr.level || {};
    const state = vbr.state || "IDLE";
    const vbrLevels = a.vbr_levels || {};
    const hhLvl = vbrLevels.hh || vbr.resistance_level || {};
    const llLvl = vbrLevels.ll || vbr.support_level || {};
    const levelTxt = (() => {
      const bits = [];
      if (hhLvl.price != null) bits.push(`HH↑ ${fmtNum(hhLvl.price, 6)}`);
      if (llLvl.price != null) bits.push(`LL↓ ${fmtNum(llLvl.price, 6)}`);
      if (bits.length) return bits.join(" · ");
      if (level.price != null)
        return `${level.structure_label || level.kind || "level"} @ ${fmtNum(level.price, 6)}`;
      return "no HH/LL yet";
    })();
    el.innerHTML = `<div class="signal-card ${place ? "place" : "wait"}">
      <div class="top">
        <div class="badge-row">${place ? sideBadge(d.side) : `<span class="badge badge-wait"><span class="icon-pause"></span> NO TRADE</span>`}
          <span class="badge badge-score">Score ${fmtNum(d.score, 0)}</span>
          <span class="badge badge-ok">${a.symbol || ""}</span>
          <span class="badge badge-ok">VBR</span>
        </div>
        <span class="muted">${fmtTime(a.ts)}</span>
      </div>
      <div class="meta-row">
        <span class="meta-pill"><span class="reason-ico">◎</span>State ${state}</span>
        <span class="meta-pill"><span class="reason-ico">═</span>${levelTxt}${level.mode ? ` · ${level.mode}` : ""}</span>
        <span class="meta-pill"><span class="reason-ico">↕</span>Side ${vbr.side || "—"}</span>
        <span class="meta-pill"><span class="reason-ico">V</span>Vol ${vbr.break_volume_ratio ?? a.volume_ratio ?? "—"}</span>
      </div>
      <div class="meta-row">
        <span class="meta-pill"><span class="reason-ico">1h</span>Struct ${a.structure_tf || "1h"}</span>
        <span class="meta-pill"><span class="reason-ico">1h</span>Confirm ${a.confirm_tf || "1h"}</span>
        <span class="meta-pill"><span class="reason-ico">1h</span>HTF ${a.htf_tf || "1h"} ${vbr.htf_ok == null ? "" : (vbr.htf_ok ? "ok" : "against")}</span>
        <span class="meta-pill"><span class="reason-ico">$</span>${fmtNum(a.mark, 6)}</span>
        <span class="meta-pill"><span class="reason-ico">T</span>15m ${(a.trend_bias_15m || (a.mtf_trend && a.mtf_trend.bias_a) || "—")}</span>
        <span class="meta-pill"><span class="reason-ico">T</span>30m ${(a.trend_bias_30m || (a.mtf_trend && a.mtf_trend.bias_b) || "—")}</span>
        <span class="meta-pill"><span class="reason-ico">P</span>Human ${
          a.chart_analysis && a.chart_analysis.human_ok === true
            ? "OK"
            : a.chart_analysis && a.chart_analysis.human_ok === false
              ? humanReason(a.chart_analysis.human_reason || "wait")
              : a.human_entry && a.human_entry.ok === false
                ? humanReason(a.human_entry.reason || "wait")
                : "—"
        }</span>
        <span class="meta-pill"><span class="reason-ico">H</span>High-rev ${
          a.chart_analysis && a.chart_analysis.high_reversal_ok === true
            ? "OK"
            : a.chart_analysis && a.chart_analysis.high_reversal_ok === false
              ? humanReason(a.chart_analysis.high_reversal_reason || "wait")
              : "—"
        }</span>
        <span class="meta-pill"><span class="reason-ico">R</span>RSI ${
          a.chart_analysis && a.chart_analysis.rsi != null
            ? fmtNum(a.chart_analysis.rsi, 1)
            : "—"
        }</span>
      </div>
      <div class="meta-row">
        <span class="meta-pill"><span class="reason-ico">🛡</span>SL ${vbr.sl != null ? fmtNum(vbr.sl, 6) : "—"}</span>
        <span class="meta-pill"><span class="reason-ico">◎</span>TP ${vbr.tp != null ? fmtNum(vbr.tp, 6) : "—"}</span>
        <span class="meta-pill"><span class="reason-ico">R</span>${vbr.r_multiple != null ? fmtNum(vbr.r_multiple, 2) + "R" : "—"}</span>
      </div>
      <div class="reason-line">${reasonChip(a.mtf_reason || "vbr_breakout_retest")} ${reasonChip(d.reason || state)}</div>
    </div>`;
    const whyTitle = place ? "Why place trade" : "Why no trade";
    const whyText = humanReason(d.reason);
    const detail = a.why_place || a.why_reject || "";
    const rejects = (d.rejects || []).map((r) => reasonChip(r)).join(" ") || `<span class="muted">none</span>`;
    const se = a.smart_exits || {};
    const smartLine =
      se && se.ok && se.sl != null && se.tp != null
        ? `<div class="muted">Smart SL ${fmtNum(se.sl, 6)} · TP ${fmtNum(se.tp, 6)}` +
          `${se.r_multiple != null ? ` · ${fmtNum(se.r_multiple, 2)}R` : ""}` +
          `${se.risk_usd != null ? ` · risk≈$${fmtNum(se.risk_usd, 3)}` : ""}` +
          `${se.clamped ? " · clamped" : ""}` +
          `${se.tp_source ? ` · ${se.tp_source}` : ""}</div>`
        : se && se.reason
          ? `<div class="muted">Smart SL/TP skip: ${se.reason}${
              se.metrics && se.metrics.clamp_ratio != null
                ? ` · clamp_ratio=${fmtNum(se.metrics.clamp_ratio, 2)}`
                : ""
            }</div>`
          : "";
    whyEl.innerHTML = `<div class="signal-card ${place ? "place" : "wait"}">
      <div class="top"><strong class="why-title ${place ? "ok" : "no"}">${place ? "✓" : "✕"} ${whyTitle}</strong></div>
      <div class="reason-line">${reasonChip(d.reason)}</div>
      <div class="muted">${detail}</div>
      ${smartLine}
      <div class="reject-row"><span class="muted">Rejects:</span> ${rejects}</div>
    </div>`;
    banner.innerHTML = `<span class="banner-ico">${place ? "✓" : "⏸"}</span><b>${place ? "PLACE" : "WAIT"}:</b> ${whyText}${detail ? " — " + detail : ""}`;
    banner.className = "why-banner " + (place ? "ok" : "no");
    renderChartAnalysis(a);
  }

  function renderSignals(rows) {
    $("signals").innerHTML =
      (rows || [])
        .slice()
        .reverse()
        .map(
          (s) => `<div class="signal-card">
        <div class="top"><div class="badge-row">${sideBadge(s.side)} <span class="badge badge-score">${s.score ?? "—"}</span> <span class="badge badge-ok">${s.symbol || ""}</span></div>
          <span class="muted">${s.when || fmtTime(s.ts)}</span></div>
        <div class="reason-line">${reasonChip(s.reason)} ${s.structure ? `<span class="meta-pill">${s.structure}</span>` : ""}</div>
        <div class="muted">${s.why || ""} ${s.tf ? "· " + s.tf : ""}</div>
      </div>`
        )
        .join("") || `<div class="muted">No signals yet — press Start when ready</div>`;
  }

  function renderOpens(rows) {
    const el = $("opens");
    if (!el) return;
    // Open Trade tab shows EVERY pair (not only the chart focus)
    let live = realPositions(rows);
    if (!live.length && (state?.exchange_positions || []).length) {
      live = realPositions(state.exchange_positions || []).map((p) => ({
        symbol: p.symbol,
        side: p.side,
        entry_price: p.entry_price,
        quantity: p.size ?? p.quantity,
        mark_price: p.mark_price,
        unrealized_pnl: p.unrealized_pnl,
        opened_at: null,
        reason: "exchange",
        trail_status: "OPEN",
        mode: "live",
        leverage: p.leverage,
        margin_type: p.margin_type,
        notional_usdt: p.notional_usdt,
      }));
    }
    const focus = chartSymbol();
    let upnlSum = 0;
    let upnlN = 0;
    const cards = live
      .slice()
      .sort((a, b) => Number(b.opened_at || 0) - Number(a.opened_at || 0))
      .map((t) => {
        const bumped = !!t.size_bumped;
        const reqN = t.requested_notional_usdt;
        const actN = t.notional_usdt;
        const reqM = t.requested_margin_usdt;
        const sym = String(t.symbol || "").toUpperCase();
        const pnl = tradePnlUsdt(t);
        if (pnl != null) {
          upnlSum += pnl;
          upnlN += 1;
        }
        const onFocus = sym === focus ? " focus-pair" : "";
        return `<div class="signal-card place open-trade-card${onFocus}" data-pair="${sym}">
        <div class="top"><div class="badge-row">${sideBadge(t.side)} <span class="badge badge-ok">${t.mode || "paper"}</span>
          <span class="muted">${t.margin_type || ""} ${t.leverage || ""}x · <b>${sym}</b></span>
          ${pnl != null ? `<span class="meta-pill ${pnl >= 0 ? "pnl-up" : "pnl-down"}">uPnL $${fmtNum(pnl, 2)}</span>` : ""}
        </div></div>
        <div class="levels">
          <span class="lvl entry">Entry px ${fmtNum(t.entry_price, 6)}</span>
          <span class="lvl sl">🛡 SL ${fmtNum(t.sl, 6)}</span>
          <span class="lvl tp">${
            t.tp != null
              ? `◎ TP ${fmtNum(t.tp, 6)}${t.r_multiple != null ? ` · ${fmtNum(t.r_multiple, 2)}R` : ""}`
              : "⇄ Hold / trail"
          }</span>
          <span class="meta-pill">${t.trail_status || "OPEN"}${t.trail_strong ? " · STRONG" : ""}</span>
        </div>
        <div class="size-line">
          <span class="meta-pill">Qty ${fmtNum(t.quantity, 6)}</span>
          <span class="meta-pill">Size $${fmtNum(actN, 2)}</span>
          <span class="meta-pill">Margin used $${fmtNum(t.margin_usdt, 2)}</span>
          ${bumped ? `<span class="meta-pill bump">Set $${fmtNum(reqM, 2)} → min size raised from $${fmtNum(reqN, 2)}</span>` : ""}
        </div>
        <div class="reason-line">${reasonChip(t.reason)} ${t.why ? `<span class="muted">— ${t.why}</span>` : ""}</div>
        <div class="muted">${t.when || fmtTime(t.opened_at)} · score ${t.score ?? "—"} · tap card → chart</div>
      </div>`;
      });
    el.innerHTML = cards.join("") || `<div class="muted">No open trades</div>`;
    el.querySelectorAll(".open-trade-card[data-pair]").forEach((card) => {
      card.onclick = () => {
        const sym = card.getAttribute("data-pair");
        showTab("trade");
        switchChartPair(sym);
      };
    });
    const nEl = $("opens-n");
    const uEl = $("opens-upnl");
    const hEl = $("opens-hint");
    const topN = $("top-n-opens");
    if (nEl) nEl.textContent = String(live.length);
    if (topN) topN.textContent = String(live.length);
    if (uEl) uEl.textContent = upnlN ? `$${fmtNum(upnlSum, 2)}` : "—";
    if (hEl) {
      hEl.textContent = live.length
        ? `${live.map((t) => String(t.symbol || "").replace("USDT", "")).join(" · ")}`
        : "No open positions";
    }
  }

  function updateSizeHint() {
    const el = $("size-hint");
    if (!el) return;
    const margin = Number($("amount")?.value);
    const lev = Number($("leverage")?.value) || 1;
    const mark = Number(state?.mark_price || state?.last_price || 0);
    const sym = String($("symbol")?.value || state?.controls?.symbol || "BTCUSDT").toUpperCase();
    if (!Number.isFinite(margin) || margin <= 0) {
      el.textContent = "Set margin — size = margin × leverage";
      return;
    }
    const planned = margin * lev;
    // BTCUSDT futures min notional is typically 50; show bump estimate when mark known
    let minN = 5;
    if (sym.includes("BTC")) minN = 50;
    else if (sym.includes("ETH")) minN = 20;
    const actual = Math.max(planned, minN);
    // rough step bump for BTC 0.001
    let shown = actual;
    if (mark > 0 && sym.includes("BTC")) {
      const step = 0.001;
      const qty = Math.ceil(actual / mark / step - 1e-12) * step;
      shown = qty * mark;
    }
    const needMargin = shown / lev;
    if (shown > planned * 1.01) {
      el.innerHTML = `You set <b>$${fmtNum(margin, 2)}</b> margin × ${lev}x = <b>$${fmtNum(planned, 2)}</b> size.<br>Exchange min for ${sym} raises entry size to ~<b>$${fmtNum(shown, 2)}</b> (needs ~$${fmtNum(needMargin, 2)} margin). <b>Entry</b> below = price, not this amount.`;
    } else {
      el.innerHTML = `Entry size ≈ <b>$${fmtNum(shown, 2)}</b> ($${fmtNum(margin, 2)} × ${lev}x). <b>Entry</b> in trade card = price, not USDT amount.`;
    }
  }

  function renderExPos(rows) {
    const el = $("ex-pos");
    if (!el) return;
    const all = realPositions(rows);
    el.innerHTML =
      all
        .map(
          (t) => `<div class="signal-card place open-trade-card" data-pair="${String(t.symbol || "").toUpperCase()}">
        <div class="top"><div class="badge-row">${sideBadge(t.side)} <span class="badge badge-ok">EXCHANGE</span> <span class="muted"><b>${t.symbol}</b></span></div></div>
        <div>Size ${fmtNum(t.size ?? t.quantity, 6)} · Entry ${fmtNum(t.entry_price, 4)} · Mark ${fmtNum(t.mark_price, 4)}</div>
        <div class="muted">uPnL ${fmtNum(t.unrealized_pnl, 4)} · Liq ${fmtNum(t.liquidation_price, 4)} · ${t.leverage || ""}x</div>
      </div>`
        )
        .join("") || `<div class="muted">No live exchange positions</div>`;
    el.querySelectorAll(".open-trade-card[data-pair]").forEach((card) => {
      card.onclick = () => {
        showTab("trade");
        switchChartPair(card.getAttribute("data-pair"));
      };
    });
  }

  function renderOrders(rows) {
    const el = $("orders");
    if (!el) return;
    const scoped = (rows || []).filter((o) => o && (o.price != null || o.orig_qty != null || o.type || o.triggerPrice));
    el.innerHTML =
      scoped
        .map((o) => {
          const typ = String(o.type || o.orderType || "").toUpperCase();
          const isSl = typ.includes("STOP");
          const isTp = typ.includes("TAKE_PROFIT") || typ.includes("PROFIT");
          const label = isSl ? "🛡 SL" : isTp ? "◎ TP" : o.type || o.orderType || "ORDER";
          const cls = isSl ? "sl" : isTp ? "tp" : "ok";
          const px = o.price ?? o.triggerPrice ?? o.trigger_price ?? "—";
          const qty = o.orig_qty ?? o.quantity ?? "—";
          return `<div class="signal-card">
        <div class="top"><div class="badge-row">${sideBadge(o.side)} <span class="badge badge-${cls === "ok" ? "ok" : cls === "sl" ? "short" : "long"}">${label}</span>
          <span class="muted">${o.kind || o.algoType || ""} <b>${o.symbol || ""}</b></span></div></div>
        <div class="muted">Trigger ${px} · Qty ${qty} · ${o.status || o.algoStatus || ""}</div>
      </div>`;
        })
        .join("") || `<div class="muted">No open SL/TP algos</div>`;
  }

  function renderActivity(acts, closed) {
    const items = [];
    forChartSymbol(closed || [])
      .slice()
      .reverse()
      .forEach((t) => {
      items.push({
        ts: t.closed_at,
        html: `<div class="signal-card"><div class="top">${sideBadge(t.side)} <span class="badge badge-wait">CLOSED ${t.exit_reason || ""}</span>
          <span class="muted">${t.symbol || ""}</span></div>
          <div class="muted">exit ${fmtNum(t.exit_price, 4)} · ${fmtTime(t.closed_at)}</div></div>`,
      });
    });
    (acts || []).slice().reverse().forEach((a) => {
      items.push({
        ts: a.ts,
        html: `<div class="signal-card"><div class="top"><span class="badge badge-ok">${a.level || "info"}</span><span class="muted">${fmtTime(a.ts)}</span></div>
          <div class="reason-line">${a.text || ""}</div></div>`,
      });
    });
    items.sort((a, b) => (b.ts || 0) - (a.ts || 0));
    $("activity").innerHTML =
      items
        .slice(0, 40)
        .map((i) => i.html)
        .join("") || `<div class="muted">No activity</div>`;
    renderTradeHistory();
  }

  function exitBucket(reason) {
    const r = String(reason || "").toLowerCase();
    if (!r) return "other";
    if (r === "tp" || r.includes("take_profit") || r.includes("tp_hit") || r.startsWith("tp")) return "tp";
    if (r === "sl" || r.includes("stop") || r.includes("sl_hit") || r.startsWith("sl")) return "sl";
    return "other";
  }

  function tradePnlUsdt(t) {
    const entry = Number(t.entry_price || 0);
    const qty = Number(t.quantity || t.size || 0);
    const side = String(t.side || "").toUpperCase();
    const exitPx = Number(t.exit_price || 0);
    const mark = Number(t.mark_price || 0);
    const px = exitPx > 0 ? exitPx : mark;
    if (!(entry > 0 && qty > 0 && px > 0)) {
      if (t.unrealized_pnl != null) return Number(t.unrealized_pnl);
      return null;
    }
    return side === "BUY" ? (px - entry) * qty : (entry - px) * qty;
  }

  function historySignalLabel(t) {
    return (
      t.reason ||
      t.why ||
      t.structure_type ||
      t.exit_mode ||
      t.trail_status ||
      "—"
    );
  }

  function renderTradeHistory() {
    const body = $("trade-history-body");
    if (!body) return;
    const opens = realPositions(state?.open_trades || state?.exchange_positions || []);
    // Prefer hub open_trades; fall back to exchange rows shaped as opens
    let live = realPositions(state?.open_trades || []);
    if (!live.length && (state?.exchange_positions || []).length) {
      live = (state.exchange_positions || []).map((p) => ({
        symbol: p.symbol,
        side: p.side,
        entry_price: p.entry_price,
        quantity: p.size,
        mark_price: p.mark_price,
        unrealized_pnl: p.unrealized_pnl,
        opened_at: null,
        reason: "exchange",
        trail_status: "OPEN",
        mode: "live",
      }));
    }
    const closed = [...(state?.closed_trades || [])];
    const tpHits = closed.filter((t) => exitBucket(t.exit_reason) === "tp");
    const slHits = closed.filter((t) => exitBucket(t.exit_reason) === "sl");
    const allRows = [
      ...live.map((t) => ({ ...t, _hist: "live" })),
      ...closed.map((t) => ({ ...t, _hist: exitBucket(t.exit_reason) })),
    ];

    const setN = (id, n) => {
      const el = $(id);
      if (el) el.textContent = String(n);
    };
    setN("hist-n-live", live.length);
    setN("hist-n-tp", tpHits.length);
    setN("hist-n-sl", slHits.length);
    setN("hist-n-all", allRows.length);

    document.querySelectorAll(".history-tab").forEach((btn) => {
      btn.classList.toggle("active-tab", btn.getAttribute("data-hist") === historyTab);
    });

    let rows = [];
    if (historyTab === "live") rows = live.map((t) => ({ ...t, _hist: "live" }));
    else if (historyTab === "tp") rows = tpHits.map((t) => ({ ...t, _hist: "tp" }));
    else if (historyTab === "sl") rows = slHits.map((t) => ({ ...t, _hist: "sl" }));
    else rows = allRows;

    rows = rows
      .slice()
      .sort(
        (a, b) =>
          Number(b.closed_at || b.opened_at || 0) - Number(a.closed_at || a.opened_at || 0)
      );

    if (!rows.length) {
      body.innerHTML = `<tr><td colspan="10" class="muted">No trades in this tab</td></tr>`;
      return;
    }

    body.innerHTML = rows
      .map((t) => {
        const isLive = t._hist === "live" || (!t.exit_reason && !t.closed_at);
        const status = isLive
          ? t.trail_status || "OPEN"
          : String(t.exit_reason || t._hist || "closed").toUpperCase();
        const pnl = tradePnlUsdt(t);
        const pnlCls = pnl == null ? "" : pnl >= 0 ? "pnl-pos" : "pnl-neg";
        const pnlTxt = pnl == null ? "—" : `${pnl >= 0 ? "+" : ""}${fmtNum(pnl, 4)}`;
        const when = isLive ? t.opened_at || t.when : t.closed_at || t.opened_at;
        return `<tr>
          <td>${fmtTime(when)}</td>
          <td>${t.symbol || "—"}</td>
          <td>${sideBadge(t.side)}</td>
          <td class="sig" title="${historySignalLabel(t)}">${historySignalLabel(t)}</td>
          <td>${fmtNum(t.entry_price, 6)}</td>
          <td>${t.sl != null ? fmtNum(t.sl, 6) : "—"}</td>
          <td>${t.tp != null ? fmtNum(t.tp, 6) : "—"}</td>
          <td>${isLive ? "—" : fmtNum(t.exit_price, 6)}</td>
          <td>${status}</td>
          <td class="${pnlCls}">${pnlTxt}</td>
        </tr>`;
      })
      .join("");
  }

  function applyControls(c, opts = {}) {
    if (!c) return;
    $("amount").value = c.margin_per_trade_usdt;
    $("leverage").value = c.leverage;
    $("margin-type").value = c.margin_type === "ISOLATED" ? "ISOLATED" : "CROSSED";
    // Respect manual pair lock — WS state/controls must not yank the chart pair
    const allowSymbol = opts.allowSymbol === true || !manualPairLock;
    let focusSym = String(c.symbol || "BTCUSDT").toUpperCase();
    if (!allowSymbol && lockedPair) {
      focusSym = lockedPair;
    } else if (allowSymbol && c.symbol) {
      focusSym = String(c.symbol).toUpperCase();
      // Only (re)lock when this matches the active lock / user intent — never
      // let a stale switch response relock to a prior pair.
      if (opts.allowSymbol === true && (!lockedPair || lockedPair === focusSym)) {
        lockChartPair(focusSym);
      }
    }
    $("symbol").value = focusSym;
    if (state && state.controls) {
      state.controls = { ...state.controls, ...c, symbol: focusSym };
    }
    $("interval").value = c.interval || "1h";
    $("chart-source").value = c.chart_source || "live";
    $("sl-pct").value = c.stop_loss_pct ?? 0.7;
    if ($("tp-pct")) {
      $("tp-pct").value = c.take_profit_pct ?? 1.2;
    }
    $("trigger-type").value = c.trigger_type || "MARK_PRICE";
    $("trade-mode").value =
      c.mode === "live" ? "public_lead" : c.mode === "public_lead" ? "public_lead" : "paper";
    $("mode-pill").textContent = c.mode || "paper";
    const title = $("chart-title");
    if (title) title.textContent = `Chart · ${focusSym}`;
    renderPairTabs(focusSym);
    renderBotStatus();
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
    updateSizeHint();
  }

  function renderApiStatus(api) {
    if (!api) return;
    $("api-status").textContent = api.configured
      ? `configured · ${api.api_key_hint}`
      : "not configured";
  }

  function sma(values, period) {
    const out = new Array(values.length).fill(null);
    if (period < 1) return out;
    for (let i = period - 1; i < values.length; i++) {
      let sum = 0;
      let ok = true;
      for (let j = i - period + 1; j <= i; j++) {
        const v = values[j];
        if (v == null || !Number.isFinite(v)) {
          ok = false;
          break;
        }
        sum += v;
      }
      if (ok) out[i] = sum / period;
    }
    return out;
  }

  function computeStochastic(ohlc, kLen = STOCH_K_LEN, kSmooth = STOCH_K_SMOOTH, dSmooth = STOCH_D_SMOOTH) {
    // TradingView Stoch: raw %K → SMA(%K Smoothing) → %D = SMA(%K, %D Smoothing)
    // Chart TF + wait-for-close: use bars as provided (closed history + current forming bar).
    const raw = new Array(ohlc.length).fill(null);
    for (let i = 0; i < ohlc.length; i++) {
      if (i + 1 < kLen) continue;
      let hi = -Infinity;
      let lo = Infinity;
      for (let j = i - kLen + 1; j <= i; j++) {
        const h = Number(ohlc[j].high);
        const l = Number(ohlc[j].low);
        if (h > hi) hi = h;
        if (l < lo) lo = l;
      }
      const range = hi - lo;
      const close = Number(ohlc[i].close);
      raw[i] = range > 0 ? (100 * (close - lo)) / range : 50;
    }
    const k = sma(raw, kSmooth);
    const d = sma(k, dSmooth);
    const kLine = [];
    const dLine = [];
    for (let i = 0; i < ohlc.length; i++) {
      const t = ohlc[i].time;
      if (k[i] != null && Number.isFinite(k[i])) kLine.push({ time: t, value: k[i] });
      if (d[i] != null && Number.isFinite(d[i])) dLine.push({ time: t, value: d[i] });
    }
    return { k: kLine, d: dLine };
  }

  function ensureTvChart() {
    if (tvChart || typeof LightweightCharts === "undefined") return;
    const el = $("tv-chart");
    if (!el || el.clientWidth < 40) return;
    tvChart = LightweightCharts.createChart(el, {
      layout: {
        background: { color: "#0c1117" },
        textColor: "#9db0c7",
        fontFamily: "IBM Plex Sans, Segoe UI, sans-serif",
      },
      grid: {
        vertLines: { color: "#1c2633" },
        horzLines: { color: "#1c2633" },
      },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#2a3542" },
      leftPriceScale: {
        visible: true,
        borderColor: "#2a3542",
        scaleMargins: { top: 0.72, bottom: 0.02 },
      },
      timeScale: {
        borderColor: "#2a3542",
        timeVisible: true,
        secondsVisible: false,
      },
      width: el.clientWidth,
      height: el.clientHeight || 480,
    });
    // All pairs: force 6 decimal places on the right price axis / last-value tags
    const PRICE_6DP = { type: "price", precision: 6, minMove: 0.000001 };
    // Reg overlays must NOT drive right-scale autoscaling — extended 4h/1h bands
    // otherwise squash candles (Y spans whole channel while bars look flat).
    const REG_OVERLAY = {
      priceFormat: PRICE_6DP,
      autoscaleInfoProvider: () => null,
    };
    candleSeries = tvChart.addCandlestickSeries({
      upColor: "#3ecf8e",
      downColor: "#f07178",
      borderUpColor: "#3ecf8e",
      borderDownColor: "#f07178",
      wickUpColor: "#3ecf8e",
      wickDownColor: "#f07178",
      priceFormat: PRICE_6DP,
      // MARK price line owns the live tag — hide series last-value to avoid a double tag
      lastValueVisible: false,
      priceLineVisible: false,
    });
    regBaseSeries = tvChart.addLineSeries({
      color: "#e6c07b",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: "Level",
      ...REG_OVERLAY,
    });
    regUpSeries = tvChart.addLineSeries({
      color: "#3ecf8e",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: "HH ↑",
      ...REG_OVERLAY,
    });
    regDownSeries = tvChart.addLineSeries({
      color: "#f07178",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: "LL ↓",
      ...REG_OVERLAY,
    });
    // 15m / 30m EMA overlay (bias = sticky structure, not EMA flip)
    reg30BaseSeries = tvChart.addLineSeries({
      color: "#61afef",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: "15m EMA",
      ...REG_OVERLAY,
    });
    reg30UpSeries = tvChart.addLineSeries({
      color: "#56b6c2",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
      title: "30m EMA",
      ...REG_OVERLAY,
    });
    reg30DownSeries = tvChart.addLineSeries({
      color: "#c678dd",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      title: "",
      ...REG_OVERLAY,
    });
    try {
      reg30DownSeries.setData([]);
    } catch (_) {}
    // Stoch overlay inside same chart (left 0–100 scale) — display only
    const stochScaleOpts = {
      priceScaleId: "left",
      autoscaleInfoProvider: () => ({
        priceRange: { minValue: 0, maxValue: 100 },
      }),
    };
    stochKSeries = tvChart.addLineSeries({
      color: "#2962ff",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: true,
      title: "Stoch %K",
      ...stochScaleOpts,
    });
    stochDSeries = tvChart.addLineSeries({
      color: "#ff6d00",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: true,
      title: "Stoch %D",
      ...stochScaleOpts,
    });
    [80, 50, 20].forEach((lvl) => {
      stochKSeries.createPriceLine({
        price: lvl,
        color: lvl === 50 ? "#3a4554" : "#2a3542",
        lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed,
        axisLabelVisible: lvl !== 50,
        title: "",
      });
    });
    volumeSeries = tvChart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
      color: "#3d9cfd55",
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.88, bottom: 0 },
    });
    candleSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.05, bottom: 0.3 },
    });
    tvChart.subscribeCrosshairMove((param) => {
      const legend = $("tv-legend");
      if (!legend) return;
      if (!param || !param.time || !param.seriesData) {
        return;
      }
      const bar = param.seriesData.get(candleSeries);
      if (!bar) return;
      const k = stochKSeries ? param.seriesData.get(stochKSeries) : null;
      const d = stochDSeries ? param.seriesData.get(stochDSeries) : null;
      let extra = "";
      if (k && k.value != null) extra += `  %K ${fmtNum(k.value, 2)}`;
      if (d && d.value != null) extra += `  %D ${fmtNum(d.value, 2)}`;
      legend.textContent = `O ${fmtNum(bar.open, 6)}  H ${fmtNum(bar.high, 6)}  L ${fmtNum(bar.low, 6)}  C ${fmtNum(bar.close, 6)}${extra}`;
    });
    // If user pans/zooms, lock viewport until they click Follow live / change TF / reload
    tvChart.timeScale().subscribeVisibleLogicalRangeChange(() => {
      if (ignoreRangeEvent || !chartBootstrapped) return;
      userPinnedView = true;
      updateFollowBtn();
    });
  }

  // Lightweight Charts shares ONE time scale across all series. Any overlay time
  // that is not on the candle grid invents an extra logical slot (dense/gappy bars).
  // Stoch: sample onto every candle. Reg/markers: snap endpoints to nearest candle.
  function alignOverlayToCandleTimes(rows, candleTimes) {
    if (!candleTimes || !candleTimes.length || !rows || !rows.length) return [];
    const pts = rows
      .map((p) => {
        const time = toTvTime(p.time);
        if (time == null || !Number.isFinite(Number(p.value))) return null;
        return { time, value: Number(p.value) };
      })
      .filter(Boolean)
      .sort((a, b) => a.time - b.time);
    if (!pts.length) return [];
    const out = [];
    let j = 0;
    for (const ct of candleTimes) {
      while (j + 1 < pts.length && pts[j + 1].time <= ct) j += 1;
      if (pts[j].time <= ct) out.push({ time: ct, value: pts[j].value });
    }
    return out;
  }

  function nearestCandleTime(t, candleTimes) {
    if (!candleTimes || !candleTimes.length || t == null) return null;
    let best = candleTimes[0];
    let bestD = Math.abs(t - best);
    // candleTimes are sorted ascending in drawChart
    for (let i = 0; i < candleTimes.length; i++) {
      const ct = candleTimes[i];
      const d = Math.abs(t - ct);
      if (d < bestD) {
        best = ct;
        bestD = d;
      }
      if (ct > t && d >= bestD) break;
    }
    return best;
  }

  function snapOverlayPointsToCandles(rows, candleTimes) {
    if (!candleTimes || !candleTimes.length || !rows || !rows.length) return [];
    const m = new Map();
    rows.forEach((p) => {
      const time = toTvTime(p.time);
      if (time == null || !Number.isFinite(Number(p.value))) return;
      const snapped = nearestCandleTime(time, candleTimes);
      if (snapped == null) return;
      m.set(snapped, { time: snapped, value: Number(p.value) });
    });
    let out = [...m.values()].sort((a, b) => a.time - b.time);
    // Horizontal HH/LL: if snap dropped points, stretch value across visible candles
    if (out.length < 2 && rows.length && candleTimes.length >= 2) {
      const val = Number(rows[rows.length - 1].value);
      if (Number.isFinite(val)) {
        out = [
          { time: candleTimes[0], value: val },
          { time: candleTimes[candleTimes.length - 1], value: val },
        ];
      }
    }
    return out;
  }

  function updateStochSeries(ohlcData, sig) {
    if (!stochKSeries || !stochDSeries) return;
    // VBR path: hide Stoch overlay (clean chart)
    if ((state?.analysis?.strategy || "vbr") === "vbr") {
      stochKSeries.setData([]);
      stochDSeries.setData([]);
      stochKSeries.applyOptions({ title: "" });
      stochDSeries.applyOptions({ title: "" });
      lastStochSig = "vbr-off";
      return;
    }
    // Prefer server signal-TF Stoch series (default 30m); fallback = chart TF compute
    const lines = state?.analysis?.stochastic_lines || {};
    const kLine = Array.isArray(lines.k) ? lines.k : [];
    const dLine = Array.isArray(lines.d) ? lines.d : [];
    const tf = state?.analysis?.stochastic_tf || "30m";
    const candleTimes = (ohlcData || [])
      .map((c) => toTvTime(c.time))
      .filter((t) => t != null && t > 0);
    let stochSig = sig || "";
    if (kLine.length && dLine.length) {
      const lastK = kLine[kLine.length - 1] || {};
      stochSig = `sig:${tf}:${kLine.length}:${lastK.time}:${lastK.value}:aligned:${candleTimes.length}`;
      if (stochSig === lastStochSig) return;
      // Snap finer-TF Stoch onto candle grid — never feed raw 30m times into the axis
      if (candleTimes.length >= 2) {
        stochKSeries.setData(alignOverlayToCandleTimes(kLine, candleTimes));
        stochDSeries.setData(alignOverlayToCandleTimes(dLine, candleTimes));
      } else {
        stochKSeries.setData([]);
        stochDSeries.setData([]);
      }
      stochKSeries.applyOptions({ title: `Stoch %K ${tf}` });
      stochDSeries.applyOptions({ title: `Stoch %D ${tf}` });
      lastStochSig = stochSig;
      return;
    }
    if (!ohlcData || !ohlcData.length) return;
    if (sig && sig === lastStochSig) return;
    const closed = ohlcData.length > 1 ? ohlcData.slice(0, -1) : ohlcData;
    const stoch = computeStochastic(closed, STOCH_K_LEN, STOCH_K_SMOOTH, STOCH_D_SMOOTH);
    stochKSeries.setData(stoch.k);
    stochDSeries.setData(stoch.d);
    lastStochSig = sig || "";
  }

  function fitChartContent() {
    if (!tvChart || !candleSeries) return;
    ignoreRangeEvent = true;
    try {
      // Fit TIME to candles only — fitContent() also includes Reg/Stoch overlays
      // that can extend past the last bar and squash/gap the candle axis.
      const data =
        typeof candleSeries.data === "function" ? candleSeries.data() : null;
      if (data && data.length >= 2) {
        const from = data[0].time;
        const to = data[data.length - 1].time;
        if (from != null && to != null && to > from) {
          tvChart.timeScale().setVisibleRange({ from, to });
        } else {
          tvChart.timeScale().fitContent();
        }
      } else {
        tvChart.timeScale().fitContent();
      }
    } catch (_) {
      try {
        tvChart.timeScale().fitContent();
      } catch (_) {}
    }
    requestAnimationFrame(() => {
      ignoreRangeEvent = false;
    });
  }

  function unlockFollowLive() {
    userPinnedView = false;
    updateFollowBtn();
    fitChartContent();
  }

  function updateFollowBtn() {
    const btn = $("btn-follow-live");
    if (!btn) return;
    if (userPinnedView) {
      btn.hidden = false;
      btn.textContent = "Follow live";
    } else {
      btn.hidden = true;
    }
  }

  function renderSessionStats(st) {
    const s = st || state?.session_stats || {};
    const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
    set("stat-open", String(s.open_count ?? 0));
    set("stat-upnl", s.open_upnl_usdt != null ? `$${fmtNum(s.open_upnl_usdt, 2)}` : "$0");
    set("stat-avg-win", s.avg_win_usdt != null ? `$${fmtNum(s.avg_win_usdt, 2)}` : "—");
    set("stat-avg-loss", s.avg_loss_usdt != null ? `$${fmtNum(s.avg_loss_usdt, 2)}` : "—");
    set("stat-wr", s.win_rate_pct != null ? `${fmtNum(s.win_rate_pct, 0)}%` : "—");
    set("stat-closed", `${s.closed_count ?? 0} closed`);
  }

  function clearHudLines() {
    if (!candleSeries) return;
    [hudEntryLine, hudSlLine, hudTpLine].forEach((line) => {
      if (!line) return;
      try { candleSeries.removePriceLine(line); } catch (_) {}
    });
    hudEntryLine = hudSlLine = hudTpLine = null;
    lastHudSig = "";
  }

  function clearAnalysisLines() {
    if (!candleSeries) {
      analysisExtLine = analysisGuard15Line = analysisGuard30Line = null;
      analysisZoneHiLine = analysisZoneLoLine = null;
      lastChartAnalysisSig = "";
      return;
    }
    [
      analysisExtLine,
      analysisGuard15Line,
      analysisGuard30Line,
      analysisZoneHiLine,
      analysisZoneLoLine,
    ].forEach((line) => {
      if (!line) return;
      try { candleSeries.removePriceLine(line); } catch (_) {}
    });
    analysisExtLine = analysisGuard15Line = analysisGuard30Line = null;
    analysisZoneHiLine = analysisZoneLoLine = null;
    lastChartAnalysisSig = "";
  }

  function upsertAnalysisLine(existing, price, color, title) {
    if (!candleSeries || !Number.isFinite(Number(price)) || Number(price) <= 0) {
      if (existing && candleSeries) {
        try { candleSeries.removePriceLine(existing); } catch (_) {}
      }
      return null;
    }
    const px = Number(price);
    if (existing) {
      try {
        existing.applyOptions({ price: px, color, title });
        return existing;
      } catch (_) {
        try { candleSeries.removePriceLine(existing); } catch (_) {}
      }
    }
    return candleSeries.createPriceLine({
      price: px,
      color,
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: true,
      title,
    });
  }

  function biasClass(b) {
    if (b === "bullish") return "bull";
    if (b === "bearish") return "bear";
    return "flat";
  }

  function biasArrow(b) {
    if (b === "bullish") return "↑";
    if (b === "bearish") return "↓";
    return "·";
  }

  function renderChartAnalysis(a) {
    const box = $("chart-analysis");
    if (!box) return;
    const focus = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
    const aSym = String((a && a.symbol) || "").toUpperCase();
    if (!a || (aSym && focus && aSym !== focus)) {
      box.hidden = true;
      clearAnalysisLines();
      return;
    }
    box.hidden = false;
    const ca = a.chart_analysis || {};
    const mt = a.mtf_trend || {};
    const hr = a.high_reversal || {};
    const d = a.decision || {};
    const vbr = a.vbr || {};
    const b15 = ca.bias_15m || a.trend_bias_15m || mt.bias_a || "—";
    const b30 = ca.bias_30m || a.trend_bias_30m || mt.bias_b || "—";
    const hrOk = ca.high_reversal_ok != null ? ca.high_reversal_ok : hr.ok;
    const place = !!d.ok;
    const hum = a.human_entry || {};
    const humOk = ca.human_ok != null ? ca.human_ok : hum.ok;
    const humReason = ca.human_reason || hum.reason || "—";
    const humMetrics = hum.metrics || {};
    const reason = d.reason || vbr.reason || a.status || "—";
    const armed =
      place ||
      !!vbr.break_time ||
      ["BREAK_WATCH", "RETEST_TOUCH", "ENTRY_SIGNAL"].includes(String(vbr.state || "")) ||
      String(reason).includes("waiting") ||
      String(reason).includes("pullback") ||
      String(reason).includes("retest");

    const trendEl = $("ca-trend");
    if (trendEl) {
      const s15 = ca.structure_15m || (mt.tf_a_detail && mt.tf_a_detail.structure) || "";
      const s30 = ca.structure_30m || (mt.tf_b_detail && mt.tf_b_detail.structure) || "";
      trendEl.innerHTML =
        `<b class="${biasClass(b15)}">15m ${biasArrow(b15)}</b>` +
        ` <b class="${biasClass(b30)}">30m ${biasArrow(b30)}</b>` +
        (s15 || s30 ? ` <span class="flat">${s15 || "—"}/${s30 || "—"}</span>` : "");
    }
    const stEl = $("ca-status");
    if (stEl) {
      const dist =
        humMetrics.dist_pct != null ? humMetrics.dist_pct : ca.extension_pct;
      const hcls = humOk === true ? "ok" : humOk === false ? "wait" : "flat";
      const bits = [
        humOk === true
          ? `<b class="ok">PB✓</b>`
          : humOk === false
            ? `<b class="wait">PB…</b>`
            : null,
        hrOk === false ? `<b class="wait">EXT</b>` : null,
        dist != null ? `dist ${fmtNum(dist, 2)}%` : null,
        `±${ca.human_zone_pct != null ? fmtNum(ca.human_zone_pct, 1) : "0.8"}%`,
      ].filter(Boolean);
      stEl.innerHTML = bits.join(" · ") || `<span class="${hcls}">${humanReason(humReason)}</span>`;
    }
    const plEl = $("ca-place");
    if (plEl) {
      plEl.innerHTML = place
        ? `<b class="ok">PLACE ${d.side || ""}</b> · ${humanReason(reason)}`
        : `<b class="wait">WAIT</b> · ${humanReason(reason)}`;
    }

    const lines = ca.lines || {};
    const side = String(
      hum.side || hr.side || vbr.side || d.side || ""
    ).toUpperCase();
    const extPct =
      ca.extension_pct != null
        ? ca.extension_pct
        : ((hr.metrics || {}).extension || {}).extension_pct;
    const showExt = hrOk === false || (extPct != null && Math.abs(Number(extPct)) >= 0.15);
    let extPx = null;
    if (showExt) {
      if (side === "BUY") extPx = lines.ext_cap_buy;
      else if (side === "SELL") extPx = lines.ext_cap_sell;
      else extPx = lines.ext_cap_buy || lines.ext_cap_sell;
    }
    // Zone only when armed; guards only when structure bias is active
    const zoneHi = armed ? lines.zone_hi : null;
    const zoneLo = armed ? lines.zone_lo : null;
    const g15 = armed && b15 !== "—" ? lines.guard_15m : null;
    const g30 = armed && b30 !== "—" ? lines.guard_30m : null;
    const sig = `${extPx}:${g15}:${g30}:${zoneHi}:${zoneLo}:${side}:${armed}`;
    if (candleSeries && sig !== lastChartAnalysisSig) {
      analysisZoneHiLine = upsertAnalysisLine(analysisZoneHiLine, zoneHi, "#7dd3c0", "Z↑");
      analysisZoneLoLine = upsertAnalysisLine(analysisZoneLoLine, zoneLo, "#7dd3c0", "Z↓");
      analysisExtLine = upsertAnalysisLine(
        analysisExtLine,
        extPx,
        "#e5a84b",
        side === "SELL" ? "EXT↓" : "EXT↑"
      );
      analysisGuard15Line = upsertAnalysisLine(analysisGuard15Line, g15, "#c678dd", "G15");
      analysisGuard30Line = upsertAnalysisLine(analysisGuard30Line, g30, "#a78bfa", "G30");
      lastChartAnalysisSig = sig;
    }
  }

  function upsertHudLine(existing, price, color, title) {
    if (!candleSeries || !Number.isFinite(Number(price)) || Number(price) <= 0) {
      if (existing) {
        try { candleSeries.removePriceLine(existing); } catch (_) {}
      }
      return null;
    }
    const px = Number(price);
    if (existing) {
      try {
        existing.applyOptions({ price: px, title });
        return existing;
      } catch (_) {
        try { candleSeries.removePriceLine(existing); } catch (_) {}
      }
    }
    return candleSeries.createPriceLine({
      price: px,
      color,
      lineWidth: title === "ENTRY" ? 2 : 1,
      lineStyle:
        title === "ENTRY"
          ? LightweightCharts.LineStyle.Solid
          : LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: true,
      title,
    });
  }

  function renderPositionHud(ov) {
    const box = $("position-hud");
    if (!box) return;
    const focus = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
    if (!ov || String(ov.symbol || "").toUpperCase() !== focus) {
      box.hidden = true;
      clearHudLines();
      return;
    }
    box.hidden = false;
    const side = String(ov.side || "").toUpperCase();
    const sideEl = $("hud-side");
    if (sideEl) {
      sideEl.textContent = side || "—";
      sideEl.className = "hud-pill " + (side === "BUY" ? "buy" : side === "SELL" ? "sell" : "");
    }
    const st = String(ov.status || "OPEN").toUpperCase();
    const stEl = $("hud-status");
    if (stEl) {
      stEl.textContent = st;
      stEl.className =
        "hud-status" + (st.includes("TRAIL") ? " trail" : st.includes("BE") ? " be" : "");
    }
    const pnl = Number(ov.upnl_usdt);
    const pct = ov.pnl_pct;
    const pnlEl = $("hud-pnl");
    if (pnlEl) {
      const sign = pnl >= 0 ? "+" : "";
      pnlEl.textContent =
        `PnL ${sign}$${fmtNum(pnl, 2)}` +
        (pct != null ? ` (${sign}${fmtNum(pct, 2)}%)` : "");
      pnlEl.className = "hud-pnl " + (pnl >= 0 ? "pos" : "neg");
    }
    const rEl = $("hud-r");
    if (rEl) {
      rEl.textContent =
        ov.r_multiple != null
          ? `R ${fmtNum(ov.r_multiple, 2)}${ov.strong ? " · STRONG" : ""}`
          : "R —";
    }
    const setLvl = (id, label, v) => {
      const el = $(id);
      if (!el) return;
      el.innerHTML = `${label} <b>${v != null ? fmtNum(v, 6) : "—"}</b>`;
    };
    setLvl("hud-entry", "Entry", ov.entry);
    setLvl("hud-sl", "SL", ov.sl);
    setLvl("hud-tp", "TP", ov.tp);
    setLvl("hud-mark", "Mark", ov.mark);

    // Live price lines (VIP) — update every tick, independent of marker rebuild
    if (candleSeries) {
      const sig = `${ov.entry}:${ov.sl}:${ov.tp}:${st}`;
      if (sig !== lastHudSig || !hudEntryLine) {
        hudEntryLine = upsertHudLine(hudEntryLine, ov.entry, "#3d9cfd", "ENTRY");
        hudSlLine = upsertHudLine(hudSlLine, ov.sl, "#f07178", "SL");
        hudTpLine = upsertHudLine(hudTpLine, ov.tp, "#3ecf8e", "TP");
        lastHudSig = sig;
      } else {
        hudEntryLine = upsertHudLine(hudEntryLine, ov.entry, "#3d9cfd", "ENTRY");
        hudSlLine = upsertHudLine(hudSlLine, ov.sl, "#f07178", "SL");
        hudTpLine = upsertHudLine(hudTpLine, ov.tp, "#3ecf8e", "TP");
      }
    }
  }

  function clearPriceLines() {
    if (!candleSeries) return;
    priceLines.forEach((line) => {
      try {
        candleSeries.removePriceLine(line);
      } catch (_) {}
    });
    // Always drop mark line explicitly (may not yet be in priceLines)
    if (markPriceLine) {
      try {
        candleSeries.removePriceLine(markPriceLine);
      } catch (_) {}
    }
    priceLines = [];
    markPriceLine = null;
    clearHudLines();
    clearAnalysisLines();
  }

  function toTvTime(t) {
    const n = Number(t);
    if (!Number.isFinite(n)) return null;
    return Math.floor(n < 2e10 ? n : n / 1000);
  }

  function syncMarkLine(price) {
    if (!candleSeries || !Number.isFinite(Number(price)) || Number(price) <= 0) return;
    const px = Number(price);
    if (markPriceLine) {
      try {
        markPriceLine.applyOptions({ price: px });
        return;
      } catch (_) {
        try {
          candleSeries.removePriceLine(markPriceLine);
        } catch (_) {}
        markPriceLine = null;
      }
    }
    // One MARK only — Binance mark price (PnL / SL-TP trigger ref), not VBR LVL
    markPriceLine = candleSeries.createPriceLine({
      price: px,
      color: "#e6c07b",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: true,
      title: "MARK",
    });
    if (!priceLines.includes(markPriceLine)) priceLines.push(markPriceLine);
  }

  function structureStyle(m, sell) {
    const tag = `${m.label || ""} ${m.reason || ""}`.toUpperCase();
    const isBos = tag.includes("BOS");
    // Icon only — no chart text for BOS / CHoCH
    if (isBos) {
      return {
        shape: sell ? "arrowDown" : "arrowUp",
        color: sell ? "#f07178" : "#3ecf8e",
        position: sell ? "aboveBar" : "belowBar",
        text: "",
      };
    }
    // CHoCH (or other structure)
    return {
      shape: "circle",
      color: sell ? "#c084fc" : "#22d3ee",
      position: sell ? "aboveBar" : "belowBar",
      text: "",
    };
  }

  function drawChart(chart, opts = {}) {
    ensureTvChart();
    if (!tvChart || !candleSeries) return;
    const light = !!opts.light;
    const candles = (chart && chart.candles) || [];
    // Prefer DOM selection (user intent) over possibly-stale state.controls mid-switch
    const wantSym = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
    const chartSym = chart?.symbol != null && chart.symbol !== ""
      ? String(chart.symbol).toUpperCase()
      : "";
    // Drop stale WS/state chart payloads for a different pair
    if (chartSym && wantSym && chartSym !== wantSym) return;
    const focus = wantSym || chartSym;
    const markers = ((chart && chart.markers) || []).filter((m) => {
      const ms = String(m.symbol || focus).toUpperCase();
      return ms === focus && m.price != null && Number(m.price) > 0;
    });
    const interval = chart?.interval || state?.controls?.interval || "1h";
    const symbol = focus;
    if (!light) {
      $("chart-meta").textContent = `${chart?.source || "live"} · ${interval}`;
      renderTfBar(interval);
    }

    // New symbol/TF => allow auto view again (like a fresh chart load)
    const contextChanged = interval !== lastChartInterval || symbol !== lastChartSymbol;
    if (contextChanged) {
      lastChartInterval = interval;
      lastChartSymbol = symbol;
      lastCandleSig = "";
      lastMarkerSig = "";
      lastRegSig = "";
      lastStochSig = "";
      userPinnedView = false;
      chartBootstrapped = false;
      updateFollowBtn();
      clearPriceLines();
      // Reset price scale so BTC ~47k zone does not stick on a $0.01 pair
      try {
        candleSeries.priceScale().applyOptions({
          autoScale: true,
          scaleMargins: { top: 0.05, bottom: 0.3 },
        });
      } catch (_) {}
    }

    if (!candles.length) return;

    // Deduplicate / sort ascending; drop non-monotonic / mixed-TF junk bars
    const byTime = new Map();
    candles.forEach((c) => {
      const time = toTvTime(c.time);
      if (time == null || time <= 0) return;
      byTime.set(time, {
        time,
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
      });
    });
    let data = [...byTime.values()].sort((a, b) => a.time - b.time);
    // Keep dominant bar step (e.g. 4h=14400) — reject stray TF-mixed points
    if (data.length >= 4) {
      const steps = [];
      for (let i = 1; i < data.length; i++) steps.push(data[i].time - data[i - 1].time);
      const freq = new Map();
      steps.forEach((s) => freq.set(s, (freq.get(s) || 0) + 1));
      let dom = steps[0];
      let best = 0;
      freq.forEach((n, s) => {
        if (n > best) {
          best = n;
          dom = s;
        }
      });
      if (dom > 0) {
        const filtered = [data[0]];
        for (let i = 1; i < data.length; i++) {
          const dlt = data[i].time - filtered[filtered.length - 1].time;
          // allow 1× or 2× step (one missing bar); drop wild gaps/mixes
          if (dlt === dom || dlt === dom * 2) filtered.push(data[i]);
          else if (dlt > 0 && dlt < dom * 0.25) continue; // denser TF noise
          else if (dlt > dom * 2 && dlt <= dom * 6) filtered.push(data[i]); // weekend/gap
          // else skip outlier
        }
        if (filtered.length >= Math.max(10, Math.floor(data.length * 0.5))) data = filtered;
      }
    }
    const last = data[data.length - 1];
    const mid = data[Math.floor(data.length / 2)] || last;
    const first = data[0];
    // Include first/mid closes so pair switches (same 4h grid, different OHLC) force setData.
    // Live ticks only move the last bar → seriesId stays stable → update(last) is safe.
    const seriesId = last
      ? `${symbol}:${interval}:${data.length}:${first.time}:${last.time}:${first.close}:${mid.close}`
      : "";
    const candleSig = last
      ? `${seriesId}:${last.open}:${last.high}:${last.low}:${last.close}`
      : "";

    // Full setData on pair/TF/history change; light path may update only the last bar
    if (!light || contextChanged || candleSig !== lastCandleSig) {
      const prevSeriesId = lastCandleSig ? lastCandleSig.split(":").slice(0, 7).join(":") : "";
      const sameSeries = !!prevSeriesId && prevSeriesId === seriesId;
      if (contextChanged || !lastCandleSig || !sameSeries || !light) {
        candleSeries.setData(data);
        const vols = candles
          .map((c) => {
            const time = toTvTime(c.time);
            if (time == null) return null;
            const up = Number(c.close) >= Number(c.open);
            return {
              time,
              value: Number(c.volume) || 0,
              color: up ? "rgba(62,207,142,0.35)" : "rgba(240,113,120,0.35)",
            };
          })
          .filter(Boolean)
          .sort((a, b) => a.time - b.time);
        if (volumeSeries) volumeSeries.setData(vols);
        updateStochSeries(data, candleSig);
      } else if (last) {
        try {
          candleSeries.update(last);
          if (volumeSeries) {
            const c = candles[candles.length - 1];
            const time = toTvTime(c?.time);
            if (time != null) {
              volumeSeries.update({
                time,
                value: Number(c.volume) || 0,
                color:
                  Number(c.close) >= Number(c.open)
                    ? "rgba(62,207,142,0.35)"
                    : "rgba(240,113,120,0.35)",
              });
            }
          }
          updateStochSeries(data, candleSig);
        } catch (_) {
          candleSeries.setData(data);
          updateStochSeries(data, candleSig);
        }
      }
      lastCandleSig = candleSig;
    }

    if (last) {
      $("tv-legend").textContent = `${symbol}  O ${fmtNum(last.open, 6)}  H ${fmtNum(last.high, 6)}  L ${fmtNum(last.low, 6)}  C ${fmtNum(last.close, 6)}`;
    }

    // Markers: BOS/CHoCH icon-only; skip heavy rebuild on light ticks if unchanged
    const markerSig = markers
      .map((m) => `${m.kind}:${m.time}:${m.price}:${m.side}:${m.label || m.reason || ""}`)
      .join("|");
    if (!light || contextChanged || markerSig !== lastMarkerSig) {
      const tvMarkers = [];
      markers.forEach((m) => {
        // Never fall back to the latest candle — that paints a false "late signal"
        const time = toTvTime(m.time);
        if (time == null || !m.price) return;
        const sell = String(m.side || "").toUpperCase() === "SELL" || m.kind === "reject";
        let shape = "circle";
        let position = sell ? "aboveBar" : "belowBar";
        let color = sell ? "#f07178" : "#3ecf8e";
        let text = "";
        if (m.kind === "entry") {
          shape = sell ? "arrowDown" : "arrowUp";
          color = "#3d9cfd";
        } else if (m.kind === "exit") {
          shape = "square";
          color = "#e6c07b";
        } else if (m.kind === "structure") {
          const st = structureStyle(m, sell);
          shape = st.shape;
          color = st.color;
          position = st.position;
          text = "";
        } else if (m.kind === "signal") {
          shape = sell ? "arrowDown" : "arrowUp";
        } else if (m.kind === "hh_ll") {
          // Same HH/HL/LH/LL labels as the place gate
          shape = m.shape || "circle";
          color = m.color || color;
          position = m.position || position;
          text = m.text || m.structure_label || m.label || "";
        } else if (m.kind === "vbr") {
          shape = m.shape || "circle";
          color = m.color || color;
          position = m.position || position;
          text = m.text || m.label || "";
        } else if (m.kind === "choch") {
          // CHoCH removed — skip markers
          return;
        } else if (m.kind === "reject") {
          // skip reject text noise on chart
          return;
        }
        tvMarkers.push({ time, position, color, shape, text });
      });
      const candleTimes = data.map((c) => c.time);
      const clamped = tvMarkers
        .map((m) => {
          const snapped = nearestCandleTime(m.time, candleTimes);
          return snapped == null ? null : { ...m, time: snapped };
        })
        .filter(Boolean)
        .sort((a, b) => a.time - b.time);
      candleSeries.setMarkers(clamped);

      // Rebuild structure lines only — ENTRY/SL/TP axis labels come solely from
      // position HUD (renderPositionHud). Drawing them again here doubled every tag.
      priceLines.forEach((line) => {
        if (line === markPriceLine) return;
        if (line === hudEntryLine || line === hudSlLine || line === hudTpLine) return;
        if (
          line === analysisExtLine ||
          line === analysisGuard15Line ||
          line === analysisGuard30Line ||
          line === analysisZoneHiLine ||
          line === analysisZoneLoLine
        )
          return;
        try {
          candleSeries.removePriceLine(line);
        } catch (_) {}
      });
      priceLines = [
        markPriceLine,
        hudEntryLine,
        hudSlLine,
        hudTpLine,
        analysisExtLine,
        analysisGuard15Line,
        analysisGuard30Line,
        analysisZoneHiLine,
        analysisZoneLoLine,
      ].filter(Boolean);
      lastMarkerSig = markerSig;
    }

    // Mark line: cheap update every tick
    const markPx =
      focus === String(state?.controls?.symbol || "").toUpperCase()
        ? state?.mark_price
        : state?.analyses?.[focus]?.mark || state?.mark_price;
    syncMarkLine(markPx);

    // Prefer focused-pair analysis (state.analysis can lag behind chart symbol)
    const focusAnalysis =
      (state?.analyses && focus && state.analyses[focus]) || state?.analysis || {};
    // VBR HH/LL + sticky 15m/30m structure trend (EMA line = overlay only)
    const regLines = focusAnalysis.regression_lines || {};
    const trendLines = focusAnalysis.trend_lines || {};
    const mt = focusAnalysis.mtf_trend || {};
    const bias15 = focusAnalysis.trend_bias_15m || mt.bias_a || "—";
    const bias30 = focusAnalysis.trend_bias_30m || mt.bias_b || "—";
    const regSig = `${(regLines.base || []).length}:${(regLines.up || []).length}:${(regLines.down || []).length}|${(trendLines.ema_a || []).length}:${(trendLines.ema_b || []).length}:${bias15}:${bias30}`;
    if (!light || contextChanged || regSig !== lastRegSig) {
      const candleTimes = data.map((c) => c.time);
      // Open-trade HUD already owns ENTRY/SL/TP axis tags — hide VBR Level
      // last-value labels so they don't stack on the same price (e.g. SL == Level).
      const hudOpen =
        state?.position_overlay &&
        String(state.position_overlay.symbol || "").toUpperCase() === focus &&
        (state.position_overlay.entry != null || state.position_overlay.sl != null);
      const setRegNamed = (series, pts, label, { axisTag = true } = {}) => {
        if (!series) return;
        // Snap overlay times onto the chart candle grid (overlay TF ≠ candle TF
        // otherwise inserts an extra logical slot → ratio-2 gap).
        const line = snapOverlayPointsToCandles(pts || [], candleTimes);
        series.setData(line);
        const lastPt = line.length ? line[line.length - 1].value : null;
        const px = lastPt != null ? fmtNum(lastPt, 6) : "—";
        series.applyOptions({
          title: axisTag && lastPt != null ? `${label} ${px}` : label,
          lastValueVisible: !!(axisTag && lastPt != null),
          priceFormat: { type: "price", precision: 6, minMove: 0.000001 },
          autoscaleInfoProvider: () => null,
        });
      };
      // Both-side VBR: HH (up break) + LL (down break); optional active Level
      let upPts = regLines.up || [];
      let dnPts = regLines.down || [];
      const vl = focusAnalysis.vbr_levels || {};
      const t0 = candleTimes[0];
      const t1 = candleTimes[candleTimes.length - 1];
      if ((!upPts || upPts.length < 2) && vl.hh && vl.hh.price != null && t0 != null && t1 != null) {
        upPts = [
          { time: t0, value: Number(vl.hh.price) },
          { time: t1, value: Number(vl.hh.price) },
        ];
      }
      if ((!dnPts || dnPts.length < 2) && vl.ll && vl.ll.price != null && t0 != null && t1 != null) {
        dnPts = [
          { time: t0, value: Number(vl.ll.price) },
          { time: t1, value: Number(vl.ll.price) },
        ];
      }
      const hasDual = upPts.length || dnPts.length;
      setRegNamed(
        regBaseSeries,
        regLines.base,
        hasDual ? "Break lvl" : "Level",
        { axisTag: !hudOpen && (regLines.base || []).length > 0 }
      );
      const hhLab = String((vl.hh && vl.hh.structure_label) || "HH").toUpperCase();
      const llLab = String((vl.ll && vl.ll.structure_label) || "LL").toUpperCase();
      const upTitle =
        hhLab === "HH" ? "HH ↑" : hhLab === "LH" ? "LH ↑" : `${hhLab || "LVL"} ↑`;
      const dnTitle =
        llLab === "LL" ? "LL ↓" : llLab === "HL" ? "HL ↓" : `${llLab || "LVL"} ↓`;
      setRegNamed(regUpSeries, upPts, upTitle, { axisTag: !hudOpen });
      setRegNamed(regDownSeries, dnPts, dnTitle, { axisTag: !hudOpen });
      const arrow = (b) => (b === "bullish" ? "↑" : b === "bearish" ? "↓" : "·");
      setRegNamed(
        reg30BaseSeries,
        trendLines.ema_a || [],
        `15m ${arrow(bias15)}`,
        { axisTag: true }
      );
      setRegNamed(
        reg30UpSeries,
        trendLines.ema_b || [],
        `30m ${arrow(bias30)}`,
        { axisTag: true }
      );
      try {
        reg30DownSeries.setData([]);
        reg30DownSeries.applyOptions({ title: "", lastValueVisible: false });
      } catch (_) {}
      lastRegSig = regSig;
    }

    // Keep on-chart analysis overlay in sync with focused pair
    if (focusAnalysis && Object.keys(focusAnalysis).length) {
      renderChartAnalysis(focusAnalysis);
    }

    // Auto-fit only on first paint / TF-symbol change — never while user has panned
    if (!userPinnedView && (!chartBootstrapped || contextChanged)) {
      fitChartContent();
      chartBootstrapped = true;
    }
    updateFollowBtn();
  }

  function renderTfBar(active) {
    const bar = $("tf-bar");
    if (!bar) return;
    const existing = bar.querySelectorAll("button[data-tf]");
    if (existing.length === TF_OPTIONS.length) {
      existing.forEach((btn) => {
        btn.classList.toggle("active", btn.getAttribute("data-tf") === active);
      });
      return; // avoid wiping listeners every WS tick
    }
    bar.innerHTML = TF_OPTIONS.map(
      (tf) => `<button type="button" data-tf="${tf}" class="${tf === active ? "active" : ""}">${tf}</button>`
    ).join("");
    bar.querySelectorAll("button[data-tf]").forEach((btn) => {
      btn.onclick = async () => {
        const interval = btn.getAttribute("data-tf");
        $("interval").value = interval;
        userPinnedView = false;
        chartBootstrapped = false;
        lastCandleSig = "";
        lastRegSig = "";
        lastStochSig = "";
        lastMarkerSig = "";
        lastChartInterval = null;
        lastChartSymbol = null;
        updateFollowBtn();
        // Clear stale TF bars immediately so prior interval cannot flash mid-fetch
        clearChartSeries();
        bar.querySelectorAll("button[data-tf]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-tf") === interval);
        });
        const st = await api("/api/controls", {
          method: "POST",
          body: JSON.stringify({
            interval,
            symbol: $("symbol").value,
            chart_source: $("chart-source").value || "live",
          }),
        });
        applyControls(st.controls, { allowSymbol: true });
        if (st.chart && Array.isArray(st.chart.candles) && st.chart.candles.length) {
          if (!state) state = {};
          state.controls = st.controls || state.controls;
          state.chart = st.chart;
          drawChart(st.chart);
        }
        ingest(await api("/api/state"));
      };
    });
  }

  function ingest(msg) {
    if (!msg) return;
    if (msg.type === "state") {
      const keepPair = manualPairLock ? lockedPair || chartSymbol() : null;
      state = msg;
      applyControls(msg.controls, { allowSymbol: !manualPairLock });
      if (keepPair) {
        state.controls = { ...(state.controls || {}), symbol: keepPair };
        $("symbol").value = keepPair;
        const title = $("chart-title");
        if (title) title.textContent = `Chart · ${keepPair}`;
        void resyncLockedPairIfDrifted(msg.controls?.symbol);
      }
      renderApiStatus(msg.api_keys);
      renderTicker(msg.market, msg.account);
      const focus = focusPairOrLocked();
      const focusAnalysis =
        (state.analyses && state.analyses[focus]) ||
        (String(msg.analysis?.symbol || "").toUpperCase() === focus ? msg.analysis : null) ||
        msg.analysis;
      if (focusAnalysis) renderAnalysis(focusAnalysis);
      renderPairStrip();
      renderSignals(msg.signals);
      renderOpens(msg.open_trades);
      renderExPos(msg.exchange_positions);
      renderOrders(msg.open_orders);
      renderActivity(msg.activities, msg.closed_trades);
      renderTradeHistory();
      const chartSym = String(msg.chart?.symbol || "").toUpperCase();
      if (!keepPair || !chartSym || chartSym === keepPair) {
        drawChart(msg.chart);
      }
      renderPositionHud(msg.position_overlay);
      renderSessionStats(msg.session_stats);
      return;
    }
    if (msg.type === "analysis") {
      if (!state) state = {};
      if (msg.analyses) state.analyses = msg.analyses;
      const focus = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
      const incoming = msg.analysis || {};
      const aSym = String(incoming.symbol || "").toUpperCase();
      if (!aSym || !focus || aSym === focus) {
        state.analysis = incoming;
        renderAnalysis(incoming);
      } else if (state.analyses && state.analyses[focus]) {
        state.analysis = state.analyses[focus];
        renderAnalysis(state.analysis);
      }
      renderPairStrip();
      if (state.chart) drawChart({ ...state.chart, markers: state.chart.markers });
      return;
    }
    if (msg.type === "price") {
      if (!state) state = {};
      state.last_price = msg.price;
      state.mark_price = msg.mark_price;
      state.market = msg.market;
      state.account = msg.account || state.account;
      if (msg.analyses) state.analyses = msg.analyses;
      const focus = String(chartSymbol() || state?.controls?.symbol || "").toUpperCase();
      const priceSym = String(msg.symbol || msg.market?.symbol || msg.analysis?.symbol || "").toUpperCase();
      if (msg.analysis && (!priceSym || !focus || priceSym === focus || String(msg.analysis.symbol || "").toUpperCase() === focus)) {
        state.analysis = msg.analysis;
      } else if (focus && state.analyses && state.analyses[focus]) {
        state.analysis = state.analyses[focus];
      }
      state.exchange_positions = msg.exchange_positions || state.exchange_positions;
      state.open_orders = msg.open_orders || state.open_orders;
      if (msg.open_trades) state.open_trades = msg.open_trades;
      if (msg.position_overlay !== undefined) state.position_overlay = msg.position_overlay;
      if (msg.session_stats) state.session_stats = msg.session_stats;
      if (!priceSym || !focus || priceSym === focus) {
        renderTicker(msg.market, state.account);
      }
      if (state.analysis) renderAnalysis(state.analysis);
      // Avoid rebuilding pair icons on every price tick (blinks). Analysis WS updates strip.
      if (msg.analyses) renderPairStrip();
      if (msg.exchange_positions) renderExPos(msg.exchange_positions);
      if (msg.open_orders) renderOrders(msg.open_orders);
      if (msg.open_trades) renderOpens(msg.open_trades);
      if (msg.open_trades || msg.exchange_positions) renderTradeHistory();
      renderPositionHud(state.position_overlay);
      renderSessionStats(state.session_stats);
      if (msg.chart) {
        const focus = focusPairOrLocked();
        const incoming = String(msg.chart.symbol || msg.symbol || "").toUpperCase();
        const incomingCandles = msg.chart.candles;
        // Require explicit symbol when locked — never stamp focus onto foreign OHLC
        if (manualPairLock && !incoming) {
          // drop unscope chart tick
        } else if (incoming && focus && incoming !== focus) {
          // Stale tick for a different pair — keep current chart
        } else if (!incoming || incoming === focus) {
          if (Array.isArray(incomingCandles) && incomingCandles.length === 0) {
            // keep existing series until fresh klines arrive
          } else {
            state.chart = {
              ...(state.chart || {}),
              ...msg.chart,
              symbol: incoming || focus,
            };
            drawChart(state.chart, { light: true });
          }
        }
      } else {
        syncMarkLine(state.mark_price);
      }
      return;
    }
    if (msg.type === "controls") {
      applyControls(msg.controls, { allowSymbol: !manualPairLock });
      if (manualPairLock && lockedPair) {
        void resyncLockedPairIfDrifted(msg.controls?.symbol);
      }
      return;
    }
    if (msg.type === "signal") {
      if (!state) state = { signals: [] };
      state.signals = [...(state.signals || []), msg.signal].slice(-30);
      renderSignals(state.signals);
      return;
    }
    if (msg.type === "chart") {
      if (!state) state = {};
      if (msg.open_trades) state.open_trades = msg.open_trades;
      if (msg.closed_trades) state.closed_trades = msg.closed_trades;
      if (msg.exchange_positions) state.exchange_positions = msg.exchange_positions;
      if (msg.open_orders) state.open_orders = msg.open_orders;
      if (msg.chart) {
        const focus = focusPairOrLocked();
        const incoming = String(msg.chart.symbol || "").toUpperCase();
        if (manualPairLock && !incoming) {
          // drop unscope chart push
        } else if (!incoming || !focus || incoming === focus) {
          const incomingCandles = msg.chart.candles;
          if (Array.isArray(incomingCandles) && incomingCandles.length === 0) {
            // mid-refresh empty — wait for filled chart
          } else {
            state.chart = {
              ...(state.chart || {}),
              ...msg.chart,
              symbol: incoming || focus,
            };
            drawChart(state.chart);
          }
        }
      }
      renderOpens(state.open_trades);
      renderExPos(state.exchange_positions);
      renderOrders(state.open_orders);
      renderActivity(state.activities, state.closed_trades);
      renderTradeHistory();
      return;
    }
    if (msg.type === "trade") {
      if (!state) state = { open_trades: [], closed_trades: [] };
      if (msg.event === "opened") {
        state.open_trades = [...(state.open_trades || []), msg.trade];
      } else if (msg.event === "closed") {
        state.open_trades = (state.open_trades || []).filter((t) => t.position_id !== msg.trade.position_id);
        state.closed_trades = [...(state.closed_trades || []), msg.trade].slice(-100);
      }
      renderOpens(state.open_trades);
      renderExPos(state.exchange_positions);
      renderActivity(state.activities, state.closed_trades);
      renderTradeHistory();
      if (state.chart) {
        // Rebuild markers client-side for active pair after open/close
        const focus = chartSymbol();
        const marks = [];
        realPositions(forChartSymbol(state.open_trades)).forEach((t) => {
          const a = state?.analyses?.[focus] || state?.analysis || {};
          const v = a.vbr || {};
          let sidT = null;
          const sid = String(t.signal_id || "");
          if (sid.includes(":vbr_break:")) {
            const n = Number(sid.split(":").pop());
            if (Number.isFinite(n) && n > 0) sidT = n;
          }
          const entryT =
            Number(t.signal_time || t.break_time || sidT || v.confirm_time || v.break_time || t.opened_at) ||
            null;
          marks.push({
            time: entryT,
            price: t.entry_price,
            side: t.side,
            kind: "entry",
            symbol: focus,
            sl: t.sl,
            tp: t.tp,
            label: `ENTRY ${t.side}`,
          });
        });
        forChartSymbol(state.closed_trades)
          .slice(-20)
          .forEach((t) => {
            if (!t.exit_price && !t.entry_price) return;
            marks.push({
              time: t.closed_at || t.opened_at,
              price: t.exit_price || t.entry_price,
              side: t.side,
              kind: "exit",
              symbol: focus,
              exit_reason: t.exit_reason,
              label: `EXIT ${t.exit_reason || "closed"}`,
            });
          });
        state.chart = { ...state.chart, markers: marks, symbol: focus };
        drawChart(state.chart);
      }
      return;
    }
    if (msg.type === "activity") {
      if (!state) state = { activities: [] };
      state.activities = [...(state.activities || []), msg.activity].slice(-50);
      renderActivity(state.activities, state.closed_trades);
    }
  }

  let wsFailCount = 0;

  async function refreshWsToken() {
    try {
      const s = await api("/api/session");
      if (s && s.authenticated && s.token) {
        sessionStorage.setItem("fab_token", s.token);
        return s.token;
      }
    } catch (_) {}
    sessionStorage.removeItem("fab_token");
    return "";
  }

  async function connectWs() {
    if (wsRetryTimer) {
      clearTimeout(wsRetryTimer);
      wsRetryTimer = null;
    }
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
    try {
      if (ws) {
        ws.onclose = null;
        ws.close();
      }
    } catch (_) {}

    // After restart, refresh durable cookie/token before reconnect (stops 403 loops)
    let token = sessionStorage.getItem("fab_token") || "";
    if (wsFailCount > 0 || !token) {
      token = await refreshWsToken();
    }
    if (!token) {
      const pill = $("conn");
      pill.textContent = "WS offline";
      pill.classList.add("off");
      pill.classList.remove("on");
      showApp(false);
      return;
    }

    const proto = location.protocol === "https:" ? "wss" : "ws";
    const q = `?token=${encodeURIComponent(token)}`;
    ws = new WebSocket(`${proto}://${location.host}/ws${q}`);
    const pill = $("conn");
    ws.onopen = () => {
      wsFailCount = 0;
      pill.textContent = "WS live";
      pill.classList.add("on");
      pill.classList.remove("off");
    };
    ws.onclose = () => {
      wsFailCount += 1;
      pill.textContent = "WS offline";
      pill.classList.add("off");
      pill.classList.remove("on");
      const delay = Math.min(10000, 800 * Math.pow(1.6, Math.min(wsFailCount, 6)));
      wsRetryTimer = setTimeout(() => {
        connectWs();
      }, delay);
    };
    ws.onmessage = (ev) => {
      try {
        ingest(JSON.parse(ev.data));
      } catch (_) {}
    };
    pingTimer = setInterval(() => {
      if (ws && ws.readyState === 1) ws.send("ping");
    }, 15000);
  }

  function showTab(which) {
    appTab = which === "opens" || which === "settings" || which === "trade" ? which : "trade";
    const trade = appTab === "trade";
    const opens = appTab === "opens";
    const settings = appTab === "settings";
    if ($("trade-view")) $("trade-view").hidden = !trade;
    if ($("opens-view")) $("opens-view").hidden = !opens;
    if ($("settings-view")) $("settings-view").hidden = !settings;
    if ($("btn-tab-trade")) $("btn-tab-trade").classList.toggle("active-tab", trade);
    if ($("btn-tab-opens")) $("btn-tab-opens").classList.toggle("active-tab", opens);
    if ($("btn-tab-settings")) $("btn-tab-settings").classList.toggle("active-tab", settings);
    if (opens) {
      renderOpens(state?.open_trades || []);
      renderExPos(state?.exchange_positions || []);
      renderOrders(state?.open_orders || []);
      renderGateMeter();
    }
  }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").hidden = true;
    try {
      await completeLogin($("password").value);
    } catch (err) {
      $("login-error").hidden = false;
      $("login-error").textContent = String(err.message || err);
    }
  });

  $("logout").addEventListener("click", async () => {
    try {
      await api("/api/logout", { method: "POST", body: "{}" });
    } catch (_) {}
    sessionStorage.removeItem("fab_token");
    wsFailCount = 0;
    if (wsRetryTimer) {
      clearTimeout(wsRetryTimer);
      wsRetryTimer = null;
    }
    try {
      if (ws) {
        ws.onclose = null;
        ws.close();
      }
    } catch (_) {}
    showApp(false);
  });

  $("btn-tab-trade").addEventListener("click", () => showTab("trade"));
  if ($("btn-tab-opens")) {
    $("btn-tab-opens").addEventListener("click", () => {
      historyTab = "live";
      showTab("opens");
      renderTradeHistory();
    });
  }
  $("btn-tab-settings").addEventListener("click", () => showTab("settings"));
  $("btn-follow-live").addEventListener("click", () => unlockFollowLive());
  document.querySelectorAll(".history-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      historyTab = btn.getAttribute("data-hist") || "live";
      renderTradeHistory();
    });
  });

  const pairSearchEl = $("pair-search");
  if (pairSearchEl) {
    pairSearchEl.value = pairSearch;
    pairSearchEl.addEventListener("input", () => {
      pairSearch = String(pairSearchEl.value || "");
      renderPairStrip();
    });
  }

  $("btn-start").addEventListener("click", async () => {
    const enabled = $("btn-start").textContent === "Start";
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({ trading_enabled: enabled }),
    });
    applyControls(st.controls); // keep locked pair
  });

  $("btn-kill").addEventListener("click", async () => {
    const arm = $("btn-kill").textContent === "Arm kill";
    const st = await api("/api/controls", {
      method: "POST",
      body: JSON.stringify({ kill_switch: arm, trading_enabled: arm ? false : undefined }),
    });
    applyControls(st.controls); // keep locked pair
  });

  ["amount", "leverage", "symbol"].forEach((id) => {
    const node = $(id);
    if (!node) return;
    node.addEventListener("input", updateSizeHint);
    node.addEventListener("change", () => {
      updateSizeHint();
      if (id === "symbol" && node.value) lockChartPair(node.value);
    });
  });
  updateSizeHint();

  $("btn-apply").addEventListener("click", async () => {
    let mode = $("trade-mode").value;
    if (mode === "live") mode = "public_lead";
    const wantedLead = mode === "public_lead";
    if ($("symbol").value) lockChartPair($("symbol").value);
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
        take_profit_pct: Number($("tp-pct")?.value) || 1.2,
        trigger_type: $("trigger-type").value,
        mode,
      }),
    });
    applyControls(st.controls, { allowSymbol: true });
    if (wantedLead && st.live_block) {
      alert(
        (st.live_block.message || "Public Lead blocked") +
          "\n\nNeed:\n- " +
          (st.live_block.need || []).join("\n- ") +
          "\n\nReasons: " +
          (st.live_block.reasons || []).join(", ")
      );
    }
  });

  // Manual Long/Short removed — bot auto-places only on signal when Start is ON.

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

  async function completeLogin(password) {
    const login = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
    if (login.token) sessionStorage.setItem("fab_token", login.token);
    showApp(true);
    connectWs();
    const st = await api("/api/state");
    ingest(st);
    ensureTvChart();
    renderPairTabs(st?.controls?.symbol || "BTCUSDT");
    requestAnimationFrame(() => {
      if (tvChart) {
        const el = $("tv-chart");
        tvChart.applyOptions({ width: el.clientWidth, height: el.clientHeight || 520 });
      }
    });
  }

  // Prefer form login; if password was pasted into the URL, one-shot login then strip it
  let bootPassword = "";
  try {
    const u = new URL(location.href);
    bootPassword = u.searchParams.get("password") || "";
    if (u.searchParams.has("password") || u.searchParams.has("totp")) {
      u.searchParams.delete("password");
      u.searchParams.delete("totp");
      history.replaceState({}, "", u.pathname + (u.search || "") + u.hash);
    }
  } catch (_) {}

  const boot = bootPassword
    ? completeLogin(bootPassword).catch((err) => {
        $("login-error").hidden = false;
        $("login-error").textContent = String(err.message || err);
        showApp(false);
      })
    : api("/api/session")
        .then((s) => {
          if (s.authenticated) {
            if (s.token) sessionStorage.setItem("fab_token", s.token);
            showApp(true);
            connectWs();
            return api("/api/state").then((st) => {
              ingest(st);
              ensureTvChart();
              renderPairTabs(st?.controls?.symbol || "BTCUSDT");
            });
          }
          sessionStorage.removeItem("fab_token");
          showApp(false);
        })
        .catch(() => showApp(false));
  void boot;

  window.addEventListener("resize", () => {
    if (tvChart) {
      const el = $("tv-chart");
      tvChart.applyOptions({ width: el.clientWidth, height: el.clientHeight || 480 });
    }
    if (state && state.chart) drawChart(state.chart);
  });
})();
