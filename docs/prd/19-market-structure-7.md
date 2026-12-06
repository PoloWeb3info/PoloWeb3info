# PRD §7 — Automatic Market Structure Analysis

Separate Market Structure Engine with confirmed pivots only.

## Detects

Swing High / Swing Low · HH / HL / LH / LL · BOS · CHoCH · Support Zones · Resistance Zones · Breakout · Retest · Fake Breakout

## Pivot confirmation

A pivot at index `i` is confirmed only after `left` candles on the left and `right` candles on the right exist. Confirmation index = `i + right`. No signal may use a pivot before that confirmation index was knowable (no future leakage).

## Chart

Detected support/resistance zones are drawn automatically (mid + band edges) with structure markers (SH/SL/HH/HL/LH/LL, BOS, CHoCH).

## API

`GET /api/admin/market-structure/`
