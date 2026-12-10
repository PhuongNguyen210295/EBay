"""Profit / margin math. Margin is defined on revenue: profit / resale price.

All money is USD. Nothing here talks to the network, so it is unit-tested directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

from .fees import final_value_fee

ABSOLUTE_MIN_MARGIN = 0.05  # hard floor requested by the owner: never report anything below 5%


@dataclass(frozen=True)
class CostAssumptions:
    buyer_sales_tax_rate: float      # tax eBay collects from YOUR buyer; eBay charges FVF on it
    purchase_sales_tax_rate: float   # tax YOU pay when buying the item (0 with a resale certificate)
    outbound_shipping_cost: float    # what it costs you to ship the item to your buyer (you offer free shipping)
    packaging_cost: float = 0.0
    promoted_listing_rate: float = 0.0   # ad rate if you promote the listing (charged on total sale amount)
    insertion_fee: float = 0.0           # $0 within the 250 free listings/month, else $0.35
    fvf_rate_override: float | None = None


@dataclass(frozen=True)
class Deal:
    resale_price: float
    purchase_total: float
    fees: float
    other_costs: float
    profit: float
    margin: float
    max_purchase_total: float  # highest all-in purchase cost that still meets the minimum margin


def percentile(values: Iterable[float], p: float) -> float:
    """Linear-interpolated percentile, p in [0, 100]."""
    xs = sorted(values)
    if not xs:
        raise ValueError("no values")
    k = (len(xs) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def sell_side(resale_price: float, cats: Iterable[str], a: CostAssumptions) -> tuple[float, float]:
    """Return (eBay fees, other selling costs) for selling at `resale_price` with free shipping."""
    total_sale = resale_price * (1 + a.buyer_sales_tax_rate)
    fees = final_value_fee(total_sale, cats, a.fvf_rate_override)
    fees += round(total_sale * a.promoted_listing_rate, 2) + a.insertion_fee
    other = a.outbound_shipping_cost + a.packaging_cost
    return fees, other


def purchase_total(item_price: float, shipping: float, a: CostAssumptions) -> float:
    return round((item_price + shipping) * (1 + a.purchase_sales_tax_rate), 2)


def evaluate(resale_price: float, buy_price: float, buy_shipping: float, cats: Iterable[str],
             a: CostAssumptions, min_margin: float) -> Deal:
    cats = list(cats)
    fees, other = sell_side(resale_price, cats, a)
    cost = purchase_total(buy_price, buy_shipping, a)
    profit = round(resale_price - fees - other - cost, 2)
    margin = profit / resale_price if resale_price > 0 else -1.0
    max_cost = round(resale_price - fees - other - min_margin * resale_price, 2)
    return Deal(resale_price, cost, round(fees, 2), round(other, 2), profit, margin, max_cost)


def max_item_price(max_purchase_total: float, buy_shipping: float, a: CostAssumptions) -> float:
    """Highest item price / bid you can pay, given the shipping you will be charged."""
    return round(max_purchase_total / (1 + a.purchase_sales_tax_rate) - buy_shipping, 2)
