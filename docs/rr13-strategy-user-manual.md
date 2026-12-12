# RR13 Expert Advisor: Strategy User Manual

This guide explains how the RR13 MetaTrader 5 Expert Advisor (EA) reads market data, evaluates its strategies, applies trade controls, and sends an order request. It describes the RR13 EA v3.30 source and its companion Python analysis tool.

> **Important:** Historical tests and model scores are not guarantees of future results. Start on a demo account, review every setting, and confirm broker-side fills in MT5.

## 1. What the system contains

RR13 has two separate programs:

- **The MT5 Expert Advisor** watches the chart symbol and can request buy, sell, or pending limit orders when an enabled strategy and its filters agree.
- **The Python tool** can study historical bars, train a model, and write an AI score file for MT5. Python does not place trades. The EA reads its score only when the AI gate is enabled.

The EA works on the symbol of the chart where it is attached. To monitor several symbols, attach a separate EA instance to each chart and check each instance's settings and risk. The EA identifies its positions using the chart symbol and MagicNumber.

## 2. Startup and default settings

The main signal timeframe is H1. The initial input defaults are:

| Setting | Default | What it controls |
| --- | ---: | --- |
| StartEnabled | false | Starts the EA in a stopped state on a first run |
| SMC | On | Smart Money Concepts break-of-structure and order-block retest |
| London Breakout | Off | Breakout from the Asian range |
| Trend Pullback | Off | EMA200 trend with an RSI pullback |
| EMA Cross | Off | Fast/slow EMA crossover |
| Scalper | Off | Separate M5 entry with an M15 trend check |
| AI gate | Off | Requires Python's live model score when enabled |
| Risk per main trade | 1% of balance | Main strategy volume sizing |
| RewardRatio | 3 | Take-profit distance relative to stop distance |
| Session filter | On | London and New York GMT windows |
| News filter | On | Live high-impact calendar filter |
| DailyLossPercent | 3% | Daily loss lock for this chart symbol and magic number |
| MaxTradesPerDay | 3 | Main-strategy entry limit for this chart symbol and magic number |
| MaxSpreadPoints | 30 | Maximum spread for main-strategy entries |
| OnePositionOnly | true | Limits main-strategy positions for this chart symbol and magic number |

The EA saves several toggles and values in MT5 terminal global variables. A saved setting can override the input default on a later attachment or restart. Check the EA panel and Inputs tab rather than assuming the initial defaults are still active.

## 3. How the main strategies work

All four main strategies use the selected TF (H1 by default). Their signals are checked once when a new bar begins and use closed-bar data.

### 3.1 SMC: break of structure and order-block retest

**Default state:** On. UseSMC enables it; UseSMCLimit defaults to off.

1. The EA scans up to SMCLookback bars (120 by default) and identifies swing highs and lows. A swing must have SMCSwingLen (3 by default) bars on each side.
2. A bullish setup begins when the last closed bar closes above a prior swing high, after the previous bar had not closed above it. A bearish setup is the mirror image below a swing low.
3. The EA marks an order block near the origin of that impulse and keeps the setup active for up to SMC_OBMaxAgeBars (30) bars.
4. In market-entry mode, a BUY requires a later candle to touch the block's upper edge, close above its lower edge, and close bullish. A SELL uses the mirrored bearish retest. A close through the far side invalidates the block.
5. The stop is beyond the far side of the block, with a buffer of SMC_SLBufferATR (0.2 ATR by default). The EA skips the setup if the stop would exceed SMC_MaxSLATR (3 ATR).
6. The default take profit is three times the stop distance.

With UseSMCLimit enabled, the EA attempts a pending limit order at the near edge of the block instead of waiting for a confirming retest candle. A BUY LIMIT is placed at the block's upper edge; a SELL LIMIT at its lower edge. The order expires after the configured block age. The EA cancels a pending SMC order if price closes through its stop level or if trading is stopped.

### 3.2 London Breakout

**Default state:** Off.

1. The EA builds the Asian range from M15 bars between 00:00 and 07:00 GMT by default.
2. It looks for a breakout during the configured London window, from 07:00 until 10:00 GMT by default. The breakout confirmation uses the main TF (H1 by default): the last closed bar must cross above the range high for a BUY or below the range low for a SELL.
3. It skips the setup if the range is wider than LB_MaxRangeATR (4 ATR by default).
4. The stop is at the Asian range midpoint; the default take profit is three times the stop distance.
5. The EA allows at most one breakout signal per GMT day.

**Interaction note:** The EA marks the day's breakout as used as soon as it detects the crossing. If a higher-priority strategy is also signaling or a later filter blocks the breakout, it may not retry the London Breakout that day.

### 3.3 Trend Pullback

**Default state:** Off.

- **BUY:** The last closed price is above the EMA200, and RSI(14) crosses upward through 40: the prior RSI reading was below 40 and the latest closed reading is at or above 40.
- **SELL:** The last closed price is below the EMA200, and RSI(14) crosses downward through 60: the prior reading was above 60 and the latest is at or below 60.

The stop distance is ATR(14) multiplied by ATRMultiplier (1.5 by default). The take profit uses the default 3:1 reward-to-risk setting.

### 3.4 EMA Cross

**Default state:** Off.

- **BUY:** The fast EMA crosses above the slow EMA between the previous and latest closed bars.
- **SELL:** The fast EMA crosses below the slow EMA.

The default periods are EMA20 and EMA50. The stop is 1.5 ATR by default, and the take profit is three times the stop distance.

### 3.5 Scalper

**Default state:** Off. The scalper has its own entry timeframe, limits, and risk setting.

1. It checks for a new ScalpTF bar (M5 by default).
2. Trend confirmation uses the previous closed ScalpTrendTF bar (M15 by default): for an uptrend, price is above the EMA50, the EMA is rising across the last three intervals, and EMA9 is above EMA21. A downtrend uses the inverse conditions.
3. For a BUY, one of the latest two closed M5 bars must pull back to EMA21, and the latest must close bullish above EMA9. A SELL uses the mirrored bearish conditions.
4. The stop distance is the larger of 1 ATR and the recent swing extreme plus the spread. The EA skips the entry if that stop is wider than ScalpMaxSLATR (3 ATR by default).
5. It sizes the trade with ScalpRiskPercent (0.5% by default) and sets take profit to ScalpRR (3R by default).

Scalper-specific controls include a maximum of two open scalps, 20 scalps per day, a two-bar cooldown, and a 20-point maximum spread. It pauses opening new scalps after its configured target (20% by default, measured over a monthly period by default). Session, news, daily-loss, and optional AI filters also apply.

## 4. How strategies interact

On each new main-timeframe bar, the EA evaluates all enabled main strategies in this fixed priority order:

1. SMC
2. London Breakout
3. Trend Pullback
4. EMA Cross

The **first nonzero signal wins**. If that signal is then blocked by a filter, the EA logs the reason and ends the main-strategy check for that bar; it does not fall through to the next strategy.

For example, if SMC and EMA Cross both signal on the same bar, SMC is selected. If SMC then fails the AI or spread filter, EMA Cross is not tried on that bar.

The scalper is evaluated separately on its own timeframe. It can open a scalp while a main-strategy position exists because the main one-position check excludes positions tagged as scalps. This means main and scalp risk can overlap on the same symbol. The daily loss guard still covers RR13 positions for the current symbol and magic number.

For a clean comparison, test one strategy at a time first. Then enable combinations and review the Experts log and signal CSV to see which strategy generated each signal and why it was accepted or skipped.

## 5. Shared entry filters

Before a main market order is requested, the EA checks:

1. **Trading state:** The EA must be started. On a fresh install, StartEnabled=false; a previously saved start state may override it.
2. **Daily loss lock:** If the configured threshold is reached, RR13 closes its open positions for the current chart symbol and magic number, cancels its pending orders, and stops new entries until the next broker-server day.
3. **Daily entry limit:** The default main-strategy limit is three entries per server day for this chart symbol and magic number. The scalper has its own separate count.
4. **Session:** With the session filter on, entries are allowed during London (07:00–16:00 GMT) or New York (12:00–21:00 GMT) by default, if the corresponding session toggle is enabled.
5. **News:** In live trading, the EA blocks entries from 30 minutes before until 30 minutes after a high-impact calendar event for either currency in the symbol.
6. **AI gate:** If enabled, the EA requires a readable, recent Python score and an approved probability for the requested direction.
7. **Position and spread:** The main strategy enforces OnePositionOnly and the 30-point spread ceiling. The scalper applies its separate open-count and 20-point spread limits.

The daily loss and trade-count controls are per chart symbol and magic number, not a whole-account portfolio limit. If the EA is attached to several charts, do not treat each instance's limit as a combined account-wide cap.

## 6. From signal to order request

For a normal market BUY, the EA:

1. Uses the current Ask as the requested entry price.
2. Places the stop below the entry using the strategy's stop distance, respecting the broker's minimum stop distance.
3. Sets take profit at RewardRatio times the stop distance (3R by default).
4. Calculates the lot size from account balance, RiskPercent, stop distance, and the symbol's tick size/value. It rounds volume down to the broker's volume step and skips if the result is below the minimum lot.
5. Sends trade.Buy(...) with the symbol, volume, entry, stop, take profit, and RR13 strategy comment. The EA sets its magic number and a 20-point deviation. A SELL uses the Bid and mirrored prices.

For an SMC limit setup, it sends BuyLimit or SellLimit at the order-block edge rather than a market request.

The EA then manages RR13 positions on subsequent ticks. Breakeven starts at 1R and locks 20 points by default. Trailing starts at 2R and follows at a 1R distance, with a 20-point minimum step.

**Execution status:** In the current source, a true return from CTrade::Buy or CTrade::Sell is treated as “filled.” MQL5 documents that this return only confirms basic request checks; the EA should also verify the trade-server return code and deal result. Always confirm the actual position in MT5's Trade/History tabs and check the Experts log. See the [MQL5 CTrade::Buy reference](https://www.mql5.com/en/docs/standardlibrary/tradeclasses/ctrade/ctradebuy).

## 7. Python historical analysis and AI gate

The Python program is separate from the order-entry logic:

- **Study mode** tests three simple signal patterns across requested timeframes and session windows. It reports R-based historical results; it is not a complete simulation of every EA order rule.
- **Train mode** aligns features from M1, M5, M15, M30, H1, H4, and D1 to the selected decision timeframe using closed bars. It builds long and short models and evaluates them with five walk-forward splits by default. Features include EMA distances and slopes, RSI, ATR-based volatility, recent range position, candle body, recent return, and time of day/week. The training labels use an ATR stop (1.5 ATR by default), a reward target (3R), and a horizon (48 bars by default); if stop and target are touched in the same bar, the label counts as a loss.
- A direction is approved only if it meets the default minimum of 150 trades, positive expectancy above 0.05R, positive results in both halves of the out-of-sample sample, and a t-statistic of at least 3. These are historical filters, not guarantees.
- **Live mode** scores selected symbols and writes a versioned file named RR13_SYMBOL_ai.csv (where SYMBOL is the broker's chart symbol) into the MT5 terminal's MQL5\Files folder. The row format is `RR13AI1,symbol,base_tf,generated_utc,bar_utc,p_long,p_short,thr_long,thr_short`. The EA checks the schema, symbol, timeframe, UTC timestamps, probability, and threshold. Missing, mismatched, stale, or zero-edge files block that direction when the AI gate is on. Update the Python scorer and EA together; the EA intentionally rejects the older five-column file.

MT5 supplies bar times in UTC. The default `--gmt-offset` is therefore zero. Set it only when your CSV source timestamps are in a different timezone; the value is subtracted from the source hour to get GMT. Keep the VPS clock accurate because score freshness is compared in UTC.

With MT5 open and logged into the intended account, the version 2 first-screen command is:

~~~powershell
py -3.12 rr13_learn.py train --all-pairs --base M15 --bars 30000 --max-pairs 20
~~~

The first screening run evaluates every available candidate because it needs historical results to rank them. It saves up to 20 qualifying symbols in rr13_pair_selection.json and the full score table in rr13_pair_rankings.csv. The rank score is the lower of the two half-sample mean-R results for a direction that passed the existing edge checks. Subsequent all-pairs training and live scoring use the saved selection. Use --refresh-pairs to screen all available pairs again. The pair ranking is a screening aid, not a promise of profitability; selecting the best of many historical results can overstate future performance due to selection bias ([research on the Deflated Sharpe Ratio](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551)).

To start the live score writer for the selected pairs:

~~~powershell
py -3.12 rr13_learn.py live --all-pairs --base M15 --every 30
~~~

Keep that process and MT5 running. Stop the live score writer with Ctrl+C. The AI gate is off by default. To use it, keep MT5 and Python live scoring connected to the same terminal, use the same --base and AIBaseTF, and enable UseAIGate only after confirming score files are being updated. The EA closes the gate if either the generation time or scored bar is older than AIMaxAgeBars (3 AI timeframe bars by default). Python's --spread defaults to zero, so supply realistic costs when training; otherwise historical labels omit spread costs.

## 8. Testing and known limits

Use MT5 Strategy Tester to simulate the EA's MQL5 rules on broker history. The Python study and train commands answer different questions and are not substitutes for a full EA test.

Two live filters are intentionally bypassed in this source when running in Strategy Tester:

- AIAllows returns true in the tester, so the model gate is not tested there.
- The news filter is live-only; the built-in MT5 economic calendar is unavailable to EAs in the standard tester unless historical calendar data is supplied separately.

Therefore, a standard tester run does not reproduce live AI gating or historical news pauses. MT5's own documentation describes tester-specific limitations and the use of historical price data in its [Strategy Tester reference](https://www.mql5.com/en/docs/runtime/testing).

## 9. Troubleshooting

| Symptom | Checks |
| --- | --- |
| No trades appear | Confirm the EA is started, Algo Trading is permitted, the intended strategy is enabled, and the chart has enough history. Then check session, spread, daily-loss, position, news, and AI filters. |
| AI blocks every signal | Confirm UseAIGate, AIBaseTF, the Python --base, the selected model, and the timestamp/content of the symbol's AI CSV file. |
| Signal appears but no position opens | Read the MT5 Experts log and broker retcode. Check market hours, volume minimum/step, stop distance, free margin, and trading permissions. |
| London breakout does not retry | The code marks a detected breakout as used for that GMT day, even if a later filter blocks it. |
| Settings revert or differ from Inputs | Review the terminal global variables saved by this EA instance; they can override input defaults after a previous run. |

## 10. Telegram and logs

Telegram controls can start/stop trading and change strategy or filter settings. The EA persists several Telegram changes across restarts. Stop stops new entries and cancels pending orders but leaves open positions with their existing SL/TP. Exit stops trading and requests closure of RR13 positions for the current symbol and magic number.

The EA appends taken and skipped signals to RR13_SYMBOL_signals.csv under the terminal's MQL5\Files directory; replace SYMBOL with the chart symbol. The file records time, strategy, direction, taken/skipped state, and a reason when available. Keep the Telegram bot token private and configure it only in the local EA inputs.

