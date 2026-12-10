import unittest

from ebay_hunt.pricing import CostAssumptions, evaluate, max_item_price, percentile

A = CostAssumptions(buyer_sales_tax_rate=0.07, purchase_sales_tax_rate=0.0, outbound_shipping_cost=10.0,
                    packaging_cost=1.0)


class Pricing(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertEqual(percentile([10, 20], 25), 12.5)

    def test_profit_and_margin_by_hand(self):
        d = evaluate(200.0, 150.0, 0.0, [], A, 0.05)
        fee = round(214.0 * 0.136 + 0.40, 2)            # FVF is charged on price + buyer sales tax
        profit = round(200 - fee - 11.0 - 150.0, 2)
        self.assertEqual(d.fees, fee)
        self.assertEqual(d.profit, profit)
        self.assertAlmostEqual(d.margin, profit / 200.0)

    def test_max_purchase_hits_exactly_min_margin(self):
        d = evaluate(200.0, 0.0, 0.0, [], A, 0.05)
        at_max = evaluate(200.0, d.max_purchase_total, 0.0, [], A, 0.05)
        self.assertAlmostEqual(at_max.margin, 0.05, places=3)

    def test_max_item_price_accounts_for_shipping_and_tax(self):
        a = CostAssumptions(0.0, 0.10, 0.0)
        self.assertEqual(max_item_price(110.0, 5.0, a), 95.0)


if __name__ == "__main__":
    unittest.main()
