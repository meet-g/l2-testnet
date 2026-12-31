"""Ensemble Composite Alpha Signal combining multi-factor L2 microstructure predictors."""

from typing import Dict, List, Optional

from core.orderbook import OrderBook
from core.trade_stream import TradeManager
from signals.absorption import AbsorptionSignal
from signals.adaptive_alpha import AdaptiveAlphaSignal
from signals.base import BaseSignal, SignalResult
from signals.dynamic_spread import DynamicSpreadSignal
from signals.instant_fill import InstantFillSignal
from signals.microprice import MicroPriceSignal
from signals.momentum_expansion import MomentumExpansionSignal
from signals.convexity_cascade import ConvexityCascadeSignal
from signals.hedged_convexity import HedgedConvexitySignal
from signals.queue_replenishment import QueueReplenishmentSignal
from signals.stock_microstructure import StockMicrostructureSignal
from signals.qdap import QDAPSignal
from signals.sweep import SweepSignal
from signals.voi import VOISignal
from signals.wobi import WOBISignal
from signals.vpin import VPINSignal


class CompositeAlphaSignal(BaseSignal):
    """Ensemble Alpha Model combining all L2 microstructure indicators.
    
    Dynamically conditions factor weights based on the volatility and toxicity regime:
    1. Low-Volatility / Normal Regime:
       - Higher weight on static book imbalance (WOBI) and MicroPrice.
    2. High-Toxicity Regime (Surging VPIN):
       - Shifts weight to VOI, CVD Absorption, and aggressive flow direction.
    """

    def __init__(
        self,
        name: str = "CompositeAlpha",
        w_wobi: float = 0.25,
        w_voi: float = 0.25,
        w_microprice: float = 0.20,
        w_absorption: float = 0.15,
        w_vpin: float = 0.15,
        w_qdap: float = 0.20,
        enabled_signals: Optional[Dict[str, bool]] = None,
    ):
        super().__init__(name)
        self.w_wobi = w_wobi
        self.w_voi = w_voi
        self.w_microprice = w_microprice
        self.w_absorption = w_absorption
        self.w_vpin = w_vpin
        self.w_qdap = w_qdap
        self.enabled_signals = enabled_signals or {}
        self._enabled_signals_cache: Dict[str, bool] = {
            sig: self.enabled_signals.get(sig, True)
            for sig in [
                "WOBI", "VOI", "MicroPrice", "VPIN", "Absorption", "Sweep",
                "AdaptiveML", "QDAP", "MomentumExpansion", "ConvexityCascade",
                "HedgedConvexity", "QueueReplenishment", "InstantFill", "DynamicSpread", "StockMicrostructure"
            ]
        }

        # Sub-signal components
        self.signal_wobi = WOBISignal()
        self.signal_voi = VOISignal()
        self.signal_microprice = MicroPriceSignal()
        self.signal_vpin = VPINSignal()
        self.signal_absorption = AbsorptionSignal()
        self.signal_sweep = SweepSignal()
        self.signal_adaptive = AdaptiveAlphaSignal() if self.is_enabled("AdaptiveML") else None
        self.signal_qdap = QDAPSignal()
        self.signal_mom = MomentumExpansionSignal()
        self.signal_convexity = ConvexityCascadeSignal()
        self.signal_hedged = HedgedConvexitySignal()
        self.signal_queue_replenishment = QueueReplenishmentSignal()
        self.signal_queue_rep = self.signal_queue_replenishment
        self.signal_instant_fill = InstantFillSignal()
        self.signal_dynamic_spread = DynamicSpreadSignal()
        self.signal_stock_micro = StockMicrostructureSignal()

        # Share stateless/bucket-cached VPIN calculator across sub-signals to avoid 5x redundant compute
        self.signal_mom.vpin = self.signal_vpin
        self.signal_convexity.vpin_signal = self.signal_vpin
        self.signal_hedged.vpin_signal = self.signal_vpin
        self.signal_queue_replenishment.vpin_signal = self.signal_vpin

        self._sub_signal_map: Dict[str, BaseSignal] = {
            "WOBI": self.signal_wobi,
            "VOI": self.signal_voi,
            "MicroPrice": self.signal_microprice,
            "VPIN": self.signal_vpin,
            "Absorption": self.signal_absorption,
            "Sweep": self.signal_sweep,
            "QDAP": self.signal_qdap,
            "MomentumExpansion": self.signal_mom,
            "ConvexityCascade": self.signal_convexity,
            "HedgedConvexity": self.signal_hedged,
            "QueueReplenishment": self.signal_queue_replenishment,
            "InstantFill": self.signal_instant_fill,
            "DynamicSpread": self.signal_dynamic_spread,
            "StockMicrostructure": self.signal_stock_micro,
        }

    def compute_single(
        self,
        sig_key: str,
        book: OrderBook,
        trades: TradeManager,
        timestamp_ms: Optional[int] = None,
    ) -> Optional[SignalResult]:
        """Fast-path single sub-signal evaluation (<25us) for live order execution priority."""
        if sig_key == "CompositeAlpha":
            return None
        if not self.is_enabled(sig_key):
            now_ms = timestamp_ms or book.last_update_time_ms
            return SignalResult(sig_key, 0.0, 0.0, 0.0, now_ms, {"enabled": False})
        now_ms = timestamp_ms or book.last_update_time_ms
        if sig_key == "AdaptiveML":
            if self.signal_adaptive is None:
                self.signal_adaptive = AdaptiveAlphaSignal()
            res = self.signal_adaptive.compute(book, trades, now_ms)
            res.metadata["enabled"] = True
            return res
        sig_obj = self._sub_signal_map.get(sig_key)
        if sig_obj is None:
            return None
        res = sig_obj.compute(book, trades, now_ms)
        res.metadata["enabled"] = True
        return res

    def is_enabled(self, sig_name: str) -> bool:
        """Returns True if the signal is enabled in configuration."""
        val = self._enabled_signals_cache.get(sig_name)
        if val is None:
            val = self.enabled_signals.get(sig_name, True)
            self._enabled_signals_cache[sig_name] = val
        return val

    def compute(
        self,
        book: OrderBook,
        trades: TradeManager,
        timestamp_ms: Optional[int] = None,
        precomputed_single: Optional[Dict[str, SignalResult]] = None,
    ) -> SignalResult:
        now_ms = timestamp_ms or book.last_update_time_ms
        pre = precomputed_single or {}

        en_wobi = self.is_enabled("WOBI")
        en_voi = self.is_enabled("VOI")
        en_mp = self.is_enabled("MicroPrice")
        en_vpin = self.is_enabled("VPIN")
        en_abs = self.is_enabled("Absorption")
        en_sweep = self.is_enabled("Sweep")
        en_adaptive = self.is_enabled("AdaptiveML")
        en_qdap = self.is_enabled("QDAP")
        en_mom = self.is_enabled("MomentumExpansion")
        en_convexity = self.is_enabled("ConvexityCascade")
        en_hedged = self.is_enabled("HedgedConvexity")
        en_qr = self.is_enabled("QueueReplenishment")
        en_instant_fill = self.is_enabled("InstantFill")
        en_dynamic_spread = self.is_enabled("DynamicSpread")
        en_stock_micro = self.is_enabled("StockMicrostructure")

        res_wobi = pre["WOBI"] if "WOBI" in pre else (self.signal_wobi.compute(book, trades, now_ms) if en_wobi else SignalResult("WOBI", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_voi = pre["VOI"] if "VOI" in pre else (self.signal_voi.compute(book, trades, now_ms) if en_voi else SignalResult("VOI", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_mp = pre["MicroPrice"] if "MicroPrice" in pre else (self.signal_microprice.compute(book, trades, now_ms) if en_mp else SignalResult("MicroPrice", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_vpin = pre["VPIN"] if "VPIN" in pre else (self.signal_vpin.compute(book, trades, now_ms) if en_vpin else SignalResult("VPIN", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_abs = pre["Absorption"] if "Absorption" in pre else (self.signal_absorption.compute(book, trades, now_ms) if en_abs else SignalResult("Absorption", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_sweep = pre["Sweep"] if "Sweep" in pre else (self.signal_sweep.compute(book, trades, now_ms) if en_sweep else SignalResult("Sweep", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))

        # Attach enabled state before passing precomputed base signals into AdaptiveML
        res_wobi.metadata["enabled"] = en_wobi
        res_voi.metadata["enabled"] = en_voi
        res_mp.metadata["enabled"] = en_mp
        res_vpin.metadata["enabled"] = en_vpin
        res_abs.metadata["enabled"] = en_abs
        res_sweep.metadata["enabled"] = en_sweep

        if "AdaptiveML" in pre:
            res_adaptive = pre["AdaptiveML"]
        elif en_adaptive:
            if self.signal_adaptive is None:
                self.signal_adaptive = AdaptiveAlphaSignal()
            res_adaptive = self.signal_adaptive.compute(
                book,
                trades,
                now_ms,
                precomputed={
                    "WOBI": res_wobi,
                    "VOI": res_voi,
                    "MicroPrice": res_mp,
                    "VPIN": res_vpin,
                    "Absorption": res_abs,
                },
            )
        else:
            res_adaptive = SignalResult("AdaptiveML", 0.0, 0.0, 0.0, now_ms, {"enabled": False})

        res_qdap = pre["QDAP"] if "QDAP" in pre else (self.signal_qdap.compute(book, trades, now_ms) if en_qdap else SignalResult("QDAP", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_mom = pre["MomentumExpansion"] if "MomentumExpansion" in pre else (self.signal_mom.compute(book, trades, now_ms) if en_mom else SignalResult("MomentumExpansion", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_convexity = pre["ConvexityCascade"] if "ConvexityCascade" in pre else (self.signal_convexity.compute(book, trades, now_ms) if en_convexity else SignalResult("ConvexityCascade", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_hedged = pre["HedgedConvexity"] if "HedgedConvexity" in pre else (self.signal_hedged.compute(book, trades, now_ms) if en_hedged else SignalResult("HedgedConvexity", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_qr = pre["QueueReplenishment"] if "QueueReplenishment" in pre else (self.signal_queue_replenishment.compute(book, trades, now_ms) if en_qr else SignalResult("QueueReplenishment", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_instant_fill = pre["InstantFill"] if "InstantFill" in pre else (self.signal_instant_fill.compute(book, trades, now_ms) if en_instant_fill else SignalResult("InstantFill", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_dynamic_spread = pre["DynamicSpread"] if "DynamicSpread" in pre else (self.signal_dynamic_spread.compute(book, trades, now_ms) if en_dynamic_spread else SignalResult("DynamicSpread", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))
        res_stock_micro = pre["StockMicrostructure"] if "StockMicrostructure" in pre else (self.signal_stock_micro.compute(book, trades, now_ms) if en_stock_micro else SignalResult("StockMicrostructure", 0.0, 0.0, 0.0, now_ms, {"enabled": False}))

        res_adaptive.metadata["enabled"] = en_adaptive
        res_qdap.metadata["enabled"] = en_qdap
        res_mom.metadata["enabled"] = en_mom
        res_convexity.metadata["enabled"] = en_convexity
        res_hedged.metadata["enabled"] = en_hedged
        res_qr.metadata["enabled"] = en_qr
        res_instant_fill.metadata["enabled"] = en_instant_fill
        res_dynamic_spread.metadata["enabled"] = en_dynamic_spread
        res_stock_micro.metadata["enabled"] = en_stock_micro

        # Detect regime
        is_toxic = res_vpin.metadata.get("is_toxic", False) and en_vpin
        regime = "NORMAL"

        if is_toxic:
            regime = "TOXIC_EXPANSION"
            # In toxic flow, static book quotes are unreliable
            # Shift weight toward VOI, VPIN direction, and Absorption
            adj_wobi = 0.10 if en_wobi else 0.0
            adj_voi = 0.30 if en_voi else 0.0
            adj_mp = 0.10 if en_mp else 0.0
            adj_abs = 0.25 if en_abs else 0.0
            adj_vpin = 0.15 if en_vpin else 0.0
            adj_qdap = 0.10 if en_qdap else 0.0
        else:
            adj_wobi = self.w_wobi if en_wobi else 0.0
            adj_voi = self.w_voi if en_voi else 0.0
            adj_mp = self.w_microprice if en_mp else 0.0
            adj_abs = self.w_absorption if en_abs else 0.0
            adj_vpin = self.w_vpin if en_vpin else 0.0
            adj_qdap = self.w_qdap if en_qdap else 0.0

        total_weight = adj_wobi + adj_voi + adj_mp + adj_abs + adj_vpin + adj_qdap

        if total_weight > 0:
            composite_score = (
                adj_wobi * res_wobi.score
                + adj_voi * res_voi.score
                + adj_mp * res_mp.score
                + adj_abs * res_abs.score
                + adj_vpin * res_vpin.score
                + adj_qdap * res_qdap.score
            ) / total_weight
        else:
            composite_score = 0.0

        # Overlay sweep kick if active and enabled
        if en_sweep and abs(res_sweep.score) > 0.3:
            composite_score = 0.7 * composite_score + 0.3 * res_sweep.score

        # Bound [-1.0, 1.0]
        composite_score = max(-1.0, min(1.0, composite_score))

        # Overall confidence across enabled signals
        enabled_confs = [
            res.confidence for enabled, res in [
                (en_wobi, res_wobi),
                (en_voi, res_voi),
                (en_mp, res_mp),
                (en_abs, res_abs),
                (en_vpin, res_vpin),
                (en_qdap, res_qdap),
            ] if enabled
        ]
        avg_confidence = (sum(enabled_confs) / len(enabled_confs)) if enabled_confs else 0.5

        return SignalResult(
            name=self.name,
            score=composite_score,
            raw_value=composite_score,
            confidence=avg_confidence,
            timestamp_ms=now_ms,
            metadata={
                "regime": regime,
                "sub_signals": {
                    "WOBI": res_wobi,
                    "VOI": res_voi,
                    "MicroPrice": res_mp,
                    "VPIN": res_vpin,
                    "Absorption": res_abs,
                    "Sweep": res_sweep,
                    "AdaptiveML": res_adaptive,
                    "QDAP": res_qdap,
                    "MomentumExpansion": res_mom,
                    "ConvexityCascade": res_convexity,
                    "HedgedConvexity": res_hedged,
                    "QueueReplenishment": res_qr,
                    "InstantFill": res_instant_fill,
                    "DynamicSpread": res_dynamic_spread,
                    "StockMicrostructure": res_stock_micro,
                },
            },
        )
