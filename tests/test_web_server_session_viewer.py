"""Unit tests for Previous Session Viewer API endpoints and static dashboard integration."""

import asyncio
import csv
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock

from fastapi import HTTPException

from ui.web_server import (
    TelemetryBroadcaster,
    build_viewer_parser,
    create_viewer_app,
    create_web_app,
)


def _write_csv(path: str, fieldnames: list, rows: list) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


TRADE_FIELDS = [
    "trade_id", "session_id", "strategy_name", "coin", "network", "is_live",
    "side", "execution_type", "entry_time", "entry_price", "size_btc",
    "notional_usd", "entry_signal", "exit_time", "exit_price", "exit_signal",
    "holding_secs", "gross_pnl_usd", "entry_fee_usd", "exit_fee_usd",
    "total_fees_usd", "net_pnl_usd", "return_bps", "exit_reason",
    "peak_mfe_bps", "trough_mae_bps", "strategy_equity_after", "order_id", "notes",
]

LIVE_ORDER_FIELDS = [
    "event_id", "session_id", "timestamp", "strategy_name", "coin", "network",
    "event_type", "side", "size_btc", "price", "notional_usd", "tif",
    "order_id", "status", "fill_price", "fill_size", "error", "signal_score",
]


class TestWebServerSessionViewer(unittest.TestCase):
    """Tests /api/sessions endpoints against isolated temporary audit directories."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_session_viewer_")

        # 1. Closed HYPE session with same-second multi-strategy trade closes
        self.hype_sid = "session_20261117_141116_786_0c99"
        hype_dir = os.path.join(self.temp_dir, self.hype_sid)
        os.makedirs(hype_dir, exist_ok=True)
        with open(os.path.join(hype_dir, "session_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({
                "session_id": self.hype_sid,
                "status": "CLOSED",
                "start_time_iso": "2026-11-17T14:11:16",
                "end_time_iso": "2026-11-18T14:11:16",
                "duration_secs": 86400.0,
                "coin": "HYPE",
                "network": "Mainnet",
                "is_live_mode": False,
                "enabled_strategies": ["Hedged_Convexity", "Convexity_Cascade"],
                "session_summary": {
                    "total_trades": 3,
                    "winning_trades": 2,
                    "losing_trades": 1,
                    "win_rate_pct": 66.7,
                    "gross_pnl_usd": 35.0,
                    "total_fees_usd": 6.0,
                    "net_pnl_usd": 29.0,
                    "profit_factor": 3.9,
                    "total_volume_btc": 300.0,
                },
                "strategies": {
                    "Hedged_Convexity": {"trades": 2, "net_pnl_usd": 19.0},
                    "Convexity_Cascade": {"trades": 1, "net_pnl_usd": 10.0},
                },
            }, f, indent=2)

        _write_csv(os.path.join(hype_dir, "all_trades.csv"), TRADE_FIELDS, [
            {
                "trade_id": "HC-0001", "session_id": self.hype_sid, "strategy_name": "Hedged_Convexity",
                "coin": "HYPE", "network": "Mainnet", "is_live": "NO", "side": "LONG", "execution_type": "MAKER",
                "entry_time": "2026-11-17T14:20:00", "entry_price": "50.00", "size_btc": "100.0",
                "notional_usd": "5000.00", "entry_signal": "+0.88", "exit_time": "2026-11-17T14:21:00",
                "exit_price": "50.30", "exit_signal": "-0.10", "holding_secs": "60.0",
                "gross_pnl_usd": "+30.00", "entry_fee_usd": "+1.00", "exit_fee_usd": "+1.00",
                "total_fees_usd": "+2.00", "net_pnl_usd": "+28.00", "return_bps": "+56.0",
                "exit_reason": "TAKE_PROFIT", "peak_mfe_bps": "+60.0", "trough_mae_bps": "-2.0",
                "strategy_equity_after": "10028.00", "order_id": "", "notes": "",
            },
            {
                "trade_id": "HC-0002", "session_id": self.hype_sid, "strategy_name": "Hedged_Convexity",
                "coin": "HYPE", "network": "Mainnet", "is_live": "NO", "side": "SHORT", "execution_type": "MAKER",
                "entry_time": "2026-11-17T14:53:35", "entry_price": "51.00", "size_btc": "100.0",
                "notional_usd": "5100.00", "entry_signal": "-0.87", "exit_time": "2026-11-17T14:53:45",
                "exit_price": "51.07", "exit_signal": "+0.20", "holding_secs": "10.0",
                "gross_pnl_usd": "-7.00", "entry_fee_usd": "+1.00", "exit_fee_usd": "+1.00",
                "total_fees_usd": "+2.00", "net_pnl_usd": "-9.00", "return_bps": "-17.6",
                "exit_reason": "DEFENSIVE_MAKER_HEDGE", "peak_mfe_bps": "+1.0", "trough_mae_bps": "-15.0",
                "strategy_equity_after": "10019.00", "order_id": "", "notes": "",
            },
            {
                "trade_id": "CC-0003", "session_id": self.hype_sid, "strategy_name": "Convexity_Cascade",
                "coin": "HYPE", "network": "Mainnet", "is_live": "NO", "side": "LONG", "execution_type": "MAKER",
                "entry_time": "2026-11-17T14:53:40", "entry_price": "51.00", "size_btc": "100.0",
                "notional_usd": "5100.00", "entry_signal": "+0.82", "exit_time": "2026-11-17T14:53:45",
                "exit_price": "51.12", "exit_signal": "-0.05", "holding_secs": "5.0",
                "gross_pnl_usd": "+12.00", "entry_fee_usd": "+1.00", "exit_fee_usd": "+1.00",
                "total_fees_usd": "+2.00", "net_pnl_usd": "+10.00", "return_bps": "+19.6",
                "exit_reason": "TRAILING_STOP", "peak_mfe_bps": "+22.0", "trough_mae_bps": "0.0",
                "strategy_equity_after": "10010.00", "order_id": "", "notes": "same-sec close",
            },
        ])
        with open(os.path.join(hype_dir, "session_audit_report.md"), "w", encoding="utf-8") as f:
            f.write("# Report for HYPE\nNet PnL: +$29.00\n")

        # 2. Currently RUNNING SKHYNIX session whose manifest still reports 0 trades while CSV has 1 trade
        self.skhx_sid = "session_20261205_010549_842_abf7"
        skhx_dir = os.path.join(self.temp_dir, self.skhx_sid)
        os.makedirs(skhx_dir, exist_ok=True)
        with open(os.path.join(skhx_dir, "session_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({
                "session_id": self.skhx_sid,
                "status": "RUNNING",
                "start_time_iso": "2026-12-05T01:05:49",
                "end_time_iso": "2026-12-05T01:06:00",
                "duration_secs": 11.0,
                "coin": "xyz:SKHX",
                "network": "Mainnet",
                "is_live_mode": True,
                "enabled_strategies": ["Stock_Microstructure_Alpha"],
                "session_summary": {"total_trades": 0, "net_pnl_usd": 0.0},
            }, f, indent=2)

        _write_csv(os.path.join(skhx_dir, "all_trades.csv"), TRADE_FIELDS, [
            {
                "trade_id": "SMA-0001", "session_id": self.skhx_sid, "strategy_name": "Stock_Microstructure_Alpha",
                "coin": "xyz:SKHX", "network": "Mainnet", "is_live": "YES", "side": "LONG", "execution_type": "MAKER",
                "entry_time": "2026-12-05T01:10:00", "entry_price": "1075.00", "size_btc": "1.0",
                "notional_usd": "1075.00", "entry_signal": "+0.62", "exit_time": "2026-12-05T01:10:30",
                "exit_price": "1076.50", "exit_signal": "-0.15", "holding_secs": "30.0",
                "gross_pnl_usd": "+1.50", "entry_fee_usd": "+0.03", "exit_fee_usd": "+0.03",
                "total_fees_usd": "+0.06", "net_pnl_usd": "+1.44", "return_bps": "+13.4",
                "exit_reason": "TAKE_PROFIT", "peak_mfe_bps": "+15.0", "trough_mae_bps": "-1.0",
                "strategy_equity_after": "10001.44", "order_id": "999111", "notes": "",
            }
        ])
        _write_csv(os.path.join(skhx_dir, "live_orders.csv"), LIVE_ORDER_FIELDS, [
            {
                "event_id": "EVT-0001", "session_id": self.skhx_sid, "timestamp": "2026-12-05T01:09:59",
                "strategy_name": "Stock_Microstructure_Alpha", "coin": "xyz:SKHX", "network": "Mainnet",
                "event_type": "FILLED", "side": "BUY", "size_btc": "1.0", "price": "1075.00",
                "notional_usd": "1075.00", "tif": "Alo", "order_id": "999111", "status": "ok",
                "fill_price": "1075.00", "fill_size": "1.0", "error": "", "signal_score": "+0.62",
            }
        ])

        # 3. Empty paper session (excluded unless include_empty=True)
        self.empty_sid = "session_20261206_000001_000_0000"
        empty_dir = os.path.join(self.temp_dir, self.empty_sid)
        os.makedirs(empty_dir, exist_ok=True)
        with open(os.path.join(empty_dir, "session_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({
                "session_id": self.empty_sid,
                "status": "CLOSED",
                "start_time_iso": "2026-12-06T00:00:01",
                "coin": "BTC",
                "network": "Testnet",
                "is_live_mode": False,
                "session_summary": {"total_trades": 0, "net_pnl_usd": 0.0},
            }, f, indent=2)

        self.runner = MagicMock()
        self.runner.auditor = MagicMock()
        self.runner.auditor.audit_dir = self.temp_dir
        self.runner.auditor.session_id = self.skhx_sid
        self.runner.config.market.coin = "xyz:SKHX"

        self.broadcaster = TelemetryBroadcaster(target_fps=10.0)
        self.app = create_web_app(lambda: self.runner, self.broadcaster, audit_dir=self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _get_route_endpoint(self, path: str, method: str):
        for route in self.app.routes:
            if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
                return route.endpoint
        raise ValueError(f"Route {method} {path} not found")

    def test_list_sessions_filters_and_running_csv_fallback(self):
        endpoint = self._get_route_endpoint("/api/sessions", "GET")

        # Default: skips empty non-live session, computes live CSV metrics for RUNNING session
        res = asyncio.run(endpoint())
        self.assertEqual(res["total_matching"], 2)
        self.assertEqual(res["current_session_id"], self.skhx_sid)
        self.assertEqual(res["available_coins"], ["HYPE", "xyz:SKHX"])

        newest = res["sessions"][0]
        self.assertEqual(newest["session_id"], self.skhx_sid)
        self.assertTrue(newest["is_current_session"])
        self.assertEqual(newest["total_trades"], 1)
        self.assertEqual(newest["net_pnl_usd"], 1.44)
        self.assertTrue(newest["has_live_orders"])
        self.assertGreater(newest["duration_secs"], 200.0)

        # Coin alias canonicalization: SKHYNIX resolves to xyz:SKHX
        res_skhynix = asyncio.run(endpoint(coin="SKHYNIX"))
        self.assertEqual(res_skhynix["total_matching"], 1)
        self.assertEqual(res_skhynix["sessions"][0]["session_id"], self.skhx_sid)

        # Include empty sessions
        res_empty = asyncio.run(endpoint(include_empty=True))
        self.assertEqual(res_empty["total_matching"], 3)

        # Search by strategy name
        res_search = asyncio.run(endpoint(search="Convexity_Cascade"))
        self.assertEqual(res_search["total_matching"], 1)
        self.assertEqual(res_search["sessions"][0]["session_id"], self.hype_sid)

    def test_get_session_detail_coalesces_equity_curve_and_filters(self):
        endpoint = self._get_route_endpoint("/api/sessions/{session_id}", "GET")
        detail = asyncio.run(endpoint(session_id=self.hype_sid))

        self.assertEqual(detail["session_id"], self.hype_sid)
        self.assertEqual(detail["summary"]["total_trades"], 3)
        self.assertEqual(detail["summary"]["net_pnl_usd"], 29.0)
        self.assertEqual(detail["summary"]["max_drawdown_usd"], 9.0)

        # Two trades closed at 14:53:45 -> equity curve must coalesce to 2 strictly ascending points
        curve = detail["equity_curve"]
        self.assertEqual(len(curve), 2)
        self.assertLess(curve[0]["time"], curve[1]["time"])
        self.assertEqual(curve[0]["value"], 28.0)
        self.assertEqual(curve[1]["value"], 29.0)
        self.assertEqual(curve[1]["trades"], 2)

        # Strategy filter isolates trades & equity curve while retaining full strategy breakdown
        filtered = asyncio.run(endpoint(session_id=self.hype_sid, strategy="Hedged_Convexity"))
        self.assertEqual(filtered["total_filtered_trades"], 2)
        self.assertEqual(filtered["filtered_summary"]["net_pnl_usd"], 19.0)
        self.assertEqual(filtered["equity_curve"][-1]["value"], 19.0)
        self.assertIn("Convexity_Cascade", filtered["strategies"])

        # Live orders loaded for SKHX session
        sk_detail = asyncio.run(endpoint(session_id=self.skhx_sid))
        self.assertEqual(sk_detail["live_orders_total"], 1)
        self.assertEqual(sk_detail["live_orders"][0]["order_id"], "999111")

    def test_session_security_and_report_export(self):
        detail_ep = self._get_route_endpoint("/api/sessions/{session_id}", "GET")
        report_ep = self._get_route_endpoint("/api/sessions/{session_id}/report", "GET")
        export_ep = self._get_route_endpoint("/api/sessions/{session_id}/export", "GET")

        with self.assertRaises(HTTPException) as ctx_bad:
            asyncio.run(detail_ep(session_id="../etc"))
        self.assertEqual(ctx_bad.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx_404:
            asyncio.run(detail_ep(session_id="session_missing_123"))
        self.assertEqual(ctx_404.exception.status_code, 404)

        rep = asyncio.run(report_ep(session_id=self.hype_sid))
        self.assertIn("Report for HYPE", rep["markdown"])

        csv_resp = asyncio.run(export_ep(session_id=self.hype_sid, kind="trades"))
        self.assertEqual(csv_resp.filename, f"{self.hype_sid}_all_trades.csv")

        with self.assertRaises(HTTPException) as ctx_kind:
            asyncio.run(export_ep(session_id=self.hype_sid, kind="secret"))
        self.assertEqual(ctx_kind.exception.status_code, 400)

    def test_static_html_contains_previous_session_viewer(self):
        index_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui", "static", "index.html")
        with open(index_path, "r", encoding="utf-8") as f:
            html = f.read()

        for marker in (
            'id="tab-btn-history"',
            'id="view-history"',
            'id="history-equity-chart"',
            'id="history-trades-tbody"',
            "/api/sessions",
            "switchDashboardView('history')",
            "enterArchiveViewerMode",
            "status.viewer_only",
        ):
            self.assertIn(marker, html)

    def test_standalone_viewer_app_status_and_sessions(self):
        viewer_app = create_viewer_app(audit_dir=self.temp_dir)
        status_ep = next(
            r.endpoint for r in viewer_app.routes
            if getattr(r, "path", None) == "/api/status" and "GET" in getattr(r, "methods", set())
        )
        sessions_ep = next(
            r.endpoint for r in viewer_app.routes
            if getattr(r, "path", None) == "/api/sessions" and "GET" in getattr(r, "methods", set())
        )

        st = asyncio.run(status_ep())
        self.assertTrue(st["viewer_only"])
        self.assertFalse(st["is_running"])
        self.assertEqual(st["audit_dir"], self.temp_dir)

        res = asyncio.run(sessions_ep())
        self.assertEqual(res["total_matching"], 2)
        self.assertIsNone(res["current_session_id"])

        # Standard app without viewer_only still rejects missing runner with 503
        non_viewer_app = create_web_app(lambda: None, TelemetryBroadcaster(), audit_dir=self.temp_dir, viewer_only=False)
        non_viewer_status = next(
            r.endpoint for r in non_viewer_app.routes
            if getattr(r, "path", None) == "/api/status" and "GET" in getattr(r, "methods", set())
        )
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(non_viewer_status())
        self.assertEqual(ctx.exception.status_code, 503)

    def test_viewer_cli_parsers(self):
        import main
        import main_core
        import main_scalper

        viewer_args = build_viewer_parser().parse_args([])
        self.assertEqual(viewer_args.host, "127.0.0.1")
        self.assertEqual(viewer_args.port, 8050)
        self.assertEqual(viewer_args.audit_dir, "audits")
        self.assertTrue(viewer_args.open_browser)

        no_browser_args = build_viewer_parser().parse_args(["--port", "8099", "--no-browser"])
        self.assertEqual(no_browser_args.port, 8099)
        self.assertFalse(no_browser_args.open_browser)

        for mod in (main, main_core, main_scalper):
            p = mod.build_parser()
            for mode in ("sessions", "viewer"):
                parsed = p.parse_args([mode, "--port", "8055"])
                self.assertEqual(parsed.mode, mode)
                self.assertEqual(parsed.port, 8055)


if __name__ == "__main__":
    unittest.main()
