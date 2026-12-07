# PRD Step 7 — Live fapi adapter (code only)

**Status:** implemented on branch `cursor/futures-ai-step7-live-adapter-a013`  
**Depends on:** Step 6 paper journal  
**Deploy:** **none** (droplet unlock is a separate explicit step)

## Ships

- HMAC signed `BinanceFuturesSignedClient` (stdlib; injectable transport for tests)
- Market entry via `POST /fapi/v1/order`
- Protective exits via `POST /fapi/v1/algoOrder` (`algoType=CONDITIONAL`, `triggerPrice`)
- Verify protections with `GET /fapi/v1/openAlgoOrders` (not classic openOrders)
- Emergency flatten if SL missing after entry
- `reconcile_symbol` vs `positionRisk` + openAlgoOrders
- Admin `live_arming_status` report — **default OFF**
- Contract fixtures (recorded-shape responses; no live network)

## Acceptance

- [x] Default settings: live not armed / deploy unlocked false
- [x] Unarmed `LiveBroker.open_entry` blocked
- [x] Armed path places market + algo SL/TP and verifies openAlgoOrders
- [x] Missing SL list → flatten path
- [x] **No droplet deploy in this step**

## Explicit non-goals

- Redeploy to `188.166.180.145`
- Auto-enabling `FUTURES_LIVE_ENABLED`
- Profitability claims
