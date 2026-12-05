"""Auction fees and profit math (all amounts in copper, per unit unless stated)."""
from __future__ import annotations


def deposit(vendor_price: float, rate: float) -> float:
    """Deposit per unit for one listing (lost if the auction doesn't sell)."""
    return max(1.0, (vendor_price or 0) * rate) if rate > 0 else 0.0


def sell_probability(daily_sold: float, avg_listed: float) -> float:
    """Rough chance that a competitively priced listing sells within its duration.

    Turnover = how much of the listed stock sells per day. Being the cheapest listing
    helps, hence the factor 2. Clamped to [0.1, 0.95]; 0.5 when we have no data.
    """
    if daily_sold is None or daily_sold != daily_sold:  # NaN
        return 0.5
    if avg_listed <= 0:
        return 0.95 if daily_sold > 0 else 0.1
    return max(0.1, min(0.95, 2.0 * daily_sold / avg_listed))


def net_profit(buy: float, sell: float, cut: float, deposit_unit: float, p_sell: float,
               transfer: float = 0.0) -> float:
    """Expected profit per unit of buying at `buy` and reselling at `sell`.

    profit = sell × (1 − cut) − buy − deposit × (1 − p_sell) − transfer
    Failed listings are assumed to be relisted, so a failure costs only the deposit.
    """
    return sell * (1.0 - cut) - buy - deposit_unit * (1.0 - p_sell) - transfer


def break_even_markup(cut: float) -> float:
    """How much more than the buy price you need to sell for (ignoring deposit)."""
    return 1.0 / (1.0 - cut) - 1.0
