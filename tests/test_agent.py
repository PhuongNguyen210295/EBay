"""End-to-end agent logic against a fake client. The listings below are SYNTHETIC test fixtures shaped like
the Browse API itemSummary schema; they are not real eBay data."""

import unittest

from ebay_hunt.agent import Agent
from ebay_hunt.client import EbayError


def item(i, price, ship=0.0, cond="1000", title="Widget Pro 2", fb=99.5, score=500, opts=("FIXED_PRICE",), bids=0):
    s = {"itemId": f"v1|{i}|0", "title": title, "itemWebUrl": f"https://example.invalid/{i}",
         "price": {"value": str(price), "currency": "USD"}, "conditionId": cond, "condition": "New",
         "leafCategoryIds": ["111"], "categories": [{"categoryId": "111", "categoryName": "Gadgets"}],
         "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": str(ship), "currency": "USD"}}],
         "seller": {"username": f"s{i}", "feedbackPercentage": str(fb), "feedbackScore": score},
         "buyingOptions": list(opts)}
    if "AUCTION" in opts:
        s["currentBidPrice"] = {"value": str(price), "currency": "USD"}
        s["bidCount"] = bids
        s["itemEndDate"] = "2030-01-01T00:00:00.000Z"
    return s


class FakeClient:
    calls = 0

    def __init__(self, fixed, auctions):
        self.fixed, self.auctions = fixed, auctions

    def search(self, **p):
        if "AUCTION" in p["filter"]:
            return {"total": len(self.auctions), "itemSummaries": self.auctions}
        return {"total": len(self.fixed), "itemSummaries": self.fixed}

    def default_category_tree_id(self):
        return "0"

    def category_suggestions(self, tree, q):
        return [{"category": {"categoryId": "111", "categoryName": "Gadgets"}}]

    def best_selling(self, cat, limit):
        raise EbayError(403, "Insufficient permissions to fulfill the request (scope)", "x")


CFG = {"min_margin": 0.05, "min_profit": 0, "comp_percentile": 25, "min_comps": 10,
       "costs": {"buyer_sales_tax_rate": 0.0, "purchase_sales_tax_rate": 0.0, "outbound_shipping_cost": 8.0},
       "seller_filters": {"min_feedback_percentage": 98, "min_feedback_score": 10},
       "exclude_title_words": ["for parts"],
       "trending": {"best_selling_categories": ["Gadgets"]},
       "watchlist": [{"q": "widget pro 2"}]}


class AgentTest(unittest.TestCase):
    def run_agent(self, fixed, auctions=(), cfg=CFG):
        return Agent(FakeClient(fixed, list(auctions)), cfg, log=lambda *_: None).run()

    def test_finds_underpriced_and_respects_floor(self):
        comps = [item(i, 200 + i) for i in range(20)]            # 200..219
        cheap = item(100, 140, ship=5)                            # clearly profitable
        marginal = item(101, 158)                                 # below 5% margin -> must be excluded
        reps, opps = self.run_agent(comps + [cheap, marginal])
        ids = {o.url.rsplit("/", 1)[1] for o in opps}
        self.assertIn("100", ids)
        self.assertNotIn("101", ids)
        self.assertTrue(all(o.margin_pct >= 5.0 for o in opps))
        self.assertEqual(reps[0].source, "watchlist")             # BEST_SELLING 403 -> watchlist fallback

    def test_floor_cannot_be_lowered(self):
        cfg = dict(CFG, min_margin=0.01)
        comps = [item(i, 200 + i) for i in range(20)]
        _, opps = self.run_agent(comps + [item(101, 158)], cfg=cfg)
        self.assertTrue(all(o.margin_pct >= 5.0 for o in opps))

    def test_filters_bad_sellers_parts_and_unknown_shipping(self):
        comps = [item(i, 200 + i) for i in range(20)]
        bad_seller = item(200, 120, fb=90.0)
        parts = item(201, 50, title="Widget Pro 2 for parts")
        no_ship = item(202, 100); no_ship["shippingOptions"] = []
        _, opps = self.run_agent(comps + [bad_seller, parts, no_ship])
        self.assertEqual(opps, [])

    def test_too_few_comps_gives_no_guess(self):
        reps, opps = self.run_agent([item(i, 200 + i) for i in range(5)] + [item(99, 100)])
        self.assertEqual(opps, [])
        self.assertIn("fewer than", reps[0].note)

    def test_auction_max_bid(self):
        comps = [item(i, 200 + i) for i in range(20)]
        auc = item(300, 60, opts=("AUCTION",), bids=4)
        reps, opps = self.run_agent(comps, [auc])
        a = [o for o in opps if o.kind == "AUCTION"][0]
        self.assertGreater(a.max_item_price_for_min_margin, 60)
        self.assertEqual(reps[0].auctions_with_bids, 1)


if __name__ == "__main__":
    unittest.main()
