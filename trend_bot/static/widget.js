const $ = (id) => document.getElementById(id);
let token = localStorage.getItem("tb_token") || "";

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

function showLogin() {
  $("login").classList.remove("hidden");
  $("app").classList.add("hidden");
}

function showApp() {
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
}

function render(state) {
  const open = state.open || [];
  const signals = {};
  (state.signals || []).forEach((s) => { signals[s.symbol] = s; });
  const total = Number(state.unrealized || 0);
  $("totalPnl").textContent = pnlMoney(total);
  $("totalPnl").className = pnlClass(total);
  $("openCount").textContent = String(open.length);
  $("updated").textContent = new Date().toLocaleTimeString();
  const list = $("list");
  if (!open.length) {
    list.innerHTML = '<div class="empty">No open pairs right now.</div>';
    return;
  }
  list.innerHTML = open.map((p) => {
    const sig = signals[p.symbol] || {};
    const hold = sig.hold || "HOLD";
    const u = Number(p.unrealized || 0);
    const lev = Number(p.leverage || state.leverage || 10) || 10;
    const basis = Math.abs(Number(p.entry || 0) * Number(p.qty || 0)) / lev;
    const margin = basis || Number(p.margin || 3) || 3;
    const roe = (u / margin) * 100;
    const roeSign = roe > 0 ? "+" : "";
    return `<article class="row">
      <div class="pair"><img alt="" src="/api/logo/${encodeURIComponent(p.symbol)}" /><span>${p.symbol}</span>
        <span class="side ${p.side === "LONG" ? "long" : "short"}">${p.side}</span>
        <span class="hold ${hold === "EXIT" ? "exit" : ""}">${hold}</span></div>
      <div class="pnl ${pnlClass(u)}">${pnlMoney(u)}<small>${roeSign}${roe.toFixed(1)}%</small></div>
      <div class="prices">entry ${px(p.entry)} · mark ${px(p.mark)}</div>
    </article>`;
  }).join("");
}

async function loadWidgetSetup() {
  const res = await fetch("/api/widget-link", { headers: headers(), credentials: "same-origin" });
  if (!res.ok) return;
  const data = await res.json();
  const key = data.key || "";
  $("widgetKey").textContent = key || "—";
  $("copyScript").onclick = async () => {
    const src = await fetch("/static/positions-widget.js?v=1").then((r) => r.text());
    const script = src.replace('const KEY = "PASTE_WIDGET_KEY";', 'const KEY = "' + key + '";');
    try {
      await navigator.clipboard.writeText(script);
      $("copyScript").textContent = "Copied";
    } catch (err) {
      $("copyScript").textContent = "Copy failed";
    }
  };
}

async function refresh() {
  const res = await fetch("/api/state", { headers: headers(), credentials: "same-origin" });
  if (res.status === 401) {
    showLogin();
    return;
  }
  render(await res.json());
}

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
  loadWidgetSetup().catch(() => {});
  refresh().catch(() => {});
};

if (token) {
  showApp();
  loadWidgetSetup().catch(() => {});
  refresh().catch(showLogin);
} else {
  showLogin();
}

setInterval(() => {
  if (token && !$("app").classList.contains("hidden")) refresh().catch(() => {});
}, 2000);

if (window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone) {
  const hint = $("hint");
  if (hint) hint.hidden = true;
}
