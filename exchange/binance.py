from __future__ import annotations

import time
from datetime import datetime
from typing import List

import pandas as pd
import requests

from exchange.base import ExchangeInterface

_BASE_URL = "https://fapi.binance.com"

# candle_size_s → Binance interval string
_INTERVAL_MAP = {
    60: "1m",
    180: "3m",
    300: "5m",
    900: "15m",
    1800: "30m",
    3600: "1h",
    14400: "4h",
    86400: "1d",
}


def _to_ms(dt: datetime) -> int:
    """Convert datetime to millisecond epoch. Naive datetimes are treated as UTC."""
    from datetime import timezone
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class BinanceExchange(ExchangeInterface):
    @property
    def id(self) -> str:
        return "binance"

    @property
    def rate_limit_s(self) -> float:
        # Binance Futures REST: 1200 weight/min. Lightweight endpoints cost 1 weight.
        return 0.05

    def get_taker_fee(self) -> float:
        # Standard taker fee for Binance USDT-M futures (VIP 0)
        return 0.0004

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get(self, endpoint: str, params: dict) -> object:
        self._apply_rate_limit()
        url = f"{_BASE_URL}{endpoint}"
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # Interface implementation
    # ------------------------------------------------------------------

    def get_funding_rates(self, start: datetime, end: datetime, tickers: List[str]) -> pd.DataFrame:
        def loader():
            rows = []
            for symbol in tickers:
                cursor_ms = _to_ms(start)
                end_ms = _to_ms(end)
                while cursor_ms <= end_ms:
                    try:
                        data = self._get("/fapi/v1/fundingRate", {
                            "symbol": symbol,
                            "startTime": cursor_ms,
                            "endTime": end_ms,
                            "limit": 1000,
                        })
                    except Exception as e:
                        print(f"[{self.id}] Funding fetch failed for {symbol}: {e}")
                        break
                    if not data:
                        break
                    for item in data:
                        rows.append({
                            "exchange": self.id,
                            "symbol": symbol,
                            "timestamp": pd.Timestamp(item["fundingTime"], unit="ms"),
                            "funding_rate": float(item["fundingRate"]),
                        })
                    if len(data) < 1000:
                        break
                    cursor_ms = int(data[-1]["fundingTime"]) + 1
            return pd.DataFrame(rows)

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
            cursor_ms = _to_ms(start)
            end_ms = _to_ms(end)
            while cursor_ms <= end_ms:
                try:
                    data = self._get("/fapi/v1/klines", {
                        "symbol": symbol,
                        "interval": interval,
                        "startTime": cursor_ms,
                        "endTime": end_ms,
                        "limit": 1500,
                    })
                except Exception as e:
                    print(f"[{self.id}] Candle fetch failed for {symbol}: {e}")
                    break
                if not data:
                    break
                for c in data:
                    # [openTime, open, high, low, close, volume, closeTime, ...]
                    rows.append({
                        "timestamp": pd.Timestamp(c[0], unit="ms"),
                        "open": float(c[1]),
                        "high": float(c[2]),
                        "low": float(c[3]),
                        "close": float(c[4]),
                    })
                if len(data) < 1500:
                    break
                cursor_ms = int(data[-1][6]) + 1  # closeTime of last candle + 1ms
            if not rows:
                return pd.DataFrame()
            df = pd.DataFrame(rows).set_index("timestamp")
            return df[~df.index.duplicated(keep="last")]

        return self._cached(
            f"candles.{symbol}.{start.isoformat()}.{end.isoformat()}.{candle_size_s}", loader
        )
