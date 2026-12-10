"""Minimal eBay REST client (stdlib only): OAuth client-credentials tokens, Browse, Taxonomy, Buy Marketing.

Endpoints and scopes are taken from eBay's published OpenAPI specs:
  Browse      https://api.ebay.com/buy/browse/v1            scope https://api.ebay.com/oauth/api_scope
  Taxonomy    https://api.ebay.com/commerce/taxonomy/v1     scope https://api.ebay.com/oauth/api_scope
  Marketing   https://api.ebay.com/buy/marketing/v1_beta    scope https://api.ebay.com/oauth/api_scope/buy.marketing
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.ebay.com"
TOKEN_URL = f"{API}/identity/v1/oauth2/token"
SCOPE_PUBLIC = "https://api.ebay.com/oauth/api_scope"
SCOPE_MARKETING = "https://api.ebay.com/oauth/api_scope/buy.marketing"

KEYSET_HELP = (
    "eBay rejected the App ID / Cert ID (invalid_client). Check, in order:\n"
    "  1. developer.ebay.com > Application Keys: is the Production keyset enabled? New production keysets stay\n"
    "     disabled until you subscribe to or opt out of 'Marketplace Account Deletion' notifications\n"
    "     (Alerts & Notifications page). An app that only reads public listings and stores no user data\n"
    "     can apply for the opt-out exemption.\n"
    "  2. EBAY_CLIENT_ID / EBAY_CLIENT_SECRET in .env are copied exactly (use the copy buttons).\n"
    "  3. You are using the Production keys (they start with PRD), not Sandbox (SBX)."
)


class EbayError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {body[:500]}")
        self.status, self.body, self.url = status, body, url


class EbayClient:
    def __init__(self, client_id: str, client_secret: str, marketplace: str = "EBAY_US",
                 buyer_zip: str | None = None, max_calls: int = 500, timeout: int = 30):
        if not client_id or not client_secret:
            raise ValueError("EBAY_CLIENT_ID and EBAY_CLIENT_SECRET must be set (see .env.example)")
        self._basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self.marketplace = marketplace
        self.buyer_zip = buyer_zip
        self.max_calls = max_calls
        self.timeout = timeout
        self.calls = 0
        self._tokens: dict[str, tuple[str, float]] = {}

    # ---------- auth ----------
    def token(self, scope: str = SCOPE_PUBLIC) -> str:
        tok = self._tokens.get(scope)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": scope}).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {self._basic}",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if "invalid_client" in text:
                raise EbayError(e.code, text + "\n\n" + KEYSET_HELP, TOKEN_URL) from None
            raise EbayError(e.code, text, TOKEN_URL) from None
        self._tokens[scope] = (data["access_token"], time.time() + int(data.get("expires_in", 7200)))
        return data["access_token"]

    # ---------- transport ----------
    def get(self, path: str, params: dict | None = None, scope: str = SCOPE_PUBLIC) -> dict:
        if self.calls >= self.max_calls:
            raise RuntimeError(f"max_calls_per_run ({self.max_calls}) reached; raise it in config if intended")
        url = f"{API}{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        headers = {
            "Authorization": f"Bearer {self.token(scope)}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "Accept": "application/json",
        }
        if self.buyer_zip:
            # Improves shipping-cost accuracy (recommended by the Browse API docs when sorting by price).
            headers["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + urllib.parse.quote(
                f"country=US,zip={self.buyer_zip}", safe="")
        delay = 2.0
        for attempt in range(4):
            self.calls += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                            timeout=self.timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                text = e.read().decode(errors="replace")
                if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise EbayError(e.code, text, url) from None
            except urllib.error.URLError:
                if attempt < 3:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
        raise RuntimeError("unreachable")

    # ---------- APIs ----------
    def search(self, **params) -> dict:
        return self.get("/buy/browse/v1/item_summary/search", params)

    def default_category_tree_id(self) -> str:
        return self.get("/commerce/taxonomy/v1/get_default_category_tree_id",
                        {"marketplace_id": self.marketplace})["categoryTreeId"]

    def category_suggestions(self, tree_id: str, q: str) -> list[dict]:
        return self.get(f"/commerce/taxonomy/v1/category_tree/{tree_id}/get_category_suggestions",
                        {"q": q}).get("categorySuggestions", [])

    def best_selling(self, category_id: str, limit: int = 20) -> list[dict]:
        """Buy Marketing API getMerchandisedProducts (metric BEST_SELLING). Needs the buy.marketing scope,
        which eBay does not grant to every keyset; callers must handle EbayError."""
        data = self.get("/buy/marketing/v1_beta/merchandised_product",
                        {"category_id": category_id, "metric_name": "BEST_SELLING", "limit": limit},
                        scope=SCOPE_MARKETING)
        return data.get("merchandisedProducts", [])
