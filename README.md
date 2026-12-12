# RR13 EA and historical learning tools

This project contains the RR13 MetaTrader 5 Expert Advisor and a Python tool for historical analysis, model training, and live AI scores.

See the [RR13 Strategy User Manual](docs/rr13-strategy-user-manual.md) for strategy rules, interactions, filters, risk controls, AI scoring, and testing limits.

## Requirements

- Windows with MetaTrader 5 installed and connected to a broker account
- Python 3.11 or newer
- Python packages in `requirements.txt`
- Historical OHLC bars available in MT5, or CSV files named `<SYMBOL>_<TF>.csv`

Install dependencies from PowerShell:

```powershell
py -3 -m pip install -r requirements.txt
```

## Train pair models

Run from this folder. The first all-pairs run evaluates the available MT5 Forex symbols using 30,000 bars per timeframe and features aligned from M1 through D1. It saves a selection of up to 20 pairs that pass the existing stable out-of-sample edge checks:

```powershell
py -3 rr13_learn.py train --all-pairs --base M15 --bars 30000 --max-pairs 20
```

Because the first run must measure every candidate to rank them, it does not reduce the initial screening time. It writes `rr13_pair_selection.json` and `rr13_pair_rankings.csv`; later all-pairs training and live scoring use only the selected symbols. Use `--refresh-pairs` to screen all available pairs again. Models are written as `rr13_model_<SYMBOL>.joblib`. Runtime models and selection files are local artifacts and are excluded from Git.

For CSV data, pass `--source csv --csv-dir <folder>`. Pair discovery uses files named `<SYMBOL>_M1.csv`; training expects data for each timeframe from M1 to D1.

## Run live scoring

Keep MT5 open and run:

```powershell
py -3 rr13_learn.py live --all-pairs --base M15 --every 30
```

The scorer writes `RR13_<SYMBOL>_ai.csv` files into MT5's `MQL5\Files` directory. The EA reads the score file for the chart symbol. Set `UseAIGate` to `true` and `AIBaseTF` to `PERIOD_M15` in the EA inputs.

The training gate stays closed for a direction when walk-forward analysis does not meet its edge criteria.

## Install the EA

Open `RR13_EA.mq5` in MetaEditor, compile it, then attach the resulting Expert Advisor to the desired MT5 chart. Keep automated trading off until you have reviewed the strategy settings and tested the EA on a demo account.

## Data and security

The repository intentionally excludes broker history, generated models, compiled `.ex5` files, logs, and `.env` credentials. The Telegram bot token input defaults to blank; enter any private token only in your local MT5 EA settings.

