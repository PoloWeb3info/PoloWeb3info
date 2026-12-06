# PRD §9 — Signal Generation Engine

Centralized Signal Engine. Every strategy sends its analysis here.

## Combined inputs

| Factor | Role |
|--------|------|
| Regression Trend | Channel / slope / reclaim |
| EMA | Trend + pullback |
| RSI | Momentum recovery / exhaustion |
| MACD | Histogram momentum |
| Bollinger Bands | Volatility edges |
| Volume | Participation |
| ADX | Trend vs sideways |
| ATR | Volatility / stop distance filter |
| VWAP | Intraday fair value |
| Market Structure | HH/HL · BOS/CHoCH |
| Multi-Timeframe Trend | 1h/15m/5m confluence + HTF veto |
| Liquidity | Order-book depth |
| Spread | Execution cost gate |

## Strategy ingress

Strategies call `SignalEngine.submit(StrategySubmission(...))`. The engine merges submissions with core factor votes from analysis/market/MTF snapshots, then emits one `TradeSignal` (spot-only; sell = exit, never open short).

## API

`GET /api/admin/signals/`  
`GET /api/admin/signals/inputs`
