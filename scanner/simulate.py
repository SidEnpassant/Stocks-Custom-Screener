"""Money-based trade simulation (spec 15).

Answers the owner's question directly: if these trades had been taken with
Rs 1,00,000 across at most 10 slots, out of 100 trades how many made money and how many
lost, after real costs and slippage?

This is stricter than the signal study in section 14, and the gap between the two is the
point. The study counts every signal; this can only hold 10 positions, so on a busy day
it takes the highest-scoring signals and lets the rest go. It also charges the real cost
table in `costs.py` rather than a flat percentage, and it fills at the next open plus
slippage rather than at the open itself.

The luck check replays the same per-trade results in thousands of random orders, because
the order trades arrive in changes how much capital each one gets -- so a single equity
curve flatters or punishes a strategy by luck alone.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from . import costs, indicators as I
from .config import CFG

log = logging.getLogger(__name__)

TRADE_COLUMNS = [
    "symbol", "setup", "bucket", "signal_date", "entry_date", "entry_price",
    "quantity", "buy_value", "exit_date", "exit_price", "sell_value", "costs_inr",
    "pnl_inr", "result_pct", "holding_days", "exit_reason", "score",
]


@dataclass
class Position:
    symbol: str
    setup: str
    bucket: str
    signal_date: date
    entry_date: date
    entry_price: float
    quantity: int
    score: float
    stop_armed_on: date | None = None     # the day a close fell below the slow line


@dataclass
class Simulation:
    trades: pd.DataFrame
    equity: pd.DataFrame
    start_capital: float
    end_capital: float
    open_at_end: int = 0
    skipped_no_cash: int = 0
    skipped_circuit: int = 0
    skipped_no_slot: int = 0

    @property
    def pnl_inr(self) -> float:
        return round(self.end_capital - self.start_capital, 2)

    @property
    def pnl_pct(self) -> float:
        return round(self.pnl_inr / self.start_capital * 100.0, 2)


def slippage_pct(bucket: str) -> float:
    table = CFG.simulation.slippage_pct
    key = {"large": "large", "mid": "mid", "small": "small",
           "penny": "penny", "SME": "sme"}.get(bucket, "small")
    return float(getattr(table, key))


@dataclass
class Prices:
    """One stock's arrays, indexed by date, for the event loop."""

    dates: list[date]
    index: dict
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    slow_line: np.ndarray
    lot_size: int

    @classmethod
    def load(cls, symbol: str, factors: pd.DataFrame) -> Prices | None:
        from . import store

        history = store.load(symbol, adjusted=True, factors=factors)
        if len(history) < int(CFG.universe.min_candles):
            return None
        high = history["high"].to_numpy(dtype="float64")
        low = history["low"].to_numpy(dtype="float64")
        close = history["close"].to_numpy(dtype="float64")
        length, factor = CFG.supertrend.trio[-1]
        slow = I.supertrend(high, low, close, int(length), float(factor))
        lot = history["lot_size"].dropna()
        dates = list(history["date"])
        return cls(dates=dates, index={d: i for i, d in enumerate(dates)},
                   open=history["open"].to_numpy(dtype="float64"),
                   high=high, low=low, close=close, slow_line=slow.line,
                   lot_size=int(lot.iloc[-1]) if len(lot) else 1)


def _locked_down(prices: Prices, i: int) -> bool:
    """Lower-circuit locked at the open: nothing can be sold (spec 15.1)."""
    return bool(prices.open[i] == prices.low[i] == prices.close[i]
                and i > 0 and prices.close[i] < prices.close[i - 1])


def _locked_up(prices: Prices, i: int) -> bool:
    return bool(prices.open[i] == prices.high[i] == prices.low[i]
                and i > 0 and prices.close[i] > prices.close[i - 1])


def simulate(signals: pd.DataFrame, *, sessions: list[date] | None = None,
             take_profit_pct: float | None = None,
             prices: dict[str, Prices | None] | None = None,
             setups: set[str] | None = None) -> Simulation:
    """Walk the sessions in order, holding at most `max_open_trades` positions.

    `prices` and `sessions` are injectable so the tests can drive the loop over
    hand-written candles instead of the store.
    """
    from . import adjust
    from .calendar import TradingCalendar

    if signals.empty:
        raise ValueError("no signals to simulate")

    traded = set(CFG.simulation.setups_traded) if setups is None else set(setups)
    wanted = signals.loc[signals["setup"].isin(traded)].copy()
    if wanted.empty:
        raise ValueError("no signals in the configured setups_traded")

    if prices is None:
        factors = adjust.load_factors()
        prices = {symbol: Prices.load(symbol, factors)
                  for symbol in sorted(set(wanted["symbol"]))}

    if sessions is None:
        sessions = sorted(TradingCalendar.load().sessions)
    # Start at the first signal, but run to the END of the data, not to the last
    # signal: a position opened late still has to be managed to its exit. Cutting the
    # loop at the last signal date would force-close those as "open at end" and
    # under-report every real stop.
    first = wanted["signal_date"].min()
    sessions = [d for d in sessions if d >= first]

    by_date: dict[date, pd.DataFrame] = {
        day: group.sort_values("score", ascending=False)
        for day, group in wanted.groupby("signal_date")
    }

    capital = float(CFG.simulation.start_capital_inr)
    max_open = int(CFG.simulation.max_open_trades)
    open_positions: dict[str, Position] = {}
    pending_exits: dict[str, str] = {}      # symbol -> reason
    trades: list[dict] = []
    equity_rows: list[dict] = []
    skipped = {"cash": 0, "circuit": 0, "slot": 0}

    def close_position(position: Position, exit_day: date, exit_price: float,
                       reason: str) -> None:
        nonlocal capital
        slip = slippage_pct(position.bucket) / 100.0
        fill = exit_price * (1.0 - slip)
        buy_value = position.quantity * position.entry_price
        sell_value = position.quantity * fill
        charge = costs.round_trip(buy_value, sell_value)
        pnl = sell_value - buy_value - charge
        capital += sell_value - charge
        trades.append(
            {
                "symbol": position.symbol, "setup": position.setup,
                "bucket": position.bucket, "signal_date": position.signal_date,
                "entry_date": position.entry_date, "entry_price": position.entry_price,
                "quantity": position.quantity, "buy_value": round(buy_value, 2),
                "exit_date": exit_day, "exit_price": round(fill, 4),
                "sell_value": round(sell_value, 2), "costs_inr": round(charge, 2),
                "pnl_inr": round(pnl, 2),
                "result_pct": round(pnl / buy_value * 100.0, 3) if buy_value else 0.0,
                "holding_days": (exit_day - position.entry_date).days,
                "exit_reason": reason, "score": position.score,
            }
        )

    for day in sessions:
        # --- 1. exits that were armed yesterday fill at today's open
        for symbol in list(pending_exits):
            position = open_positions.get(symbol)
            price = prices.get(symbol)
            if position is None or price is None or day not in price.index:
                continue
            i = price.index[day]
            if _locked_down(price, i):
                continue        # cannot sell into a lower circuit; try again tomorrow
            close_position(position, day, float(price.open[i]), pending_exits.pop(symbol))
            open_positions.pop(symbol, None)

        # --- 2. arm an exit when today's close is below the slow Supertrend
        for symbol, position in open_positions.items():
            if symbol in pending_exits:
                continue
            price = prices.get(symbol)
            if price is None or day not in price.index:
                continue
            i = price.index[day]
            if np.isfinite(price.slow_line[i]) and price.close[i] < price.slow_line[i]:
                pending_exits[symbol] = "close below slow ST"
            elif take_profit_pct is not None:
                gain = (price.close[i] / position.entry_price - 1.0) * 100.0
                if gain >= take_profit_pct:
                    pending_exits[symbol] = "take profit"

        # --- 3. new entries from yesterday's signals, best score first
        todays = by_date.get(day)
        if todays is not None:
            for signal in todays.itertuples(index=False):
                free = max_open - len(open_positions)
                if free <= 0:
                    skipped["slot"] += 1
                    continue
                symbol = signal.symbol
                if symbol in open_positions:
                    continue
                price = prices.get(symbol)
                if price is None or day not in price.index:
                    continue
                i = price.index[day]
                if i + 1 >= len(price.dates):
                    continue
                entry_idx = i + 1
                if _locked_up(price, entry_idx):
                    skipped["circuit"] += 1
                    continue

                slip = slippage_pct(signal.bucket) / 100.0
                fill = float(price.open[entry_idx]) * (1.0 + slip)
                if not np.isfinite(fill) or fill <= 0:
                    continue

                allocation = capital / free
                lot = price.lot_size if signal.bucket == "SME" else 1
                units = int(allocation // (fill * lot))
                quantity = units * lot
                if quantity <= 0:
                    skipped["cash"] += 1
                    continue
                buy_value = quantity * fill
                if buy_value > capital:
                    skipped["cash"] += 1
                    continue

                capital -= buy_value
                open_positions[symbol] = Position(
                    symbol=symbol, setup=signal.setup, bucket=signal.bucket,
                    signal_date=signal.signal_date, entry_date=price.dates[entry_idx],
                    entry_price=fill, quantity=quantity, score=float(signal.score))

        # --- 4. mark to market
        held = 0.0
        for symbol, position in open_positions.items():
            price = prices.get(symbol)
            if price is None or day not in price.index:
                held += position.quantity * position.entry_price
                continue
            held += position.quantity * float(price.close[price.index[day]])
        equity_rows.append({"date": day, "cash": round(capital, 2),
                            "holdings": round(held, 2),
                            "equity": round(capital + held, 2),
                            "open_trades": len(open_positions)})

    # --- end of data: close what is still open at the last close (spec 15.1)
    open_at_end = len(open_positions)
    for symbol, position in list(open_positions.items()):
        price = prices.get(symbol)
        if price is None or not price.dates:
            continue
        i = len(price.dates) - 1
        close_position(position, price.dates[i], float(price.close[i]), "open at end")
        open_positions.pop(symbol, None)

    # every rupee is accounted for: cash now equals start capital plus the P&L of
    # every closed trade, so the two ways of stating the result must agree
    end_capital = capital
    if trades:
        from_pnl = float(CFG.simulation.start_capital_inr) + sum(t["pnl_inr"] for t in trades)
        if abs(from_pnl - end_capital) > 1.0:
            log.warning("capital mismatch: cash %.2f vs start + P&L %.2f",
                        end_capital, from_pnl)

    return Simulation(
        trades=pd.DataFrame(trades, columns=TRADE_COLUMNS),
        equity=pd.DataFrame(equity_rows),
        start_capital=float(CFG.simulation.start_capital_inr),
        end_capital=round(end_capital, 2),
        open_at_end=open_at_end,
        skipped_no_cash=skipped["cash"],
        skipped_circuit=skipped["circuit"],
        skipped_no_slot=skipped["slot"],
    )


# ------------------------------------------------------------------------- metrics

def max_drawdown(equity: pd.Series) -> tuple[float, float]:
    """(rupees, percent) of the deepest peak-to-trough fall."""
    if equity.empty:
        return 0.0, 0.0
    values = equity.to_numpy(dtype="float64")
    peaks = np.maximum.accumulate(values)
    drops = peaks - values
    i = int(np.argmax(drops))
    return round(float(drops[i]), 2), round(float(drops[i] / peaks[i] * 100.0), 2)


def longest_losing_streak(results: pd.Series) -> int:
    longest = current = 0
    for value in results:
        current = current + 1 if value < 0 else 0
        longest = max(longest, current)
    return longest


def report_metrics(sim: Simulation) -> dict:
    """Spec 15.2."""
    trades = sim.trades
    if trades.empty:
        return {"trades": 0}

    wins = trades.loc[trades["pnl_inr"] > 0]
    losses = trades.loc[trades["pnl_inr"] <= 0]
    gross_win = float(wins["pnl_inr"].sum())
    gross_loss = float(-losses["pnl_inr"].sum())
    dd_inr, dd_pct = max_drawdown(sim.equity["equity"]) if not sim.equity.empty else (0, 0)

    days = ((sim.equity["date"].iloc[-1] - sim.equity["date"].iloc[0]).days
            if len(sim.equity) > 1 else 0)
    years = days / 365.25 if days else 0.0
    cagr = (((sim.end_capital / sim.start_capital) ** (1 / years) - 1) * 100.0
            if years > 0 and sim.end_capital > 0 else float("nan"))

    return {
        "trades": len(trades),
        "profit_trades_per_100": round(len(wins) / len(trades) * 100.0, 1),
        "loss_trades_per_100": round(len(losses) / len(trades) * 100.0, 1),
        "win_rate_pct": round(len(wins) / len(trades) * 100.0, 1),
        "total_pnl_inr": sim.pnl_inr,
        "total_pnl_pct": sim.pnl_pct,
        "cagr_pct": round(cagr, 2) if np.isfinite(cagr) else None,
        "avg_win_inr": round(float(wins["pnl_inr"].mean()), 2) if len(wins) else 0.0,
        "avg_loss_inr": round(float(losses["pnl_inr"].mean()), 2) if len(losses) else 0.0,
        "biggest_win_inr": round(float(trades["pnl_inr"].max()), 2),
        "biggest_loss_inr": round(float(trades["pnl_inr"].min()), 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "max_drawdown_inr": dd_inr,
        "max_drawdown_pct": dd_pct,
        "longest_losing_streak": longest_losing_streak(trades["pnl_inr"]),
        "avg_holding_days": round(float(trades["holding_days"].mean()), 1),
        "total_costs_inr": round(float(trades["costs_inr"].sum()), 2),
        "open_at_end": sim.open_at_end,
        "skipped_no_cash": sim.skipped_no_cash,
        "skipped_circuit": sim.skipped_circuit,
        "skipped_no_slot": sim.skipped_no_slot,
    }


def _replay(results: np.ndarray, start: float, slots: int) -> tuple[float, float]:
    """Compound one ordering of per-trade results. Returns (final capital, worst DD %)."""
    capital = start
    peak = capital
    worst = 0.0
    for result in results:
        capital += capital / slots * result        # one slot's worth of the cash free then
        peak = max(peak, capital)
        if peak > 0:
            worst = max(worst, (peak - capital) / peak * 100.0)
    return capital, worst


def luck_check(sim: Simulation, runs: int | None = None, seed: int = 20261209) -> dict:
    """How much of the result is the order trades arrived in, and how much is luck of
    the draw (spec 15.2).

    Spec 15.2 asks for percentiles of final capital, drawdown and profitable trades per
    100 from replaying the trades "in random orders". Reordering alone cannot move two
    of those three:

      * final capital is a product of per-trade factors, and multiplication does not
        care about order, so every permutation ends on the same rupee;
      * the count of profitable trades is a property of the list, not its order.

    Only the drawdown is path-dependent. So reporting a permutation "range" for the
    other two would be a constant dressed up as a range. Both views are returned:

      `reordered`  the same trades in a new order -- answers "how much did the sequence
                   flatter my drawdown?"
      `resampled`  the same number of trades drawn WITH replacement -- answers "if I had
                   caught a different sample of setups like these, where might I have
                   landed?", which is the range worth reading.
    """
    results = sim.trades["result_pct"].to_numpy(dtype="float64") / 100.0
    if len(results) == 0:
        return {}
    runs = int(CFG.simulation.luck_check_runs) if runs is None else int(runs)
    rng = np.random.default_rng(seed)
    slots = int(CFG.simulation.max_open_trades)
    n = len(results)

    order_dd = np.empty(runs)
    draw_final = np.empty(runs)
    draw_dd = np.empty(runs)
    draw_profitable = np.empty(runs)

    for run in range(runs):
        _, worst = _replay(rng.permutation(results), sim.start_capital, slots)
        order_dd[run] = worst

        sample = rng.choice(results, size=n, replace=True)
        final, worst = _replay(sample, sim.start_capital, slots)
        draw_final[run] = final
        draw_dd[run] = worst
        draw_profitable[run] = float((sample > 0).mean() * 100.0)

    def band(values: np.ndarray) -> dict:
        p5, p50, p95 = np.percentile(values, [5, 50, 95])
        return {"p5": round(float(p5), 2), "p50": round(float(p50), 2),
                "p95": round(float(p95), 2)}

    fixed_final, _ = _replay(results, sim.start_capital, slots)
    return {
        "runs": runs, "seed": seed, "trades": n,
        "reordered": {
            "max_drawdown_pct": band(order_dd),
            "final_capital_is_invariant": round(float(fixed_final), 2),
            "profitable_per_100_is_invariant": round(float((results > 0).mean() * 100.0), 1),
        },
        "resampled": {
            "final_capital": band(draw_final),
            "max_drawdown_pct": band(draw_dd),
            "profitable_per_100": band(draw_profitable),
        },
    }


# -------------------------------------------------------------------------- report

def nifty_buy_and_hold(sessions: list[date], start_capital: float) -> pd.DataFrame:
    """The same money in the Nifty 50 over the same dates (spec 15.2)."""
    from .backtest import nifty_series

    nifty = nifty_series()
    if nifty.empty or not sessions:
        return pd.DataFrame(columns=["date", "equity"])
    closes = dict(zip(nifty["date"], nifty["close"]))
    first = next((closes[d] for d in sessions if d in closes), None)
    if not first:
        return pd.DataFrame(columns=["date", "equity"])
    rows = [{"date": d, "equity": round(start_capital * closes[d] / first, 2)}
            for d in sessions if d in closes]
    return pd.DataFrame(rows)


def write_report(sim: Simulation, metrics: dict, luck: dict) -> "Path":
    from pathlib import Path

    from .backtest import _md_table
    from .config import BACKTEST, ensure_dirs

    ensure_dirs()
    BACKTEST.mkdir(parents=True, exist_ok=True)
    trades = sim.trades

    bench = nifty_buy_and_hold(list(sim.equity["date"]), sim.start_capital)
    bench_end = float(bench["equity"].iloc[-1]) if not bench.empty else None

    lines: list[str] = [
        "# Trading simulation",
        "",
        f"Rs {sim.start_capital:,.0f} start capital, at most "
        f"{CFG.simulation.max_open_trades} open trades, each new trade sized from the "
        f"cash free at the time. Entry is the next open plus slippage, exit is the next "
        f"open after a close below the slow (12,3) Supertrend, minus slippage. Real "
        f"costs from `costs.py`, not a flat percentage.",
        "",
        f"Setups traded: {', '.join(CFG.simulation.setups_traded)}.",
        "",
        "## The owner's question, answered",
        "",
    ]
    if not metrics.get("trades"):
        lines += ["No trades were taken.", ""]
    else:
        lines += [
            f"Out of **{metrics['trades']} trades**, "
            f"**{metrics['profit_trades_per_100']:.0f} of every 100 made a profit** and "
            f"{metrics['loss_trades_per_100']:.0f} made a loss.",
            "",
            f"Final capital **Rs {sim.end_capital:,.0f}** from Rs "
            f"{sim.start_capital:,.0f}: **{sim.pnl_pct:+.1f}%** "
            f"(Rs {sim.pnl_inr:+,.0f})"
            + (f", against Rs {bench_end:,.0f} "
               f"({(bench_end / sim.start_capital - 1) * 100:+.1f}%) for the same money "
               f"left in the Nifty 50." if bench_end else "."),
            "",
            f"Rs {metrics['total_costs_inr']:,.0f} of that went on costs and taxes.",
            "",
            "## Everything else", "",
            _md_table(pd.DataFrame([{"metric": k, "value": v}
                                    for k, v in metrics.items()])),
            "",
        ]

    if luck:
        resampled = luck["resampled"]
        reordered = luck["reordered"]
        lines += [
            "## Luck check", "",
            f"{luck['runs']:,} replays of the same {luck['trades']} per-trade results, "
            f"fixed seed {luck['seed']}.",
            "",
            "**Reordering the same trades** cannot change the final capital: the "
            "per-trade factors multiply, and multiplication does not care about order. "
            "Nor can it change how many trades were profitable, which is a property of "
            "the list. So those two are stated once, not as a range. What the order "
            "does change is the drawdown:",
            "",
            f"- Final capital, every ordering: **Rs "
            f"{reordered['final_capital_is_invariant']:,.0f}**",
            f"- Profitable per 100, every ordering: "
            f"**{reordered['profitable_per_100_is_invariant']:.0f}**",
            f"- Max drawdown: **{reordered['max_drawdown_pct']['p5']:.1f}% to "
            f"{reordered['max_drawdown_pct']['p95']:.1f}%** "
            f"(median {reordered['max_drawdown_pct']['p50']:.1f}%)",
            "",
            "**Drawing a different sample of trades** from the same distribution is the "
            "range worth reading, because it asks what a different run of similar setups "
            "might have produced:",
            "",
            f"- In 90% of draws, final capital was between **Rs "
            f"{resampled['final_capital']['p5']:,.0f} and Rs "
            f"{resampled['final_capital']['p95']:,.0f}** "
            f"(median Rs {resampled['final_capital']['p50']:,.0f}).",
            f"- Between **{resampled['profitable_per_100']['p5']:.0f} and "
            f"{resampled['profitable_per_100']['p95']:.0f} of 100 trades** were "
            f"profitable.",
            f"- Max drawdown between **{resampled['max_drawdown_pct']['p5']:.1f}% and "
            f"{resampled['max_drawdown_pct']['p95']:.1f}%**.",
            "",
        ]

    if not trades.empty:
        by_setup = trades.groupby("setup").agg(
            trades=("pnl_inr", "size"),
            profit_per_100=("pnl_inr", lambda s: round((s > 0).mean() * 100, 1)),
            total_pnl_inr=("pnl_inr", lambda s: round(s.sum(), 0)),
            avg_result_pct=("result_pct", lambda s: round(s.mean(), 2)),
        ).reset_index().sort_values("total_pnl_inr", ascending=False)
        by_bucket = trades.groupby("bucket").agg(
            trades=("pnl_inr", "size"),
            profit_per_100=("pnl_inr", lambda s: round((s > 0).mean() * 100, 1)),
            total_pnl_inr=("pnl_inr", lambda s: round(s.sum(), 0)),
            avg_result_pct=("result_pct", lambda s: round(s.mean(), 2)),
        ).reset_index().sort_values("total_pnl_inr", ascending=False)
        lines += ["## By setup", "", _md_table(by_setup), "",
                  "## By bucket", "",
                  "Penny and SME fills stay optimistic even with slippage: thin books, "
                  "circuits and operator activity are not modelled.", "",
                  _md_table(by_bucket), ""]

    lines += [
        "## What was turned away", "",
        f"- {sim.skipped_no_slot:,} signals arrived with all "
        f"{CFG.simulation.max_open_trades} slots full. This is the gap between the "
        f"signal study and real money: the study counts every signal, this can only "
        f"hold ten.",
        f"- {sim.skipped_no_cash:,} were skipped because one share or lot cost more than "
        f"the slot allowed.",
        f"- {sim.skipped_circuit:,} were skipped because the entry day opened at the "
        f"upper circuit.",
        f"- {sim.open_at_end} positions were still open at the end and were closed at "
        f"the last close.",
        "",
        "## What this does not tell you", "",
        "- One run of one strategy over one 3-year period. The luck check is there "
        "because a single equity curve is a single draw.",
        "- Slippage is a flat per-bucket percentage, not a model of the order book.",
        "- Past results do not carry forward. This is a screener, not a system.",
        "",
    ]

    trades.to_csv(BACKTEST / "trades.csv", index=False)
    if not sim.equity.empty:
        equity = sim.equity.merge(bench.rename(columns={"equity": "nifty_equity"}),
                                  on="date", how="left")
        equity.to_csv(BACKTEST / "equity_curve.csv", index=False)
    path = BACKTEST / "REPORT_SIMULATION.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run_and_report(signals: pd.DataFrame) -> tuple[Simulation, dict, "Path"]:
    sim = simulate(signals)
    metrics = report_metrics(sim)
    luck = luck_check(sim)
    return sim, metrics, write_report(sim, metrics, luck)
