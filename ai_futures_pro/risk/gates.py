def daily_loss_ok(equity: float, start_equity: float, max_loss_pct: float) -> bool:
    if start_equity <= 0:
        return False
    dd = (start_equity - equity) / start_equity * 100.0
    return dd < max_loss_pct
