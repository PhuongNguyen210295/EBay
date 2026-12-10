import unittest

from ebay_hunt.fees import final_value_fee, rule_for


class OfficialExamples(unittest.TestCase):
    """Worked examples published on eBay's 'Selling fees' help page (read 2026-12-10)."""

    def test_smartphone_most_categories(self):
        # $400 + 6% tax = $424 total sale -> 13.6% of $424 + $0.40 = $58.06
        self.assertEqual(final_value_fee(424.0, ["Cell Phones & Accessories", "Cell Phones & Smartphones"]), 58.06)

    def test_trading_card_tiered(self):
        # $9,500 + 6% = $10,070 -> 13.25% of 7,500 + 2.35% of 2,570 + $0.40 = $1,054.55
        self.assertEqual(final_value_fee(10070.0, ["Sports Mem, Cards & Fan Shop", "Sports Trading Cards"]), 1054.55)


class Rules(unittest.TestCase):
    def test_per_order_fee_small_order(self):
        self.assertEqual(final_value_fee(10.0, []), round(10 * 0.136 + 0.30, 2))

    def test_athletic_shoes_over_150_no_per_order_fee(self):
        cats = ["Clothing, Shoes & Accessories", "Men", "Men's Shoes", "Athletic Shoes"]
        self.assertEqual(final_value_fee(200.0, cats), 16.0)
        self.assertEqual(final_value_fee(100.0, cats), round(13.6 + 0.40, 2))

    def test_books_and_vinyl_exception(self):
        self.assertEqual(rule_for(["Books & Magazines"]).name, "Books / Movies / Music")
        self.assertEqual(rule_for(["Music", "Vinyl Records"]).name, "Most categories")

    def test_watches_three_tiers(self):
        cats = ["Jewelry & Watches", "Watches, Parts & Accessories", "Wristwatches"]
        expected = 1000 * 0.15 + 6500 * 0.065 + 500 * 0.03 + 0.40
        self.assertEqual(final_value_fee(8000.0, cats), round(expected, 2))

    def test_jewelry_whole_amount_rate(self):
        self.assertEqual(final_value_fee(6000.0, ["Jewelry & Watches", "Fine Jewelry"]), round(6000 * 0.09 + 0.40, 2))

    def test_override(self):
        self.assertEqual(final_value_fee(100.0, ["Books & Magazines"], rate_override=0.127), 13.1)


if __name__ == "__main__":
    unittest.main()
