"""Trade simulation (spec 15, 18.5).

Every case drives the event loop over hand-written candles, so the arithmetic is
checkable by hand and nothing depends on a backfill being present.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from scanner import costs, simulate
from scanner.config import CFG

DAYS = [date(2025, 1, 6) + timedelta(days=n) for n in range(12)]


def prices_for(candles: list[tuple[float, float, float, float]], *,
               slow: float | list[float] = 1.0, lot_size: int = 1,
               days: list[date] | None = None) -> simulate.Prices:
    """Hand-written candles as a Prices object. `slow` defaults far below, so no stop."""
    days = DAYS[: len(candles)] if days is None else days
    arrays = {k: np.array([c[i] for c in candles], dtype="float64")
              for i, k in enumerate(("open", "high", "low", "close"))}
    slow_line = (np.full(len(candles), float(slow), dtype="float64")
                 if not isinstance(slow, list)
                 else np.array(slow, dtype="float64"))
    return simulate.Prices(dates=list(days), index={d: i for i, d in enumerate(days)},
                           slow_line=slow_line, lot_size=lot_size, **arrays)


def signal(symbol: str = "TESTCO", *, setup: str = "D", day: date = DAYS[0],
           score: float = 50.0, bucket: str = "large") -> dict:
    return {"symbol": symbol, "setup": setup, "signal_date": day, "score": score,
            "bucket": bucket}


def flat(n: int, price: float = 100.0) -> list[tuple[float, float, float, float]]:
    return [(price, price * 1.01, price * 0.99, price)] * n


# ---------------------------------------------------------------- position sizing

def test_sizing_rounds_down_to_whole_shares():
    """Spec 15.1: allocation / price, rounded DOWN, never part of a share."""
    sim = simulate.simulate(
        pd.DataFrame([signal()]),
        sessions=DAYS[:4],
        prices={"TESTCO": prices_for(flat(4, 333.0))},
        setups={"D"})
    trade = sim.trades.iloc[0]
    allocation = CFG.simulation.start_capital_inr / CFG.simulation.max_open_trades
    fill = 333.0 * (1 + simulate.slippage_pct("large") / 100.0)
    assert trade["quantity"] == int(allocation // fill)
    assert trade["buy_value"] <= allocation + 0.01


def test_sme_buys_whole_lots_only():
    """Spec 15.1: SME trades in fixed lots, so the quantity is a multiple of the lot."""
    sim = simulate.simulate(
        pd.DataFrame([signal(bucket="SME")]),
        sessions=DAYS[:4],
        prices={"TESTCO": prices_for(flat(4, 5.0), lot_size=1200)},
        setups={"D"})
    trade = sim.trades.iloc[0]
    assert trade["quantity"] % 1200 == 0
    assert trade["quantity"] > 0


def test_a_share_costlier_than_the_allocation_is_skipped():
    """One slot is 10,000, so a 60,000 share cannot be bought at all."""
    sim = simulate.simulate(
        pd.DataFrame([signal()]),
        sessions=DAYS[:4],
        prices={"TESTCO": prices_for(flat(4, 60_000.0))},
        setups={"D"})
    assert sim.trades.empty
    assert sim.skipped_no_cash == 1


def test_an_sme_lot_costlier_than_the_allocation_is_skipped():
    sim = simulate.simulate(
        pd.DataFrame([signal(bucket="SME")]),
        sessions=DAYS[:4],
        prices={"TESTCO": prices_for(flat(4, 500.0), lot_size=1200)},
        setups={"D"})
    assert sim.trades.empty
    assert sim.skipped_no_cash == 1


def test_at_most_max_open_trades_are_held():
    """Spec 15.1: 10 slots, and the 11th same-day signal waits."""
    max_open = int(CFG.simulation.max_open_trades)
    symbols = [f"S{n:02d}" for n in range(max_open + 5)]
    signals = pd.DataFrame([signal(s, score=100 - n) for n, s in enumerate(symbols)])
    sim = simulate.simulate(
        signals, sessions=DAYS[:5],
        prices={s: prices_for(flat(5, 100.0)) for s in symbols},
        setups={"D"})
    assert sim.equity["open_trades"].max() == max_open
    assert sim.skipped_no_slot == 5
    assert len(sim.trades) == max_open


def test_the_highest_score_gets_the_slot():
    """Spec 15.1 orders same-day signals by score."""
    signals = pd.DataFrame([signal("LOW", score=10.0), signal("HIGH", score=90.0)])
    with_one_slot = {"LOW": prices_for(flat(4, 100.0)), "HIGH": prices_for(flat(4, 100.0))}
    sim = simulate.simulate(signals, sessions=DAYS[:4], prices=with_one_slot, setups={"D"})
    # both fit here, but the order of entry follows the score
    assert list(sim.trades.sort_values("entry_date")["symbol"])[0] == "HIGH"


def test_a_stock_already_held_is_not_bought_again():
    signals = pd.DataFrame([signal(day=DAYS[0]), signal(day=DAYS[1])])
    sim = simulate.simulate(signals, sessions=DAYS[:5],
                            prices={"TESTCO": prices_for(flat(5, 100.0))}, setups={"D"})
    assert len(sim.trades) == 1


# -------------------------------------------------------------------------- exits

def test_exit_is_the_next_open_after_a_close_below_the_slow_line():
    candles = [
        (100, 101, 99, 100),      # signal day
        (100, 101, 99, 100),      # entry here
        (100, 101, 80, 85),       # closes below the slow line of 90
        (88, 89, 87, 88),         # exit fills at this open
        (88, 89, 87, 88),
    ]
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:5],
                            prices={"TESTCO": prices_for(candles, slow=90.0)},
                            setups={"D"})
    trade = sim.trades.iloc[0]
    assert trade["exit_date"] == DAYS[3]
    slip = simulate.slippage_pct("large") / 100.0
    assert trade["exit_price"] == pytest.approx(88.0 * (1 - slip))
    assert trade["exit_reason"] == "close below slow ST"


def test_a_gap_down_fills_at_the_gap_not_at_the_stop_line():
    """Spec 15.1: the fill is the open, however far below the line it is."""
    candles = [
        (100, 101, 99, 100),
        (100, 101, 99, 100),
        (100, 101, 80, 85),       # below the slow line
        (60, 62, 59, 61),         # gaps far below
        (60, 62, 59, 61),
    ]
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:5],
                            prices={"TESTCO": prices_for(candles, slow=90.0)},
                            setups={"D"})
    trade = sim.trades.iloc[0]
    slip = simulate.slippage_pct("large") / 100.0
    assert trade["exit_price"] == pytest.approx(60.0 * (1 - slip))
    assert trade["result_pct"] < -35.0


def test_a_lower_circuit_delays_the_exit_to_the_next_tradeable_candle():
    """Spec 15.1's penny-stock behaviour: you cannot sell into a locked-down open."""
    candles = [
        (100, 101, 99, 100),
        (100, 101, 99, 100),      # entry
        (100, 101, 80, 85),       # arms the exit
        (80, 80, 80, 80),         # locked down: open == low == close, lower than before
        (75, 78, 74, 77),         # the first candle that can actually be sold
    ]
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:5],
                            prices={"TESTCO": prices_for(candles, slow=90.0)},
                            setups={"D"})
    trade = sim.trades.iloc[0]
    assert trade["exit_date"] == DAYS[4]
    slip = simulate.slippage_pct("large") / 100.0
    assert trade["exit_price"] == pytest.approx(75.0 * (1 - slip))


def test_an_upper_circuit_entry_is_skipped():
    candles = [
        (100, 101, 99, 100),
        (120, 120, 120, 120),     # locked up at the open: nothing to buy
        (120, 125, 119, 124),
    ]
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:3],
                            prices={"TESTCO": prices_for(candles)}, setups={"D"})
    assert sim.trades.empty
    assert sim.skipped_circuit == 1


def test_positions_open_at_the_end_are_closed_at_the_last_close():
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:4],
                            prices={"TESTCO": prices_for(flat(4, 100.0))}, setups={"D"})
    trade = sim.trades.iloc[0]
    assert trade["exit_reason"] == "open at end"
    assert sim.open_at_end == 1


def test_take_profit_is_off_by_default_and_works_when_set():
    candles = [
        (100, 101, 99, 100),
        (100, 101, 99, 100),      # entry near 100
        (100, 130, 99, 125),      # +25%
        (125, 126, 124, 125),
        (125, 126, 124, 125),
    ]
    prices = {"TESTCO": prices_for(candles)}
    without = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:5],
                                prices=prices, setups={"D"})
    assert without.trades.iloc[0]["exit_reason"] == "open at end"

    with_tp = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:5],
                                prices=prices, setups={"D"}, take_profit_pct=20.0)
    trade = with_tp.trades.iloc[0]
    assert trade["exit_reason"] == "take profit"
    assert trade["exit_date"] == DAYS[3]


# -------------------------------------------------------------------------- costs

def test_costs_are_charged_on_both_sides():
    sim = simulate.simulate(pd.DataFrame([signal()]), sessions=DAYS[:4],
                            prices={"TESTCO": prices_for(flat(4, 100.0))}, setups={"D"})
    trade = sim.trades.iloc[0]
    expected = costs.round_trip(trade["buy_value"], trade["sell_value"])
    assert trade["costs_inr"] == pytest.approx(expected, abs=0.01)
    assert trade["costs_inr"] > 0
    # a flat trade therefore loses money
    assert trade["pnl_inr"] < 0


def test_slippage_hurts_both_sides():
    """Buying pays up, selling takes less: the entry fill is above the open."""
    sim = simulate.simulate(pd.DataFrame([signal(bucket="penny")]), sessions=DAYS[:4],
                            prices={"TESTCO": prices_for(flat(4, 5.0))}, setups={"D"})
    trade = sim.trades.iloc[0]
    slip = simulate.slippage_pct("penny") / 100.0
    assert slip == pytest.approx(1.0 / 100.0)
    assert trade["entry_price"] == pytest.approx(5.0 * (1 + slip))
    assert trade["exit_price"] == pytest.approx(5.0 * (1 - slip))


def test_slippage_by_bucket_comes_from_config():
    assert simulate.slippage_pct("large") < simulate.slippage_pct("small")
    assert simulate.slippage_pct("penny") == simulate.slippage_pct("SME")
    assert simulate.slippage_pct("nonsense") == simulate.slippage_pct("small")


def test_capital_is_conserved():
    symbols = ["A", "B", "C"]
    signals = pd.DataFrame([signal(s) for s in symbols])
    sim = simulate.simulate(signals, sessions=DAYS[:6],
                            prices={s: prices_for(flat(6, 100.0)) for s in symbols},
                            setups={"D"})
    assert sim.end_capital == pytest.approx(
        sim.start_capital + sim.trades["pnl_inr"].sum(), abs=1.0)


# ------------------------------------------------------------------------ metrics

def built_sim(results: list[float]) -> simulate.Simulation:
    """A Simulation with hand-chosen per-trade results, for the metric maths."""
    start = float(CFG.simulation.start_capital_inr)
    trades = pd.DataFrame(
        [
            {"symbol": f"S{n}", "setup": "D", "bucket": "large",
             "signal_date": DAYS[0], "entry_date": DAYS[0], "entry_price": 100.0,
             "quantity": 10, "buy_value": 1000.0, "exit_date": DAYS[1],
             "exit_price": 100.0 * (1 + r / 100), "sell_value": 1000.0 * (1 + r / 100),
             "costs_inr": 5.0, "pnl_inr": 1000.0 * r / 100, "result_pct": r,
             "holding_days": 5, "exit_reason": "close below slow ST", "score": 50.0}
            for n, r in enumerate(results)
        ]
    )
    equity = pd.DataFrame({"date": DAYS[: len(results)],
                           "equity": start + trades["pnl_inr"].cumsum()})
    return simulate.Simulation(trades=trades, equity=equity, start_capital=start,
                               end_capital=start + trades["pnl_inr"].sum())


def test_profit_and_loss_counts_per_100():
    metrics = simulate.report_metrics(built_sim([10, 10, 10, -5, -5, -5, -5, 20, -1, -1]))
    assert metrics["trades"] == 10
    assert metrics["profit_trades_per_100"] == pytest.approx(40.0)
    assert metrics["loss_trades_per_100"] == pytest.approx(60.0)
    assert metrics["profit_trades_per_100"] + metrics["loss_trades_per_100"] == 100.0


def test_profit_factor_and_extremes():
    metrics = simulate.report_metrics(built_sim([10, -5]))
    assert metrics["profit_factor"] == pytest.approx(2.0)
    assert metrics["biggest_win_inr"] == pytest.approx(100.0)
    assert metrics["biggest_loss_inr"] == pytest.approx(-50.0)


def test_max_drawdown():
    equity = pd.Series([100.0, 120.0, 90.0, 110.0])
    rupees, percent = simulate.max_drawdown(equity)
    assert rupees == pytest.approx(30.0)
    assert percent == pytest.approx(25.0)


def test_longest_losing_streak():
    assert simulate.longest_losing_streak(pd.Series([1, -1, -1, -1, 1, -1])) == 3
    assert simulate.longest_losing_streak(pd.Series([1, 2, 3])) == 0


def test_metrics_of_nothing():
    empty = simulate.Simulation(trades=pd.DataFrame(), equity=pd.DataFrame(),
                                start_capital=100_000.0, end_capital=100_000.0)
    assert simulate.report_metrics(empty) == {"trades": 0}


# --------------------------------------------------------------------- luck check

def test_reordering_cannot_change_the_final_capital():
    """The honest part of the luck check: a permutation of per-trade factors multiplies
    to the same number, so a "range" for final capital would be fiction."""
    sim = built_sim([10, -5, 20, -8, 3])
    check = simulate.luck_check(sim, runs=200)
    assert "final_capital" not in check["reordered"]
    assert check["reordered"]["final_capital_is_invariant"] > 0
    assert check["reordered"]["profitable_per_100_is_invariant"] == pytest.approx(60.0)
    # only the drawdown is path-dependent, and it does vary
    band = check["reordered"]["max_drawdown_pct"]
    assert band["p95"] >= band["p50"] >= band["p5"]
    assert band["p95"] > band["p5"]


def test_resampling_gives_a_real_range():
    sim = built_sim([10, -5, 20, -8, 3, 15, -12, 7, -3, 9])
    check = simulate.luck_check(sim, runs=500)
    band = check["resampled"]["final_capital"]
    assert band["p5"] < band["p50"] < band["p95"]
    wins = check["resampled"]["profitable_per_100"]
    assert wins["p5"] < wins["p95"]


def test_the_luck_check_is_reproducible_with_the_fixed_seed():
    """Spec 18.5."""
    sim = built_sim([10, -5, 20, -8, 3])
    first = simulate.luck_check(sim, runs=300)
    second = simulate.luck_check(sim, runs=300)
    assert first == second
    different = simulate.luck_check(sim, runs=300, seed=99)
    assert different["resampled"] != first["resampled"]


def test_luck_check_of_nothing():
    empty = simulate.Simulation(trades=pd.DataFrame({"result_pct": []}),
                                equity=pd.DataFrame(), start_capital=1.0, end_capital=1.0)
    assert simulate.luck_check(empty, runs=10) == {}
