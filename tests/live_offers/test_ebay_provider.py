from __future__ import annotations

import datetime as dt

import pytest

from em_tasks.live_offers.models import (
  ENDED,
  IN_STOCK,
  LIMITED,
  OOS,
  UNKNOWN,
  OfferCheck,
  ProviderAuthError,
)
from em_tasks.live_offers.providers.ebay import (
  ITEM_GROUP_PATH,
  LEGACY_ITEM_PATH,
  TOKEN_PATH,
  EbayBrowseOfferProvider,
)
from tests.live_offers.conftest import FakeResponse
from tests.live_offers.fixtures import (
  EBAY_ITEM_GROUP,
  EBAY_NOT_FOUND,
  EBAY_TOKEN,
  ebay_error,
  ebay_item,
)

NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)


def check(item_id="111007085048", check_id=1):
  return OfferCheck(
    id=check_id, provider="ebay", marketplace="US", source_product_id=item_id
  )


def make(session, clock=lambda: 1000.0):
  return EbayBrowseOfferProvider(
    "cid", "secret", session=session, clock=clock, now=lambda: NOW
  )


def test_in_stock_item(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(200, ebay_item()))
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == IN_STOCK
  assert (result.price, result.currency, result.shipping_price, result.quantity) == (
    24.99,
    "USD",
    5.0,
    7,
  )
  get = [c for c in fake_session.calls if c["method"] == "GET"][0]
  assert get["params"] == {"legacy_item_id": "111007085048"}
  assert get["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_US"
  assert get["headers"]["Authorization"] == "Bearer v^1.1#token"


@pytest.mark.parametrize(
  "status,expected",
  [("LIMITED_STOCK", LIMITED), ("OUT_OF_STOCK", OOS), ("SOMETHING", UNKNOWN)],
)
def test_availability_mapping(fake_session, status, expected):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(200, ebay_item(status=status)))
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == expected


def test_past_end_date_is_ended(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add(
    "GET",
    LEGACY_ITEM_PATH,
    FakeResponse(200, ebay_item(end_date="2026-12-01T00:00:00.000Z")),
  )
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == ENDED


def test_not_found_is_ended(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(404, EBAY_NOT_FOUND))
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == ENDED and "11001" in result.error


def test_item_group_falls_back_and_aggregates(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(400, EBAY_ITEM_GROUP))
  fake_session.add(
    "GET",
    ITEM_GROUP_PATH,
    FakeResponse(
      200,
      {
        "items": [
          ebay_item(item_id="v1|1|10", status="OUT_OF_STOCK", price="9.99"),
          ebay_item(item_id="v1|1|11", status="IN_STOCK", price="14.99", quantity=2),
          ebay_item(
            item_id="v1|1|12", status="LIMITED_STOCK", price="12.50", quantity=1
          ),
        ]
      },
    ),
  )
  p = make(fake_session)
  [result] = p.check("US", [check()])
  assert result.availability == IN_STOCK
  assert result.price == 12.5  # lowest buyable variation, not the OOS one
  assert result.quantity == 3
  assert result.result == {
    "item_group": True,
    "variation_count": 3,
    "variations_in_stock": 2,
  }
  assert p.requests_made == 2
  group_call = [c for c in fake_session.calls if c["url"].endswith(ITEM_GROUP_PATH)][0]
  assert group_call["params"] == {"item_group_id": "111007085048"}


def test_item_group_all_out_of_stock(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(400, EBAY_ITEM_GROUP))
  fake_session.add(
    "GET",
    ITEM_GROUP_PATH,
    FakeResponse(
      200,
      {"items": [ebay_item(status="OUT_OF_STOCK"), ebay_item(status="OUT_OF_STOCK")]},
    ),
  )
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == OOS and result.price is None


def test_item_group_not_found_is_ended(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(400, EBAY_ITEM_GROUP))
  fake_session.add("GET", ITEM_GROUP_PATH, FakeResponse(404, EBAY_NOT_FOUND))
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == ENDED


def test_token_is_cached_until_expiry(fake_session):
  clock = {"t": 1000.0}
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add("GET", LEGACY_ITEM_PATH, FakeResponse(200, ebay_item()))
  p = make(fake_session, clock=lambda: clock["t"])
  p.check("US", [check(check_id=1), check(check_id=2)])
  assert sum(1 for c in fake_session.calls if c["method"] == "POST") == 1
  clock["t"] += 7200
  p.check("US", [check(check_id=3)])
  assert sum(1 for c in fake_session.calls if c["method"] == "POST") == 2


def test_401_refreshes_token_once(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add(
    "GET",
    LEGACY_ITEM_PATH,
    FakeResponse(401, ebay_error(1001, "Invalid access token")),
    FakeResponse(200, ebay_item()),
  )
  [result] = make(fake_session).check("US", [check()])
  assert result.availability == IN_STOCK
  assert sum(1 for c in fake_session.calls if c["method"] == "POST") == 2


def test_token_refused_raises_auth_error(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(401, {"error": "invalid_client"}))
  with pytest.raises(ProviderAuthError):
    make(fake_session).check("US", [check()])


def test_throttle_stops_the_rest_as_unknown(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add(
    "GET",
    LEGACY_ITEM_PATH,
    FakeResponse(200, ebay_item()),
    FakeResponse(429, ebay_error(2001, "Too many requests")),
  )
  p = make(fake_session)
  results = p.check("US", [check(check_id=1), check(check_id=2), check(check_id=3)])
  assert [r.availability for r in results] == [IN_STOCK, UNKNOWN, UNKNOWN]
  assert [r.release for r in results] == [False, True, True]
  assert p.requests_made == 2


def test_server_error_is_unknown_for_that_item_only(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add(
    "GET",
    LEGACY_ITEM_PATH,
    FakeResponse(500, ebay_error(10000, "internal")),
    FakeResponse(200, ebay_item()),
  )
  results = make(fake_session).check("US", [check(check_id=1), check(check_id=2)])
  assert [r.availability for r in results] == [UNKNOWN, IN_STOCK]


def test_rest_item_id_and_unsupported_id(fake_session):
  fake_session.add("POST", TOKEN_PATH, FakeResponse(200, EBAY_TOKEN))
  fake_session.add(
    "GET", "/buy/browse/v1/item/v1%7C111007085048%7C0", FakeResponse(200, ebay_item())
  )
  results = make(fake_session).check(
    "US", [check("v1|111007085048|0", 1), check("https://ebay.com/itm/1", 2)]
  )
  assert [r.availability for r in results] == [IN_STOCK, UNKNOWN]
