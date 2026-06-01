from __future__ import annotations

from datetime import datetime
from typing import List

import pandas as pd
import requests

from exchange.base import ExchangeInterface

_BASE_URL = "https://api.hyperliquid.xyz"

# candle_size_s → Hyperliquid interval string
_INTERVAL_MAP = {
    60: "1m",
    300: "5m",
    900: "15m",
    3600: "1h",
    14400: "4h",
    86400: "1d",
}

# Hyperliquid uses coin names (BTC, ETH) not USDT-suffixed symbols
def _to_coin(symbol: str) -> str:
    return symbol.replace("USDT", "").replace("USD", "")


def _to_ms(dt: datetime) -> int:
    """Convert datetime to millisecond epoch. Naive datetimes are treated as UTC."""
    from datetime import timezone
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class HyperliquidExchange(ExchangeInterface):
    @property
    def id(self) -> str:
        return "hyperliquid"

    @property
    def rate_limit_s(self) -> float:
        # Hyperliquid does not publish a hard rate limit; 10 req/s is conservative
        return 0.1

    def get_taker_fee(self) -> float:
        # Standard taker fee for Hyperliquid (non-VIP)
        return 0.00035

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _post(self, payload: dict) -> object:
        self._apply_rate_limit()
        resp = requests.post(
            f"{_BASE_URL}/info",
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # Interface implementation
    # ------------------------------------------------------------------

    def get_funding_rates(self, start: datetime, end: datetime, tickers: List[str]) -> pd.DataFrame:
        def loader():
            rows = []
            start_ms = _to_ms(start)
            end_ms = _to_ms(end)
            for symbol in tickers:
                coin = _to_coin(symbol)
                cursor_ms = start_ms
                while cursor_ms <= end_ms:
                    try:
                        data = self._post({
                            "type": "fundingHistory",
                            "coin": coin,
                            "startTime": cursor_ms,
                            "endTime": end_ms,
                        })
                    except Exception as e:
                        print(f"[{self.id}] Funding fetch failed for {symbol} (marking unsupported): {e}")
                        self._unsupported_symbols.add(symbol)
                        break
                    if not data:
                        break
                    for item in data:
                        ts_ms = int(item["time"])
                        if ts_ms > end_ms:
                            break
                        rows.append({
                            "exchange": self.id,
                            "symbol": symbol,
                            "timestamp": pd.Timestamp(ts_ms, unit="ms"),
                            "funding_rate": float(item["fundingRate"]),
                        })
                    if len(data) < 500:
                        break
                    cursor_ms = int(data[-1]["time"]) + 1
            if not rows:
                return pd.DataFrame()
            return pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)

        return self._cached(
            f"funding.{start.isoformat()}.{end.isoformat()}.{','.join(tickers)}", loader
        )

    def get_market_price_candles(
        self, symbol: str, start: datetime, end: datetime, candle_size_s: int
    ) -> pd.DataFrame:
        if symbol in self._unsupported_symbols:
            return pd.DataFrame()

        interval = _INTERVAL_MAP.get(candle_size_s)
        if interval is None:
            raise ValueError(
                f"[{self.id}] Unsupported candle_size_s={candle_size_s}. "
                f"Supported: {sorted(_INTERVAL_MAP.keys())}"
            )
        coin = _to_coin(symbol)

        def loader():
            rows = []
            cursor_ms = _to_ms(start)
            end_ms = _to_ms(end)
            while cursor_ms <= end_ms:
                try:
                    data = self._post({
                        "type": "candleSnapshot",
                        "req": {
                            "coin": coin,
                            "interval": interval,
                            "startTime": cursor_ms,
                            "endTime": end_ms,
                        },
                    })
                except Exception as e:
                    print(f"[{self.id}] Candle fetch failed for {symbol} (marking unsupported): {e}")
                    self._unsupported_symbols.add(symbol)
                    break
                if not data:
                    break
                for c in data:
                    ts_ms = int(c["t"])
                    if ts_ms > end_ms:
                        break
                    rows.append({
                        "timestamp": pd.Timestamp(ts_ms, unit="ms"),
                        "open": float(c["o"]),
                        "high": float(c["h"]),
                        "low": float(c["l"]),
                        "close": float(c["c"]),
                    })
                if len(data) < 5000:
                    break
                cursor_ms = int(data[-1]["t"]) + candle_size_s * 1000
            if not rows:
                return pd.DataFrame()
            df = pd.DataFrame(rows).set_index("timestamp")
            return df[~df.index.duplicated(keep="last")]

        return self._cached(
            f"candles.{symbol}.{start.isoformat()}.{end.isoformat()}.{candle_size_s}", loader
        )
