# RR13 EA and historical learning tools

This project contains the RR13 MetaTrader 5 Expert Advisor and a Python tool for historical analysis, model training, and live AI scores.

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

Run from this folder. This trains separate models for MT5 Forex-group symbols using 30,000 bars per timeframe and features aligned from M1 through D1:

```powershell
py -3 rr13_learn.py train --all-pairs --base M15 --bars 30000
```

Models are written as `rr13_model_<SYMBOL>.joblib`. They are local runtime artifacts and are excluded from Git.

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

