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

## About Project

The strategy captures funding-rate arbitrage by shorting a perpetual contract on the exchange with the highest funding rate and simultaneously longing the same asset on another exchange with a lower funding rate. Since both positions offset each other, the primary source of profit is the funding-rate spread after fees and execution costs.

The edge exists because funding rates are calculated independently across exchanges, creating temporary discrepancies, especially in smaller and less efficiently arbitraged assets. Hyperliquid's hourly funding mechanism can further amplify these differences relative to exchanges with 8-hour funding cycles.

The backtest assumes ideal conditions, including fills at candle close prices, simultaneous execution of both legs, known funding rates before settlement, sufficient liquidity, fixed fees, and no capital or margin frictions. In live trading, slippage, spreads, execution delays, funding-rate changes, and operational risks can materially reduce profitability.

Before deploying capital, the strategy should incorporate realistic slippage assumptions, require a minimum funding edge significantly above fees, and be validated through paper trading. For larger capital allocations, order-book depth, risk controls, and testing across a broader universe of assets and market conditions become essential.

The highest-priority next steps are optimizing entry and exit timing around funding events and expanding the strategy to more assets and exchange pairs, particularly where structural funding-cycle differences create persistent opportunities.
