# RR13 user manual: fixed-M15 SMC mode

RR13 is a two-VPS system. The Windows VPS runs MetaTrader 5 (MT5), the Expert Advisor (EA), and a Python bridge. The Ubuntu VPS stores candle history, performs the historical SMC backtest, serves the website, and returns approved settings. **The EA is the only part that places or manages broker orders.**

This deployment is fixed to **M15** and the **Smart Money Concepts (SMC) break-of-structure plus order-block retest strategy**, using limit orders. It learns only symbols with the RR13 EA attached to their MT5 chart. It does not scan every broker pair.

## How one setup becomes an order

1. **Chart registration:** When the EA loads on a symbol, it registers that symbol with Ubuntu and refreshes the registration periodically. Detaching the EA marks it inactive.
2. **History sync:** The Windows bridge polls Ubuntu for active symbols. By default it requests up to five years of M15 candles, then sends new bars. Set `--history-years` to change the request. MT5 and the broker determine how many bars are available; Ubuntu stores received bars in `/opt/rr13/data/rr13_market.db`.
3. **Historical SMC analysis:** After at least 1,000 M15 bars are available, Ubuntu finds confirmed swing highs/lows and break-of-structure events across the available history. For each event it identifies a nearby opposing candle as the order block.
4. **Parameter selection:** Ubuntu compares a bounded set of SMC parameters using chronological training folds. It chooses one configuration based only on the training portion, then evaluates it on a later holdout segment.
5. **Readiness gate:** A training configuration must have enough trades across three chronological folds and positive mean R in each fold. A direction is approved only when the later holdout has at least 30 trades for that direction, win rate strictly greater than 60%, and positive mean R. If there is no qualifying training configuration, the default setup’s holdout is reported descriptively and both directions stay blocked. These thresholds are validation rules, not promises of future returns.
6. **Live setup:** On each new M15 bar, the EA waits for a valid structure break. It stages a buy-limit or sell-limit order at the order-block edge. A newer valid setup may replace an older pending setup. The order expires after the configured number of M15 bars or is cancelled if price closes through the stop level.
7. **Risk and exit:** The stop sits beyond the order block by the configured ATR buffer. Setups whose stop is too wide are skipped. The take-profit uses the configured reward multiple (default 3R). The EA applies its account risk, daily-loss, spread, session, and position controls before sending an order.

“R” is the initial amount at risk on a trade. For example, a 3R take-profit aims at three times the entry-to-stop distance before costs. A limit order may never fill; this is expected and is not counted as a trade in the backtest.

## Historical test and limitations

The backtest uses all available M15 OHLC candles and the recorded spread where available; it does not require a fixed number of years. If a bar reaches both stop and target, the simulation counts the stop first. A pending order that fills and touches an exit within the same bar is treated conservatively. It divides available history chronologically: early folds select parameters and the later portion evaluates the selected configuration.

If no configuration qualifies in the training folds, the report still shows a descriptive holdout for the default SMC settings. That fallback is not selected or approved for trading; the live gate stays closed. The model cannot guarantee a 60% live win rate. Broker history, commission, slippage, execution, gaps, and available spread data can differ from the simulation. Repeated retraining also means a holdout is not permanently untouched. Review the trade count, expectancy, spread assumptions, and demo results before enabling live trading. Never raise risk to compensate for a failed validation gate.

## Install and connect the Windows side

1. Keep MT5 logged in to the intended broker account. In **Tools → Options → Charts**, set **Max bars in chart** as high as the history you want MT5 to expose (200,000 supports roughly five years of M15), restart MT5, and wait for the broker to load history. The learner uses available data after its 1,000-bar warm-up.
2. Copy the updated `RR13_EA.mq5` into the terminal's `MQL5\Experts` folder and compile it in MetaEditor. The EA should use `TF=PERIOD_M15` and `AIBaseTF=PERIOD_M15`. Keep `StartEnabled=false` until the connection and demo behavior are checked.
3. In MT5, open **Tools → Options → Expert Advisors** and allow WebRequest for `https://169-58-149-237.sslip.io`.
4. Set the EA inputs `ChartAPIUrl`, `ChartAPIToken`, `ScoreAPIUrl`, and `ScoreAPIToken`. Ubuntu token names are `RR13_CHART_TOKEN` and `RR13_SCORE_TOKEN` in `/etc/rr13/rr13.env`. Do not paste token values into chat or source control.
5. Attach the EA to each M15 chart symbol you want analyzed. An attached EA chart is the symbol selection mechanism; no other pair is included.
6. From Windows PowerShell in the folder containing `rr13_mt5_bridge.py`, set the Ubuntu feed URL and feed token, then start:

```powershell
$env:RR13_FEED_URL = 'https://169-58-149-237.sslip.io/api/bars'
$env:RR13_FEED_TOKEN = '<RR13_FEED_TOKEN from Ubuntu>'
$env:RR13_TRADES_URL = 'https://169-58-149-237.sslip.io/api/trades'
$env:RR13_TRADE_TOKEN = '<RR13_TRADE_TOKEN from Ubuntu>'
py -3.12 .\rr13_mt5_bridge.py --follow-charts
```

Keep the terminal and bridge running. The bridge needs the same logged-in MT5 terminal as the EA. For live trade logging, keep the trade URL and token set too.

## Ubuntu status and website

- RR13 website: [https://169-58-149-237.sslip.io](https://169-58-149-237.sslip.io)
- Performance page: [https://169-58-149-237.sslip.io/performance.html](https://169-58-149-237.sslip.io/performance.html)
- Manual: [https://169-58-149-237.sslip.io/manual.html](https://169-58-149-237.sslip.io/manual.html)
- Worker state: `systemctl status rr13-chart-worker --no-pager`
- Worker progress: `journalctl -u rr13-chart-worker -f`
- Feed and website health: `systemctl status rr13-feed rr13-site --no-pager`
- Feed status endpoint: `https://169-58-149-237.sslip.io/api/status` (requires the feed bearer token)

Market bars, SMC results, score settings, and trade snapshots live in `/opt/rr13/data/rr13_market.db` on Ubuntu. Ubuntu secrets live in `/etc/rr13/rr13.env`, which should stay owner/root-readable. Back up the database and environment file securely.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `MT5 initialize failed` | Run the bridge on the Windows VPS where the logged-in MT5 terminal is running. The Ubuntu VPS cannot attach to the Windows terminal API. |
| Chart does not appear on Ubuntu | Confirm the EA compiled and loaded, WebRequest domain is allowlisted, `ChartAPIToken` is correct, and the Experts tab has no HTTP error. |
| Bridge reports no active charts | Keep the EA attached and ensure `RR13_FEED_TOKEN` is set; the bridge uses the feed token for `/api/selection`. |
| Ubuntu says history is short | Raise MT5 **Max bars in chart**, restart MT5, allow history to download, and keep the bridge running. Check broker history availability. |
| No setup becomes ready | Review worker logs and coverage first. A short sample may be analyzed but still fail the minimum out-of-sample trade-count, >60% win-rate, or positive-expectancy checks; the gate then stays closed. |
| EA will not send an order | Check Algo Trading, `StartEnabled`, the M15 timeframe, spread/session/daily limits, the readiness score, order size rules, and broker minimum stop distance. |
| Dashboard has no trades | Keep the bridge running with `RR13_TRADES_URL` and `RR13_TRADE_TOKEN`; the EA must use the configured magic number. |

The MT5 Strategy Tester bypasses the remote Ubuntu approval gate; tester trades are not proof that the live readiness gate passed. Use a demo account to confirm the complete flow before enabling live orders. The EA, bridge, Ubuntu services, broker, and site can fail independently; the approval gate is designed to block a new SMC setup when its score is absent or stale.
