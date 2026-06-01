# Backtesting Engine

A modular Python backtesting engine for funding-rate arbitrage across multiple exchanges.

## Structure

- `config.py` - backtest configuration including multiple tickers, exchanges, candle size, entry/exit offsets, and time range.
- `exchange/base.py` - shared `ExchangeInterface` and cache helper.
- `exchange/cache.py` - in-memory + file-backed cache.
- `exchange/binance.py` - Binance exchange implementation.
- `exchange/bybit.py` - Bybit exchange implementation.
- `exchange/hyperliquid.py` - Hyperliquid exchange implementation.
- `engine.py` - backtest engine and trade reporting.
- `main.py` - entrypoint to run the backtest.
- `requirements.txt` - Python dependencies.

## How it works

1. Load config and exchange implementations.
2. Fetch funding events for each exchange and ticker.
3. For each funding event, choose the best hedge exchange and entry prices.
4. Take a long/short delta-neutral position if entry-based funding profit exceeds estimated fees.
5. Calculate actual PnL at exit using the chosen candle prices.
6. Print all trades taken.

## Run

```bash
pip install -r requirements.txt
python3 main.py
```

## Notes

- The exchange implementations currently produce synthetic market/funding data.
- Cache files are stored in `cache/` to speed repeated runs.
- Multi-ticker support is enabled in `config.py`.
