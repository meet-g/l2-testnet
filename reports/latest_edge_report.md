# Hyperliquid L2 Alpha Edge & Performance Report (xyz:SKHX - Mainnet)

- **Network**: Hyperliquid Mainnet
- **Asset**: xyz:SKHX-PERP
- **Timestamp**: 2026-12-09 22:58:42
- **Mid Price**: $996.22
- **Book Spread**: $0.01 (0.10 bps)
- **Total Cumulative CVD**: -8251.7730 XYZ:SKHX

## 1. Paper-Trading Performance Summary

| Strategy | Trades | Win Rate | Gross PnL ($) | Net Fees ($) | Net PnL ($) | Profit Factor | Sharpe Ratio | Max Drawdown ($) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Hedged_Convexity | 2 | 50.0% | $+1.05 | -$1.02 | $+0.03 | 1.01 | 2.24 | $6.81 |
| Convexity_Cascade | 30 | 53.3% | $+122.66 | -$15.04 | $+107.62 | 2.33 | 194.96 | $22.69 |

## 2. Predictive Edge Matrix (Information Coefficient & Directional Hit Rate)

| Signal Factor | 1s IC | 1s Hit% | 3s IC | 3s Hit% | 5s IC | 5s Hit% | 10s IC | 10s Hit% | 30s IC | 30s Hit% | 60s IC | 60s Hit% |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Hedged_Convexity | +0.072 | 4.2% | +0.122 | 12.3% | +0.159 | 20.3% | +0.223 | 40.7% | +0.156 | 52.2% | +0.153 | 58.3% |
| Convexity_Cascade | +0.051 | 3.8% | +0.089 | 11.1% | +0.115 | 18.3% | +0.155 | 36.7% | +0.067 | 49.0% | +0.029 | 54.5% |

## 3. Position Trade Log (Executed Positions)

| Exit Time | Strategy | Side & Size | Exit Price | Exec Type | Exit Reason | Net PnL ($) | Return (bps) |
| :--- | :--- | :---: | :---: | :---: | :--- | :---: | :---: |
| 06:15:07 | Convexity_Cascade | LONG 8.89 BTC | $956.5 | MAKER | TRAILING_STOP | $+2.74 | +3.2 bps |
| 08:38:08 | Convexity_Cascade | LONG 8.89 BTC | $955.6 | MAKER | DEFENSIVE_MAKER_HEDGE | $-3.89 | -4.6 bps |
| 14:57:41 | Convexity_Cascade | SHORT 9.02 BTC | $939.7 | MAKER | TAKE_PROFIT | $+20.15 | +23.7 bps |
| 16:29:24 | Convexity_Cascade | LONG 9.11 BTC | $932.4 | MAKER | DEFENSIVE_MAKER_HEDGE | $-4.06 | -4.8 bps |
| 20:57:19 | Convexity_Cascade | LONG 8.99 BTC | $944.7 | MAKER | DEFENSIVE_MAKER_HEDGE | $-6.44 | -7.6 bps |
| 00:27:17 | Convexity_Cascade | LONG 8.98 BTC | $946.8 | MAKER | TRAILING_STOP | $+7.06 | +8.3 bps |
| 02:00:28 | Convexity_Cascade | LONG 8.97 BTC | $948.1 | MAKER | TRAILING_STOP | $+8.71 | +10.3 bps |
| 14:07:17 | Convexity_Cascade | SHORT 8.96 BTC | $948.2 | MAKER | TRAILING_STOP | $+7.00 | +8.2 bps |
| 14:38:47 | Convexity_Cascade | LONG 8.80 BTC | $964.1 | MAKER | DEFENSIVE_MAKER_HEDGE | $-12.13 | -14.3 bps |
| 15:33:08 | Convexity_Cascade | SHORT 8.72 BTC | $973.7 | MAKER | TRAILING_STOP | $+4.87 | +5.7 bps |
| 15:53:18 | Convexity_Cascade | SHORT 8.69 BTC | $978.8 | MAKER | DEFENSIVE_MAKER_HEDGE | $-4.16 | -4.9 bps |
| 16:08:23 | Convexity_Cascade | SHORT 8.69 BTC | $978.4 | MAKER | DEFENSIVE_MAKER_HEDGE | $-6.85 | -8.1 bps |
| 16:27:18 | Convexity_Cascade | SHORT 8.73 BTC | $973.5 | MAKER | PROFIT_DECAY_EXIT | $-0.68 | -0.8 bps |
| 19:04:27 | Convexity_Cascade | SHORT 8.83 BTC | $961.9 | MAKER | TRAILING_STOP | $+2.89 | +3.4 bps |
| 21:39:19 | Convexity_Cascade | SHORT 8.65 BTC | $983.0 | MAKER | PROFIT_DECAY_EXIT | $-3.62 | -4.3 bps |
