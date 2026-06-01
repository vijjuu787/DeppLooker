from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, date as _date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    _MATPLOTLIB = True
except ImportError:
    _MATPLOTLIB = False

from config import BacktestConfig
from exchange.base import ExchangeInterface


@dataclass
class Trade:
    symbol: str
    exchange_long: str
    exchange_short: str
    entry_time: datetime
    exit_time: datetime
    funding_time: datetime
    # sign convention: positive = longs pay shorts
    short_funding_rate: float   # rate on the short-side exchange at funding_time
    long_funding_rate: float    # rate on the long-side exchange at funding_time (0 if no event)
    long_entry_price: float
    short_entry_price: float
    long_exit_price: float
    short_exit_price: float
    coin_qty: float
    # net funding received = short_rate * short_notional − long_rate * long_notional
    funding_credit: float
    entry_fees: float
    exit_fees: float

    @property
    def fees(self) -> float:
        return self.entry_fees + self.exit_fees

    @property
    def long_pnl(self) -> float:
        return self.coin_qty * (self.long_exit_price - self.long_entry_price)

    @property
    def short_pnl(self) -> float:
        return self.coin_qty * (self.short_entry_price - self.short_exit_price)

    @property
    def pnl(self) -> float:
        return self.funding_credit + self.long_pnl + self.short_pnl - self.fees

    @property
    def net_funding_rate(self) -> float:
        return self.short_funding_rate - self.long_funding_rate


def _nearest_price_at(candles: pd.DataFrame, target_time: datetime) -> Optional[float]:
    """Return close price at or just before target_time."""
    if candles.empty:
        return None
    if target_time in candles.index:
        return float(candles.loc[target_time, "close"])
    earlier = candles.loc[candles.index <= target_time]
    if not earlier.empty:
        return float(earlier.iloc[-1]["close"])
    return float(candles.iloc[0]["close"])


def run_backtest(exchanges: List[ExchangeInterface], config: BacktestConfig) -> List[Trade]:
    """
    Main backtest loop.

    Algorithm:
      1. Collect all funding events from all exchanges.
      2. Group by (symbol, funding_time). Exchanges without an event at that
         time get funding_rate = 0 (they're still valid delta-hedges).
      3. For each group, evaluate every (short_ex, long_ex) pair where short_ex
         has an actual funding event. Pick the most profitable one.
      4. One trade is taken per (symbol, funding_time) — no duplicates.

    Funding P&L:
      SHORT on A (rate_A): receives  rate_A × notional_A
      LONG  on B (rate_B): pays      rate_B × notional_B
      net_funding = rate_A × notional_A − rate_B × notional_B

    Decision uses entry-time prices only; actual PnL uses both entry and exit.
    """
    if len(exchanges) < 2:
        print("Need at least 2 exchanges for funding-rate arbitrage.")
        return []

    exchange_map: Dict[str, ExchangeInterface] = {ex.id: ex for ex in exchanges}
    all_exchange_ids = list(exchange_map.keys())

    # Collect all funding events
    all_dfs: List[pd.DataFrame] = []
    for ex in exchanges:
        df = ex.get_funding_rates(config.start, config.end, config.tickers)
        if not df.empty:
            all_dfs.append(df)

    if not all_dfs:
        return []

    all_funding = pd.concat(all_dfs, ignore_index=True)
    all_funding["timestamp"] = pd.to_datetime(all_funding["timestamp"])
    # Round to nearest minute so sub-second API offsets (e.g. Hyperliquid's 197ms) don't
    # split events that belong to the same nominal funding time into separate groups.
    all_funding["timestamp"] = all_funding["timestamp"].dt.round("min")

    trades: List[Trade] = []

    for (symbol, funding_time), group in all_funding.groupby(["symbol", "timestamp"]):
        funding_dt: datetime = pd.Timestamp(funding_time).to_pydatetime()
        entry_time = funding_dt - timedelta(seconds=config.entry_offset * config.candle_size_s)
        exit_time = funding_dt + timedelta(seconds=config.exit_offset * config.candle_size_s)

        # Exchanges that actually have a funding event at this (symbol, timestamp)
        event_rates: Dict[str, float] = {
            row["exchange"]: float(row["funding_rate"]) for _, row in group.iterrows()
        }

        # All exchanges with their rate — 0 for those without a concurrent event
        full_rates: Dict[str, float] = {
            ex_id: event_rates.get(ex_id, 0.0) for ex_id in all_exchange_ids
        }

        # Pre-fetch candles for all exchanges once (cached after first call)
        candles: Dict[str, pd.DataFrame] = {}
        for ex_id in all_exchange_ids:
            try:
                candles[ex_id] = exchange_map[ex_id].get_market_price_candles(
                    symbol, entry_time, exit_time, config.candle_size_s
                )
            except Exception as e:
                print(f"[{ex_id}] Candle fetch failed for {symbol}: {e}")
                candles[ex_id] = pd.DataFrame()

        # Evaluate (short_ex, long_ex) pairs.
        # We only SHORT on an exchange that HAS a funding event (so we collect actual funding).
        # We may LONG on any exchange; its concurrent funding rate is accounted for in full_rates.
        best: Optional[Tuple] = None
        best_expected: float = 0.0

        for short_id in event_rates:
            for long_id in all_exchange_ids:
                if short_id == long_id:
                    continue

                short_rate = event_rates[short_id]
                long_rate = full_rates[long_id]

                # Net funding must be positive for the trade to make sense
                if short_rate - long_rate <= 0:
                    continue

                short_entry = _nearest_price_at(candles.get(short_id, pd.DataFrame()), entry_time)
                long_entry = _nearest_price_at(candles.get(long_id, pd.DataFrame()), entry_time)

                if short_entry is None or long_entry is None:
                    continue

                # Equal coin quantity on both legs (invest up to investment_per_trade per side)
                coin_qty = min(
                    config.investment_per_trade / short_entry,
                    config.investment_per_trade / long_entry,
                )

                # Net funding credit using actual per-side notionals
                funding_credit = coin_qty * (
                    short_rate * short_entry - long_rate * long_entry
                )
                if funding_credit <= 0:
                    continue

                # Estimated total fees for 4 orders (entry+exit on both legs)
                short_ex = exchange_map[short_id]
                long_ex = exchange_map[long_id]
                est_fees = coin_qty * (
                    (short_ex.get_taker_fee() * short_entry + long_ex.get_taker_fee() * long_entry)
                    * 2
                )

                expected = funding_credit - est_fees
                if expected > best_expected:
                    best_expected = expected
                    best = (short_id, long_id, short_rate, long_rate,
                            short_entry, long_entry, coin_qty, funding_credit)

        if best is None:
            continue

        short_id, long_id, short_rate, long_rate, short_entry, long_entry, coin_qty, _ = best
        short_ex = exchange_map[short_id]
        long_ex = exchange_map[long_id]

        short_exit = _nearest_price_at(candles.get(short_id, pd.DataFrame()), exit_time)
        long_exit = _nearest_price_at(candles.get(long_id, pd.DataFrame()), exit_time)

        if short_exit is None or long_exit is None:
            continue

        # Funding is settled at funding_time; use mark price at that moment for accuracy.
        # Candles already cover [entry_time, exit_time] which includes funding_dt.
        short_mark = _nearest_price_at(candles.get(short_id, pd.DataFrame()), funding_dt)
        long_mark = _nearest_price_at(candles.get(long_id, pd.DataFrame()), funding_dt)
        sm = short_mark if short_mark is not None else short_entry
        lm = long_mark if long_mark is not None else long_entry
        funding_credit = coin_qty * (short_rate * sm - long_rate * lm)

        # Exact fees using actual entry and exit prices
        entry_fees = coin_qty * (
            short_ex.get_taker_fee() * short_entry + long_ex.get_taker_fee() * long_entry
        )
        exit_fees = coin_qty * (
            short_ex.get_taker_fee() * short_exit + long_ex.get_taker_fee() * long_exit
        )

        trade = Trade(
            symbol=symbol,
            exchange_long=long_id,
            exchange_short=short_id,
            entry_time=entry_time,
            exit_time=exit_time,
            funding_time=funding_dt,
            short_funding_rate=short_rate,
            long_funding_rate=long_rate,
            long_entry_price=long_entry,
            short_entry_price=short_entry,
            long_exit_price=long_exit,
            short_exit_price=short_exit,
            coin_qty=coin_qty,
            funding_credit=funding_credit,
            entry_fees=entry_fees,
            exit_fees=exit_fees,
        )
        trades.append(trade)

    return trades


def _compute_stats(trades: List[Trade], config: BacktestConfig) -> dict:
    n = len(trades)
    if n == 0:
        return {}

    capital = config.investment_per_trade * 2  # total notional per trade (both legs)
    days = max((config.end - config.start).days, 1)

    total_pnl = sum(t.pnl for t in trades)
    total_return = total_pnl / capital
    cagr = (1 + total_return) ** (365.25 / days) - 1

    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [t.pnl for t in trades if t.pnl <= 0]
    win_rate = len(wins) / n
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")

    holding_secs = [(t.exit_time - t.entry_time).total_seconds() for t in trades]
    avg_holding_min = sum(holding_secs) / n / 60

    # Daily PnL series over the full backtest window (for Sharpe / Sortino)
    date_pnl: Dict[_date, float] = {}
    for t in trades:
        d = t.funding_time.date()
        date_pnl[d] = date_pnl.get(d, 0.0) + t.pnl

    all_dates: List[_date] = []
    cur = config.start.date()
    end_d = config.end.date()
    while cur <= end_d:
        all_dates.append(cur)
        cur += timedelta(days=1)

    daily_pnl = [date_pnl.get(d, 0.0) for d in all_dates]
    daily_ret = [p / capital for p in daily_pnl]
    n_days = len(daily_ret)

    mean_ret = sum(daily_ret) / n_days if n_days else 0.0
    std_ret = statistics.stdev(daily_ret) if n_days > 1 else 0.0
    sharpe = (mean_ret / std_ret) * math.sqrt(365.25) if std_ret > 0 else 0.0

    # Sortino: downside deviation uses squared negative returns averaged over all days
    downside_sq = sum(min(r, 0) ** 2 for r in daily_ret)
    down_std = math.sqrt(downside_sq / n_days) if n_days > 0 else 0.0
    sortino = (mean_ret / down_std) * math.sqrt(365.25) if down_std > 0 else 0.0

    # Trade-level equity curve and drawdown
    trade_times = [t.funding_time for t in trades]
    trade_pnls = [t.pnl for t in trades]
    cum_pnl_trade: List[float] = []
    running = 0.0
    for p in trade_pnls:
        running += p
        cum_pnl_trade.append(running)

    peak = 0.0
    peak_time = trade_times[0]
    max_dd_abs = 0.0
    max_dd_dur = timedelta(0)
    drawdowns: List[float] = []
    for eq, t in zip(cum_pnl_trade, trade_times):
        if eq > peak:
            peak = eq
            peak_time = t
        dd = peak - eq
        if dd > max_dd_abs:
            max_dd_abs = dd
            max_dd_dur = t - peak_time
        drawdowns.append(-dd / capital * 100)  # negative so plot goes downward

    max_dd_pct = max_dd_abs / capital * 100

    # Daily equity curve (for context in stats block)
    cum_pnl_daily: List[float] = []
    running = 0.0
    for p in daily_pnl:
        running += p
        cum_pnl_daily.append(running)

    return {
        "n_trades": n,
        "capital": capital,
        "days": days,
        "total_pnl": total_pnl,
        "total_return_pct": total_return * 100,
        "cagr_pct": cagr * 100,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_dd_pct": max_dd_pct,
        "max_dd_abs": max_dd_abs,
        "max_dd_dur_secs": max_dd_dur.total_seconds(),
        "win_rate_pct": win_rate * 100,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "profit_factor": profit_factor,
        "avg_holding_min": avg_holding_min,
        "trade_times": trade_times,
        "cum_pnl_trade": cum_pnl_trade,
        "drawdowns": drawdowns,
        "all_dates": all_dates,
        "cum_pnl_daily": cum_pnl_daily,
    }


def _fmt_duration(secs: float) -> str:
    if secs < 60:
        return f"{secs:.0f}s"
    if secs < 3600:
        return f"{secs/60:.1f} min"
    if secs < 86400:
        h = int(secs // 3600)
        m = int((secs % 3600) // 60)
        return f"{h}h {m}m"
    d = int(secs // 86400)
    h = int((secs % 86400) // 3600)
    return f"{d}d {h}h"


def _stats_block(stats: dict) -> str:
    if not stats:
        return ""
    pf = stats["profit_factor"]
    pf_str = f"{pf:.4f}" if pf != float("inf") else "inf"
    lines = [
        "",
        "=" * 52,
        "  PERFORMANCE SUMMARY",
        "=" * 52,
        f"  Capital (notional per trade)  : ${stats['capital']:.2f}",
        f"  Backtest period               : {stats['days']} days",
        f"  Number of trades              : {stats['n_trades']}",
        f"  Avg holding period            : {_fmt_duration(stats['avg_holding_min'] * 60)}",
        "  " + "-" * 48,
        f"  Total Return                  : {stats['total_return_pct']:+.4f}%",
        f"  CAGR                          : {stats['cagr_pct']:+.4f}%",
        "  " + "-" * 48,
        f"  Sharpe Ratio  (annualized)    : {stats['sharpe']:+.4f}",
        f"  Sortino Ratio (annualized)    : {stats['sortino']:+.4f}",
        "  " + "-" * 48,
        f"  Max Drawdown                  : {stats['max_dd_pct']:.4f}%  (${stats['max_dd_abs']:.4f})",
        f"  Max DD Duration (peak→trough) : {_fmt_duration(stats['max_dd_dur_secs'])}",
        "  " + "-" * 48,
        f"  Win Rate                      : {stats['win_rate_pct']:.2f}%",
        f"  Avg Win                       : ${stats['avg_win']:.4f}",
        f"  Avg Loss                      : ${stats['avg_loss']:.4f}",
        f"  Profit Factor                 : {pf_str}",
        "=" * 52,
    ]
    return "\n".join(lines) + "\n"


def _save_plots(stats: dict, base_path: Path) -> Optional[Path]:
    if not _MATPLOTLIB or not stats:
        return None

    trade_times = stats["trade_times"]
    cum_pnl = stats["cum_pnl_trade"]
    drawdowns = stats["drawdowns"]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8), sharex=False)
    fig.suptitle("Funding-Rate Arbitrage Backtest", fontsize=13, fontweight="bold")

    # --- Equity curve ---
    ax1.plot(trade_times, cum_pnl, color="steelblue", linewidth=1.5, zorder=3)
    ax1.axhline(0, color="gray", linewidth=0.7, linestyle="--", zorder=2)
    ax1.fill_between(
        trade_times, cum_pnl, 0,
        where=[p >= 0 for p in cum_pnl],
        alpha=0.25, color="green", zorder=1,
    )
    ax1.fill_between(
        trade_times, cum_pnl, 0,
        where=[p < 0 for p in cum_pnl],
        alpha=0.25, color="red", zorder=1,
    )
    ax1.set_title("Equity Curve (Cumulative PnL per trade)")
    ax1.set_ylabel("Cumulative PnL ($)")
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    ax1.grid(True, alpha=0.3)

    # --- Drawdown ---
    ax2.fill_between(trade_times, drawdowns, 0, alpha=0.4, color="crimson", zorder=1)
    ax2.plot(trade_times, drawdowns, color="darkred", linewidth=1, zorder=2)
    ax2.axhline(0, color="gray", linewidth=0.7, linestyle="--", zorder=3)
    ax2.set_title("Drawdown (%)")
    ax2.set_ylabel("Drawdown (%)")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    ax2.grid(True, alpha=0.3)

    fig.autofmt_xdate(rotation=30)
    plt.tight_layout()

    plot_path = Path(str(base_path) + ".png")
    plt.savefig(plot_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return plot_path


def _format_report(trades: List[Trade], stats: Optional[dict] = None) -> str:
    """Build the trade report as a string (shared by print and file save)."""
    if not trades:
        return "No profitable trades found.\n"

    col_w = {
        "num": 4, "symbol": 8, "long": 13, "short": 13,
        "entry": 17, "fund_t": 17,
        "s_rate": 9, "l_rate": 9,
        "qty": 10, "fund$": 10, "fees$": 9,
        "long_pnl": 10, "short_pnl": 10, "pnl": 10,
    }

    def row(*vals):
        keys = list(col_w.keys())
        return " | ".join(str(v).rjust(col_w[keys[i]]) for i, v in enumerate(vals))

    header = row(
        "#", "Symbol", "Long Exch", "Short Exch",
        "Entry Time", "Funding Time",
        "S.Rate%", "L.Rate%",
        "Qty", "Fund.$", "Fees.$",
        "Long PnL", "Shrt PnL", "PnL.$",
    )
    sep = "-" * len(header)
    lines = [sep, header, sep]

    total_funding = total_fees = total_pnl = 0.0
    for i, t in enumerate(trades, 1):
        total_funding += t.funding_credit
        total_fees += t.fees
        total_pnl += t.pnl
        lines.append(row(
            i, t.symbol, t.exchange_long, t.exchange_short,
            t.entry_time.strftime("%Y-%m-%dT%H:%M"),
            t.funding_time.strftime("%Y-%m-%dT%H:%M"),
            f"{t.short_funding_rate:.4%}", f"{t.long_funding_rate:.4%}",
            f"{t.coin_qty:.6f}", f"{t.funding_credit:.4f}", f"{t.fees:.4f}",
            f"{t.long_pnl:.4f}", f"{t.short_pnl:.4f}", f"{t.pnl:.4f}",
        ))

    lines += [
        sep,
        f"  Total trades : {len(trades)}"
        f"  |  Funding credit : ${total_funding:.2f}"
        f"  |  Fees : ${total_fees:.2f}"
        f"  |  Net PnL : ${total_pnl:.2f}",
        sep,
    ]

    if stats:
        lines.append(_stats_block(stats))

    return "\n".join(lines) + "\n"


def print_trade_report(trades: List[Trade], config: Optional[BacktestConfig] = None) -> None:
    stats = _compute_stats(trades, config) if (trades and config is not None) else {}
    print(_format_report(trades, stats), end="")


def save_results(trades: List[Trade], config: BacktestConfig) -> None:
    """Write the trade report (txt), plots (png), and raw trade data (csv) to config.results_dir."""
    out = Path(config.results_dir)
    out.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    period = f"{config.start.strftime('%Y%m%d')}_{config.end.strftime('%Y%m%d')}"
    base_name = f"report_{period}_{stamp}"

    stats = _compute_stats(trades, config) if trades else {}

    # --- TXT ---
    txt_path = out / f"{base_name}.txt"
    txt_path.write_text(_format_report(trades, stats), encoding="utf-8")
    print(f"Report saved : {txt_path}")

    # --- Plots ---
    if stats:
        plot_path = _save_plots(stats, out / base_name)
        if plot_path:
            print(f"Plots saved  : {plot_path}")
        elif not _MATPLOTLIB:
            print("Plots skipped: matplotlib not installed (pip install matplotlib)")

    # --- CSV ---
    if not trades:
        return
    rows = [
        {
            "symbol": t.symbol,
            "exchange_long": t.exchange_long,
            "exchange_short": t.exchange_short,
            "entry_time": t.entry_time,
            "exit_time": t.exit_time,
            "funding_time": t.funding_time,
            "short_funding_rate": t.short_funding_rate,
            "long_funding_rate": t.long_funding_rate,
            "net_funding_rate": t.net_funding_rate,
            "long_entry_price": t.long_entry_price,
            "short_entry_price": t.short_entry_price,
            "long_exit_price": t.long_exit_price,
            "short_exit_price": t.short_exit_price,
            "coin_qty": t.coin_qty,
            "funding_credit": t.funding_credit,
            "entry_fees": t.entry_fees,
            "exit_fees": t.exit_fees,
            "fees": t.fees,
            "long_pnl": t.long_pnl,
            "short_pnl": t.short_pnl,
            "pnl": t.pnl,
        }
        for t in trades
    ]
    csv_path = out / f"trades_{period}_{stamp}.csv"
    pd.DataFrame(rows).to_csv(csv_path, index=False)
    print(f"CSV saved    : {csv_path}")
