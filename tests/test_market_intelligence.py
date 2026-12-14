import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from rr13_db import connect, ensure_schema
from rr13_instruments import canonical_for_broker_symbol, resolve_broker_symbol
from rr13_data_reconcile import reconcile_pair
from rr13_smc_backtest import load_external_bars, persist_structure_events, save_result, simulate
from rr13_mt5_bridge import rr13_magic_numbers, strategy_from_comment, timeframe_from_comment
from rr13_dukascopy_import import api_root_from_feed_url
import rr13_feed_server as feed
from rr13_market_intelligence import (
    TIMEFRAME_MINUTES,
    adaptive_a_plus_threshold,
    aggregate_observed_bars,
    analyze_smc,
    classify_market_regime,
    validate_bars,
    StructureEvent,
)
from rr13_dual_strategy import analyze_dual_strategy, classify_agreement
import rr13_chart_worker as chart_worker
import rr13_site_server as site_server


class MarketIntelligenceTests(unittest.TestCase):
    def test_mt5_timeframe_universe_has_21_frames(self):
        self.assertEqual(len(TIMEFRAME_MINUTES), 21)
        self.assertIn("MN1", TIMEFRAME_MINUTES)
        self.assertIn("M2", TIMEFRAME_MINUTES)

    def test_trade_bridge_recovers_smc_timeframe_and_chart_magic(self):
        self.assertEqual(strategy_from_comment("RR13 smc M15"), "SMC")
        self.assertEqual(timeframe_from_comment("RR13 smc M15"), "M15")
        ids = rr13_magic_numbers(130013)
        self.assertIn(130013, ids)  # Legacy base ID remains readable.
        self.assertIn(130013 + 15, ids)

    def test_external_data_import_uses_the_same_feed_host_root(self):
        self.assertEqual(api_root_from_feed_url("https://host.example/api/bars"), "https://host.example")
        self.assertEqual(api_root_from_feed_url("https://host.example"), "https://host.example")

    def test_external_backtest_joins_bid_ask_and_stays_out_of_live_score_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "market.db"
            with connect(db_path) as db:
                ensure_schema(db)
                rows = [
                    ("dukascopy", "btcusd", "BTCUSD", "M15", "bid", 100, 10, 12, 9, 11,
                     None, "{}", "v1", 1.0),
                    ("dukascopy", "btcusd", "BTCUSD", "M15", "ask", 100, 10.1, 12.1, 9.1, 11.2,
                     None, "{}", "v1", 1.0),
                ]
                db.executemany(
                    "INSERT INTO rr13_external_bars(provider,instrument,mapped_symbol,timeframe,price_side,time,open,high,low,close,volume,source_metadata,data_version,quality_score) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows,
                )
            bars, instrument, version = load_external_bars(str(db_path), "dukascopy", "BTCUSD", "M15")
            self.assertEqual(instrument, "btcusd")
            self.assertEqual(version, "v1")
            self.assertAlmostEqual(float(bars.iloc[0].spread), 0.2)
            save_result(str(db_path), "BTCUSD", "M15",
                        {"config": {}, "ready": True, "latest_bar": 100}, "v1",
                        dataset_source="dukascopy_reference")
            with connect(db_path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM rr13_smc_results_v2").fetchone()[0], 0)
                source = db.execute("SELECT dataset_source FROM rr13_backtest_runs").fetchone()[0]
            self.assertEqual(source, "dukascopy_reference")

    def test_resampler_does_not_create_empty_candles(self):
        source = pd.DataFrame({
            "time": pd.to_datetime(["2026-01-01T00:00:00Z", "2026-01-01T00:01:00Z",
                                    "2026-01-01T00:04:00Z", "2026-01-01T00:10:00Z"], utc=True),
            "open": [1, 2, 4, 10], "high": [2, 3, 5, 11],
            "low": [0.5, 1.5, 3.5, 9.5], "close": [1.5, 2.5, 4.5, 10.5],
        })
        result = aggregate_observed_bars(source, "M1", "M5")
        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[0].source_count, 3)
        self.assertEqual(result.iloc[1].source_count, 1)
        self.assertEqual(result.iloc[0].open, 1)
        self.assertEqual(result.iloc[0].close, 4.5)

    def test_quality_reports_duplicates_and_gaps_without_repairing(self):
        source = pd.DataFrame({
            "time": pd.to_datetime(["2026-01-01T00:00Z", "2026-01-01T00:01Z",
                                    "2026-01-01T00:01Z", "2026-01-01T00:10Z"], utc=True),
            "open": [1, 1, 1, 1], "high": [2, 2, 2, 2],
            "low": [0, 0, 0, 0], "close": [1, 1, 1, 1],
        })
        report = validate_bars(source, "M1")
        self.assertEqual(report["duplicates"], 1)
        self.assertGreaterEqual(report["observed_gaps"], 1)
        self.assertEqual(len(source), 4)

    def test_smc_pivot_is_emitted_only_after_confirmation(self):
        values = [1, 2, 3, 5, 3, 2, 1, 2, 3, 4, 3, 2, 1, 2, 4, 3, 2, 1, 2, 3, 4, 2, 1, 2, 3]
        frame = pd.DataFrame({"time": pd.date_range("2026-01-01", periods=len(values), freq="15min", tz="UTC"),
                              "open": values, "high": np.array(values)+0.5,
                              "low": np.array(values)-0.5, "close": values})
        events = analyze_smc(frame, swing_left=2, swing_right=2)
        pivots = [event for event in events if event.kind == "swing_high"]
        self.assertTrue(pivots)
        for event in pivots:
            self.assertGreaterEqual(event.timestamp, frame.time.iloc[event.details["pivot_index"]+2])
        self.assertTrue({"higher_high", "lower_high", "higher_low", "lower_low"}
                        & {event.kind for event in events})

    def test_smc_reports_confirmed_trendline_liquidity_sweep(self):
        times = pd.date_range("2026-01-01", periods=24, freq="15min", tz="UTC")
        highs = np.full(24, 106.0)
        highs[3], highs[6], highs[7] = 110.0, 108.0, 109.0
        frame = pd.DataFrame({"time": times, "open": np.full(24, 105.0), "high": highs,
                              "low": np.full(24, 104.0), "close": np.full(24, 105.0)})
        def forced_pivots(values, left, right, high):
            return [(2, 110.0, 3), (5, 108.0, 6)] if high else []
        with patch("rr13_market_intelligence._confirmed_pivots", side_effect=forced_pivots):
            events = analyze_smc(frame, swing_left=1, swing_right=1)
        line_sweeps = [event for event in events if event.kind == "trendline_liquidity"]
        self.assertTrue(line_sweeps)
        self.assertEqual(line_sweeps[0].direction, -1)

    def test_adaptive_threshold_never_lowers_base_or_updates_thin_samples(self):
        thin = pd.DataFrame({"score": [9, 10], "r_multiple": [1, -1]})
        self.assertEqual(adaptive_a_plus_threshold(thin, 7, 30)["threshold"], 7)
        sample = pd.DataFrame({"score": [5] * 30, "r_multiple": [1] * 30})
        report = adaptive_a_plus_threshold(sample, 7, 30)
        self.assertEqual(report["threshold"], 7)
        self.assertFalse(report["updated"])

    def test_regime_detector_reports_thin_history_unstable(self):
        bars = pd.DataFrame({"time": pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC"),
                             "open": range(10), "high": np.arange(10)+1,
                             "low": np.arange(10)-1, "close": range(10)})
        self.assertEqual(classify_market_regime(bars)["regime"], "unstable")

    def test_instrument_resolution_does_not_choose_between_suffixes(self):
        self.assertEqual(resolve_broker_symbol("EURUSD", ["EURUSDm"]), "EURUSDm")
        with self.assertRaises(ValueError):
            resolve_broker_symbol("EURUSD", ["EURUSDm", "EURUSD.pro"])
        self.assertEqual(canonical_for_broker_symbol("BTCUSDm"), "BTCUSD")

    def test_backtest_records_expired_invalidated_and_end_of_window_limit_setups(self):
        times = pd.date_range("2026-01-01", periods=6, freq="15min", tz="UTC")
        base = pd.DataFrame({"time": times, "open": [10.5] * 6, "high": [11.0] * 6,
                             "low": [10.5] * 6, "close": [10.7] * 6, "spread": [0.0] * 6})
        params = {"age": 1, "buffer": 0.2, "max_sl": 3.0}
        expired = simulate(base, np.ones(6), {1: (1, 10.0, 8.0, 1.0)}, params, 1, 5, 3.0,
                           record_trades=True)["trade_log"]
        self.assertEqual(expired[0]["status"], "expired")
        self.assertIsNone(expired[0]["opened_at"])

        invalid = base.copy()
        invalid.loc[2, "close"] = 7.0
        invalidated = simulate(invalid, np.ones(6), {1: (1, 10.0, 8.0, 1.0)}, params, 1, 5, 3.0,
                               record_trades=True)["trade_log"]
        self.assertEqual(invalidated[0]["status"], "invalidated")

        pending = simulate(base, np.ones(6), {1: (1, 10.0, 8.0, 1.0)},
                           {"age": 20, "buffer": 0.2, "max_sl": 3.0}, 1, 3, 3.0,
                           record_trades=True)["trade_log"]
        self.assertEqual(pending[0]["status"], "unfilled_at_end")

    def test_backtest_records_replaced_and_completed_limit_setups(self):
        times = pd.date_range("2026-01-01", periods=6, freq="15min", tz="UTC")
        frame = pd.DataFrame({"time": times, "open": [10.5] * 6, "high": [11.0] * 6,
                              "low": [10.5, 10.5, 10.5, 10.5, 0.0, 10.5],
                              "close": [10.7] * 6, "spread": [0.0] * 6})
        result = simulate(frame, np.ones(6), {1: (1, 10.0, 8.0, 1.0),
                                              2: (-1, 12.0, 10.0, 1.0)},
                          {"age": 20, "buffer": 0.2, "max_sl": 3.0}, 1, 5, 3.0,
                          record_trades=True)
        statuses = [setup["status"] for setup in result["trade_log"]]
        self.assertIn("cancelled", statuses)
        self.assertIn("win", statuses)

    def test_database_schema_supports_postgres_ready_tables_on_sqlite(self):
        with tempfile.TemporaryDirectory() as temporary:
            with connect(Path(temporary) / "market.db") as db:
                ensure_schema(db)
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertTrue({"bars", "rr13_external_bars", "rr13_data_discrepancies",
                             "rr13_external_ticks", "rr13_instrument_specs", "rr13_execution_records",
                             "rr13_broker_bar_versions", "rr13_dual_strategy_snapshots",
                             "rr13_strategy_validation_runs"}.issubset(tables))

    def test_a_plus_grades_distinct_confirmation_components_and_tracks_timeframes(self):
        from rr13_dual_strategy import analyze_dual_strategy
        timestamp = pd.Timestamp("2026-12-01T12:00:00Z")
        events = [
            StructureEvent(timestamp, "liquidity_sweep", 1, 100.0, {}),
            StructureEvent(timestamp, "choch", 1, 100.0, {}),
            StructureEvent(timestamp, "fvg", 1, 100.0, {}),
            StructureEvent(timestamp, "bos", 1, 100.0, {}),
            # Repeated same-type events must not turn 4/4 into a higher score.
            StructureEvent(timestamp, "bos", 1, 100.0, {}),
        ]
        frame = pd.DataFrame({"time": pd.date_range(end=timestamp, periods=50, freq="15min"),
                              "open": np.arange(50) + 100.0, "high": np.arange(50) + 102.0,
                              "low": np.arange(50) + 99.0, "close": np.arange(50) + 101.0})
        with patch("rr13_dual_strategy.analyze_smc", return_value=events):
            result = analyze_dual_strategy("EURUSDm", {"M15": frame, "M30": frame}, minimum_grade=3)
        a_plus = result["timeframes"]["M15"]["a_plus"]
        self.assertEqual(a_plus["current_grade"], "A+[4/4]")
        self.assertTrue(a_plus["opportunities"][0]["qualified"])
        self.assertEqual(len(a_plus["opportunities"][0]["confirmations"]), 4)
        self.assertEqual({x["timeframe"] for x in a_plus["opportunities"][0]["confirmations"]}, {"M15"})
        self.assertGreater(result["cross_timeframe_duplicate_events"], 0)
        same_event = [x for x in result["unique_opportunities"]
                      if x["strategy"] == "A+" and x["direction"] == "bullish"]
        self.assertEqual(len(same_event), 1)
        self.assertEqual(set(same_event[0]["observed_timeframes"]), {"M15", "M30"})

    def test_agreement_is_classified_but_unvalidated_uplift_stays_off(self):
        a_plus = {"active": True, "bias": "bullish"}
        smc = {"active": True, "bias": "bullish"}
        result = classify_agreement(a_plus, smc)
        self.assertEqual(result["classification"], "bullish_agreement")
        self.assertFalse(result["quality_uplift_supported"])
        self.assertEqual(result["direction"], "bullish")

    def test_agreement_uplift_requires_frozen_positive_oos_evidence(self):
        a_plus = {"active": True, "bias": "bearish"}
        smc = {"active": True, "bias": "bearish"}
        validation = {"frozen_oos": True, "oos_samples": 150,
                      "combined_minus_best_individual_expectancy_r": 0.12,
                      "expectancy_delta_lower_95ci_r": 0.02}
        self.assertTrue(classify_agreement(a_plus, smc, validation)["quality_uplift_supported"])
        validation["expectancy_delta_lower_95ci_r"] = -0.01
        self.assertFalse(classify_agreement(a_plus, smc, validation)["quality_uplift_supported"])

    def test_chart_worker_persists_an_immutable_multitimeframe_snapshot_once_per_bar_set(self):
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "dual.db"
            with connect(db_path) as db:
                ensure_schema(db)
                times = pd.date_range("2026-10-01", periods=80, freq="15min", tz="UTC")
                close = 100 + np.sin(np.arange(80) / 3) * 2 + np.arange(80) * 0.02
                db.executemany(
                    "INSERT INTO bars(symbol,timeframe,time,open,high,low,close,spread,volume) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    [("EURUSDm", "M15", int(t.timestamp()), float(c), float(c + 0.5),
                      float(c - 0.5), float(c), 0.0001, 1.0) for t, c in zip(times, close)],
                )
            with patch.object(chart_worker, "DB", str(db_path)):
                self.assertTrue(chart_worker.refresh_dual_snapshot("EURUSDm"))
                self.assertFalse(chart_worker.refresh_dual_snapshot("EURUSDm"))
            with connect(db_path) as db:
                row = db.execute("SELECT payload,data_versions FROM rr13_dual_strategy_snapshots").fetchone()
                self.assertEqual(db.execute("SELECT COUNT(*) FROM rr13_dual_strategy_snapshots").fetchone()[0], 1)
            payload = __import__("json").loads(row["payload"])
            self.assertIn("M15", payload["timeframes"])
            self.assertFalse(payload["execution_enabled"])

    def test_dual_strategy_api_requires_private_session_and_returns_snapshots(self):
        import hashlib
        import hmac
        import json
        import time

        class FakeRequest:
            def __init__(self, cookies=None, params=None):
                self.cookies = cookies or {}
                self.query_params = params or {}

        with tempfile.TemporaryDirectory() as temporary, patch.object(site_server, "DB_PATH", Path(temporary) / "site.db"), \
                patch.dict("os.environ", {"SESSION_SECRET": "unit-test-session-secret"}):
            with connect(site_server.DB_PATH) as db:
                ensure_schema(db)
                db.execute("INSERT INTO rr13_dual_strategy_snapshots VALUES(?,?,?,?,?,?)",
                           ("snap-1", "EURUSDm", 1790000000, "test-v1", "{}", json.dumps({"symbol": "EURUSDm", "timeframes": {"M15": {}}})))
            with self.assertRaises(Exception) as raised:
                site_server.dual_strategy(FakeRequest())
            self.assertEqual(getattr(raised.exception, "status_code", None), 401)
            expiry = int(time.time()) + 600
            body = f"rr13-session-v1:{expiry}".encode()
            signature = hmac.new(b"unit-test-session-secret", body, hashlib.sha256).hexdigest()
            response = site_server.dual_strategy(FakeRequest({"rr13_session": f"{expiry}.{signature}"}))
            self.assertEqual(response["total"], 1)
            self.assertEqual(response["snapshots"][0]["symbol"], "EURUSDm")
            filtered = site_server.dual_strategy(
                FakeRequest({"rr13_session": f"{expiry}.{signature}"}, {"timeframe": "M15"}))
            self.assertEqual(filtered["total"], 1)
            absent = site_server.dual_strategy(
                FakeRequest({"rr13_session": f"{expiry}.{signature}"}, {"timeframe": "H1"}))
            self.assertEqual(absent["total"], 0)

    def test_reconciliation_quarantines_differences_and_missing_bars(self):
        broker = [(100, 1, 2, 0.5, 1.5), (150, 1.5, 2, 1, 1.7)]
        external = [(100, 1, 2.1, 0.5, 1.5), (130, 1.5, 1.8, 1.2, 1.6),
                    (160, 1.5, 2, 1, 1.7)]
        rows = reconcile_pair(broker, external, symbol="EURUSD", timeframe="M1", tolerance=0.0001)
        self.assertEqual({row["field"] for row in rows},
                         {"bid_high", "bid_missing_external_candle", "bid_missing_broker_candle"})
        self.assertTrue(all(row["status"] == "quarantined" for row in rows))

    def test_smc_structure_events_are_persisted_with_source_and_regime(self):
        values = [1, 2, 3, 5, 3, 2, 1, 2, 3, 4, 3, 2, 1, 2, 4, 3, 2, 1,
                  2, 3, 4, 2, 1, 2, 3, 4, 2, 1, 3, 5, 2, 1, 2, 4, 3]
        frame = pd.DataFrame({"time": pd.date_range("2026-01-01", periods=len(values), freq="15min", tz="UTC"),
                              "open": values, "high": np.array(values)+0.5,
                              "low": np.array(values)-0.5, "close": values})
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "events.db"
            report = persist_structure_events(str(db_path), "EURUSDm", "M15", frame)
            with connect(db_path) as db:
                count = db.execute("SELECT COUNT(*) FROM rr13_smc_event_records WHERE source='exness_mt5'").fetchone()[0]
            self.assertEqual(count, report["event_count"])
            self.assertIn("regime", report)

    def test_broker_bar_revisions_are_versioned_without_losing_current_value(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_db = feed.DB_PATH
            feed.DB_PATH = Path(temporary) / "feed.db"
            try:
                with patch.dict("os.environ", {"RR13_FEED_TOKEN": "test-token"}):
                    first = feed.BarBatch(symbol="EURUSDm", timeframe="M1", bars=[
                        feed.Bar(time=100, open=1.0, high=1.1, low=0.9, close=1.0,
                                 volume=42, volume_basis="tick_volume")])
                    second = feed.BarBatch(symbol="EURUSDm", timeframe="M1", bars=[
                        feed.Bar(time=100, open=1.0, high=1.2, low=0.9, close=1.05,
                                 volume=44, volume_basis="real_volume")])
                    feed.ingest_bars(first, "Bearer test-token")
                    feed.ingest_bars(second, "Bearer test-token")
                with connect(feed.DB_PATH) as db:
                    versions = db.execute("SELECT COUNT(*) FROM rr13_broker_bar_versions").fetchone()[0]
                    latest = db.execute("SELECT high,close,volume FROM bars WHERE symbol='EURUSDm' AND timeframe='M1' AND time=100").fetchone()
                self.assertEqual(versions, 2)
                self.assertEqual(tuple(latest), (1.2, 1.05, 44.0))
            finally:
                feed.DB_PATH = original_db

    def test_external_tick_ingest_persists_bid_ask_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            original_db = feed.DB_PATH
            feed.DB_PATH = Path(temporary) / "ticks.db"
            try:
                tick = feed.ExternalTick(time_ms=1700000000123, bid_price=1.1,
                                         ask_price=1.2, bid_volume=3.0, ask_volume=4.0)
                batch = feed.ExternalTickBatch(provider="dukascopy", instrument="eurusd",
                    mapped_symbol="EURUSD", data_version="test-v1", ticks=[tick, tick])
                with patch.dict("os.environ", {"RR13_FEED_TOKEN": "test-token"}):
                    feed.ingest_external_ticks(batch, "Bearer test-token")
                with connect(feed.DB_PATH) as db:
                    count = db.execute("SELECT COUNT(*) FROM rr13_external_ticks").fetchone()[0]
                    row = db.execute("SELECT bid_price,ask_price,bid_volume,ask_volume,time_ms FROM rr13_external_ticks").fetchone()
                self.assertEqual(count, 1)
                self.assertEqual(tuple(row), (1.1, 1.2, 3.0, 4.0, 1700000000123))
            finally:
                feed.DB_PATH = original_db


if __name__ == "__main__":
    unittest.main()
