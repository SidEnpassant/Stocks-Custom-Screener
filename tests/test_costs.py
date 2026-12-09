"""Transaction costs (spec 15.3, 18.1).

Spec 18.1 asks for a match against "a published calculator example within 1 rupee".
https://zerodha.com/charges/ publishes the rate table but no worked equity-delivery
example, so there is no third-party total to compare with. These tests instead pin every
line item to hand arithmetic off that table, which is what would catch the real risk: a
misread GST base, or charging stamp duty on the sell side.
"""

from __future__ import annotations

import pytest

from scanner import costs


BUY = 100_000.0
SELL = 110_000.0


def test_buy_leg_line_by_line():
    """100,000 buy, worked out by hand from the rate table."""
    c = costs.leg_charges(BUY, side="buy")
    assert c.brokerage == pytest.approx(0.0)                 # delivery is free
    assert c.stt == pytest.approx(100.0)                     # 0.1%
    assert c.transaction == pytest.approx(3.07)              # 0.00307%
    assert c.sebi == pytest.approx(0.10)                     # 10 per crore
    assert c.ipft == pytest.approx(0.0001)                   # 0.01 per crore
    assert c.stamp_duty == pytest.approx(15.0)               # 0.015%, buy only
    assert c.gst == pytest.approx((0.0 + 3.07 + 0.10 + 0.0001) * 0.18)
    assert c.dp == pytest.approx(0.0)                        # nothing on a buy
    assert c.total == pytest.approx(118.74, abs=0.01)


def test_sell_leg_line_by_line():
    c = costs.leg_charges(SELL, side="sell")
    assert c.stt == pytest.approx(110.0)
    assert c.transaction == pytest.approx(3.377)
    assert c.stamp_duty == pytest.approx(0.0)                # never on a sell
    assert c.dp == pytest.approx(15.34)                      # per scrip, GST included
    assert c.gst == pytest.approx((3.377 + 0.11 + 0.00011) * 0.18)
    # 110 + 3.377 + 0.11 + 0.00011 + 0.6277 + 15.34 = 129.4548
    assert c.total == pytest.approx(129.45, abs=0.01)


def test_gst_excludes_stt_and_stamp_duty():
    """The base is brokerage + transaction + SEBI + IPFT, and nothing else."""
    c = costs.leg_charges(BUY, side="buy")
    base = c.brokerage + c.transaction + c.sebi + c.ipft
    assert c.gst == pytest.approx(base * costs.GST_PCT / 100.0)
    # if STT were in the base the GST would be roughly 18 rupees larger
    assert c.gst < 1.0


def test_dp_charge_is_not_grossed_up_again():
    """15.34 already contains 2.34 of GST (3.5 CDSL + 9.5 broker + 2.34 GST)."""
    c = costs.leg_charges(SELL, side="sell")
    assert c.dp == pytest.approx(costs.DP_CHARGE_PER_SELL)
    assert c.gst < 1.0


def test_round_trip_is_the_sum_of_both_legs():
    expected = (costs.leg_charges(BUY, side="buy").total
                + costs.leg_charges(SELL, side="sell").total)
    assert costs.round_trip(BUY, SELL) == pytest.approx(expected, abs=0.01)
    assert costs.round_trip(BUY, SELL) == pytest.approx(248.20, abs=0.05)


def test_round_trip_percent_is_well_under_the_quick_study_approximation():
    """config's cost_round_trip_pct of 0.25 is the backtest's rough figure.

    The real cost on a 1 lakh trade is about a quarter of a percent, so the
    approximation is reasonable -- and slightly conservative on a winning trade.
    """
    pct = costs.round_trip_pct(BUY, SELL)
    assert 0.2 < pct < 0.3


def test_small_trades_are_dominated_by_the_dp_charge():
    """A small trade costs multiples of a big one, proportionally: real for penny stocks."""
    small = costs.round_trip_pct(2_000.0, 2_200.0)
    big = costs.round_trip_pct(BUY, SELL)
    assert small == pytest.approx(1.0, abs=0.05)
    assert small > big * 4                      # the flat DP charge does this
    charges = costs.leg_charges(2_200.0, side="sell")
    assert charges.dp / charges.total > 0.8


def test_non_individual_brokerage_is_capped_at_twenty():
    small = costs.leg_charges(10_000.0, side="buy", individual=False)
    assert small.brokerage == pytest.approx(10.0)            # 0.1% of 10,000
    large = costs.leg_charges(1_000_000.0, side="buy", individual=False)
    assert large.brokerage == pytest.approx(20.0)            # the cap
    assert costs.leg_charges(1_000_000.0, side="buy").brokerage == pytest.approx(0.0)


def test_net_proceeds_deducts_both_legs():
    quantity, buy, sell = 100, 1_000.0, 1_100.0
    gross = quantity * (sell - buy)
    net = costs.net_proceeds(quantity, buy, sell)
    assert net < gross
    assert gross - net == pytest.approx(costs.round_trip(100_000.0, 110_000.0), abs=0.01)


def test_a_losing_trade_still_pays_costs():
    net = costs.net_proceeds(100, 1_000.0, 900.0)
    assert net < -10_000.0


def test_zero_and_negative_values_are_safe():
    assert costs.leg_charges(0.0, side="buy").total == pytest.approx(0.0)
    assert costs.leg_charges(-5.0, side="buy").total == pytest.approx(0.0)
    assert costs.round_trip_pct(0.0, 100.0) == 0.0


def test_an_unknown_side_is_rejected():
    with pytest.raises(ValueError, match="buy or sell"):
        costs.leg_charges(100.0, side="hold")


def test_configurable_dp_charge():
    """Spec 15.3 wants the DP charge configurable; brokers differ."""
    c = costs.leg_charges(SELL, side="sell", dp_charge=20.0)
    assert c.dp == pytest.approx(20.0)


def test_the_rate_table_matches_the_verified_figures():
    """A deliberate tripwire: changing a rate without re-verifying breaks this."""
    assert costs.STT_PCT == 0.1
    assert costs.NSE_TRANSACTION_PCT == 0.00307      # NOT the 0.00297 in spec 15.3
    assert costs.SEBI_PER_CRORE == 10.0
    assert costs.STAMP_DUTY_PCT == 0.015
    assert costs.GST_PCT == 18.0
    assert costs.DP_CHARGE_PER_SELL == 15.34
    assert costs.BROKERAGE_PER_ORDER == 0.0
