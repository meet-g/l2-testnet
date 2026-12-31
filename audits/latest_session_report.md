# Trading Session Audit Report: `session_20261207_034952_677_1fca`

- **Session ID**: `session_20261207_034952_677_1fca`
- **Target Asset**: `xyz:SKHX-PERP`
- **Network**: Hyperliquid `Mainnet`
- **Execution Mode**: PAPER TRADING SIMULATION
- **Session Start**: 2026-12-07T03:49:52
- **Session End**: 2026-12-09 22:58:41
- **Duration**: 4028m 49s (241729.2s)
- **Master CSV**: [`all_trades.csv`](all_trades.csv)
- **Detailed Event Stream**: [`trades_audit.jsonl`](trades_audit.jsonl)

---

## 1. Executive Strategy Performance Audit

| Strategy | Trades | Win Rate | Volume (XYZ:SKHX) | Net Fees/Reb ($) | Net PnL ($) | Return (bps) | Profit Factor | Strategy Audit File |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Convexity_Cascade** | 30 | 53.3% | 264.9300 | -$15.04 | **+$107.62** | +4.3 bps | 2.33 | [`Convexity_Cascade.csv`](strategies/Convexity_Cascade.csv) |
| **Hedged_Convexity** | 2 | 50.0% | 18.0200 | -$1.02 | **+$0.03** | +0.0 bps | 1.01 | [`Hedged_Convexity.csv`](strategies/Hedged_Convexity.csv) |

---

## 2. Individual Trade Logs per Strategy

### Strategy: `Convexity_Cascade`

- **Total Executed Trades**: 30 | **Wins**: 16 | **Losses**: 14 | **Win Rate**: 53.3% | **Net PnL**: $+107.62
- **Audit CSV**: [`strategies/Convexity_Cascade.csv`](strategies/Convexity_Cascade.csv)

| # | Trade ID | Side | Size (XYZ:SKHX) | Entry Time | Entry Px | Exit Time | Exit Px | Hold (s) | Exit Reason | Fees ($) | Net PnL ($) | Return (bps) |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: | :---: | :---: |
| 1 | `CC-0001` | LONG | 9.0800 | 04:25:44 | $935.6 | 04:26:04 | $936.6 | 20.9s | `TRAILING_STOP` | -$0.51 | **+$7.76** | +9.1 bps |
| 2 | `CC-0002` | LONG | 8.9900 | 05:09:39 | $945.1 | 05:09:41 | $944.2 | 1.8s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$8.96** | -10.5 bps |
| 3 | `CC-0004` | LONG | 4.4900 | 11:49:37 | $946.3 | 11:50:22 | $946.9 | 45.3s | `TRAILING_STOP` | -$0.26 | **+$2.23** | +5.2 bps |
| 4 | `CC-0005` | SHORT | 9.1500 | 12:27:33 | $929.1 | 12:27:48 | $928.4 | 15.0s | `TRAILING_STOP` | -$0.51 | **+$6.06** | +7.1 bps |
| 5 | `CC-0006` | LONG | 9.2800 | 20:58:24 | $916.3 | 20:59:40 | $916.0 | 75.5s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$3.94** | -4.6 bps |
| 6 | `CC-0007` | SHORT | 9.2900 | 23:03:10 | $914.9 | 23:05:22 | $915.8 | 132.5s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$8.87** | -10.4 bps |
| 7 | `CC-0008` | SHORT | 9.0800 | 00:33:35 | $936.1 | 00:34:07 | $935.6 | 31.8s | `TRAILING_STOP` | -$0.51 | **+$3.90** | +4.6 bps |
| 8 | `CC-0009` | LONG | 9.0700 | 00:46:12 | $937.5 | 00:46:19 | $936.9 | 6.2s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$6.31** | -7.4 bps |
| 9 | `CC-0010` | SHORT | 9.2700 | 01:21:01 | $916.7 | 01:21:26 | $913.7 | 24.8s | `TAKE_PROFIT` | -$0.51 | **+$27.86** | +32.8 bps |
| 10 | `CC-0011` | LONG | 9.2700 | 01:28:22 | $916.4 | 01:29:15 | $919.2 | 53.0s | `TAKE_PROFIT` | -$0.51 | **+$25.82** | +30.4 bps |
| 11 | `CC-0012` | SHORT | 9.0200 | 02:11:25 | $942.0 | 02:12:04 | $939.5 | 39.4s | `TAKE_PROFIT` | -$0.51 | **+$21.95** | +25.8 bps |
| 12 | `CC-0013` | LONG | 9.0100 | 02:55:05 | $942.9 | 02:55:06 | $946.2 | 1.0s | `TAKE_PROFIT` | -$0.51 | **+$30.03** | +35.4 bps |
| 13 | `CC-0015` | SHORT | 9.0500 | 03:15:09 | $939.4 | 03:15:40 | $938.3 | 31.6s | `TRAILING_STOP` | -$0.51 | **+$9.31** | +11.0 bps |
| 14 | `CC-0016` | LONG | 9.0300 | 04:21:28 | $941.3 | 04:21:53 | $941.0 | 25.0s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$3.49** | -4.1 bps |
| 15 | `CC-0017` | LONG | 8.9300 | 06:02:48 | $951.6 | 06:02:49 | $950.9 | 1.6s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$7.30** | -8.6 bps |
| 16 | `CC-0018` | LONG | 8.8900 | 06:14:19 | $956.2 | 06:15:07 | $956.5 | 48.1s | `TRAILING_STOP` | -$0.51 | **+$2.74** | +3.2 bps |
| 17 | `CC-0019` | LONG | 8.8900 | 08:35:33 | $956.0 | 08:38:08 | $955.6 | 155.4s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$3.89** | -4.6 bps |
| 18 | `CC-0020` | SHORT | 9.0200 | 14:57:09 | $942.0 | 14:57:41 | $939.7 | 32.3s | `TAKE_PROFIT` | -$0.51 | **+$20.15** | +23.7 bps |
| 19 | `CC-0021` | LONG | 9.1100 | 16:29:03 | $932.8 | 16:29:24 | $932.4 | 20.8s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$4.06** | -4.8 bps |
| 20 | `CC-0022` | LONG | 8.9900 | 20:57:07 | $945.3 | 20:57:19 | $944.7 | 12.1s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$6.44** | -7.6 bps |
| 21 | `CC-0023` | LONG | 8.9800 | 00:26:28 | $946.0 | 00:27:17 | $946.8 | 49.6s | `TRAILING_STOP` | -$0.51 | **+$7.06** | +8.3 bps |
| 22 | `CC-0024` | LONG | 8.9700 | 01:59:25 | $947.1 | 02:00:28 | $948.1 | 62.4s | `TRAILING_STOP` | -$0.51 | **+$8.71** | +10.3 bps |
| 23 | `CC-0025` | SHORT | 8.9600 | 14:06:15 | $949.0 | 14:07:17 | $948.2 | 61.9s | `TRAILING_STOP` | -$0.51 | **+$7.00** | +8.2 bps |
| 24 | `CC-0026` | LONG | 8.8000 | 14:38:41 | $965.5 | 14:38:47 | $964.1 | 6.0s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$12.13** | -14.3 bps |
| 25 | `CC-0027` | SHORT | 8.7200 | 15:32:31 | $974.3 | 15:33:08 | $973.7 | 37.2s | `TRAILING_STOP` | -$0.51 | **+$4.87** | +5.7 bps |
| 26 | `CC-0028` | SHORT | 8.6900 | 15:52:15 | $978.4 | 15:53:18 | $978.8 | 62.3s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$4.16** | -4.9 bps |
| 27 | `CC-0029` | SHORT | 8.6900 | 16:08:03 | $977.7 | 16:08:23 | $978.4 | 20.3s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$6.85** | -8.1 bps |
| 28 | `CC-0030` | SHORT | 8.7300 | 16:26:37 | $973.5 | 16:27:18 | $973.5 | 41.2s | `PROFIT_DECAY_EXIT` | -$0.51 | **-$0.68** | -0.8 bps |
| 29 | `CC-0031` | SHORT | 8.8300 | 19:04:13 | $962.2 | 19:04:27 | $961.9 | 14.3s | `TRAILING_STOP` | -$0.51 | **+$2.89** | +3.4 bps |
| 30 | `CC-0032` | SHORT | 8.6500 | 21:37:52 | $982.6 | 21:39:19 | $983.0 | 86.4s | `PROFIT_DECAY_EXIT` | -$0.51 | **-$3.62** | -4.3 bps |

### Strategy: `Hedged_Convexity`

- **Total Executed Trades**: 2 | **Wins**: 1 | **Losses**: 1 | **Win Rate**: 50.0% | **Net PnL**: $+0.03
- **Audit CSV**: [`strategies/Hedged_Convexity.csv`](strategies/Hedged_Convexity.csv)

| # | Trade ID | Side | Size (XYZ:SKHX) | Entry Time | Entry Px | Exit Time | Exit Px | Hold (s) | Exit Reason | Fees ($) | Net PnL ($) | Return (bps) |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: | :---: | :---: |
| 1 | `HC-0003` | LONG | 8.9800 | 11:49:34 | $946.3 | 11:50:22 | $946.9 | 48.4s | `TRAILING_STOP` | -$0.51 | **+$4.88** | +5.7 bps |
| 2 | `HC-0014` | SHORT | 9.0400 | 03:11:10 | $940.5 | 03:11:24 | $941.0 | 13.9s | `DEFENSIVE_MAKER_HEDGE` | -$0.51 | **-$4.85** | -5.7 bps |

