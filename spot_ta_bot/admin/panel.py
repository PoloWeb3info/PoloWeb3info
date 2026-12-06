"""Centralized Admin Panel — mounts all independent Admin modules (PRD Architecture A)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.modules import (
    backtesting,
    backend_engines,
    chart_analysis,
    dashboard,
    database,
    exchange_api,
    indicators,
    logs,
    market_scanner,
    notifications,
    paper_trading,
    performance,
    portfolio,
    regression,
    risk,
    security,
    signals,
    strategy,
    trades,
)
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.security import security_state
from spot_ta_bot.status_io import read_status
from spot_ta_bot.admin.deps import STATUS_PATH

app = FastAPI(title="Spot TA Bot Admin", version="0.3.0-arch-admin")

for mod in (
    dashboard,
    exchange_api,
    market_scanner,
    chart_analysis,
    indicators,
    regression,
    strategy,
    signals,
    trades,
    risk,
    backtesting,
    paper_trading,
    portfolio,
    performance,
    notifications,
    logs,
    security,
    backend_engines,
    database,
):
    app.include_router(mod.router)


@app.get("/api/admin/modules")
async def list_modules(_: None = Depends(require_admin)) -> dict[str, Any]:
    return {"ok": True, "count": len(ADMIN_MODULES), "modules": list(ADMIN_MODULES)}


# ---- legacy compatibility routes from §1/§2 ----
@app.get("/api/health")
async def health() -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    sec = security_state()
    return {
        "ok": True,
        "prd_section": "architecture_admin",
        "running": bool(st.get("running")),
        "trading_mode": st.get("trading_mode") or "unknown",
        "market_type": st.get("market_type") or "spot",
        "spot_only": True,
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "admin_modules": len(ADMIN_MODULES),
        "backend_engines": len(BACKEND_ENGINES),
        "status_present": Path(STATUS_PATH).is_file(),
    }


@app.get("/api/status")
async def status(_: None = Depends(require_admin)) -> dict[str, Any]:
    st = read_status(STATUS_PATH)
    if not st:
        return {"ok": False, "detail": "status_not_ready"}
    return {"ok": True, "status": st}


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    # Independent-module admin shell
    nav = "".join(
        f'<button type="button" data-path="{m["path"]}" data-id="{m["id"]}">{m["title"]}</button>'
        for m in ADMIN_MODULES
    )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Spot TA Bot — Admin Panel</title>
<style>
:root {{ --bg:#0b1220; --panel:#121a2b; --line:#243047; --text:#e8eefc; --muted:#9db0d0; --accent:#6ea8fe; --ok:#3ddc97; --bad:#ff6b6b; }}
*{{box-sizing:border-box}} body{{margin:0;font-family:ui-sans-serif,system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--text);display:grid;grid-template-columns:280px 1fr;min-height:100vh}}
aside{{border-right:1px solid var(--line);background:#0e1626;padding:1rem;overflow:auto}}
main{{padding:1.25rem 1.5rem;overflow:auto}}
h1{{font-size:1.15rem;margin:0 0 .25rem}} .sub{{color:var(--muted);font-size:.85rem;margin-bottom:1rem}}
nav{{display:flex;flex-direction:column;gap:.35rem}}
nav button{{text-align:left;background:transparent;border:1px solid transparent;color:var(--text);padding:.55rem .7rem;border-radius:8px;cursor:pointer}}
nav button:hover,nav button.active{{background:#18233a;border-color:var(--line)}}
.top{{display:flex;gap:.75rem;flex-wrap:wrap;align-items:end;margin-bottom:1rem}}
input{{background:#0b1220;border:1px solid var(--line);color:var(--text);padding:.5rem .7rem;border-radius:8px;min-width:220px}}
.btn{{background:var(--accent);color:#081018;border:0;border-radius:8px;padding:.55rem .9rem;font-weight:600;cursor:pointer}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1rem}}
pre{{white-space:pre-wrap;word-break:break-word;background:#0b1220;border:1px solid var(--line);border-radius:8px;padding:1rem;max-height:70vh;overflow:auto;font-size:.82rem}}
.pill{{display:inline-block;padding:.15rem .5rem;border-radius:999px;background:#1a2438;color:var(--muted);font-size:.75rem}}
.pill.ok{{color:var(--ok)}} .pill.bad{{color:var(--bad)}}
@media (max-width:860px){{body{{grid-template-columns:1fr}} aside{{border-right:0;border-bottom:1px solid var(--line)}}}}
</style></head>
<body>
<aside>
  <h1>Admin Panel</h1>
  <div class="sub">Independent modules · Spot only · Live gated</div>
  <nav id="nav">{nav}</nav>
</aside>
<main>
  <div class="top">
    <div>
      <div class="sub">Admin password</div>
      <input id="pwd" type="password" placeholder="X-Admin-Password" />
    </div>
    <button class="btn" id="load">Load module</button>
    <span id="health" class="pill">health…</span>
  </div>
  <div class="card">
    <h1 id="title">Dashboard</h1>
    <div class="sub" id="path">/api/admin/dashboard</div>
    <pre id="out">Select a module and click Load.</pre>
  </div>
</main>
<script>
const pwd = document.getElementById('pwd');
const out = document.getElementById('out');
const title = document.getElementById('title');
const pathEl = document.getElementById('path');
const health = document.getElementById('health');
let active = '/api/admin/dashboard';
pwd.value = localStorage.getItem('admin_pwd') || '';
pwd.addEventListener('change', () => localStorage.setItem('admin_pwd', pwd.value));
async function refreshHealth() {{
  try {{
    const r = await fetch('/api/health');
    const j = await r.json();
    health.textContent = `modules=${{j.admin_modules}} live=${{j.live_orders_allowed}} api=${{j.api_ok}} equity=${{j.equity_usdt}}`;
    health.className = 'pill ' + (j.ok && j.live_orders_allowed === false ? 'ok' : 'bad');
  }} catch (e) {{ health.textContent = 'health error'; health.className = 'pill bad'; }}
}}
async function load(path) {{
  active = path;
  pathEl.textContent = path;
  out.textContent = 'Loading…';
  const r = await fetch(path, {{ headers: {{ 'X-Admin-Password': pwd.value }} }});
  const text = await r.text();
  try {{ out.textContent = JSON.stringify(JSON.parse(text), null, 2); }}
  catch {{ out.textContent = text; }}
}}
document.getElementById('nav').addEventListener('click', (e) => {{
  const btn = e.target.closest('button[data-path]');
  if (!btn) return;
  document.querySelectorAll('nav button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  title.textContent = btn.textContent;
  load(btn.dataset.path);
}});
document.getElementById('load').onclick = () => load(active);
refreshHealth();
setInterval(refreshHealth, 10000);
document.querySelector('nav button')?.classList.add('active');
</script>
</body></html>"""
