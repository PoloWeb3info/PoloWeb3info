# Depth + tape (trade flow) market making

## Is it possible?

Yes. Binance public REST gives **order book depth** (`/api/v3/depth`) and **market trades** (`/api/v3/trades`). Our bot already polls both each quote cycle (spot). Full websocket L2+OFI is better for HFT; for a ~5s retail poll loop, REST depth+tape is the practical design.

## What research supports

| Idea | Source / takeaway | Our use |
|------|-------------------|---------|
| Volume imbalance predicts short mid moves | Stoikov / Cont et al.; “worst-kept secret of HFT” | Multi-level weighted depth imbalance |
| Microprice better fair value for **makers** | Stoikov microprice; Hedonist Research (sub-fee for takers, useful for passive side) | L1 microprice `(Qb·Pa + Qa·Pb)/(Qa+Qb)` |
| Multi-level order-flow matters | MLOFI (arXiv 1907.06230) | Depth across ~10 levels, near levels weighted higher |
| Inventory AS + adverse selection | Avellaneda–Stoikov + HFT book “AdvSel” | Reservation skew + widen when tape fights inventory |
| Queue / cancel | Deep Hawkes MM | Queue-preserving requotes; bull chase when lagged |

## What we follow each cycle

1. **Depth (20 levels)** → weighted imbalance  
2. **Last ~80 public trades** → aggressor buy/sell notional (CVD proxy) + large-print flow  
3. **Combined flow signal** → regime, fair value lean, toxicity widen  
4. Existing **stops** (soft −8 / hard −15 bps, daily $5, peak trail $4)

## Limits (honest)

- Polling ≠ exchange colocation; we will lose to faster makers on queue.  
- Maker fees still dominate 1-tick round-trips.  
- Tape/depth help **side selection and safety**, not a free profit machine.
