"""eBay.com (US) final value fees for sellers without an eBay Store.

Source: eBay Help, "Selling fees" (https://www.ebay.com/help/selling/fees-credits-invoices/selling-fees?id=4822),
read 2026-12-10. The fee is a percentage of the *total amount of the sale* (item price + shipping charged
+ handling + sales tax collected by eBay) plus a per-order fee of $0.30 (order <= $10) or $0.40 (order > $10).

Store subscribers, sellers below performance standards, and vehicle listings pay different rates. Use
`fvf_rate_override` in the config if those apply to you. Re-check the source page periodically: eBay
changes these rates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

PER_ORDER_FEE_SMALL = 0.30  # order total <= $10.00
PER_ORDER_FEE_LARGE = 0.40  # order total  > $10.00
SMALL_ORDER_THRESHOLD = 10.00


def _tiered(tiers: list[tuple[float, float]]) -> Callable[[float], float]:
    """Marginal tiers: [(upper_bound, rate), ...]; last upper bound may be inf."""

    def fee(total: float) -> float:
        out, lower = 0.0, 0.0
        for upper, rate in tiers:
            if total <= lower:
                break
            out += (min(total, upper) - lower) * rate
            lower = upper
        return out

    return fee


def _whole(threshold: float, rate_at_or_below: float, rate_above: float) -> Callable[[float], float]:
    """Single rate on the whole amount, chosen by whether the total exceeds a threshold."""
    return lambda total: total * (rate_at_or_below if total <= threshold else rate_above)


INF = float("inf")


@dataclass(frozen=True)
class FeeRule:
    name: str
    matches: Callable[[set[str]], bool]
    fvf: Callable[[float], float]
    per_order_fee: Callable[[float], float] | None = None  # None -> standard per-order fee


def _has(*names: str) -> Callable[[set[str]], bool]:
    return lambda cats: any(n in cats for n in names)


def _std_per_order(total: float) -> float:
    return PER_ORDER_FEE_SMALL if total <= SMALL_ORDER_THRESHOLD else PER_ORDER_FEE_LARGE


def _athletic_shoes(cats: set[str]) -> bool:
    return "Athletic Shoes" in cats and ("Men's Shoes" in cats or "Women's Shoes" in cats)


# Most specific rules first. Matching is on category *names* returned by the Browse API
# (`itemSummary.categories` includes top-level, branch and leaf categories).
RULES: list[FeeRule] = [
    FeeRule("Athletic Shoes (Men/Women)", _athletic_shoes,
            lambda t: t * (0.08 if t >= 150 else 0.136),
            per_order_fee=lambda t: 0.0 if t >= 150 else _std_per_order(t)),
    FeeRule("Watches, Parts & Accessories", _has("Watches, Parts & Accessories"),
            _tiered([(1000, 0.15), (7500, 0.065), (INF, 0.03)])),
    FeeRule("Women's Bags & Handbags", _has("Women's Bags & Handbags"), _whole(2000, 0.15, 0.09)),
    FeeRule("Bullion", lambda c: "Bullion" in c and "Coins & Paper Money" in c, _whole(7500, 0.136, 0.07)),
    FeeRule("Guitars & Basses", _has("Guitars & Basses"), _tiered([(7500, 0.067), (INF, 0.0235)])),
    FeeRule("NFTs", lambda c: any(n.endswith("NFTs") for n in c), lambda t: t * 0.05),
    FeeRule("Select Business & Industrial",
            _has("Heavy Equipment Parts & Attachments", "Heavy Equipment",
                 "Commercial Printing Presses", "Food Trucks, Trailers & Carts"),
            _tiered([(15000, 0.03), (INF, 0.005)])),
    FeeRule("Select Collectibles (cards/comics)",
            _has("Comic Books & Memorabilia", "Non-Sport Trading Cards",
                 "Sports Trading Cards", "Collectible Card Games"),
            _tiered([(7500, 0.1325), (INF, 0.0235)])),
    FeeRule("Coins & Paper Money", _has("Coins & Paper Money"), _tiered([(7500, 0.1325), (INF, 0.0235)])),
    FeeRule("Jewelry & Watches", _has("Jewelry & Watches"), _whole(5000, 0.15, 0.09)),
    FeeRule("Books / Movies / Music", _has("Books & Magazines", "Movies & TV", "Music"),
            _tiered([(7500, 0.153), (INF, 0.0235)])),
]
DEFAULT_RULE = FeeRule("Most categories", lambda c: True, _tiered([(7500, 0.136), (INF, 0.0235)]))


def rule_for(category_names: Iterable[str]) -> FeeRule:
    cats = set(category_names)
    # Vinyl Records are excluded from the 15.3% Music rate on eBay's fee page.
    for rule in RULES:
        if rule.name == "Books / Movies / Music" and "Vinyl Records" in cats:
            continue
        if rule.matches(cats):
            return rule
    return DEFAULT_RULE


def final_value_fee(total_sale_amount: float, category_names: Iterable[str] = (),
                    rate_override: float | None = None) -> float:
    """FVF including the per-order fee, rounded to cents."""
    if rate_override is not None:
        return round(total_sale_amount * rate_override + _std_per_order(total_sale_amount), 2)
    rule = rule_for(category_names)
    per_order = (rule.per_order_fee or _std_per_order)(total_sale_amount)
    return round(rule.fvf(total_sale_amount) + per_order, 2)
