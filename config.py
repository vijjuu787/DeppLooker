from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List


@dataclass(frozen=True)
class BacktestConfig:
    exchanges: List[str]
    tickers: List[str]
    candle_size_s: int
    entry_offset: int
    exit_offset: int
    investment_per_trade: float
    start: datetime
    end: datetime
    cache_dir: str = "cache"
    results_dir: str = "results"


def get_default_config() -> BacktestConfig:
    # All datetimes are UTC. Rolling window: last 8 days up to yesterday.
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    return BacktestConfig(
        exchanges=["binance", "bybit", "hyperliquid"],
        tickers=["MMTUSDT", "ALTUSDT", "GUAUSDT"],
        candle_size_s=60,
        entry_offset=1,
        exit_offset=1,
        investment_per_trade=1000.0,
        start=today - timedelta(days=8),
        end=today - timedelta(days=1),
        cache_dir="cache",
        results_dir="results",
    )
