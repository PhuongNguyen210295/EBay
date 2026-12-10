# EBay Hunt

An agent that finds eBay listings you can **buy and resell at a margin of at least 5%** after all eBay
fees and your own costs. It uses only official eBay APIs and has no dependencies beyond Python 3.10+.

## What it does

1. **Finds trending products**
   * eBay **Best Selling** products (Buy Marketing API, `BEST_SELLING`) for the categories you name. Category
     names are matched to eBay IDs through the Taxonomy API. This needs the `buy.marketing` OAuth scope,
     which eBay grants per keyset. If it is refused, the agent says so and continues.
   * Your **watchlist** of keywords or eBay product IDs (ePIDs).
   * A live **demand reading** per product: the number of auctions ending in the next 24 h, how many have
     bids, and the average bid count.
2. **Prices each product** from up to 400 live Buy It Now listings (Browse API). It keeps only the
   dominant leaf category and groups by condition, so accessories, parts and used items don't skew the price.
3. **Estimates the resale price** as the 25th percentile (configurable) of comparable all-in prices
   (item + shipping). This is deliberately conservative: to sell, you have to undercut most competitors.
4. **Calculates profit** using eBay.com's official final value fee table. It handles per-category rates,
   tiers, the $0.30/$0.40 per-order fee, and FVF charged on sales tax. Your shipping, packaging, purchase
   tax, promoted-listing rate and insertion fee are subtracted too.
5. **Keeps only deals with margin ≥ `min_margin`** (profit ÷ resale price). The 5% floor is enforced in
   code and cannot be configured lower. For each deal it reports the **maximum price/bid** that still keeps 5%.
6. **Skips risky listings**: unknown shipping cost, sellers under 98% / 50 feedback, titles such as
   "for parts" or "box only". Prices more than 50% below the median are flagged as possible scams or mismatches.

Results are printed and saved to `reports/opportunities_<timestamp>.json` and `.csv`.

## Honest limits

* eBay's **sold-price** API (Marketplace Insights) is *Limited Release*, open only to approved developers.
  Without it, resale prices are estimated from **active** listings, not completed sales. Check sold
  listings on ebay.com before buying anything expensive.
* The old Finding/Shopping APIs were decommissioned on 2025-02-04 and the Merchandising API
  (`getMostWatchedItems`) is deprecated. `watchCount` in the Browse API needs special approval. That is why
  "trending" here means Best Selling + bid activity + your watchlist.
* Fees are the **non-Store** US rates. Store subscribers and sellers below performance standards should
  set `costs.fvf_rate_override`.
* Auction opportunities show the *current* bid, and the final price will rise. Never bid above
  `max_item_price_for_min_margin`.

## Setup

```bash
cp .env.example .env               # paste your Production App ID and Cert ID (.env is git-ignored)
cp config.example.json config.json # then edit the cost numbers and watchlist
python3 -m ebay_hunt               # or: python3 -m ebay_hunt --config config.json --out reports
python3 -m unittest discover -s tests -t .
```

**Production keyset must be enabled.** New production keys return `invalid_client` until you either
subscribe to or opt out of *Marketplace Account Deletion* notifications (developer.ebay.com → Alerts &
Notifications). This app reads only public listing data and stores no eBay user data, so the
opt-out/exemption route applies.

### Config fields you must set (`config.json`)

| field | meaning |
|---|---|
| `buyer_zip` | your ZIP: lets eBay return shipping cost for calculated-shipping listings |
| `costs.buyer_sales_tax_rate` | typical sales tax your buyers pay (eBay charges FVF on it), e.g. `0.07` |
| `costs.purchase_sales_tax_rate` | tax you pay when buying (`0` with a resale certificate) |
| `costs.outbound_shipping_cost` | what shipping the item to your buyer costs you |
| `costs.packaging_cost`, `promoted_listing_rate`, `insertion_fee` | optional extra costs |
| `min_margin` (≥ 0.05), `min_profit` | your thresholds |
| `watchlist` | `[{"q": "exact model", "price_min": 50, "price_max": 600}, {"epid": "..."}]` |
| `trending.best_selling_categories` | category names for Best Selling discovery |

### Run it on a schedule

```cron
0 */4 * * * cd /path/to/EBay && /usr/bin/python3 -m ebay_hunt >> reports/run.log 2>&1
```

Each target costs about 3 API calls (2 Buy It Now searches + 1 auction search). `max_calls_per_run` caps the total.

## Sources (read 2026-12-10)

* Browse API `item_summary/search` OpenAPI spec v1.20.4 and the Buy API field-filter reference: developer.ebay.com
* Buy Marketing API v1_beta.2.0 (`getMerchandisedProducts`, scope `buy.marketing`); Taxonomy API v1.1.1
* eBay API deprecation status page (Finding/Shopping decommissioned 2025-02-04; Merchandising deprecated)
* eBay Help, *Selling fees* (id 4822): rates, per-order fee, worked examples (used as unit tests)
