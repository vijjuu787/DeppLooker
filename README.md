# Funding rate Arbitrage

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

The strategy enters positions approximately 2 seconds before the funding settlement timestamp, rather than one full minute before settlement. This significantly reduces directional market exposure and minimizes the risk of adverse price movements before funding is paid. Since positions are held for only a few seconds around the funding event, the strategy becomes even more focused on capturing the funding-rate spread rather than generating returns from price movements.

However, entering this close to settlement introduces a different set of challenges. Execution speed becomes critical, as both legs must be filled before the funding snapshot is taken. Even small API delays, exchange latency, order queue positioning, or temporary exchange congestion can cause one or both orders to miss the funding event entirely. In addition, funding rates may still be updated shortly before settlement on some exchanges, meaning the final realized funding payment can differ from the rate observed a few seconds earlier.

The primary risk is no longer market direction but execution quality. A trade that misses funding by a few milliseconds still incurs trading fees while receiving none of the expected funding credit. Therefore, successful implementation depends heavily on low-latency infrastructure, reliable exchange connectivity, accurate exchange time synchronization, and robust monitoring of order execution status.

Because the holding period is extremely short, the strategy's profitability is largely determined by funding income minus trading fees, bid-ask spreads, and slippage. As a result, only funding-rate spreads that comfortably exceed all expected transaction costs should be traded. The edge remains real and observable, but its successful capture depends more on execution precision than on market forecasting.
