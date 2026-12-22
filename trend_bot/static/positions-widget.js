// Scriptable home-screen widget for Trend Bot open positions.
// Replace KEY with the widget key shown on /widget after login.
const KEY = "PASTE_WIDGET_KEY";
const URL = "http://165.245.183.179/api/widget?key=" + encodeURIComponent(KEY);

function money(n) {
  const v = Number(n || 0);
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return sign + "$" + Math.abs(v).toFixed(3);
}

async function load() {
  const req = new Request(URL);
  req.timeoutInterval = 15;
  return await req.loadJSON();
}

function addLine(widget, left, right, rightColor) {
  const row = widget.addStack();
  row.layoutHorizontally();
  const a = row.addText(left);
  a.font = Font.mediumSystemFont(12);
  a.textColor = Color.white();
  a.lineLimit = 1;
  row.addSpacer();
  const b = row.addText(right);
  b.font = Font.boldSystemFont(12);
  b.textColor = rightColor;
  b.lineLimit = 1;
}

async function createWidget() {
  const widget = new ListWidget();
  widget.backgroundColor = new Color("#0b1220");
  widget.setPadding(12, 12, 12, 12);
  try {
    const data = await load();
    const total = widget.addText("Open PnL  " + money(data.pnl));
    total.font = Font.boldSystemFont(16);
    total.textColor = Number(data.pnl) >= 0 ? new Color("#3dd68c") : new Color("#ff6b7a");
    const meta = widget.addText((data.open || 0) + " open");
    meta.font = Font.systemFont(11);
    meta.textColor = new Color("#93a0bb");
    widget.addSpacer(6);
    const rows = (data.positions || []).slice(0, 6);
    if (!rows.length) {
      const empty = widget.addText("No open pairs");
      empty.textColor = new Color("#93a0bb");
      empty.font = Font.systemFont(12);
    }
    rows.forEach((p) => {
      const pnl = Number(p.pnl || 0);
      addLine(
        widget,
        (p.symbol || "").replace("USDT", "") + " " + (p.side || ""),
        money(pnl),
        pnl >= 0 ? new Color("#3dd68c") : new Color("#ff6b7a")
      );
    });
    if ((data.positions || []).length > 6) {
      const more = widget.addText("+" + ((data.positions || []).length - 6) + " more");
      more.font = Font.systemFont(11);
      more.textColor = new Color("#93a0bb");
    }
  } catch (err) {
    const fail = widget.addText("Widget update failed");
    fail.textColor = new Color("#ff6b7a");
    fail.font = Font.systemFont(12);
  }
  widget.addSpacer();
  const stamp = widget.addText(new Date().toLocaleTimeString());
  stamp.font = Font.systemFont(10);
  stamp.textColor = new Color("#93a0bb");
  return widget;
}

const widget = await createWidget();
if (config.runsInWidget) {
  Script.setWidget(widget);
} else {
  await widget.presentMedium();
}
Script.complete();
