"""eBay provider: Browse API getItemByLegacyId, item-group fallback.

Application token (OAuth client credentials, public api_scope), cached
until shortly before it expires. One call per item; an item group (a
multi-variation listing) costs a second call.
"""

from __future__ import annotations

import base64
import datetime as dt
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote

import requests

from em_tasks.live_offers.models import (
  ENDED,
  IN_STOCK,
  LIMITED,
  OOS,
  UNKNOWN,
  OfferCheck,
  OfferCheckResult,
  ProviderAuthError,
  ProviderThrottled,
  utc_now,
)
from em_tasks.live_offers.providers.base import OfferProvider

API_BASE_URL = "https://api.ebay.com"
TOKEN_PATH = "/identity/v1/oauth2/token"
ITEM_PATH = "/buy/browse/v1/item/{}"
LEGACY_ITEM_PATH = "/buy/browse/v1/item/get_item_by_legacy_id"
ITEM_GROUP_PATH = "/buy/browse/v1/item/get_items_by_item_group"
SCOPE = "https://api.ebay.com/oauth/api_scope"
TOKEN_REFRESH_MARGIN = 120  # seconds

# Browse API error ids.
ITEM_NOT_FOUND = 11001
ITEM_GROUP_ERRORS = (11006,)  # legacy id is an item group: use get_items_by_item_group

STATUS_MAP = {"IN_STOCK": IN_STOCK, "LIMITED_STOCK": LIMITED, "OUT_OF_STOCK": OOS}


def _float(value: Any) -> float | None:
  try:
    return round(float(value), 2) if value is not None else None
  except (TypeError, ValueError):
    return None


def _parse_time(value: Any) -> dt.datetime | None:
  if not value:
    return None
  try:
    return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
  except ValueError:
    return None


class _Ended(Exception):
  pass


class _ItemGroup(Exception):
  pass


class EbayBrowseOfferProvider(OfferProvider):
  name = "ebay"

  def __init__(
    self,
    client_id: str,
    client_secret: str,
    base_url: str = API_BASE_URL,
    session: requests.Session | None = None,
    timeout: float = 15,
    clock: Callable[[], float] = time.time,
    now: Callable[[], dt.datetime] = utc_now,
  ):
    super().__init__()
    if not client_id or not client_secret:
      raise ValueError("eBay client_id and client_secret are required")
    self.client_id = client_id
    self.client_secret = client_secret
    self.base_url = base_url.rstrip("/")
    self.session = session or requests.Session()
    self.timeout = timeout
    self.clock = clock
    self.now = now
    self._token: str | None = None
    self._token_expires_at = 0.0

  # -- public ---------------------------------------------------------

  def check(
    self, marketplace: str, checks: Sequence[OfferCheck]
  ) -> list[OfferCheckResult]:
    marketplace_id = f"EBAY_{marketplace.upper()}"
    results = []
    for index, check in enumerate(checks):
      try:
        results.append(self.check_one(marketplace_id, check))
      except ProviderThrottled as error:
        # Stop calling eBay this cycle; the rest stay unknown and retry.
        results.extend(
          OfferCheckResult.released(c.id, str(error)) for c in checks[index:]
        )
        break
      except ProviderAuthError:
        raise
      except Exception as error:  # one bad item never fails the rest
        results.append(
          OfferCheckResult.unknown(check.id, f"{type(error).__name__}: {error}")
        )
    return results

  def check_one(self, marketplace_id: str, check: OfferCheck) -> OfferCheckResult:
    item_id = check.source_product_id
    if item_id.startswith("v1|"):
      path, params = ITEM_PATH.format(quote(item_id, safe="")), None
    elif item_id.isdigit():
      path, params = LEGACY_ITEM_PATH, {"legacy_item_id": item_id}
    else:
      return OfferCheckResult.unknown(check.id, f"unsupported eBay item id {item_id!r}")

    try:
      item = self._get(path, params, marketplace_id)
      return self.parse_item(check.id, item)
    except _Ended as error:
      return OfferCheckResult(
        id=check.id,
        availability=ENDED,
        error=str(error),
        result={"reason": "not_found"},
      )
    except _ItemGroup:
      pass

    try:
      group = self._get(ITEM_GROUP_PATH, {"item_group_id": item_id}, marketplace_id)
    except _Ended as error:
      return OfferCheckResult(
        id=check.id,
        availability=ENDED,
        error=str(error),
        result={"reason": "not_found"},
      )
    return self.parse_group(check.id, group)

  # -- parsing ----------------------------------------------------------

  def parse_item(self, check_id: int, item: Mapping[str, Any]) -> OfferCheckResult:
    summary = self._summarize(item)
    extras = {
      "item_id": item.get("itemId"),
      "legacy_item_id": item.get("legacyItemId"),
      "condition": item.get("condition"),
      "seller": (item.get("seller") or {}).get("username"),
      "item_end_date": item.get("itemEndDate"),
      "buying_options": item.get("buyingOptions"),
    }
    extras = {k: v for k, v in extras.items() if v is not None}
    availability = summary["availability"]
    return OfferCheckResult(
      id=check_id,
      availability=availability,
      price=summary["price"],
      currency=summary["currency"],
      shipping_price=summary["shipping"],
      quantity=summary["quantity"],
      offer_count=1 if availability in (IN_STOCK, LIMITED) else 0,
      result=extras,
      error=None
      if availability != UNKNOWN
      else "no availability in Browse API response",
    )

  def parse_group(self, check_id: int, group: Mapping[str, Any]) -> OfferCheckResult:
    """A multi-variation listing. The order item does not say which
    variation, so: in stock if any variation is, price = lowest in stock."""
    items = [i for i in (group.get("items") or []) if isinstance(i, Mapping)]
    if not items:
      return OfferCheckResult(
        id=check_id,
        availability=ENDED,
        error="item group has no items",
        result={"reason": "empty_group"},
      )
    summaries = [self._summarize(i) for i in items]
    counts = {
      a: sum(1 for s in summaries if s["availability"] == a)
      for a in (IN_STOCK, LIMITED, OOS, ENDED, UNKNOWN)
    }
    if counts[IN_STOCK]:
      availability = IN_STOCK
    elif counts[LIMITED]:
      availability = LIMITED
    elif counts[UNKNOWN]:
      availability = UNKNOWN
    elif counts[OOS]:
      availability = OOS
    else:
      availability = ENDED

    buyable = [
      s
      for s in summaries
      if s["availability"] in (IN_STOCK, LIMITED) and s["price"] is not None
    ]
    best = min(buyable, key=lambda s: s["price"]) if buyable else None
    quantities = [
      s["quantity"]
      for s in summaries
      if s["availability"] in (IN_STOCK, LIMITED) and s["quantity"] is not None
    ]
    return OfferCheckResult(
      id=check_id,
      availability=availability,
      price=best["price"] if best else None,
      currency=best["currency"] if best else None,
      shipping_price=best["shipping"] if best else None,
      quantity=sum(quantities) if quantities else None,
      offer_count=counts[IN_STOCK] + counts[LIMITED],
      result={
        "item_group": True,
        "variation_count": len(items),
        "variations_in_stock": counts[IN_STOCK] + counts[LIMITED],
      },
      error=None
      if availability != UNKNOWN
      else "no availability in Browse API response",
    )

  def _summarize(self, item: Mapping[str, Any]) -> dict[str, Any]:
    price = item.get("price") or {}
    shipping_costs = [
      _float((option.get("shippingCost") or {}).get("value"))
      for option in item.get("shippingOptions") or []
      if isinstance(option, Mapping)
    ]
    shipping_costs = [c for c in shipping_costs if c is not None]
    availabilities = [
      a for a in item.get("estimatedAvailabilities") or [] if isinstance(a, Mapping)
    ]
    first = availabilities[0] if availabilities else {}

    end_date = _parse_time(item.get("itemEndDate"))
    if end_date is not None and end_date <= self.now():
      availability = ENDED
    else:
      availability = STATUS_MAP.get(
        str(first.get("estimatedAvailabilityStatus", "")).upper(), UNKNOWN
      )

    quantity = first.get("estimatedAvailableQuantity")
    return {
      "availability": availability,
      "price": _float(price.get("value")),
      "currency": price.get("currency"),
      "shipping": min(shipping_costs) if shipping_costs else None,
      "quantity": int(quantity) if isinstance(quantity, (int, float)) else None,
    }

  # -- HTTP ---------------------------------------------------------------

  def _get(
    self, path: str, params: Mapping[str, Any] | None, marketplace_id: str
  ) -> Mapping[str, Any]:
    for attempt in (1, 2):
      self.requests_made += 1
      response = self.session.get(
        f"{self.base_url}{path}",
        params=params,
        headers={
          "Authorization": f"Bearer {self._access_token()}",
          "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
          "Accept": "application/json",
        },
        timeout=self.timeout,
      )
      if response.status_code == 401 and attempt == 1:
        self._token = None  # token revoked or expired early: fetch once more
        continue
      break

    body = self._json(response)
    error_ids = {
      e.get("errorId") for e in body.get("errors") or [] if isinstance(e, Mapping)
    }
    message = (
      "; ".join(
        f"{e.get('errorId')}: {e.get('message')}"
        for e in body.get("errors") or []
        if isinstance(e, Mapping)
      )
      or f"HTTP {response.status_code}"
    )

    if response.status_code == 200:
      return body
    if error_ids & set(ITEM_GROUP_ERRORS):
      raise _ItemGroup(message)
    if response.status_code == 404 or ITEM_NOT_FOUND in error_ids:
      raise _Ended(message)
    if response.status_code == 429:
      raise ProviderThrottled(f"eBay throttled: {message}")
    if response.status_code in (401, 403):
      raise ProviderAuthError(f"eBay auth: {message}")
    raise RuntimeError(f"eBay HTTP {response.status_code}: {message}")

  def _access_token(self) -> str:
    if self._token and self.clock() < self._token_expires_at:
      return self._token
    basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
    response = self.session.post(
      f"{self.base_url}{TOKEN_PATH}",
      data={"grant_type": "client_credentials", "scope": SCOPE},
      headers={
        "Authorization": f"Basic {basic}",
        "Content-Type": "application/x-www-form-urlencoded",
      },
      timeout=self.timeout,
    )
    body = self._json(response)
    if response.status_code != 200 or not body.get("access_token"):
      raise ProviderAuthError(
        f"eBay token request failed: HTTP {response.status_code} {body.get('error_description') or body.get('error') or ''}".strip()
      )
    self._token = body["access_token"]
    self._token_expires_at = (
      self.clock() + float(body.get("expires_in", 7200)) - TOKEN_REFRESH_MARGIN
    )
    return self._token

  @staticmethod
  def _json(response: requests.Response) -> dict[str, Any]:
    try:
      body = response.json()
    except ValueError:
      return {}
    return body if isinstance(body, dict) else {}
