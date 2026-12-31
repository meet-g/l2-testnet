"""Hyperliquid L2 Microstructure Engine - High-Performance Web Dashboard Server.

Provides a decoupled, ultra-fast FastAPI + WebSocket telemetry server that streams
microstructure state, orderbook depth, alpha signals, and strategy performance at a
throttled 10 Hz rate, offloading rendering completely from the Python asyncio loop to the browser.
"""

import asyncio
import calendar
import csv
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import orjson

    def _fast_dumps_text(obj: Any) -> str:
        return orjson.dumps(obj, default=str).decode("utf-8")

    def _fast_loads_text(data: Any) -> Any:
        return orjson.loads(data)

except ImportError:
    def _fast_dumps_text(obj: Any) -> str:
        return json.dumps(obj, default=str)

    def _fast_loads_text(data: Any) -> Any:
        return json.loads(data)

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
import uvicorn

from config import canonicalize_coin_symbol

logger = logging.getLogger("web_server")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
INDEX_HTML = os.path.join(STATIC_DIR, "index.html")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class StrategyToggleRequest(BaseModel):
    strategy: str
    enabled: bool


class ScalpingModeRequest(BaseModel):
    scalping: bool
    save: bool = True


class MarketOrdersToggleRequest(BaseModel):
    enabled: bool
    slippage_pct: Optional[float] = None
    save: bool = True


class OrderSizeRequest(BaseModel):
    order_size_btc: Optional[float] = None
    order_size: Optional[float] = None


class TelemetryBroadcaster:
    """Decoupled high-frequency telemetry broadcaster with rate limiting."""

    def __init__(self, target_fps: float = 10.0):
        self.clients: Set[WebSocket] = set()
        self.target_interval: float = 1.0 / max(1.0, target_fps)
        self.last_broadcast_time: float = 0.0
        self.lock = asyncio.Lock()
        self.last_payload: Optional[str] = None
        self.is_closing: bool = False

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self.lock:
            self.clients.add(ws)
        # Send immediately the last known payload if available
        if self.last_payload:
            try:
                await ws.send_text(self.last_payload)
            except Exception:
                pass

    async def disconnect(self, ws: WebSocket) -> None:
        async with self.lock:
            self.clients.discard(ws)

    async def close_all(self) -> None:
        """Closes all active client WebSocket connections cleanly."""
        self.is_closing = True
        async with self.lock:
            active = list(self.clients)
            self.clients.clear()
        for ws in active:
            try:
                await ws.close(code=1000, reason="Server shutting down")
            except Exception:
                pass

    def should_broadcast(self, now: float) -> bool:
        return (now - self.last_broadcast_time) >= self.target_interval

    async def broadcast_snapshot(self, snapshot: Dict[str, Any], force: bool = False) -> None:
        """Broadcasts telemetry snapshot if interval elapsed or force=True."""
        now = time.time()
        if not force and not self.should_broadcast(now):
            return

        self.last_broadcast_time = now
        payload_str = _fast_dumps_text(snapshot)
        self.last_payload = payload_str

        async with self.lock:
            if not self.clients:
                return
            active_clients = list(self.clients)

        dead_clients = []
        for ws in active_clients:
            try:
                await ws.send_text(payload_str)
            except Exception:
                dead_clients.append(ws)

        if dead_clients:
            async with self.lock:
                for ws in dead_clients:
                    self.clients.discard(ws)


_ALLOWED_EXPORT_FILES: Dict[str, Tuple[str, str]] = {
    "trades": ("all_trades.csv", "text/csv"),
    "live_orders": ("live_orders.csv", "text/csv"),
    "live_fills": ("live_exchange_fills.csv", "text/csv"),
    "report": ("session_audit_report.md", "text/markdown"),
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Safely converts CSV/JSON scalar values (including signed '+1.23') to float."""
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _parse_iso_epoch(iso_str: Optional[str]) -> Optional[int]:
    """Parses ISO-like timestamp into UTC-aligned epoch seconds for chart plotting."""
    if not iso_str:
        return None
    cleaned = str(iso_str).strip().replace(" ", "T")[:19]
    if len(cleaned) < 19:
        return None
    try:
        return int(calendar.timegm(time.strptime(cleaned, "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, TypeError):
        return None


def _canon_coin(coin: Optional[str]) -> str:
    """Returns canonical asset symbol when non-empty, preserving unknown strings safely."""
    raw = str(coin or "").strip()
    if not raw:
        return ""
    try:
        return canonicalize_coin_symbol(raw)
    except Exception:
        return raw.upper()


def _resolve_audit_dir(runner: Any, override_audit_dir: Optional[str] = None) -> str:
    """Resolves the audit root directory safely across live runners and test mocks."""
    if isinstance(override_audit_dir, str) and override_audit_dir.strip():
        return override_audit_dir.strip()
    auditor = getattr(runner, "auditor", None) if runner else None
    auditor_dir = getattr(auditor, "audit_dir", None) if auditor else None
    if isinstance(auditor_dir, str) and auditor_dir.strip():
        return auditor_dir.strip()
    return "audits"


def _resolve_session_path(audit_dir: str, session_id: str) -> str:
    """Validates session_id against path traversal and returns its directory path."""
    if not session_id or not _SESSION_ID_RE.fullmatch(session_id) or ".." in session_id:
        raise HTTPException(status_code=400, detail="Invalid session_id")

    base_real = os.path.realpath(audit_dir)
    target_path = os.path.join(base_real, session_id)
    target_real = os.path.realpath(target_path)
    if not target_real.startswith(base_real + os.sep):
        raise HTTPException(status_code=400, detail="Invalid session path")
    if not os.path.isdir(target_real):
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return target_real


def _read_csv_dicts(filepath: str) -> List[Dict[str, str]]:
    """Reads all rows from a CSV file as dicts, returning empty list if missing or unreadable."""
    if not os.path.isfile(filepath):
        return []
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def _has_csv_rows(filepath: str) -> bool:
    """Checks whether a CSV file has at least one data row beyond its header."""
    if not os.path.isfile(filepath):
        return False
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            seen_header = False
            for line in f:
                if line.strip():
                    if seen_header:
                        return True
                    seen_header = True
    except Exception:
        pass
    return False


def _normalize_and_sort_trades(raw_rows: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """Normalizes raw CSV trade rows into typed dicts sorted chronologically."""
    normalized: List[Tuple[int, int, Dict[str, Any]]] = []
    for idx, row in enumerate(raw_rows):
        entry_t = row.get("entry_time", "") or ""
        exit_t = row.get("exit_time", "") or ""
        entry_ep = _parse_iso_epoch(entry_t)
        exit_ep = _parse_iso_epoch(exit_t)
        sort_ep = exit_ep if exit_ep is not None else (entry_ep if entry_ep is not None else 0)
        item = {
            "trade_index": idx + 1,
            "trade_id": row.get("trade_id", "") or f"TRD-{idx + 1:04d}",
            "strategy": row.get("strategy_name", "") or "Unknown",
            "coin": row.get("coin", "") or "",
            "network": row.get("network", "") or "",
            "is_live": str(row.get("is_live", "")).strip().upper() in ("YES", "TRUE", "1"),
            "side": (row.get("side", "") or "").upper(),
            "execution_type": row.get("execution_type", "") or "MAKER",
            "entry_time": entry_t,
            "exit_time": exit_t,
            "entry_epoch": entry_ep,
            "exit_epoch": exit_ep,
            "entry_price": _safe_float(row.get("entry_price")),
            "exit_price": _safe_float(row.get("exit_price")),
            "size": _safe_float(row.get("size_btc")),
            "notional_usd": _safe_float(row.get("notional_usd")),
            "entry_signal": _safe_float(row.get("entry_signal")),
            "exit_signal": _safe_float(row.get("exit_signal")),
            "holding_secs": _safe_float(row.get("holding_secs")),
            "gross_pnl_usd": _safe_float(row.get("gross_pnl_usd")),
            "entry_fee_usd": _safe_float(row.get("entry_fee_usd")),
            "exit_fee_usd": _safe_float(row.get("exit_fee_usd")),
            "total_fees_usd": _safe_float(row.get("total_fees_usd")),
            "net_pnl_usd": _safe_float(row.get("net_pnl_usd")),
            "return_bps": _safe_float(row.get("return_bps")),
            "exit_reason": row.get("exit_reason", "") or "UNKNOWN",
            "peak_mfe_bps": _safe_float(row.get("peak_mfe_bps")),
            "trough_mae_bps": _safe_float(row.get("trough_mae_bps")),
            "order_id": row.get("order_id", "") or "",
            "notes": row.get("notes", "") or "",
        }
        normalized.append((sort_ep, idx, item))

    normalized.sort(key=lambda pair: (pair[0], pair[1]))
    result = [pair[2] for pair in normalized]
    for seq, item in enumerate(result, 1):
        item["trade_index"] = seq
    return result


def _summarize_trades(
    trades: List[Dict[str, Any]],
    enabled_strategies: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Aggregates summary KPIs, per-strategy metrics, exit reasons, and monotonic equity curve."""
    total = len(trades)
    wins = 0
    losses = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_gross = 0.0
    total_fees = 0.0
    total_net = 0.0
    total_vol = 0.0
    total_hold = 0.0
    total_ret_bps = 0.0
    best_trade = 0.0
    worst_trade = 0.0

    cum_equity = 0.0
    peak_equity = 0.0
    max_drawdown = 0.0

    equity_curve: List[Dict[str, Any]] = []
    exit_reasons: Dict[str, Dict[str, Any]] = {}
    strat_buckets: Dict[str, List[Dict[str, Any]]] = {}

    for s_name in (enabled_strategies or []):
        strat_buckets.setdefault(s_name, [])

    for i, tr in enumerate(trades):
        net = tr["net_pnl_usd"]
        gross = tr["gross_pnl_usd"]
        fees = tr["total_fees_usd"]
        vol = tr["size"]
        hold = tr["holding_secs"]
        ret_bps = tr["return_bps"]

        if net > 0:
            wins += 1
            gross_win += net
        elif net < 0:
            losses += 1
            gross_loss += abs(net)

        total_gross += gross
        total_fees += fees
        total_net += net
        total_vol += vol
        total_hold += hold
        total_ret_bps += ret_bps

        if i == 0:
            best_trade = net
            worst_trade = net
        else:
            if net > best_trade:
                best_trade = net
            if net < worst_trade:
                worst_trade = net

        cum_equity += net
        if cum_equity > peak_equity:
            peak_equity = cum_equity
        dd = peak_equity - cum_equity
        if dd > max_drawdown:
            max_drawdown = dd

        t_epoch = tr.get("exit_epoch") or tr.get("entry_epoch")
        if t_epoch is not None:
            # Coalesce multiple trades closing within the same second so LightweightCharts stays strictly ascending
            if equity_curve and equity_curve[-1]["time"] == t_epoch:
                equity_curve[-1]["value"] = round(cum_equity, 2)
                equity_curve[-1]["trades"] += 1
            else:
                equity_curve.append({"time": t_epoch, "value": round(cum_equity, 2), "trades": 1})

        reason = tr.get("exit_reason") or "UNKNOWN"
        rb = exit_reasons.setdefault(reason, {"count": 0, "net_pnl_usd": 0.0})
        rb["count"] += 1
        rb["net_pnl_usd"] = round(rb["net_pnl_usd"] + net, 2)

        strat_buckets.setdefault(tr["strategy"], []).append(tr)

    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.9 if gross_win > 0 else 0.0)
    summary = {
        "total_trades": total,
        "winning_trades": wins,
        "losing_trades": losses,
        "win_rate_pct": round((wins / total) * 100.0, 1) if total > 0 else 0.0,
        "gross_pnl_usd": round(total_gross, 2),
        "total_fees_usd": round(total_fees, 4),
        "net_pnl_usd": round(total_net, 2),
        "profit_factor": round(pf, 2),
        "total_volume_btc": round(total_vol, 4),
        "avg_hold_secs": round(total_hold / total, 1) if total > 0 else 0.0,
        "avg_return_bps": round(total_ret_bps / total, 2) if total > 0 else 0.0,
        "max_drawdown_usd": round(max_drawdown, 2),
        "best_trade_usd": round(best_trade, 2) if total > 0 else 0.0,
        "worst_trade_usd": round(worst_trade, 2) if total > 0 else 0.0,
    }

    strategies: Dict[str, Dict[str, Any]] = {}
    for s_name, s_rows in strat_buckets.items():
        s_n = len(s_rows)
        s_wins = sum(1 for r in s_rows if r["net_pnl_usd"] > 0)
        s_losses = sum(1 for r in s_rows if r["net_pnl_usd"] < 0)
        s_gwin = sum(r["net_pnl_usd"] for r in s_rows if r["net_pnl_usd"] > 0)
        s_gloss = abs(sum(r["net_pnl_usd"] for r in s_rows if r["net_pnl_usd"] < 0))
        s_pf = (s_gwin / s_gloss) if s_gloss > 0 else (99.9 if s_gwin > 0 else 0.0)
        s_gross = sum(r["gross_pnl_usd"] for r in s_rows)
        s_fees = sum(r["total_fees_usd"] for r in s_rows)
        s_net = sum(r["net_pnl_usd"] for r in s_rows)
        s_vol = sum(r["size"] for r in s_rows)
        s_hold = sum(r["holding_secs"] for r in s_rows)
        s_ret = sum(r["return_bps"] for r in s_rows)

        s_cum = 0.0
        s_peak = 0.0
        s_mdd = 0.0
        for r in s_rows:
            s_cum += r["net_pnl_usd"]
            if s_cum > s_peak:
                s_peak = s_cum
            s_dd = s_peak - s_cum
            if s_dd > s_mdd:
                s_mdd = s_dd

        strategies[s_name] = {
            "trades": s_n,
            "wins": s_wins,
            "losses": s_losses,
            "win_rate_pct": round((s_wins / s_n) * 100.0, 1) if s_n > 0 else 0.0,
            "gross_pnl_usd": round(s_gross, 2),
            "total_fees_usd": round(s_fees, 4),
            "net_pnl_usd": round(s_net, 2),
            "profit_factor": round(s_pf, 2),
            "avg_trade_pnl": round(s_net / s_n, 4) if s_n > 0 else 0.0,
            "avg_return_bps": round(s_ret / s_n, 2) if s_n > 0 else 0.0,
            "avg_hold_secs": round(s_hold / s_n, 1) if s_n > 0 else 0.0,
            "max_drawdown_usd": round(s_mdd, 2),
            "total_volume_btc": round(s_vol, 4),
        }

    return {
        "summary": summary,
        "strategies": strategies,
        "exit_reasons": exit_reasons,
        "equity_curve": equity_curve,
    }


def _build_session_overview(
    entry_name: str,
    session_path: str,
    current_session_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Builds a lightweight overview dict for a single audit session directory without mutating disk."""
    manifest_file = os.path.join(session_path, "session_manifest.json")
    master_csv = os.path.join(session_path, "all_trades.csv")
    live_orders_csv = os.path.join(session_path, "live_orders.csv")
    report_file = os.path.join(session_path, "session_audit_report.md")

    has_manifest = os.path.isfile(manifest_file)
    has_csv = os.path.isfile(master_csv)
    if not entry_name.startswith("session_") and not has_manifest and not has_csv:
        return None

    manifest: Dict[str, Any] = {}
    if has_manifest:
        try:
            with open(manifest_file, "r", encoding="utf-8") as f:
                manifest = json.load(f) or {}
        except Exception:
            manifest = {}

    summary = dict(manifest.get("session_summary", {}) or {})
    status = manifest.get("status") or ("CLOSED" if has_csv else "UNKNOWN")
    is_live = bool(manifest.get("is_live_mode", False))
    start_iso = manifest.get("start_time_iso") or ""
    end_iso = manifest.get("end_time_iso") or ""
    duration_secs = _safe_float(manifest.get("duration_secs"), 0.0)
    coin = manifest.get("coin") or ""
    network = manifest.get("network") or ""
    enabled_strats = list(manifest.get("enabled_strategies") or [])
    manifest_strats = dict(manifest.get("strategies") or {})

    # Recompute live/fallback stats from CSV only when manifest is missing, still RUNNING, or reports 0 trades
    needs_csv_scan = has_csv and (not manifest or status != "CLOSED" or int(summary.get("total_trades", 0) or 0) == 0)
    if needs_csv_scan:
        raw_rows = _read_csv_dicts(master_csv)
        if raw_rows:
            norm_trades = _normalize_and_sort_trades(raw_rows)
            agg = _summarize_trades(norm_trades, enabled_strategies=enabled_strats)
            summary = agg["summary"]
            manifest_strats = agg["strategies"]
            if not coin:
                coin = norm_trades[0].get("coin") or "BTC"
            if not network:
                network = norm_trades[0].get("network") or "Testnet"
            if not is_live:
                is_live = any(t["is_live"] for t in norm_trades)
            if not start_iso:
                start_iso = norm_trades[0].get("entry_time") or ""
            last_exit = norm_trades[-1].get("exit_time") or norm_trades[-1].get("entry_time") or ""
            if last_exit and last_exit > end_iso:
                end_iso = last_exit
            t0 = _parse_iso_epoch(start_iso)
            t1 = _parse_iso_epoch(end_iso)
            if t0 is not None and t1 is not None and t1 >= t0:
                duration_secs = max(duration_secs, float(t1 - t0))
            if not enabled_strats:
                enabled_strats = list(manifest_strats.keys())
            if not manifest:
                status = "CLOSED"
        elif not manifest:
            return None

    if not enabled_strats and manifest_strats:
        enabled_strats = list(manifest_strats.keys())
    if not start_iso and entry_name.startswith("session_"):
        raw_tag = entry_name[len("session_"):]
        if len(raw_tag) >= 15 and raw_tag[8] == "_":
            start_iso = f"{raw_tag[0:4]}-{raw_tag[4:6]}-{raw_tag[6:8]}T{raw_tag[9:11]}:{raw_tag[11:13]}:{raw_tag[13:15]}"

    has_live_orders = _has_csv_rows(live_orders_csv)
    total_trades = int(summary.get("total_trades", 0) or 0)

    return {
        "session_id": manifest.get("session_id") or entry_name,
        "status": status,
        "coin": coin or "BTC",
        "network": network or "Testnet",
        "is_live_mode": is_live,
        "is_current_session": bool(current_session_id and (manifest.get("session_id") or entry_name) == current_session_id),
        "start_time_iso": start_iso,
        "end_time_iso": end_iso,
        "duration_secs": round(duration_secs, 1),
        "enabled_strategies": enabled_strats,
        "total_trades": total_trades,
        "winning_trades": int(summary.get("winning_trades", 0) or 0),
        "losing_trades": int(summary.get("losing_trades", 0) or 0),
        "win_rate_pct": round(_safe_float(summary.get("win_rate_pct")), 1),
        "gross_pnl_usd": round(_safe_float(summary.get("gross_pnl_usd")), 2),
        "total_fees_usd": round(_safe_float(summary.get("total_fees_usd")), 4),
        "net_pnl_usd": round(_safe_float(summary.get("net_pnl_usd")), 2),
        "profit_factor": round(_safe_float(summary.get("profit_factor")), 2),
        "total_volume_btc": round(_safe_float(summary.get("total_volume_btc")), 4),
        "has_live_orders": has_live_orders,
        "has_report": os.path.isfile(report_file),
        "has_reconciliation": bool(manifest.get("live_exchange_reconciliation")),
    }


def _list_sessions_sync(
    audit_dir: str,
    coin: Optional[str] = None,
    include_empty: bool = False,
    limit: int = 100,
    search: Optional[str] = None,
    current_session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Scans audit_dir and returns sorted session overviews and discovered coins."""
    if not os.path.isdir(audit_dir):
        return {"sessions": [], "total_matching": 0, "available_coins": []}

    overviews: List[Dict[str, Any]] = []
    with os.scandir(audit_dir) as it:
        for entry in it:
            if not entry.is_dir():
                continue
            ov = _build_session_overview(entry.name, entry.path, current_session_id=current_session_id)
            if ov is None:
                continue
            if not include_empty and ov["total_trades"] == 0 and not ov["is_live_mode"] and not ov["has_live_orders"]:
                continue
            overviews.append(ov)

    available_coins = sorted({ov["coin"] for ov in overviews if ov.get("coin")})

    if coin and coin.strip().lower() not in ("", "all"):
        coin_raw = coin.strip().upper()
        coin_canon = _canon_coin(coin).upper()
        overviews = [
            ov for ov in overviews
            if ov["coin"].upper() == coin_raw or _canon_coin(ov["coin"]).upper() == coin_canon
        ]

    if search and search.strip():
        q = search.strip().lower()
        overviews = [
            ov for ov in overviews
            if (
                q in ov["session_id"].lower()
                or q in ov["coin"].lower()
                or q in ov["network"].lower()
                or any(q in s.lower() for s in ov["enabled_strategies"])
            )
        ]

    overviews.sort(key=lambda s: (s.get("start_time_iso") or "", s.get("session_id") or ""), reverse=True)
    total_matching = len(overviews)
    capped_limit = max(1, min(500, int(limit))) if limit else 100
    return {
        "sessions": overviews[:capped_limit],
        "total_matching": total_matching,
        "available_coins": available_coins,
    }


def _load_session_detail_sync(
    audit_dir: str,
    session_id: str,
    strategy: Optional[str] = None,
    limit: int = 5000,
    offset: int = 0,
    current_session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Loads full historical telemetry, strategy metrics, equity curve, and trades for a session."""
    session_path = _resolve_session_path(audit_dir, session_id)
    manifest_file = os.path.join(session_path, "session_manifest.json")
    master_csv = os.path.join(session_path, "all_trades.csv")
    live_orders_csv = os.path.join(session_path, "live_orders.csv")
    live_fills_csv = os.path.join(session_path, "live_exchange_fills.csv")
    report_file = os.path.join(session_path, "session_audit_report.md")

    manifest: Dict[str, Any] = {}
    if os.path.isfile(manifest_file):
        try:
            with open(manifest_file, "r", encoding="utf-8") as f:
                manifest = json.load(f) or {}
        except Exception:
            manifest = {}

    raw_trades = _read_csv_dicts(master_csv)
    all_trades = _normalize_and_sort_trades(raw_trades)
    enabled_strats = list(manifest.get("enabled_strategies") or [])

    if all_trades:
        full_agg = _summarize_trades(all_trades, enabled_strategies=enabled_strats)
        summary = full_agg["summary"]
        strategies_map = full_agg["strategies"]
        exit_reasons = full_agg["exit_reasons"]
        full_equity_curve = full_agg["equity_curve"]
    else:
        summary = dict(manifest.get("session_summary") or {
            "total_trades": 0, "winning_trades": 0, "losing_trades": 0,
            "win_rate_pct": 0.0, "gross_pnl_usd": 0.0, "total_fees_usd": 0.0,
            "net_pnl_usd": 0.0, "profit_factor": 0.0, "total_volume_btc": 0.0,
            "avg_hold_secs": 0.0, "avg_return_bps": 0.0, "max_drawdown_usd": 0.0,
            "best_trade_usd": 0.0, "worst_trade_usd": 0.0,
        })
        strategies_map = dict(manifest.get("strategies") or {})
        exit_reasons = {}
        full_equity_curve = []

    strategy_filter = strategy.strip() if (strategy and strategy.strip() and strategy.strip().lower() != "all") else None
    if strategy_filter:
        filtered_trades = [t for t in all_trades if t["strategy"] == strategy_filter]
        filt_agg = _summarize_trades(filtered_trades)
        active_equity_curve = filt_agg["equity_curve"]
        filtered_summary = filt_agg["summary"]
        filtered_exit_reasons = filt_agg["exit_reasons"]
    else:
        filtered_trades = all_trades
        active_equity_curve = full_equity_curve
        filtered_summary = summary
        filtered_exit_reasons = exit_reasons

    # Present newest trades first in the table while preserving chronological equity curve
    ordered_trades = list(reversed(filtered_trades))
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(10000, int(limit))) if limit > 0 else len(ordered_trades)
    paged_trades = ordered_trades[safe_offset:safe_offset + safe_limit]

    live_orders_raw = _read_csv_dicts(live_orders_csv)
    live_fills_raw = _read_csv_dicts(live_fills_csv)

    start_iso = manifest.get("start_time_iso") or (all_trades[0]["entry_time"] if all_trades else "")
    end_iso = manifest.get("end_time_iso") or ""
    if all_trades:
        last_t = all_trades[-1]["exit_time"] or all_trades[-1]["entry_time"] or ""
        if last_t > end_iso:
            end_iso = last_t
    duration_secs = _safe_float(manifest.get("duration_secs"), 0.0)
    t0 = _parse_iso_epoch(start_iso)
    t1 = _parse_iso_epoch(end_iso)
    if t0 is not None and t1 is not None and t1 >= t0:
        duration_secs = max(duration_secs, float(t1 - t0))

    coin = manifest.get("coin") or (all_trades[0]["coin"] if all_trades and all_trades[0]["coin"] else "BTC")
    network = manifest.get("network") or (all_trades[0]["network"] if all_trades and all_trades[0]["network"] else "Testnet")
    is_live = bool(manifest.get("is_live_mode", False) or any(t["is_live"] for t in all_trades))

    return {
        "session_id": manifest.get("session_id") or session_id,
        "status": manifest.get("status") or ("CLOSED" if all_trades else "UNKNOWN"),
        "coin": coin,
        "network": network,
        "is_live_mode": is_live,
        "is_current_session": bool(current_session_id and (manifest.get("session_id") or session_id) == current_session_id),
        "start_time_iso": start_iso,
        "end_time_iso": end_iso,
        "duration_secs": round(duration_secs, 1),
        "enabled_strategies": enabled_strats or list(strategies_map.keys()),
        "summary": summary,
        "filtered_summary": filtered_summary,
        "strategy_filter": strategy_filter,
        "strategies": strategies_map,
        "exit_reasons": filtered_exit_reasons,
        "equity_curve": active_equity_curve,
        "trades": paged_trades,
        "total_filtered_trades": len(ordered_trades),
        "truncated": (safe_offset + len(paged_trades)) < len(ordered_trades),
        "live_orders": list(reversed(live_orders_raw[-1000:])),
        "live_orders_total": len(live_orders_raw),
        "live_fills": list(reversed(live_fills_raw[-1000:])),
        "live_fills_total": len(live_fills_raw),
        "live_exchange_reconciliation": manifest.get("live_exchange_reconciliation"),
        "files": {
            "has_trades_csv": os.path.isfile(master_csv),
            "has_live_orders_csv": bool(live_orders_raw),
            "has_live_fills_csv": bool(live_fills_raw),
            "has_report": os.path.isfile(report_file),
        },
    }


def create_web_app(
    runner_ref: Any,
    broadcaster: TelemetryBroadcaster,
    audit_dir: Optional[str] = None,
    viewer_only: bool = False,
) -> FastAPI:
    """Creates the FastAPI application wired to the runner instance."""
    app = FastAPI(title="Hyperliquid L2 Microstructure Alpha Dashboard", docs_url=None, redoc_url=None)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/")
    async def get_index():
        if os.path.exists(INDEX_HTML):
            return FileResponse(INDEX_HTML, media_type="text/html")
        return JSONResponse(
            status_code=404,
            content={"error": f"Dashboard UI file not found at {INDEX_HTML}"},
        )

    @app.get("/api/status")
    async def get_status():
        runner = runner_ref()
        if not runner:
            if viewer_only:
                return {
                    "viewer_only": True,
                    "coin": None,
                    "network": "ARCHIVE",
                    "is_running": False,
                    "live_mode": False,
                    "record_data": False,
                    "audit_dir": _resolve_audit_dir(None, override_audit_dir=audit_dir),
                    "client_connections": len(broadcaster.clients),
                }
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        return {
            "viewer_only": False,
            "coin": runner.config.market.coin,
            "network": runner.config.hyperliquid.network_name,
            "is_running": runner.is_running,
            "live_mode": runner.live_orders,
            "record_data": runner.record_data,
            "sample_rate_hz": runner.config.sample_rate_hz,
            "book_updates": runner.book.update_count if hasattr(runner, "book") else 0,
            "client_connections": len(broadcaster.clients),
        }

    @app.get("/api/strategies")
    async def get_strategies():
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        enabled_defs = runner.config.strategies.get_enabled_strategy_defs()
        all_defs = {}
        exec_defs = {}
        scalp_defs = {}

        for name, strat in runner.config.strategies.execution_strategies.items():
            exec_type = getattr(strat, "execution_type", getattr(strat, "execution_style", "MAKER"))
            info = {
                "enabled": strat.enabled,
                "signal_key": strat.signal_key,
                "execution_style": exec_type,
                "entry_threshold": strat.entry_threshold,
                "exit_reversal_threshold": getattr(strat, "exit_reversal_threshold", None),
                "take_profit_bps": strat.take_profit_bps,
                "stop_loss_bps": strat.stop_loss_bps,
                "category": "execution",
            }
            exec_defs[name] = info
            all_defs[name] = info

        for name, strat in runner.config.strategies.scalping_strategies.items():
            exec_type = getattr(strat, "execution_type", getattr(strat, "execution_style", "MAKER"))
            info = {
                "enabled": strat.enabled,
                "signal_key": strat.signal_key,
                "execution_style": exec_type,
                "entry_threshold": strat.entry_threshold,
                "exit_reversal_threshold": getattr(strat, "exit_reversal_threshold", None),
                "take_profit_bps": strat.take_profit_bps,
                "stop_loss_bps": strat.stop_loss_bps,
                "category": "scalping",
            }
            scalp_defs[name] = info
            all_defs[name] = info

        return {
            "strategies": all_defs,
            "execution_strategies": exec_defs,
            "scalping_strategies": scalp_defs,
            "is_scalping_mode": runner.config.strategies.is_scalping_mode_active,
            "program_name": getattr(runner.config.strategies, "program_name", "unified"),
            "active_live_strategy": getattr(runner.config.strategies.live_execution, "active_strategy", "Hedged_Convexity"),
        }

    @app.post("/api/strategies/mode/scalping")
    async def set_scalping_mode(req: ScalpingModeRequest):
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        runner.config.strategies.set_scalping_mode(enabled=req.scalping, save=req.save, enable_queue_replenishment=False)

        # Synchronize evaluator strategy definitions and close positions of newly disabled strategies
        if hasattr(runner, "evaluator") and runner.evaluator:
            evaluator = runner.evaluator
            if hasattr(evaluator, "strategies"):
                mid_px = runner.book.mid_price if hasattr(runner, "book") else 0.0
                now_ms = int(time.time() * 1000)
                for s_name, s_state in evaluator.strategies.items():
                    strat_cfg = runner.config.strategies.get_strategy(s_name)
                    if strat_cfg and not strat_cfg.enabled and s_state.is_in_position:
                        evaluator.close_open_positions(
                            mid_px,
                            now_ms,
                            reason=f"STRATEGY_DISABLED:{s_name}",
                        )

            # Rebuild strategy_defs and strategy_names
            if hasattr(evaluator, "strategy_defs"):
                evaluator.strategy_defs.clear()
            if hasattr(evaluator, "strategy_names"):
                evaluator.strategy_names.clear()

            for s_name, strat_cfg in runner.config.strategies.all_strategies.items():
                if strat_cfg.enabled:
                    exec_type = getattr(strat_cfg, "execution_type", getattr(strat_cfg, "execution_style", "MAKER"))
                    if hasattr(evaluator, "strategy_defs"):
                        evaluator.strategy_defs[s_name] = (strat_cfg.signal_key, exec_type)
                    if hasattr(evaluator, "strategy_names"):
                        evaluator.strategy_names.append(s_name)
                    if hasattr(evaluator, "strategies") and s_name not in evaluator.strategies:
                        from engine.backtester import StrategyState
                        init_cash = getattr(getattr(evaluator, "bt_cfg", None), "initial_cash_usd", 10000.0)
                        category = "scalping" if getattr(strat_cfg, "is_scalping", False) else "execution"
                        evaluator.strategies[s_name] = StrategyState(
                            name=s_name,
                            execution_type=exec_type,
                            signal_key=strat_cfg.signal_key,
                            cash_usd=init_cash,
                            category=category,
                        )

        # Cancel resting live order if active order's strategy is now disabled
        if hasattr(runner, "live_executor") and runner.live_executor:
            executor = runner.live_executor
            if executor.active_order:
                act_strat = executor.active_order.get("strategy_name")
                if act_strat and not runner.config.strategies.is_strategy_enabled(act_strat):
                    executor.cancel_order(executor.active_order["oid"])

        num_sc = len(runner.config.strategies.scalping_strategies)
        num_ex = len(runner.config.strategies.execution_strategies)
        mode_desc = f"Scalping Mode ({num_sc} scalping ON, {num_ex} core OFF)" if req.scalping else f"Core Mode ({num_ex} core ON, {num_sc} scalping OFF)"
        logger.info(f"Switched strategy preset to: {mode_desc} (Config saved: {req.save})")

        return {
            "status": "ok",
            "scalping_mode": req.scalping,
            "is_scalping_mode": runner.config.strategies.is_scalping_mode_active,
            "program_name": getattr(runner.config.strategies, "program_name", "unified"),
            "active_live_strategy": getattr(runner.config.strategies.live_execution, "active_strategy", "Hedged_Convexity"),
            "enabled_count": sum(1 for s in runner.config.strategies.all_strategies.values() if s.enabled),
            "disabled_count": sum(1 for s in runner.config.strategies.all_strategies.values() if not s.enabled),
            "message": f"Successfully activated {mode_desc}",
        }

    @app.post("/api/strategy/toggle")
    async def toggle_strategy(req: StrategyToggleRequest):
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        strat_name = req.strategy
        strat_cfg = runner.config.strategies.get_strategy(strat_name)
        if not strat_cfg:
            raise HTTPException(status_code=404, detail=f"Strategy '{strat_name}' not found")

        strat_cfg.enabled = req.enabled

        # Maintain alignment of active live execution strategy with enabled strategies
        if req.enabled:
            current_live = getattr(runner.config.strategies.live_execution, "active_strategy", None)
            curr_obj = runner.config.strategies.get_strategy(current_live) if current_live else None
            if not curr_obj or not curr_obj.enabled:
                runner.config.strategies.live_execution.active_strategy = strat_name
        elif not req.enabled and getattr(runner.config.strategies.live_execution, "active_strategy", None) == strat_name:
            runner.config.strategies.live_execution.active_strategy = runner.config.strategies.get_effective_live_strategy()

        # Persist change to strategies.json so it survives restart / reload
        try:
            runner.config.strategies.save()
        except Exception as e:
            logger.warning(f"Failed to auto-save strategies.json on toggle: {e}")

        # Update evaluator strategy definition
        if hasattr(runner, "evaluator"):
            evaluator = runner.evaluator
            exec_type = getattr(strat_cfg, "execution_type", getattr(strat_cfg, "execution_style", "MAKER"))
            if req.enabled:
                if hasattr(evaluator, "strategy_defs"):
                    evaluator.strategy_defs[strat_name] = (strat_cfg.signal_key, exec_type)
                if hasattr(evaluator, "strategy_names") and strat_name not in evaluator.strategy_names:
                    evaluator.strategy_names.append(strat_name)
                if hasattr(evaluator, "strategies"):
                    if strat_name not in evaluator.strategies:
                        from engine.backtester import StrategyState
                        init_cash = getattr(getattr(evaluator, "bt_cfg", None), "initial_cash_usd", 10000.0)
                        category = "scalping" if getattr(strat_cfg, "is_scalping", False) else "execution"
                        evaluator.strategies[strat_name] = StrategyState(
                            name=strat_name,
                            execution_type=exec_type,
                            signal_key=strat_cfg.signal_key,
                            cash_usd=init_cash,
                            category=category,
                        )
            else:
                # If disabling, close any open position first
                if hasattr(evaluator, "strategies") and strat_name in evaluator.strategies:
                    if evaluator.strategies[strat_name].is_in_position:
                        evaluator.close_open_positions(
                            runner.book.mid_price,
                            int(time.time() * 1000),
                            reason=f"STRATEGY_DISABLED:{strat_name}",
                        )
                if hasattr(evaluator, "strategy_defs"):
                    evaluator.strategy_defs.pop(strat_name, None)
                if hasattr(evaluator, "strategy_names") and strat_name in evaluator.strategy_names:
                    evaluator.strategy_names.remove(strat_name)

        # Cancel any resting live order for this strategy if disabled
        if hasattr(runner, "live_executor") and runner.live_executor:
            executor = runner.live_executor
            if not req.enabled:
                if executor.active_order and executor.active_order.get("strategy_name") == strat_name:
                    executor.cancel_order(executor.active_order["oid"])

        category = runner.config.strategies.get_strategy_category(strat_name)
        action_verb = "ENABLED" if req.enabled else "DISABLED"
        logger.info(f"Strategy '{strat_name}' ({category}) {action_verb} (Config saved to {runner.config.strategies.filepath})")

        return {
            "status": "ok",
            "strategy": strat_name,
            "enabled": req.enabled,
            "category": category,
            "message": f"Strategy {strat_name} successfully {action_verb.lower()}",
        }

    @app.post("/api/emergency/flatten")
    async def emergency_flatten():
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        now_ms = int(time.time() * 1000)
        mid_px = runner.book.mid_price if hasattr(runner, "book") else 0.0

        # Close all paper positions
        closed_paper = 0
        if hasattr(runner, "evaluator"):
            closed_paper = runner.evaluator.close_open_positions(
                mid_px, now_ms, reason="EMERGENCY_FLATTEN_USER"
            )

        # Cancel live orders and market close live position if live executor is active
        cancelled_live = 0
        closed_live = False
        if hasattr(runner, "live_executor") and runner.live_executor:
            cancelled_live = runner.live_executor.cancel_all_orders()
            if abs(getattr(runner.live_executor, "cached_position", 0.0)) > 1e-6:
                res = runner.live_executor.close_position()
                closed_live = bool(res and res.get("status") == "ok")

        return {
            "status": "ok",
            "message": "Emergency flatten initiated",
            "paper_positions_closed": closed_paper,
            "live_orders_cancelled": cancelled_live,
            "live_position_closed": closed_live,
            "price": mid_px,
        }

    @app.post("/api/config/market_orders")
    @app.post("/api/market_orders/toggle")
    async def toggle_market_orders(req: MarketOrdersToggleRequest):
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        force_mkt = bool(req.enabled)
        slip = float(req.slippage_pct) if req.slippage_pct is not None else None

        # Update strategies configuration
        if hasattr(runner, "config") and hasattr(runner.config, "strategies"):
            runner.config.strategies.set_market_orders(enabled=force_mkt, slippage_pct=slip, save=req.save)
        if hasattr(runner, "config") and hasattr(runner.config, "backtest"):
            runner.config.backtest.force_market_orders = force_mkt
            if slip is not None:
                runner.config.backtest.market_slippage_pct = slip

        # Propagate immediately to live order executor
        if hasattr(runner, "live_executor") and runner.live_executor:
            runner.live_executor.force_market_orders = force_mkt
            if slip is not None:
                runner.live_executor.market_slippage_pct = slip

        # Propagate to evaluator
        if hasattr(runner, "evaluator") and runner.evaluator and hasattr(runner.evaluator, "bt_cfg"):
            runner.evaluator.bt_cfg.force_market_orders = force_mkt
            if slip is not None:
                runner.evaluator.bt_cfg.market_slippage_pct = slip

        action_verb = "ENABLED (Taker IOC)" if force_mkt else "DISABLED (Passive Maker / Smart Taker)"
        cur_slip = getattr(getattr(runner.config.strategies, "live_execution", None), "market_slippage_pct", 0.0005)
        logger.info(f"Forced Market Orders {action_verb} (Slippage: {cur_slip*100:.2f}%, Saved: {req.save})")

        return {
            "status": "ok",
            "force_market_orders": force_mkt,
            "market_slippage_pct": cur_slip,
            "message": f"Forced market orders {action_verb}",
        }

    @app.post("/api/config/order_size")
    async def update_order_size(req: OrderSizeRequest):
        runner = runner_ref()
        if not runner:
            raise HTTPException(status_code=503, detail="Engine runner unavailable")

        raw_size = req.order_size if req.order_size is not None else req.order_size_btc
        if raw_size is None:
            raise HTTPException(status_code=400, detail="Missing order_size or order_size_btc")

        new_size = max(0.0001, float(raw_size))
        if hasattr(runner, "live_executor") and runner.live_executor:
            runner.live_executor.default_order_size_btc = new_size

        return {"status": "ok", "order_size": new_size, "order_size_btc": new_size}

    def _current_session_context() -> Tuple[str, Optional[str], Optional[str]]:
        runner = runner_ref()
        resolved_dir = _resolve_audit_dir(runner, override_audit_dir=audit_dir)
        auditor = getattr(runner, "auditor", None) if runner else None
        raw_sid = getattr(auditor, "session_id", None) if auditor else None
        curr_sid = raw_sid if isinstance(raw_sid, str) and raw_sid else None
        market = getattr(getattr(runner, "config", None), "market", None) if runner else None
        raw_coin = getattr(market, "coin", None) if market else None
        curr_coin = raw_coin if isinstance(raw_coin, str) and raw_coin else None
        return resolved_dir, curr_sid, curr_coin

    @app.get("/api/sessions")
    async def list_sessions(
        coin: Optional[str] = None,
        include_empty: bool = False,
        limit: int = 100,
        search: Optional[str] = None,
    ):
        resolved_dir, curr_sid, curr_coin = _current_session_context()
        result = await asyncio.to_thread(
            _list_sessions_sync,
            resolved_dir,
            coin=coin,
            include_empty=include_empty,
            limit=limit,
            search=search,
            current_session_id=curr_sid,
        )
        result["current_session_id"] = curr_sid
        result["current_coin"] = curr_coin
        return result

    @app.get("/api/sessions/{session_id}")
    async def get_session_detail(
        session_id: str,
        strategy: Optional[str] = None,
        limit: int = 5000,
        offset: int = 0,
    ):
        resolved_dir, curr_sid, _ = _current_session_context()
        return await asyncio.to_thread(
            _load_session_detail_sync,
            resolved_dir,
            session_id,
            strategy=strategy,
            limit=limit,
            offset=offset,
            current_session_id=curr_sid,
        )

    @app.get("/api/sessions/{session_id}/report")
    async def get_session_report(session_id: str):
        resolved_dir, _, _ = _current_session_context()

        def _read_report() -> Dict[str, Any]:
            session_path = _resolve_session_path(resolved_dir, session_id)
            report_file = os.path.join(session_path, "session_audit_report.md")
            if not os.path.isfile(report_file):
                raise HTTPException(status_code=404, detail="Audit report not yet generated for this session")
            with open(report_file, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            return {"session_id": session_id, "markdown": content}

        return await asyncio.to_thread(_read_report)

    @app.get("/api/sessions/{session_id}/export")
    async def export_session_file(session_id: str, kind: str = "trades"):
        if kind not in _ALLOWED_EXPORT_FILES:
            raise HTTPException(status_code=400, detail=f"Invalid export kind '{kind}'")
        filename, media_type = _ALLOWED_EXPORT_FILES[kind]
        resolved_dir, _, _ = _current_session_context()
        session_path = await asyncio.to_thread(_resolve_session_path, resolved_dir, session_id)
        target_file = os.path.join(session_path, filename)
        if not os.path.isfile(target_file):
            raise HTTPException(status_code=404, detail=f"Artifact '{filename}' not found for session '{session_id}'")
        return FileResponse(target_file, media_type=media_type, filename=f"{session_id}_{filename}")

    @app.websocket("/ws/telemetry")
    async def websocket_telemetry_endpoint(ws: WebSocket):
        await broadcaster.connect(ws)
        try:
            while not broadcaster.is_closing:
                try:
                    data = await asyncio.wait_for(ws.receive_text(), timeout=0.5)
                    msg = _fast_loads_text(data)
                    if msg.get("type") == "ping":
                        await ws.send_text(_fast_dumps_text({"type": "pong", "time": time.time()}))
                except asyncio.TimeoutError:
                    if broadcaster.is_closing:
                        break
                except Exception:
                    break
        except (WebSocketDisconnect, asyncio.CancelledError, Exception):
            pass
        finally:
            await broadcaster.disconnect(ws)

    return app


class NonInterferingServer(uvicorn.Server):
    """Custom Uvicorn server that avoids intercepting process-level signals."""

    import contextlib

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class DashboardWebServer:
    """Wrapper that manages Uvicorn lifecycle inside the runner's asyncio loop."""

    def __init__(
        self,
        runner: Any,
        host: str = "127.0.0.1",
        port: int = 8000,
        target_fps: float = 10.0,
        audit_dir: Optional[str] = None,
    ):
        self.runner = runner
        self.host = host
        self.port = port
        self.audit_dir = audit_dir
        self.broadcaster = TelemetryBroadcaster(target_fps=target_fps)
        self.app = create_web_app(lambda: self.runner, self.broadcaster, audit_dir=audit_dir)
        self.server: Optional[uvicorn.Server] = None
        self.server_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Starts Uvicorn server in a background asyncio task."""
        config = uvicorn.Config(
            app=self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
            loop="asyncio",
            lifespan="off",
            timeout_graceful_shutdown=0,
        )
        self.server = NonInterferingServer(config)
        self.server_task = asyncio.create_task(self.server.serve())

    async def stop(self) -> None:
        """Gracefully and promptly shuts down Uvicorn server."""
        if self.server:
            self.server.should_exit = True
            self.server.force_exit = True
        await self.broadcaster.close_all()
        if self.server_task and not self.server_task.done():
            self.server_task.cancel()
            try:
                await asyncio.wait_for(self.server_task, timeout=0.5)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass

    async def emit_telemetry(
        self,
        book: Any,
        trades: Any,
        display_signals: Dict[str, Any],
        evaluator: Any,
        network: str = "Testnet",
    ) -> None:
        """Constructs compact snapshot payload and broadcasts via WebSocket."""
        now = time.time()
        if not self.broadcaster.should_broadcast(now):
            return

        now_ms = int(now * 1000)
        coin = str(
            getattr(book, "coin", None)
            or getattr(trades, "coin", None)
            or (getattr(self.runner, "config", None) and getattr(self.runner.config.market, "coin", None))
            or "BTC"
        ).upper()

        # 1. Market & Depth Snapshot (Top 10 levels)
        bids_data = [[float(l.px), float(l.sz), int(l.n)] for l in getattr(book, "bids", [])[:10]]
        asks_data = [[float(l.px), float(l.sz), int(l.n)] for l in getattr(book, "asks", [])[:10]]

        vpin_val = trades.calculate_vpin(20) if trades else None

        market_data = {
            "coin": coin,
            "network": network,
            "mid_price": round(float(getattr(book, "mid_price", 0.0)), 2),
            "best_bid": round(float(getattr(book, "best_bid", 0.0)), 2),
            "best_ask": round(float(getattr(book, "best_ask", 0.0)), 2),
            "spread": round(float(getattr(book, "spread", 0.0)), 2),
            "spread_bps": round(float(getattr(book, "spread_bps", 0.0)), 2),
            "oracle_price": round(float(getattr(book, "oracle_price", 0.0)), 2),
            "basis_bps": round(float(getattr(book, "basis_bps", 0.0)), 2),
            "funding_rate": float(getattr(book, "funding_rate", 0.0)),
            "open_interest": round(float(getattr(book, "open_interest", 0.0)), 1),
            "cvd": round(float(getattr(trades, "total_cvd", 0.0)), 4),
            "vpin": round(float(vpin_val), 3) if vpin_val is not None else None,
            "updates": getattr(book, "update_count", 0),
            "is_xyz_stock": bool(getattr(getattr(self.runner, "config", None), "market", None) and getattr(self.runner.config.market, "is_xyz_stock", False)),
            "taker_fee_bps": float(getattr(getattr(self.runner, "config", None), "market", None) and getattr(self.runner.config.market, "taker_fee_bps", 4.5) or 4.5),
            "maker_fee_bps": float(getattr(getattr(self.runner, "config", None), "market", None) and getattr(self.runner.config.market, "maker_fee_bps", 1.5) or 1.5),
            "is_warming_up": bool(getattr(self.runner, "is_warming_up", False)),
            "warmup_remaining_secs": round(float(getattr(self.runner, "warmup_remaining_secs", 0.0)), 1),
            "force_market_orders": bool(getattr(getattr(getattr(self.runner, "config", None), "strategies", None), "live_execution", None) and getattr(self.runner.config.strategies.live_execution, "force_market_orders", False)),
            "market_slippage_pct": float(getattr(getattr(getattr(self.runner, "config", None), "strategies", None), "live_execution", None) and getattr(self.runner.config.strategies.live_execution, "market_slippage_pct", 0.0005) or 0.0005),
        }

        # 2. Signals
        signals_data = {}
        for k, v in display_signals.items():
            if hasattr(v, "score"):
                signals_data[k] = round(float(v.score), 4)
            elif isinstance(v, (int, float)):
                signals_data[k] = round(float(v), 4)

        # 3. Strategy Telemetry (Encompasses ALL configured strategies: Core Execution + Scalping)
        strategies_data = {}
        total_realized_pnl = 0.0
        total_unrealized_pnl = 0.0
        total_trades_count = 0

        is_live = bool(getattr(self.runner, "live_orders", False))
        mid_px = float(getattr(book, "mid_price", 0.0))
        runner_obj = self.runner
        all_configured = runner_obj.config.strategies.all_strategies if (runner_obj and hasattr(runner_obj, "config") and hasattr(runner_obj.config, "strategies")) else {}

        # Fallback to evaluator.strategies if runner.config is somehow not available
        if not all_configured and evaluator and hasattr(evaluator, "strategies"):
            all_configured = {name: None for name in evaluator.strategies.keys()}

        # Group live trades by strategy when in live mode
        live_strat_trades: Dict[str, List[Dict[str, Any]]] = {}
        if is_live:
            if getattr(self.runner, "auditor", None) and hasattr(self.runner.auditor, "trades") and self.runner.auditor.trades:
                for t in self.runner.auditor.trades:
                    sn = getattr(t, "strategy_name", "")
                    if sn not in live_strat_trades:
                        live_strat_trades[sn] = []
                    live_strat_trades[sn].append({
                        "net_pnl_usd": float(getattr(t, "net_pnl_usd", 0.0)),
                        "gross_pnl_usd": float(getattr(t, "gross_pnl_usd", 0.0)),
                        "fees_paid_usd": float(getattr(t, "total_fees_usd", 0.0)),
                    })
            elif hasattr(self.runner, "live_executor") and self.runner.live_executor and getattr(self.runner.live_executor, "completed_trades", None):
                for t in self.runner.live_executor.completed_trades:
                    sn = t.get("strategy", "")
                    if sn not in live_strat_trades:
                        live_strat_trades[sn] = []
                    live_strat_trades[sn].append({
                        "net_pnl_usd": float(t.get("net_pnl_usd", 0.0)),
                        "gross_pnl_usd": float(t.get("gross_pnl_usd", 0.0)),
                        "fees_paid_usd": float(t.get("total_fees_usd", 0.0)),
                    })

        for s_name, s_cfg in all_configured.items():
            state = evaluator.strategies.get(s_name) if (evaluator and hasattr(evaluator, "strategies")) else None

            if is_live:
                strat_trades = live_strat_trades.get(s_name, [])
                n_trades = len(strat_trades)
                wins = sum(1 for tr in strat_trades if tr["net_pnl_usd"] > 0)
                win_rate = (wins / n_trades * 100.0) if n_trades > 0 else 0.0
                realized_pnl = sum(tr["net_pnl_usd"] for tr in strat_trades)
                fees_paid = sum(tr["fees_paid_usd"] for tr in strat_trades)
                gross_wins = sum(tr["gross_pnl_usd"] for tr in strat_trades if tr["gross_pnl_usd"] > 0)
                gross_losses = sum(abs(tr["gross_pnl_usd"]) for tr in strat_trades if tr["gross_pnl_usd"] < 0)
                profit_factor = (gross_wins / gross_losses) if gross_losses > 0 else (99.0 if gross_wins > 0 else 0.0)

                cum = 0.0
                peak = 0.0
                max_dd = 0.0
                for tr in strat_trades:
                    cum += tr["net_pnl_usd"]
                    if cum > peak:
                        peak = cum
                    dd = peak - cum
                    if dd > max_dd:
                        max_dd = dd

                in_pos = False
                pos_info = None
                lx = getattr(self.runner, "live_executor", None)
                if lx and abs(getattr(lx, "cached_position", 0.0)) > 1e-6:
                    act_strat = getattr(lx, "position_strategy", None) or getattr(lx, "strategy_name", "")
                    if act_strat == s_name:
                        in_pos = True
                        live_pos = getattr(lx, "cached_position", 0.0)
                        live_entry = getattr(lx, "entry_price", mid_px) or mid_px
                        live_unrealized = live_pos * (mid_px - live_entry) if mid_px > 0 else 0.0
                        live_bps = (live_unrealized / (abs(live_pos) * live_entry)) * 10_000.0 if (abs(live_pos) * live_entry > 0) else 0.0
                        hold_secs = (now_ms - getattr(lx, "entry_time_ms", now_ms)) / 1000.0 if getattr(lx, "entry_time_ms", 0) > 0 else 0.0
                        pos_info = {
                            "side": "LONG" if live_pos > 0 else "SHORT",
                            "size_btc": round(abs(live_pos), 4),
                            "entry_price": round(live_entry, 2),
                            "unrealized_usd": round(live_unrealized, 3),
                            "unrealized_bps": round(live_bps, 1),
                            "stop_price": 0.0,
                            "trailing_active": getattr(lx, "trailing_stop_active", False),
                            "hold_secs": round(hold_secs, 1),
                        }
                        total_unrealized_pnl += live_unrealized

                total_realized_pnl += realized_pnl
                total_trades_count += n_trades
            else:
                perf = evaluator.get_strategy_performance(s_name, mid_px) if (evaluator and hasattr(evaluator, "get_strategy_performance") and state) else {}

                in_pos = bool(state.is_in_position) if state else False
                pos_btc = float(state.position_btc) if state else 0.0
                entry_px = float(state.entry_price) if state else 0.0

                pos_info = None
                if in_pos:
                    unrealized_usd = pos_btc * (mid_px - entry_px)
                    unrealized_bps = (unrealized_usd / (abs(pos_btc) * entry_px)) * 10_000.0 if (abs(pos_btc) * entry_px) > 0 else 0.0
                    hold_secs = (now_ms - state.entry_time_ms) / 1000.0 if state else 0.0
                    pos_info = {
                        "side": "LONG" if pos_btc > 0 else "SHORT",
                        "size_btc": round(abs(pos_btc), 4),
                        "entry_price": round(entry_px, 2),
                        "unrealized_usd": round(unrealized_usd, 3),
                        "unrealized_bps": round(unrealized_bps, 1),
                        "stop_price": round(float(state.stop_price), 2),
                        "trailing_active": getattr(state, "trailing_stop_active", False),
                        "hold_secs": round(hold_secs, 1),
                    }
                    total_unrealized_pnl += unrealized_usd

                realized_pnl = float(perf.get("realized_pnl_usd", 0.0))
                total_realized_pnl += realized_pnl
                total_trades_count += int(perf.get("trades", 0))
                n_trades = perf.get("trades", 0)
                win_rate = float(perf.get("win_rate_pct", 0.0))
                profit_factor = float(perf.get("profit_factor", 0.0))
                fees_paid = float(perf.get("fees_paid_usd", 0.0))
                max_dd = float(perf.get("max_drawdown_usd", 0.0))

            category = "scalping" if (s_cfg and getattr(s_cfg, "is_scalping", False)) else "execution"
            if state and hasattr(state, "category"):
                category = state.category

            is_enabled = bool(s_cfg.enabled) if s_cfg else (s_name in getattr(evaluator, "strategy_names", []))

            strategies_data[s_name] = {
                "enabled": is_enabled,
                "category": category,
                "in_position": in_pos,
                "position": pos_info,
                "trades": n_trades,
                "win_rate": round(win_rate, 1),
                "profit_factor": round(profit_factor, 2),
                "realized_pnl": round(realized_pnl, 2),
                "fees_paid": round(fees_paid, 3),
                "drawdown": round(max_dd, 2),
                "signal_key": getattr(s_cfg, "signal_key", "CompositeAlpha") if s_cfg else getattr(state, "signal_key", "CompositeAlpha"),
                "entry_threshold": getattr(s_cfg, "entry_threshold", 0.8) if s_cfg else 0.8,
                "execution_style": getattr(s_cfg, "execution_type", "MAKER") if s_cfg else getattr(state, "execution_type", "MAKER"),
            }

        # 4. Recent Closed Trades (last 15)
        is_live = bool(getattr(self.runner, "live_orders", False))
        recent_trades = []
        if is_live and getattr(self.runner, "auditor", None) and hasattr(self.runner.auditor, "trades") and self.runner.auditor.trades:
            for t in reversed(self.runner.auditor.trades[-15:]):
                recent_trades.append({
                    "strategy": t.strategy_name,
                    "side": t.side,
                    "size_btc": round(float(t.size_btc), 4),
                    "size": round(float(t.size_btc), 4),
                    "coin": getattr(t, "coin", coin),
                    "entry_price": round(float(t.entry_price), 2),
                    "exit_price": round(float(t.exit_price), 2),
                    "net_pnl": round(float(t.net_pnl_usd), 2),
                    "return_bps": round(float(t.return_bps), 1),
                    "exit_reason": t.exit_reason,
                    "duration_s": round(t.holding_time_secs, 1),
                    "exit_time": t.exit_time_iso.split("T")[-1] if "T" in t.exit_time_iso else t.exit_time_iso,
                    "is_live": True,
                })
        elif is_live and hasattr(self.runner, "live_executor") and self.runner.live_executor and getattr(self.runner.live_executor, "completed_trades", None):
            for t in reversed(self.runner.live_executor.completed_trades[-15:]):
                dur_s = max(0.0, (t["exit_time_ms"] - t["entry_time_ms"]) / 1000.0)
                recent_trades.append({
                    "strategy": t["strategy"],
                    "side": t["side"],
                    "size_btc": round(float(t["size_btc"]), 4),
                    "size": round(float(t["size_btc"]), 4),
                    "coin": coin,
                    "entry_price": round(float(t["entry_price"]), 2),
                    "exit_price": round(float(t["exit_price"]), 2),
                    "net_pnl": round(float(t["net_pnl_usd"]), 2),
                    "return_bps": round(float(t["return_bps"]), 1),
                    "exit_reason": t["exit_reason"],
                    "duration_s": round(dur_s, 1),
                    "exit_time": time.strftime("%H:%M:%S", time.localtime(t["exit_time_ms"] / 1000.0)),
                    "is_live": True,
                })
        elif not is_live and evaluator and hasattr(evaluator, "strategies"):
            all_closed = []
            for s_name, state in evaluator.strategies.items():
                for t in getattr(state, "trades", []):
                    all_closed.append(t)
            all_closed.sort(key=lambda t: t.exit_time_ms, reverse=True)
            for t in all_closed[:15]:
                recent_trades.append({
                    "strategy": t.strategy_name,
                    "side": t.side,
                    "size_btc": round(float(t.size_btc), 4),
                    "size": round(float(t.size_btc), 4),
                    "coin": coin,
                    "entry_price": round(float(t.entry_price), 2),
                    "exit_price": round(float(t.exit_price), 2),
                    "net_pnl": round(float(t.net_pnl_usd), 2),
                    "return_bps": round(float(t.return_bps), 1),
                    "exit_reason": t.exit_reason,
                    "duration_s": round((t.exit_time_ms - t.entry_time_ms) / 1000.0, 1),
                    "exit_time": time.strftime("%H:%M:%S", time.localtime(t.exit_time_ms / 1000.0)),
                    "is_live": False,
                })

        # 5. Live Exchange Position (if running in live orders mode)
        live_position_data = None
        if hasattr(self.runner, "live_executor") and self.runner.live_executor:
            lx = self.runner.live_executor
            live_pos = getattr(lx, "cached_position", 0.0)
            in_pos = abs(live_pos) > 1e-6
            live_entry = getattr(lx, "entry_price", mid_px) or mid_px
            live_unrealized = live_pos * (mid_px - live_entry) if (mid_px > 0 and in_pos) else 0.0
            live_bps = (live_unrealized / (abs(live_pos) * live_entry)) * 10_000.0 if (abs(live_pos) * live_entry > 0 and in_pos) else 0.0
            live_position_data = {
                "coin": getattr(lx, "coin", coin),
                "in_position": in_pos,
                "side": ("LONG" if live_pos > 0 else "SHORT") if in_pos else "FLAT",
                "size": round(abs(live_pos), 4),
                "entry_price": round(live_entry, 2),
                "unrealized_usd": round(live_unrealized, 2),
                "unrealized_bps": round(live_bps, 1),
                "active_strategy": getattr(lx, "position_strategy", None) or getattr(lx, "strategy_name", "LiveExecution"),
                "account_value": round(getattr(lx, "account_value", 0.0), 2),
                "initial_account_value": round(getattr(lx, "initial_account_value", 0.0), 2),
                "session_realized_pnl": round(total_realized_pnl, 2),
                "available_margin": round(getattr(lx, "available_margin", 0.0), 2),
            }

            # Sync active strategy live position in strategies_data
            act_strat = live_position_data.get("active_strategy")
            if act_strat and act_strat in strategies_data and in_pos:
                strategies_data[act_strat]["in_position"] = True
                strategies_data[act_strat]["position"] = {
                    "side": live_position_data["side"],
                    "size_btc": live_position_data["size"],
                    "entry_price": live_position_data["entry_price"],
                    "unrealized_usd": live_position_data["unrealized_usd"],
                    "unrealized_bps": live_position_data["unrealized_bps"],
                    "stop_price": 0.0,
                    "trailing_active": getattr(lx, "trailing_stop_active", False),
                    "hold_secs": round((now_ms - getattr(lx, "entry_time_ms", now_ms)) / 1000.0, 1) if getattr(lx, "entry_time_ms", 0) > 0 else 0.0,
                }

            if lx and getattr(lx, "active_order", None):
                ao = lx.active_order
                live_position_data["resting_order"] = {
                    "side": "BUY" if ao.get("is_buy") else "SELL",
                    "price": ao.get("price", 0.0),
                    "size": ao.get("size", 0.0),
                    "strategy": ao.get("strategy_name", ""),
                    "is_bracket": ao.get("is_bracket", False),
                }

        real_acct_val = round(getattr(self.runner.live_executor, "account_value", 0.0), 2) if (hasattr(self.runner, "live_executor") and self.runner.live_executor) else 0.0
        real_acct_delta = round(getattr(self.runner.live_executor, "account_equity_delta", 0.0), 2) if (hasattr(self.runner, "live_executor") and self.runner.live_executor) else 0.0

        portfolio_payload = {
            "total_realized_pnl": round(total_realized_pnl, 2),
            "total_unrealized_pnl": round(total_unrealized_pnl, 2),
            "total_pnl": round(total_realized_pnl + total_unrealized_pnl, 2),
            "total_trades": total_trades_count,
            "real_account_value": real_acct_val,
            "real_account_pnl": real_acct_delta,
            "is_live": is_live,
        }

        snapshot = {
            "timestamp": now_ms,
            "market": market_data,
            "book": {
                "bids": bids_data,
                "asks": asks_data,
            },
            "signals": signals_data,
            "strategies": strategies_data,
            "portfolio": portfolio_payload,
            "recent_trades": recent_trades,
            "live_position": live_position_data,
            "is_live_orders": getattr(self.runner, "live_orders", False),
            "is_scalping_mode": (
                getattr(self.runner.config.strategies, "is_scalping_mode_active", False)
                if hasattr(self.runner, "config") and hasattr(self.runner.config, "strategies")
                else False
            ),
            "force_market_orders": (
                getattr(self.runner.config.strategies.live_execution, "force_market_orders", False)
                if hasattr(self.runner, "config") and hasattr(self.runner.config, "strategies") and hasattr(self.runner.config.strategies, "live_execution")
                else False
            ),
            "market_slippage_pct": (
                getattr(self.runner.config.strategies.live_execution, "market_slippage_pct", 0.0005)
                if hasattr(self.runner, "config") and hasattr(self.runner.config, "strategies") and hasattr(self.runner.config.strategies, "live_execution")
                else 0.0005
            ),
            "program_name": (
                getattr(self.runner.config.strategies, "program_name", "unified")
                if hasattr(self.runner, "config") and hasattr(self.runner.config, "strategies")
                else "unified"
            ),
        }

        await self.broadcaster.broadcast_snapshot(snapshot)


def create_viewer_app(audit_dir: str = "audits") -> FastAPI:
    """Creates a standalone FastAPI app serving only the Previous Sessions Viewer without starting any trading runner."""
    return create_web_app(
        runner_ref=lambda: None,
        broadcaster=TelemetryBroadcaster(target_fps=10.0),
        audit_dir=audit_dir,
        viewer_only=True,
    )


def run_session_viewer_server(
    host: str = "127.0.0.1",
    port: int = 8050,
    audit_dir: str = "audits",
    open_browser: bool = True,
) -> None:
    """Launches the standalone Previous Sessions Viewer web server with zero exchange or trading engine startup."""
    import threading
    import webbrowser

    resolved_dir = os.path.abspath(audit_dir)
    app = create_viewer_app(audit_dir=audit_dir)
    display_host = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    url = f"http://{display_host}:{port}"

    print(f"\nHyperliquid L2 Engine — Standalone Session Viewer")
    print(f"  Audit Directory : {resolved_dir}")
    print(f"  Dashboard URL   : {url}")
    print(f"  Press Ctrl+C to stop.\n")

    timer: Optional[threading.Timer] = None
    if open_browser:
        timer = threading.Timer(0.6, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()

    try:
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
        )
    except KeyboardInterrupt:
        pass
    finally:
        if timer is not None:
            timer.cancel()


def build_viewer_parser():
    """Builds CLI argument parser for the standalone Previous Sessions Viewer."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Hyperliquid L2 Microstructure Alpha Engine — Standalone Session Viewer"
    )
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8050, help="Web UI port (default: 8050)")
    parser.add_argument("--audit-dir", type=str, default="audits", help="Audit sessions directory (default: audits)")
    parser.add_argument("--open-browser", dest="open_browser", action="store_true", default=True, help="Open browser automatically (default: enabled)")
    parser.add_argument("--no-browser", dest="open_browser", action="store_false", help="Do not open browser automatically")
    return parser


def main_viewer() -> None:
    """CLI entrypoint for standalone Previous Sessions Viewer."""
    args = build_viewer_parser().parse_args()
    run_session_viewer_server(
        host=args.host,
        port=args.port,
        audit_dir=args.audit_dir,
        open_browser=args.open_browser,
    )


if __name__ == "__main__":
    main_viewer()
