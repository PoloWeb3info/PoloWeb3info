const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("tb_token") || "";
let tab = localStorage.getItem("tb_widget_tab") || "live";
let lastState = null;
let closing = "";

function headers() {
  return { "Content-Type": "application/json", "X-Session-Token": token };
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

function when(ts) {
  const n = Number(ts || 0);
  if (!n) return "—";
  return new Date(n * 1000).toLocaleString();
}

function esc(value) {
  return String(value || "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function showLogin() {
  $("login").classList.remove("hidden");
  $("app").classList.add("hidden");
}

function showApp() {
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
}

function setTab(name) {
  tab = name;
  localStorage.setItem("tb_widget_tab", name);
  document.querySelectorAll("#tabs .tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === name);
  });
  ["live", "open", "history"].forEach((key) => {
    $("panel-" + key).classList.toggle("hidden", key !== name);
  });
}

function roeOf(p, state) {
  const u = Number(p.unrealized || 0);
  const lev = Number(p.leverage || state.leverage || 10) || 10;
  const basis = Math.abs(Number(p.entry || 0) * Number(p.qty || 0)) / lev;
  const margin = basis || Number(p.margin || state.margin_usdt || 3) || 3;
  return (u / margin) * 100;
}

function tradeCard(p, state, withClose) {
  const u = Number(p.unrealized || 0);
  const roe = roeOf(p, state);
  const roeSign = roe > 0 ? "+" : "";
  const side = p.side === "LONG" ? "long" : "short";
  const closeBtn = withClose
    ? `<button type="button" class="close-btn" data-close="${esc(p.symbol)}" ${closing === p.symbol ? "disabled" : ""}>${closing === p.symbol ? "Closing…" : "Close"}</button>`
    : "";
  return `<article class="row ${withClose ? "with-close" : ""}">
    <div class="pair"><img alt="" src="/api/logo/${encodeURIComponent(p.symbol)}" /><span>${esc(p.symbol)}</span>
      <span class="side ${side}">${esc(p.side)}</span></div>
    <div class="pnl ${pnlClass(u)}">${pnlMoney(u)}<small>${roeSign}${roe.toFixed(1)}%</small></div>
    <div class="prices">entry ${px(p.entry)} · mark ${px(p.mark)} · SL ${px(p.stop)} · TP ${px(p.take)}</div>
    ${closeBtn}
  </article>`;
}

function render(state) {
  lastState = state;
  const open = state.open || [];
  const total = Number(state.unrealized || 0);
  $("totalPnl").textContent = pnlMoney(total);
  $("totalPnl").className = pnlClass(total);
  $("openCount").textContent = String(open.length);
  $("updated").textContent = new Date().toLocaleTimeString();

  const live = $("liveList");
  const positions = $("openList");
  if (!open.length) {
    live.innerHTML = '<div class="empty">No live trade right now.</div>';
    positions.innerHTML = '<div class="empty">No open position to close.</div>';
  } else {
    live.innerHTML = open.map((p) => tradeCard(p, state, false)).join("");
    positions.innerHTML = open.map((p) => tradeCard(p, state, true)).join("");
    positions.querySelectorAll("button[data-close]").forEach((btn) => {
      btn.onclick = () => closeTrade(btn.dataset.close);
    });
  }

  const seenClosed = new Set();
  const closed = (state.closed || []).slice().reverse().filter((t) => {
    if (!t.id) return true;
    if (seenClosed.has(t.id)) return false;
    seenClosed.add(t.id);
    return true;
  });
  const hist = $("histList");
  if (!closed.length) {
    hist.innerHTML = '<div class="empty">No closed trade yet.</div>';
    return;
  }
  hist.innerHTML = closed.map((t) => {
    const pnl = Number(t.pnl || 0);
    const side = t.side === "LONG" ? "long" : "short";
    return `<article class="row">
      <div class="pair"><img alt="" src="/api/logo/${encodeURIComponent(t.symbol || "")}" /><span>${esc(t.symbol)}</span>
        <span class="side ${side}">${esc(t.side)}</span></div>
      <div class="pnl ${pnlClass(pnl)}">${pnlMoney(pnl)}<small>${esc(t.why || "")}</small></div>
      <div class="prices">entry ${px(t.entry)} · exit ${px(t.exit || t.close || t.mark)} · ${esc(when(t.closed_at))}</div>
    </article>`;
  }).join("");
}

async function closeTrade(symbol) {
  if (!symbol || closing) return;
  const ok = window.confirm("Close " + symbol + " now? This closes only this pair.");
  if (!ok) return;
  closing = symbol;
  $("closeErr").textContent = "";
  if (lastState) render(lastState);
  try {
    const res = await fetch("/api/close", {
      method: "POST",
      credentials: "same-origin",
      headers: headers(),
      body: JSON.stringify({ symbol }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      $("closeErr").textContent = (data && data.error) || (symbol + " close failed");
    }
    if (data.state) render(data.state);
    else await refresh();
  } catch (err) {
    $("closeErr").textContent = symbol + " close failed";
  } finally {
    closing = "";
    if (lastState) render(lastState);
  }
}

async function refresh() {
  const res = await fetch("/api/state", { headers: headers(), credentials: "same-origin" });
  if (res.status === 401) {
    showLogin();
    return;
  }
  render(await res.json());
}

document.querySelectorAll("#tabs .tab").forEach((btn) => {
  btn.onclick = () => setTab(btn.dataset.tab);
});

$("loginBtn").onclick = async () => {
  $("loginErr").textContent = "";
  const res = await fetch("/api/login", {
    method: "POST",
    credentials: "same-origin",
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
  setTab(tab);
  refresh().catch(() => {});
};

if (token) {
  showApp();
  setTab(tab);
  refresh().catch(showLogin);
} else {
  showLogin();
}

setInterval(() => {
  if (token && !$("app").classList.contains("hidden") && !closing) refresh().catch(() => {});
}, 2000);

if (window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone) {
  const hint = $("hint");
  if (hint) hint.hidden = true;
}
