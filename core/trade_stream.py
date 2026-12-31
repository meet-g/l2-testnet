"""Real-time trade stream processor, volume delta (CVD) tracking, and VPIN bucketizer."""

import bisect
from collections import deque
from dataclasses import dataclass
import time
from typing import Any, Deque, Dict, List, Optional, Tuple


@dataclass(slots=True)
class Trade:
    timestamp_ms: int
    price: float
    size: float
    side: str  # 'B' for aggressive buy (hits ask), 'A' for aggressive sell (hits bid)
    tid: int = 0
    hash: str = ""

    @property
    def is_buy(self) -> bool:
        return self.side == "B"

    @property
    def signed_size(self) -> float:
        return self.size if self.side == "B" else -self.size

    @property
    def notional(self) -> float:
        return self.price * self.size


@dataclass(slots=True)
class VolumeBucket:
    bucket_idx: int
    target_vol: float
    buy_vol: float = 0.0
    sell_vol: float = 0.0
    start_time_ms: int = 0
    end_time_ms: int = 0
    start_price: float = 0.0
    end_price: float = 0.0

    @property
    def total_vol(self) -> float:
        return self.buy_vol + self.sell_vol

    @property
    def abs_imbalance(self) -> float:
        return abs(self.buy_vol - self.sell_vol)

    @property
    def is_full(self) -> bool:
        return self.total_vol >= self.target_vol - 1e-7


class TradeManager:
    """Processes incoming trade ticks from Hyperliquid WS/REST.
    
    Maintains:
    - Recent tick history with millisecond timestamps
    - Rolling Cumulative Volume Delta (CVD) across multiple time horizons
    - Discrete fixed-volume buckets for Easley-Lopez de Prado-O'Hara VPIN calculation
    - Large trade burst / aggressive sweep detection
    """

    def __init__(
        self,
        coin: str = "BTC",
        max_trades: int = 5000,
        vpin_bucket_size_btc: float = 5.0,
        max_vpin_buckets: int = 100,
    ):
        self.coin = coin
        self.max_trades = max_trades
        self.vpin_bucket_size = vpin_bucket_size_btc
        self.max_vpin_buckets = max_vpin_buckets

        self.trades: Deque[Trade] = deque(maxlen=max_trades)
        self.total_cvd: float = 0.0
        self.total_volume: float = 0.0
        self.last_trade_time_ms: int = 0
        self.last_price: float = 0.0
        self._cvd_cache: Dict[Any, Tuple[int, Tuple[float, float, float]]] = {}

        # O(log N) prefix-sum arrays synchronized with self.trades
        self._ts_arr: List[int] = []
        self._buy_prefix: List[float] = [0.0]
        self._sell_prefix: List[float] = [0.0]
        self._arr_head: int = 0
        self._monotonic_ts: bool = True
        self._synced_last_trade: Optional[Trade] = None

        # VPIN Volume bucket tracking + O(1) prefix-sum arrays
        self.completed_buckets: Deque[VolumeBucket] = deque(maxlen=max_vpin_buckets)
        self._bkt_abs_prefix: List[float] = [0.0]
        self._bkt_signed_prefix: List[float] = [0.0]
        self._bkt_vol_prefix: List[float] = [0.0]
        self._bkt_head: int = 0
        self._synced_last_bucket: Optional[VolumeBucket] = None
        self.current_bucket: VolumeBucket = VolumeBucket(
            bucket_idx=0,
            target_vol=self.vpin_bucket_size,
            start_time_ms=int(time.time() * 1000),
        )

    def process_raw_trades(self, raw_trades: List[Dict[str, Any]]) -> List[Trade]:
        """Parses and ingests a list of raw trade dicts from Hyperliquid."""
        new_trades: List[Trade] = []
        _Trade = Trade
        _float = float
        _int = int
        _str = str
        append_new = new_trades.append
        add_trade = self._add_trade
        fallback_ms = 0
        for r in raw_trades:
            try:
                raw_t = r.get("time")
                if raw_t is None:
                    if fallback_ms == 0:
                        fallback_ms = _int(time.time() * 1000)
                    t_ms = fallback_ms
                else:
                    t_ms = _int(raw_t)
                side_raw = r["side"]
                side_val = side_raw if side_raw in ("B", "A") else _str(side_raw).upper()
                t = _Trade(
                    timestamp_ms=t_ms,
                    price=_float(r["px"]),
                    size=_float(r["sz"]),
                    side=side_val,
                    tid=_int(r.get("tid", 0)),
                    hash=_str(r.get("hash", "")),
                )
                add_trade(t)
                append_new(t)
            except (ValueError, KeyError):
                continue
        return new_trades

    def _rebuild_trade_prefix_arrays(self) -> None:
        """Rebuilds monotonic prefix-sum arrays from self.trades (e.g. after direct test mutation or compaction)."""
        ts_arr: List[int] = []
        buy_p: List[float] = [0.0]
        sell_p: List[float] = [0.0]
        b_acc = 0.0
        s_acc = 0.0
        prev_t = -1
        mono = True
        for tr in self.trades:
            t_ms = tr.timestamp_ms
            if t_ms < prev_t:
                mono = False
            prev_t = t_ms
            ts_arr.append(t_ms)
            if tr.side == "B":
                b_acc += tr.size
            else:
                s_acc += tr.size
            buy_p.append(b_acc)
            sell_p.append(s_acc)
        self._ts_arr = ts_arr
        self._buy_prefix = buy_p
        self._sell_prefix = sell_p
        self._arr_head = 0
        self._monotonic_ts = mono
        self._synced_last_trade = self.trades[-1] if self.trades else None

    def _add_trade(self, trade: Trade) -> None:
        # Check if external code mutated self.trades directly before this call
        cur_len = len(self.trades)
        active_prefix_len = len(self._ts_arr) - self._arr_head
        if cur_len != active_prefix_len or (cur_len > 0 and self.trades[-1] is not self._synced_last_trade):
            self.trades.append(trade)
            self._rebuild_trade_prefix_arrays()
        else:
            self.trades.append(trade)
            t_ms = trade.timestamp_ms
            if self._ts_arr and t_ms < self._ts_arr[-1]:
                self._monotonic_ts = False
            self._ts_arr.append(t_ms)
            sz = trade.size
            if trade.side == "B":
                self._buy_prefix.append(self._buy_prefix[-1] + sz)
                self._sell_prefix.append(self._sell_prefix[-1])
            else:
                self._buy_prefix.append(self._buy_prefix[-1])
                self._sell_prefix.append(self._sell_prefix[-1] + sz)
            if (len(self._ts_arr) - self._arr_head) > self.max_trades:
                self._arr_head += 1
            if self._arr_head >= 4096:
                self._rebuild_trade_prefix_arrays()
            else:
                self._synced_last_trade = trade

        self.last_trade_time_ms = trade.timestamp_ms
        self.last_price = trade.price
        self.total_cvd += (trade.size if trade.side == "B" else -trade.size)
        self.total_volume += trade.size
        self._cvd_cache.clear()

        # Ingest into VPIN volume buckets
        self._ingest_vpin_volume(trade)

    def _ingest_vpin_volume(self, trade: Trade) -> None:
        """Splits trade volume into constant-volume buckets for VPIN."""
        remaining_vol = trade.size
        is_buy = trade.is_buy
        t_ms = trade.timestamp_ms
        px = trade.price

        while remaining_vol > 1e-8:
            if self.current_bucket.start_price == 0.0:
                self.current_bucket.start_price = px
                self.current_bucket.start_time_ms = t_ms

            needed = self.current_bucket.target_vol - self.current_bucket.total_vol

            if remaining_vol <= needed + 1e-8:
                if is_buy:
                    self.current_bucket.buy_vol += remaining_vol
                else:
                    self.current_bucket.sell_vol += remaining_vol

                self.current_bucket.end_price = px
                self.current_bucket.end_time_ms = t_ms
                remaining_vol = 0.0
            else:
                # Fill the current bucket completely
                if is_buy:
                    self.current_bucket.buy_vol += needed
                else:
                    self.current_bucket.sell_vol += needed

                self.current_bucket.end_price = px
                self.current_bucket.end_time_ms = t_ms
                remaining_vol -= needed

                # Archive completed bucket with O(1) prefix-sum tracking
                done_bkt = self.current_bucket
                bkt_len = len(self.completed_buckets)
                active_bkt_len = len(self._bkt_vol_prefix) - 1 - self._bkt_head
                self.completed_buckets.append(done_bkt)
                if bkt_len != active_bkt_len or (bkt_len > 0 and self.completed_buckets[-2] is not self._synced_last_bucket):
                    self._rebuild_bucket_prefixes()
                else:
                    bv = done_bkt.buy_vol
                    sv = done_bkt.sell_vol
                    self._bkt_abs_prefix.append(self._bkt_abs_prefix[-1] + abs(bv - sv))
                    self._bkt_signed_prefix.append(self._bkt_signed_prefix[-1] + (bv - sv))
                    self._bkt_vol_prefix.append(self._bkt_vol_prefix[-1] + (bv + sv))
                    if (len(self._bkt_vol_prefix) - 1 - self._bkt_head) > self.max_vpin_buckets:
                        self._bkt_head += 1
                    if self._bkt_head >= 1024:
                        self._rebuild_bucket_prefixes()
                    else:
                        self._synced_last_bucket = done_bkt

                # Initialize next bucket
                new_idx = done_bkt.bucket_idx + 1
                self.current_bucket = VolumeBucket(
                    bucket_idx=new_idx,
                    target_vol=self.vpin_bucket_size * self.notional_scale,
                    start_time_ms=t_ms,
                    start_price=px,
                )

    def _rebuild_bucket_prefixes(self) -> None:
        abs_p: List[float] = [0.0]
        sig_p: List[float] = [0.0]
        vol_p: List[float] = [0.0]
        a_acc = 0.0
        s_acc = 0.0
        v_acc = 0.0
        for b in self.completed_buckets:
            bv = b.buy_vol
            sv = b.sell_vol
            a_acc += abs(bv - sv)
            s_acc += (bv - sv)
            v_acc += (bv + sv)
            abs_p.append(a_acc)
            sig_p.append(s_acc)
            vol_p.append(v_acc)
        self._bkt_abs_prefix = abs_p
        self._bkt_signed_prefix = sig_p
        self._bkt_vol_prefix = vol_p
        self._bkt_head = 0
        self._synced_last_bucket = self.completed_buckets[-1] if self.completed_buckets else None

    def get_vpin_aggregates(self, n_buckets: int) -> Tuple[float, float, float]:
        """Returns (total_abs_imbalance, total_signed_imbalance, total_vol) across last n_buckets in O(1)."""
        n_comp = len(self.completed_buckets)
        if n_comp == 0 or n_buckets <= 0:
            return 0.0, 0.0, 0.0
        active_bkt_len = len(self._bkt_vol_prefix) - 1 - self._bkt_head
        if n_comp != active_bkt_len or self.completed_buckets[-1] is not self._synced_last_bucket:
            self._rebuild_bucket_prefixes()
        take = n_buckets if n_buckets < n_comp else n_comp
        end_idx = len(self._bkt_vol_prefix) - 1
        start_idx = end_idx - take
        return (
            self._bkt_abs_prefix[end_idx] - self._bkt_abs_prefix[start_idx],
            self._bkt_signed_prefix[end_idx] - self._bkt_signed_prefix[start_idx],
            self._bkt_vol_prefix[end_idx] - self._bkt_vol_prefix[start_idx],
        )

    @property
    def notional_scale(self) -> float:
        """Dynamic notional scaling factor relative to baseline BTC ($85,000)."""
        if self.coin.upper() == "BTC" or self.last_price <= 0:
            return 1.0
        return 85000.0 / max(self.last_price, 1e-4)

    def _resolve_effective_now(self, now_ms: Optional[int]) -> int:
        """Resolves the current timestamp for window lookbacks.
        
        If now_ms is provided, uses it. In live trading (recent timestamps),
        advances with wall time to ensure CVD decay even during quiet periods without trades.
        In offline tests with synthetic timestamps, preserves last_trade_time_ms.
        """
        if now_ms is not None:
            return now_ms
        wall_ms = int(time.time() * 1000)
        if self.last_trade_time_ms is not None and self.last_trade_time_ms > 0:
            if abs(wall_ms - self.last_trade_time_ms) < 30 * 86400 * 1000:
                return wall_ms
            return self.last_trade_time_ms
        return wall_ms

    def get_cvd_in_window(self, window_secs: float, now_ms: Optional[int] = None) -> Tuple[float, float, float]:
        """Calculates (CVD, BuyVol, SellVol) over the last N seconds in O(log N) via prefix sums."""
        n_trades = len(self.trades)
        active_prefix_len = len(self._ts_arr) - self._arr_head
        if n_trades != active_prefix_len or (n_trades > 0 and self.trades[-1] is not self._synced_last_trade):
            self._rebuild_trade_prefix_arrays()
            self._cvd_cache.clear()

        effective_now = self._resolve_effective_now(now_ms)
        w_key = round(window_secs, 3)
        bucket_idx = effective_now // 250
        cached = self._cvd_cache.get(w_key)
        if cached is not None and cached[0] == bucket_idx:
            return cached[1]

        if n_trades == 0:
            res = (0.0, 0.0, 0.0)
            self._cvd_cache[w_key] = (bucket_idx, res)
            return res

        cutoff_ms = effective_now - int(window_secs * 1000)

        if self._monotonic_ts:
            idx = bisect.bisect_left(self._ts_arr, cutoff_ms, lo=self._arr_head)
            end_i = len(self._ts_arr)
            buy_vol = self._buy_prefix[end_i] - self._buy_prefix[idx]
            sell_vol = self._sell_prefix[end_i] - self._sell_prefix[idx]
            cvd = buy_vol - sell_vol
        else:
            cvd = 0.0
            buy_vol = 0.0
            sell_vol = 0.0
            for t in reversed(self.trades):
                if t.timestamp_ms < cutoff_ms:
                    break
                if t.side == "B":
                    buy_vol += t.size
                    cvd += t.size
                else:
                    sell_vol += t.size
                    cvd -= t.size

        res = (cvd, buy_vol, sell_vol)
        self._cvd_cache[w_key] = (bucket_idx, res)
        return res

    def get_exact_cvd_since(self, cutoff_ms: int) -> Tuple[float, float, float]:
        """Returns exact (cvd, buy_vol, sell_vol) for trades with timestamp_ms >= cutoff_ms in O(log N)."""
        n_trades = len(self.trades)
        if n_trades == 0:
            return 0.0, 0.0, 0.0
        active_prefix_len = len(self._ts_arr) - self._arr_head
        if n_trades != active_prefix_len or self.trades[-1] is not self._synced_last_trade:
            self._rebuild_trade_prefix_arrays()
        if self._monotonic_ts:
            idx = bisect.bisect_left(self._ts_arr, cutoff_ms, lo=self._arr_head)
            end_i = len(self._ts_arr)
            buy_vol = self._buy_prefix[end_i] - self._buy_prefix[idx]
            sell_vol = self._sell_prefix[end_i] - self._sell_prefix[idx]
            return buy_vol - sell_vol, buy_vol, sell_vol
        buy_vol = 0.0
        sell_vol = 0.0
        for t in reversed(self.trades):
            if t.timestamp_ms < cutoff_ms:
                break
            if t.side == "B":
                buy_vol += t.size
            else:
                sell_vol += t.size
        return buy_vol - sell_vol, buy_vol, sell_vol

    def get_recent_large_trades(
        self, min_sz_btc: float = 1.0, lookback_secs: float = 10.0, now_ms: Optional[int] = None
    ) -> List[Trade]:
        """Finds recent aggressive orders exceeding size threshold within lookback_secs of effective_now."""
        effective_now = self._resolve_effective_now(now_ms)
        cutoff_ms = effective_now - int(lookback_secs * 1000)

        min_sz = min_sz_btc * self.notional_scale
        large = []
        for t in reversed(self.trades):
            if t.timestamp_ms < cutoff_ms:
                break
            if t.size >= min_sz:
                large.append(t)
        return large

    def calculate_vpin(self, n_buckets: int = 30) -> Optional[float]:
        """Calculates Easley, Lopez de Prado, O'Hara Volume-Synchronized Probability of Toxicity in O(1)."""
        if len(self.completed_buckets) < n_buckets:
            return None

        total_imbalance, _, total_volume = self.get_vpin_aggregates(n_buckets)
        if total_volume <= 0.0:
            return 0.0

        return total_imbalance / total_volume
