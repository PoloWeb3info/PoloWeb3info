# PRD §1 — Project Overview

**Project:** Automated Technical Analysis & Spot Trading System  
**Exchange:** Binance Spot API  
**Starting Capital:** $100 (Simulation configuration)  
**Trading Mode:** Spot Only  
**Primary Objective:** Capital Protection + Positive Net Expectancy  
**Trading Style:** Intraday / High-Frequency Signal Scanning  
**Chart Analysis:** Multi-Indicator + Automatic Regression Trend Drawing  
**Execution:** Automated Signal-Based Trading  
**Admin:** Full Centralized Control Panel  

## Intent

Professional automated cryptocurrency Spot Trading Bot with:

- Complete Admin Panel
- Real-time market analysis
- Automatic technical indicator calculations
- Regression trend drawing
- Signal generation
- Trade execution simulation
- Risk management
- Performance analytics

The system should work similarly to a professional TradingView-based technical analysis platform combined with an automated trading engine.

## Non-negotiables (from §1)

1. **Must not depend on a single indicator** — multi-indicator + market structure, trend, volume, volatility, regression channels, support/resistance, and order book before a decision.
2. **Modular, configurable, scalable.**
3. **Spot only** (no futures / margin / leverage in this product mode).
4. **Simulation configuration starts at $100.**
5. **Primary objective:** capital protection + positive net expectancy.

## Module map (scaffold)

| Module | Responsibility |
|---|---|
| `analysis` | Multi-indicator TA + regression trend channels |
| `market` | Structure, S/R, order book conditions |
| `signals` | Multi-factor signal generation |
| `execution` | Spot execution + simulation engine |
| `risk` | Capital protection / risk gates |
| `analytics` | Performance & expectancy reporting |
| `admin` | Centralized control panel |

> Later PRD sections fill each module. §1 only locks architecture + constraints.
