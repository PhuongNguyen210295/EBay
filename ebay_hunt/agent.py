"""The hunting agent: discover trending products, price them from live comparable listings, and keep only
buys whose resale margin (profit / resale price) is at least min_margin (never below 5%).

Data limits:
* eBay's sold-price API (Marketplace Insights) is Limited Release, so resale prices are estimated
  from ACTIVE Buy It Now listings of the same product/condition. The estimate uses a low percentile
  (default 25th) of their all-in prices: to sell quickly you must undercut most competing listings.
* "Trending" comes from the Buy Marketing API BEST_SELLING metric when your keyset has the
  buy.marketing scope, plus your own watchlist. Each target also gets a live demand reading from
  active auctions (how many have bids, and how many bids).
"""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone

from .client import EbayClient, EbayError
from .fees import rule_for
from .pricing import ABSOLUTE_MIN_MARGIN, CostAssumptions, evaluate, max_item_price, percentile


@dataclass
class Listing:
    item_id: str
    title: str
    url: str
    price: float
    shipping: float
    total: float
    condition_id: str
    condition: str
    leaf_category: str
    category_names: list[str]
    epid: str | None
    seller: str
    seller_feedback_pct: float | None
    seller_feedback_score: int | None
    buying_options: list[str]
    bid_count: int = 0
    end_date: str | None = None


@dataclass
class Opportunity:
    target: str
    kind: str  # BUY_NOW or AUCTION
    title: str
    url: str
    condition: str
    buy_price: float
    buy_shipping: float
    purchase_total: float
    est_resale_price: float
    comp_median: float
    comps: int
    ebay_fees: float
    other_costs: float
    profit: float
    margin_pct: float
    max_item_price_for_min_margin: float
    fee_rule: str
    seller: str
    seller_feedback_pct: float | None
    bid_count: int = 0
    ends: str | None = None
    flags: list[str] = field(default_factory=list)


@dataclass
class TargetReport:
    target: str
    source: str
    active_listings_total: int | None = None
    auctions_ending_soon: int = 0
    auctions_with_bids: int = 0
    avg_bids_per_auction: float = 0.0
    note: str = ""


def _money(obj: dict | None) -> float | None:
    if not obj or obj.get("value") is None:
        return None
    if obj.get("currency", "USD") != "USD":
        return None
    return float(obj["value"])


def parse_listing(s: dict) -> Listing | None:
    """Normalise an itemSummary. Returns None when price or shipping cost is unknown."""
    price = _money(s.get("currentBidPrice")) if "AUCTION" in s.get("buyingOptions", []) and \
        "FIXED_PRICE" not in s.get("buyingOptions", []) else _money(s.get("price"))
    if price is None:
        price = _money(s.get("price"))
    if price is None:
        return None
    ship_costs = [_money(o.get("shippingCost")) for o in s.get("shippingOptions", [])]
    ship_costs = [c for c in ship_costs if c is not None]
    if not ship_costs:
        return None  # unknown shipping (e.g. local pickup only, or calculated without a zip)
    shipping = min(ship_costs)
    seller = s.get("seller", {})
    leaf = (s.get("leafCategoryIds") or [None])[0] or (s.get("categories") or [{}])[0].get("categoryId", "")
    fb = seller.get("feedbackPercentage")
    return Listing(
        item_id=s["itemId"], title=s.get("title", ""), url=s.get("itemWebUrl", ""),
        price=price, shipping=shipping, total=round(price + shipping, 2),
        condition_id=str(s.get("conditionId", "")), condition=s.get("condition", ""),
        leaf_category=str(leaf), category_names=[c.get("categoryName", "") for c in s.get("categories", [])],
        epid=s.get("epid"), seller=seller.get("username", ""),
        seller_feedback_pct=float(fb) if fb is not None else None,
        seller_feedback_score=seller.get("feedbackScore"),
        buying_options=s.get("buyingOptions", []), bid_count=int(s.get("bidCount", 0) or 0),
        end_date=s.get("itemEndDate"),
    )


class Agent:
    def __init__(self, client: EbayClient, cfg: dict, log=print):
        self.c = client
        self.cfg = cfg
        self.log = log
        self.min_margin = max(float(cfg.get("min_margin", ABSOLUTE_MIN_MARGIN)), ABSOLUTE_MIN_MARGIN)
        self.costs = CostAssumptions(**cfg["costs"])
        self.excluded = [w.lower() for w in cfg.get("exclude_title_words", [])]

    # ---------- discovery ----------
    def discover_targets(self) -> list[tuple[dict, str]]:
        targets: list[tuple[dict, str]] = []
        trending = self.cfg.get("trending", {})
        names = trending.get("best_selling_categories", [])
        if names:
            try:
                tree = self.c.default_category_tree_id()
                for name in names:
                    sugg = self.c.category_suggestions(tree, name)
                    if not sugg:
                        self.log(f"[trending] no eBay category found for '{name}'")
                        continue
                    cat = sugg[0]["category"]
                    try:
                        prods = self.c.best_selling(cat["categoryId"], trending.get("best_selling_limit", 10))
                    except EbayError as e:
                        if e.status in (400, 401, 403) or "scope" in e.body.lower():
                            self.log("[trending] BEST_SELLING unavailable for this keyset (needs the buy.marketing "
                                     "scope from eBay). Using the watchlist only.")
                            break
                        raise
                    self.log(f"[trending] {cat['categoryName']} ({cat['categoryId']}): {len(prods)} best sellers")
                    for p in prods:
                        if p.get("epid"):
                            targets.append(({"epid": p["epid"], "label": p.get("title", p["epid"])},
                                            f"BEST_SELLING in {cat['categoryName']}"))
            except EbayError as e:
                if e.url.endswith("/token") or "/oauth2/" in e.url:
                    if "invalid_client" in e.body:
                        raise
                    self.log(f"[trending] could not get buy.marketing token: {e.body[:200]}. Using watchlist only.")
                else:
                    raise
        for w in self.cfg.get("watchlist", []):
            if not (w.get("q") or w.get("epid")):
                self.log(f"[watchlist] entry needs 'q' or 'epid': {w}")
                continue
            targets.append((w, "watchlist"))
        if not targets:
            self.log("No targets: add items to 'watchlist' in config.json (BEST_SELLING gave none).")
        return targets

    # ---------- searching ----------
    def _base_filter(self, t: dict, buying: str) -> list[str]:
        f = [f"buyingOptions:{{{buying}}}", "deliveryCountry:US"]
        lo, hi = t.get("price_min"), t.get("price_max")
        if lo is not None or hi is not None:
            f += [f"price:[{lo if lo is not None else ''}..{hi if hi is not None else ''}]", "priceCurrency:USD"]
        conds = t.get("condition_ids", self.cfg.get("condition_ids"))
        if conds:
            f.append("conditionIds:{" + "|".join(str(c) for c in conds) + "}")
        return f

    def _query(self, t: dict) -> dict:
        q = {"epid": t["epid"]} if t.get("epid") else {"q": t["q"]}
        if t.get("category_id"):
            q["category_ids"] = t["category_id"]
        return q

    def _clean(self, items: list[dict]) -> list[Listing]:
        out = []
        for s in items:
            l = parse_listing(s)
            if l and not any(w in l.title.lower() for w in self.excluded):
                out.append(l)
        return out

    def _seller_ok(self, l: Listing) -> bool:
        sf = self.cfg.get("seller_filters", {})
        if l.seller_feedback_pct is None or l.seller_feedback_score is None:
            return False
        return (l.seller_feedback_pct >= sf.get("min_feedback_percentage", 0)
                and l.seller_feedback_score >= sf.get("min_feedback_score", 0))

    # ---------- evaluation ----------
    def hunt_target(self, t: dict, source: str) -> tuple[TargetReport, list[Opportunity]]:
        label = t.get("label") or t.get("q") or t.get("epid")
        rep = TargetReport(target=label, source=source)
        base = self._query(t)
        fp_filter = ",".join(self._base_filter(t, "FIXED_PRICE"))

        best = self.c.search(**base, filter=fp_filter, limit=200)
        cheap = self.c.search(**base, filter=fp_filter, sort="price", limit=200)
        rep.active_listings_total = best.get("total")
        seen, pool = set(), []
        for l in self._clean(best.get("itemSummaries", []) + cheap.get("itemSummaries", [])):
            if l.item_id not in seen:
                seen.add(l.item_id)
                pool.append(l)
        if not pool:
            rep.note = "no Buy It Now listings with known shipping cost"
            return rep, []

        # Keep only the dominant leaf category so accessories/parts don't pollute the comps.
        dominant = Counter(l.leaf_category for l in pool).most_common(1)[0][0]
        pool = [l for l in pool if l.leaf_category == dominant]
        groups: dict[str, list[Listing]] = {}
        for l in pool:
            groups.setdefault(l.condition_id, []).append(l)

        opps: list[Opportunity] = []
        resale_by_cond: dict[str, tuple[float, float, int, list[str]]] = {}
        p = float(self.cfg.get("comp_percentile", 25))
        min_comps = int(self.cfg.get("min_comps", 10))
        for cond, items in groups.items():
            if len(items) < min_comps + 1:
                continue
            totals = [l.total for l in items]
            resale_by_cond[cond] = (percentile(totals, p), statistics.median(totals), len(items) - 1,
                                    items[0].category_names)
            for l in items:
                comps = [x.total for x in items if x.item_id != l.item_id]
                resale = round(percentile(comps, p), 2)
                o = self._make_opp(label, "BUY_NOW", l, resale, statistics.median(comps), len(comps))
                if o:
                    opps.append(o)
        if not resale_by_cond:
            rep.note = f"fewer than {min_comps} comparable listings per condition; skipped (not enough data)"

        if self.cfg.get("include_auctions", True):
            hours = int(self.cfg.get("auction_hours", 24))
            now = datetime.now(timezone.utc)
            end = (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            af = self._base_filter(t, "AUCTION")
            af = [x for x in af if not x.startswith(("price:", "priceCurrency"))]
            af.append(f"itemEndDate:[{now.strftime('%Y-%m-%dT%H:%M:%SZ')}..{end}]")
            auc = self.c.search(**base, filter=",".join(af), sort="endingSoonest", limit=200)
            auctions = [l for l in self._clean(auc.get("itemSummaries", [])) if l.leaf_category == dominant]
            rep.auctions_ending_soon = len(auctions)
            rep.auctions_with_bids = sum(1 for a in auctions if a.bid_count > 0)
            rep.avg_bids_per_auction = round(statistics.mean([a.bid_count for a in auctions]), 2) if auctions else 0.0
            for a in auctions:
                if a.condition_id in resale_by_cond:
                    resale, med, n, _ = resale_by_cond[a.condition_id]
                    o = self._make_opp(label, "AUCTION", a, round(resale, 2), med, n)
                    if o:
                        opps.append(o)
        return rep, opps

    def _make_opp(self, label: str, kind: str, l: Listing, resale: float, median: float,
                  n: int) -> Opportunity | None:
        d = evaluate(resale, l.price, l.shipping, l.category_names, self.costs, self.min_margin)
        if d.margin < self.min_margin or d.profit < float(self.cfg.get("min_profit", 0)):
            return None
        if not self._seller_ok(l):
            return None
        flags = []
        max_disc = float(self.cfg.get("suspicious_discount", 0.5))
        if l.total < (1 - max_disc) * median:
            flags.append(f"priced >{int(max_disc*100)}% below median: verify it is the same item / not a scam")
        if kind == "AUCTION":
            flags.append("current bid only: final price will rise; never bid above max_item_price")
        if "BEST_OFFER" in l.buying_options:
            flags.append("accepts Best Offer")
        return Opportunity(
            target=label, kind=kind, title=l.title, url=l.url, condition=l.condition,
            buy_price=l.price, buy_shipping=l.shipping, purchase_total=d.purchase_total,
            est_resale_price=resale, comp_median=round(median, 2), comps=n,
            ebay_fees=d.fees, other_costs=d.other_costs, profit=d.profit,
            margin_pct=round(d.margin * 100, 2),
            max_item_price_for_min_margin=max_item_price(d.max_purchase_total, l.shipping, self.costs),
            fee_rule=rule_for(l.category_names).name if self.costs.fvf_rate_override is None else "override",
            seller=l.seller, seller_feedback_pct=l.seller_feedback_pct,
            bid_count=l.bid_count, ends=l.end_date, flags=flags,
        )

    def run(self) -> tuple[list[TargetReport], list[Opportunity]]:
        reports, opps = [], []
        for t, src in self.discover_targets():
            label = t.get("label") or t.get("q") or t.get("epid")
            try:
                rep, o = self.hunt_target(t, src)
            except EbayError as e:
                if "invalid_client" in e.body:
                    raise
                self.log(f"[{label}] eBay error {e.status}: {e.body[:300]}")
                continue
            except RuntimeError as e:
                self.log(f"[stop] {e}")
                break
            self.log(f"[{label}] listings={rep.active_listings_total} auctions_24h={rep.auctions_ending_soon} "
                     f"with_bids={rep.auctions_with_bids} -> {len(o)} opportunities {rep.note}")
            reports.append(rep)
            opps.extend(o)
        opps.sort(key=lambda x: (x.margin_pct, x.profit), reverse=True)
        return reports, opps


def to_dict(x) -> dict:
    return asdict(x)
