"""Response shapes for getItemOffersBatch and the eBay Browse API.

SP-API shapes follow the Product Pricing v0 ItemOffersResponse model
(per-item status / body / request inside ``responses``); eBay shapes follow
the Browse API item / items-by-group / error models. Values are made up.
"""

from __future__ import annotations

US = "ATVPDKIKX0DER"


def money(amount, currency="USD"):
  return {"CurrencyCode": currency, "Amount": amount}


def spapi_item(asin, status_code=200, payload=None, errors=None, marketplace_id=US):
  body = {}
  if payload is not None:
    body["payload"] = payload
  if errors is not None:
    body["errors"] = errors
  return {
    "status": {
      "statusCode": status_code,
      "reasonPhrase": "OK" if status_code == 200 else "Error",
    },
    "headers": {"x-amzn-RequestId": "req"},
    "body": body,
    "request": {"MarketplaceId": marketplace_id, "Asin": asin, "ItemCondition": "New"},
  }


def spapi_offers_payload(asin, offers, buy_box=None, total=None, status="Success"):
  summary = {
    "TotalOfferCount": len(offers) if total is None else total,
    "NumberOfOffers": [
      {"condition": "new", "fulfillmentChannel": "Merchant", "OfferCount": len(offers)}
    ],
    "LowestPrices": [
      {
        "condition": "new",
        "fulfillmentChannel": "Merchant",
        "LandedPrice": money(o["ListingPrice"]["Amount"] + o["Shipping"]["Amount"]),
        "ListingPrice": o["ListingPrice"],
        "Shipping": o["Shipping"],
      }
      for o in offers[:1]
    ],
  }
  if buy_box:
    summary["BuyBoxPrices"] = [buy_box]
  return {
    "ASIN": asin,
    "status": status,
    "ItemCondition": "New",
    "Identifier": {"MarketplaceId": US, "ASIN": asin, "ItemCondition": "New"},
    "Summary": summary,
    "Offers": offers,
  }


def spapi_offer(
  listing,
  shipping=0.0,
  seller="A1SELLER",
  buy_box=False,
  fba=False,
  prime=False,
  availability_type="NOW",
  currency="USD",
):
  return {
    "SellerId": seller,
    "SubCondition": "new",
    "ListingPrice": money(listing, currency),
    "Shipping": money(shipping, currency),
    "IsFulfilledByAmazon": fba,
    "IsBuyBoxWinner": buy_box,
    "IsFeaturedMerchant": True,
    "PrimeInformation": {"IsPrime": prime, "IsNationalPrime": prime},
    "ShippingTime": {
      "minimumHours": 24,
      "maximumHours": 48,
      "availabilityType": availability_type,
    },
    "ShipsFrom": {"Country": "US"},
  }


def spapi_batch(*items):
  return {"responses": list(items)}


INVALID_ASIN_ERROR = [
  {
    "code": "InvalidInput",
    "message": "Invalid ASIN B0BADBADBA for marketplace ATVPDKIKX0DER",
  }
]
THROTTLED_ERROR = [
  {
    "code": "QuotaExceeded",
    "message": "You exceeded your quota for the requested resource.",
  }
]


def ebay_item(
  item_id="v1|111007085048|0",
  legacy="111007085048",
  status="IN_STOCK",
  quantity=7,
  price="24.99",
  shipping="5.00",
  end_date="2099-01-01T00:00:00.000Z",
):
  item = {
    "itemId": item_id,
    "legacyItemId": legacy,
    "title": "Thing",
    "price": {"value": price, "currency": "USD"},
    "condition": "New",
    "seller": {"username": "some_seller", "feedbackPercentage": "99.5"},
    "buyingOptions": ["FIXED_PRICE"],
    "itemEndDate": end_date,
    "shippingOptions": [
      {
        "shippingCostType": "FIXED",
        "shippingCost": {"value": shipping, "currency": "USD"},
      },
    ],
    "estimatedAvailabilities": [
      {
        "deliveryOptions": ["SHIP_TO_HOME"],
        "estimatedAvailabilityStatus": status,
        "estimatedAvailableQuantity": quantity,
        "estimatedSoldQuantity": 3,
      },
    ],
  }
  if quantity is None:
    del item["estimatedAvailabilities"][0]["estimatedAvailableQuantity"]
  return item


def ebay_error(error_id, message):
  return {
    "errors": [
      {
        "errorId": error_id,
        "domain": "API_BROWSE",
        "category": "REQUEST",
        "message": message,
      }
    ]
  }


EBAY_NOT_FOUND = ebay_error(11001, "The specified item Id was not found.")
EBAY_ITEM_GROUP = ebay_error(
  11006, "The legacy Id is invalid. Use the get_items_by_item_group method."
)
EBAY_TOKEN = {
  "access_token": "v^1.1#token",
  "expires_in": 7200,
  "token_type": "Application Access Token",
}
