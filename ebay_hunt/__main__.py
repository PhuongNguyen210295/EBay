"""CLI: python -m ebay_hunt [--config config.json] [--out reports]"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .agent import Agent, to_dict
from .client import EbayClient, EbayError
from .pricing import ABSOLUTE_MIN_MARGIN

REQUIRED_COSTS = ("buyer_sales_tax_rate", "purchase_sales_tax_rate", "outbound_shipping_cost")


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text())
    cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    cfg["costs"] = {k: v for k, v in cfg.get("costs", {}).items() if not k.startswith("_")}
    missing = [k for k in REQUIRED_COSTS if k not in cfg["costs"]]
    if missing:
        sys.exit(f"config: costs.{', costs.'.join(missing)} must be set (your real numbers)")
    if float(cfg.get("min_margin", ABSOLUTE_MIN_MARGIN)) < ABSOLUTE_MIN_MARGIN:
        print(f"config: min_margin below {ABSOLUTE_MIN_MARGIN:.0%} is not allowed; using {ABSOLUTE_MIN_MARGIN:.0%}")
    if cfg.get("marketplace", "EBAY_US") != "EBAY_US":
        sys.exit("config: only EBAY_US is supported (fee table is eBay.com's)")
    return cfg


def write_reports(out: Path, cfg: dict, reports, opps) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    j, c = out / f"opportunities_{stamp}.json", out / f"opportunities_{stamp}.csv"
    j.write_text(json.dumps({
        "generated_at": datetime.now().astimezone().isoformat(),
        "assumptions": {"min_margin": max(cfg.get("min_margin", 0.05), 0.05), "costs": cfg["costs"],
                        "comp_percentile": cfg.get("comp_percentile", 25), "min_comps": cfg.get("min_comps", 10),
                        "margin_definition": "profit / estimated resale price",
                        "resale_estimate": "percentile of all-in prices of active Buy It Now listings, "
                                           "same product (or leaf category) and condition"},
        "targets": [to_dict(r) for r in reports],
        "opportunities": [to_dict(o) for o in opps],
    }, indent=2))
    fields = list(to_dict(opps[0]).keys()) if opps else ["target"]
    with c.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for o in opps:
            row = to_dict(o)
            row["flags"] = "; ".join(row.get("flags", []))
            w.writerow(row)
    return j, c


def main() -> None:
    ap = argparse.ArgumentParser(prog="ebay_hunt", description="Find eBay items to resell at >= 5% margin")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--env", default=".env")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--top", type=int, default=25, help="rows to print")
    args = ap.parse_args()

    load_env(Path(args.env))
    cfg = load_config(Path(args.config))
    costs = cfg["costs"]
    if not costs.get("outbound_shipping_cost"):
        print("WARNING: costs.outbound_shipping_cost is 0. Profits are overstated unless you really ship free.")
    if not cfg.get("buyer_zip"):
        print("WARNING: buyer_zip not set. Calculated-shipping listings may be skipped (unknown shipping cost).")

    client = EbayClient(os.environ.get("EBAY_CLIENT_ID", ""), os.environ.get("EBAY_CLIENT_SECRET", ""),
                        buyer_zip=cfg.get("buyer_zip") or None,
                        max_calls=int(cfg.get("max_calls_per_run", 500)))
    try:
        reports, opps = Agent(client, cfg).run()
    except EbayError as e:
        sys.exit(str(e))
    j, c = write_reports(Path(args.out), cfg, reports, opps)

    print(f"\n{len(opps)} opportunities with margin >= {max(cfg.get('min_margin', 0.05), 0.05):.0%} "
          f"({client.calls} API calls)")
    for o in opps[: args.top]:
        print(f"- [{o.kind}] {o.margin_pct:5.1f}%  profit ${o.profit:,.2f}  buy ${o.purchase_total:,.2f} "
              f"-> resell ~${o.est_resale_price:,.2f} (n={o.comps})  max price ${o.max_item_price_for_min_margin:,.2f}"
              f"\n    {o.title[:90]}\n    {o.url}" + (f"\n    ! {'; '.join(o.flags)}" if o.flags else ""))
    print(f"\nSaved: {j}\n       {c}")


if __name__ == "__main__":
    main()
