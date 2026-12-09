"""Indian equity-delivery transaction costs (spec 15.3).

Rates VERIFIED 2026-12-09 against https://zerodha.com/charges/ (spec VERIFY 19.7). One
table, one place to change:

| Component            | Rate                              | Side  |
|----------------------|-----------------------------------|-------|
| Brokerage            | 0 for delivery (individuals)      | both  |
| STT                  | 0.1% of value                     | both  |
| NSE transaction      | 0.00307% of value                 | both  |
| SEBI charges         | 10 per crore (0.0001%)            | both  |
| NSE IPFT             | 0.01 per crore (0.0000001%)       | both  |
| Stamp duty           | 0.015% of value                   | buy   |
| GST                  | 18% of (brokerage + transaction + SEBI + IPFT) | both |
| DP charge            | 15.34 per scrip, GST included     | sell  |

Two corrections to what the spec assumed:

  * the NSE transaction charge is **0.00307%**, not the 0.00297% in spec 15.3;
  * equity-delivery brokerage is **zero** for individuals, not 20 per order. The spec
    defaulted to 20 "conservative", which is right for a company/HUF account (0.1% or
    20, whichever is less) but overstates an individual's cost by 40 a round trip. Both
    are available; `BROKERAGE_PER_ORDER` is the default and is zero.

GST does **not** apply to STT or stamp duty, and the DP charge is already GST-inclusive,
so neither is grossed up again.

No worked example for equity delivery is published on that page, so spec 18.1's "matches
a published calculator example within 1 rupee" could not be met as written. The tests
instead verify each line item against the rate table by hand arithmetic, which is what
would catch a misread formula -- the GST base being the usual one.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- the rate table (spec 15.3) ---------------------------------------------------

BROKERAGE_PER_ORDER = 0.0        # equity delivery, individual account
BROKERAGE_NON_INDIVIDUAL_PCT = 0.1    # company/partnership/trust/HUF: 0.1% capped at 20
BROKERAGE_NON_INDIVIDUAL_CAP = 20.0

STT_PCT = 0.1                    # both sides
NSE_TRANSACTION_PCT = 0.00307    # both sides (VERIFIED: not 0.00297)
SEBI_PER_CRORE = 10.0            # both sides
IPFT_PER_CRORE = 0.01            # both sides
STAMP_DUTY_PCT = 0.015           # buy only
GST_PCT = 18.0                   # on brokerage + transaction + SEBI + IPFT
DP_CHARGE_PER_SELL = 15.34       # per scrip per sell, GST already included

_CRORE = 10_000_000.0


@dataclass(frozen=True)
class Charges:
    """Every line item for one leg, in rupees."""

    brokerage: float = 0.0
    stt: float = 0.0
    transaction: float = 0.0
    sebi: float = 0.0
    ipft: float = 0.0
    stamp_duty: float = 0.0
    gst: float = 0.0
    dp: float = 0.0

    @property
    def total(self) -> float:
        return round(self.brokerage + self.stt + self.transaction + self.sebi
                     + self.ipft + self.stamp_duty + self.gst + self.dp, 2)

    def as_dict(self) -> dict[str, float]:
        out = {k: round(v, 4) for k, v in self.__dict__.items()}
        out["total"] = self.total
        return out


def _brokerage(value: float, *, individual: bool) -> float:
    if individual:
        return BROKERAGE_PER_ORDER
    return min(value * BROKERAGE_NON_INDIVIDUAL_PCT / 100.0, BROKERAGE_NON_INDIVIDUAL_CAP)


def leg_charges(value: float, *, side: str, individual: bool = True,
                dp_charge: float = DP_CHARGE_PER_SELL) -> Charges:
    """Charges for one order. `side` is "buy" or "sell"; `value` is quantity x price."""
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be buy or sell, not {side!r}")
    value = max(0.0, float(value))

    brokerage = _brokerage(value, individual=individual)
    transaction = value * NSE_TRANSACTION_PCT / 100.0
    sebi = value * SEBI_PER_CRORE / _CRORE
    ipft = value * IPFT_PER_CRORE / _CRORE
    # GST applies to the service charges only, never to STT or stamp duty
    gst = (brokerage + transaction + sebi + ipft) * GST_PCT / 100.0

    return Charges(
        brokerage=brokerage,
        stt=value * STT_PCT / 100.0,
        transaction=transaction,
        sebi=sebi,
        ipft=ipft,
        stamp_duty=value * STAMP_DUTY_PCT / 100.0 if side == "buy" else 0.0,
        gst=gst,
        dp=dp_charge if side == "sell" else 0.0,
    )


def round_trip(buy_value: float, sell_value: float, *, individual: bool = True,
               dp_charge: float = DP_CHARGE_PER_SELL) -> float:
    """Total rupees of cost for a complete delivery trade."""
    return round(
        leg_charges(buy_value, side="buy", individual=individual).total
        + leg_charges(sell_value, side="sell", individual=individual,
                      dp_charge=dp_charge).total,
        2,
    )


def round_trip_pct(buy_value: float, sell_value: float, **kwargs) -> float:
    """Round-trip cost as a percentage of the buy value, for quick comparisons."""
    if buy_value <= 0:
        return 0.0
    return round_trip(buy_value, sell_value, **kwargs) / buy_value * 100.0


def net_proceeds(quantity: int, buy_price: float, sell_price: float, **kwargs) -> float:
    """Rupees left after a round trip, costs deducted from both legs."""
    buy_value = quantity * buy_price
    sell_value = quantity * sell_price
    return round(sell_value - buy_value - round_trip(buy_value, sell_value, **kwargs), 2)
