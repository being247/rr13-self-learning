#!/usr/bin/env bash
set -euo pipefail

cd /opt/rr13
export RR13_MARKET_DB=/opt/rr13/data/rr13_market.db
export RR13_SCORE_API_URL="${RR13_SCORE_API_URL:?Set RR13_SCORE_API_URL in the service environment}"
export RR13_SCORE_TOKEN="${RR13_SCORE_TOKEN:?Set RR13_SCORE_TOKEN in the service environment}"

python3 rr13_learn.py train --all-pairs --source sqlite --db-path "$RR13_MARKET_DB" \
  --base M15 --bars 30000 --max-pairs 20
exec python3 rr13_learn.py live --all-pairs --source sqlite --db-path "$RR13_MARKET_DB" \
  --base M15 --every 30

