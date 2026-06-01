from exchange.cache import ExchangeCache
from exchange.binance import BinanceExchange
from exchange.bybit import BybitExchange
from exchange.hyperliquid import HyperliquidExchange
from engine import print_trade_report, run_backtest, save_results
from config import get_default_config


EXCHANGE_FACTORIES = {
    "binance": BinanceExchange,
    "bybit": BybitExchange,
    "hyperliquid": HyperliquidExchange,
}


def build_exchanges(config):
    cache = ExchangeCache(config.cache_dir)
    exchanges = []
    for exchange_id in config.exchanges:
        factory = EXCHANGE_FACTORIES.get(exchange_id.lower())
        if not factory:
            raise ValueError(f"Unsupported exchange in config: {exchange_id}")
        exchanges.append(factory(cache))
    return exchanges


def main() -> None:
    config = get_default_config()
    exchanges = build_exchanges(config)
    trades = run_backtest(exchanges, config)
    print_trade_report(trades, config)
    save_results(trades, config)


if __name__ == "__main__":
    main()
