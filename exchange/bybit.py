from __future__ import annotations

from datetime import datetime
from typing import List

import pandas as pd
import requests

from exchange.base import ExchangeInterface

_BASE_URL = "https://api.bybit.com"

# candle_size_s → Bybit interval string (linear category)
_INTERVAL_MAP = {
    60: "1",
    180: "3",
    300: "5",
    900: "15",
    1800: "30",
    3600: "60",
    14400: "240",
    86400: "D",
}


def _to_ms(dt: datetime) -> int:
    """Convert datetime to millisecond epoch. Naive datetimes are treated as UTC."""
    from datetime import timezone
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class BybitExchange(ExchangeInterface):
    @property
    def id(self) -> str:
        return "bybit"

    @property
    def rate_limit_s(self) -> float:
        # Bybit V5: 120 req per 10s window for most market endpoints
        return 0.083

    def get_taker_fee(self) -> float:
        # Standard taker fee for Bybit USDT linear perpetuals (VIP 0)
        return 0.00055

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get(self, endpoint: str, params: dict) -> dict:
        self._apply_rate_limit()
        url = f"{_BASE_URL}{endpoint}"
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        body = resp.json()
        if body.get("retCode", 0) != 0:
            raise RuntimeError(f"Bybit API error {body.get('retCode')}: {body.get('retMsg')}")
        return body

    # ------------------------------------------------------------------
    # Interface implementation
    # ------------------------------------------------------------------

    def get_funding_rates(self, start: datetime, end: datetime, tickers: List[str]) -> pd.DataFrame:
        def loader():
            rows = []
            for symbol in tickers:
                # Bybit funding/history is newest-first; paginate by moving end backward
                cursor_end_ms = _to_ms(end)
                start_ms = _to_ms(start)
                while True:
                    try:
                        body = self._get("/v5/market/funding/history", {
                            "category": "linear",
                            "symbol": symbol,
                            "startTime": start_ms,
                            "endTime": cursor_end_ms,
                            "limit": 200,
                        })
                    except Exception as e:
                        print(f"[{self.id}] Funding fetch failed for {symbol}: {e}")
                        break
                    items = body["result"]["list"]  # newest first
                    if not items:
                        break
                    for item in items:
                        rows.append({
                            "exchange": self.id,
                            "symbol": symbol,
                            "timestamp": pd.Timestamp(int(item["fundingRateTimestamp"]), unit="ms"),
                            "funding_rate": float(item["fundingRate"]),
                        })
                    if len(items) < 200:
                        break
                    # Oldest item in this page → move end to just before it
                    cursor_end_ms = int(items[-1]["fundingRateTimestamp"]) - 1
                    if cursor_end_ms < start_ms:
                        break
            if not rows:
                return pd.DataFrame()
            df = pd.DataFrame(rows)
            return df.sort_values("timestamp").reset_index(drop=True)

        return self._cached(
            f"funding.{start.isoformat()}.{end.isoformat()}.{','.join(tickers)}", loader
        )

    def get_market_price_candles(
        self, symbol: str, start: datetime, end: datetime, candle_size_s: int
    ) -> pd.DataFrame:
        interval = _INTERVAL_MAP.get(candle_size_s)
        if interval is None:
            raise ValueError(
                f"[{self.id}] Unsupported candle_size_s={candle_size_s}. "
                f"Supported: {sorted(_INTERVAL_MAP.keys())}"
            )

        def loader():
            rows = []
            # Bybit kline: newest first, paginate by moving end backward
            cursor_end_ms = _to_ms(end)
            start_ms = _to_ms(start)
            while True:
                try:
                    body = self._get("/v5/market/kline", {
                        "category": "linear",
                        "symbol": symbol,
                        "interval": interval,
                        "start": start_ms,
                        "end": cursor_end_ms,
                        "limit": 1000,
                    })
                except Exception as e:
                    print(f"[{self.id}] Candle fetch failed for {symbol}: {e}")
                    break
                items = body["result"]["list"]  # newest first
                if not items:
                    break
                for c in items:
                    # [startTime, open, high, low, close, volume, turnover]
                    rows.append({
                        "timestamp": pd.Timestamp(int(c[0]), unit="ms"),
                        "open": float(c[1]),
                        "high": float(c[2]),
                        "low": float(c[3]),
                        "close": float(c[4]),
                    })
                if len(items) < 1000:
                    break
                cursor_end_ms = int(items[-1][0]) - 1
                if cursor_end_ms < start_ms:
                    break
            if not rows:
                return pd.DataFrame()
            df = pd.DataFrame(rows).sort_values("timestamp").set_index("timestamp")
            return df[~df.index.duplicated(keep="last")]

        return self._cached(
            f"candles.{symbol}.{start.isoformat()}.{end.isoformat()}.{candle_size_s}", loader
        )
