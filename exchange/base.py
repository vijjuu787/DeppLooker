from __future__ import annotations

import abc
import time
from datetime import datetime
from typing import List

import pandas as pd

from exchange.cache import ExchangeCache


class ExchangeInterface(abc.ABC):
    def __init__(self, cache: ExchangeCache):
        self.cache = cache
        self._last_request_time: float = 0.0
        self._unsupported_symbols: set = set()

    @property
    @abc.abstractmethod
    def id(self) -> str:
        raise NotImplementedError

    @property
    def rate_limit_s(self) -> float:
        """Minimum seconds between API requests. Override per exchange."""
        return 0.0

    @abc.abstractmethod
    def get_taker_fee(self) -> float:
        """Returns the taker fee as a fraction (e.g. 0.0004 = 0.04%)."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_funding_rates(self, start: datetime, end: datetime, tickers: List[str]) -> pd.DataFrame:
        """
        Returns funding rate events in [start, end] for the given tickers.

        Columns: exchange, symbol, timestamp, funding_rate
        funding_rate sign convention: positive = longs pay shorts.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_market_price_candles(
        self, symbol: str, start: datetime, end: datetime, candle_size_s: int
    ) -> pd.DataFrame:
        """
        Returns OHLC candles indexed by timestamp.

        Columns: open, high, low, close
        """
        raise NotImplementedError

    def _apply_rate_limit(self) -> None:
        """Sleep if needed to respect the exchange's request rate limit."""
        if self.rate_limit_s <= 0:
            return
        elapsed = time.monotonic() - self._last_request_time
        wait = self.rate_limit_s - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request_time = time.monotonic()

    def _cached(self, key: str, loader):
        return self.cache.get_or_fetch(f"{self.id}.{key}", loader)
