"""Live offer checks: real-time source price and stock for ordered products.

Flow (contract: live offer checks v2): em-ops queues checks in em-products →
the dispatcher (em-celery ``live_offer_dispatch``, queue ``live_dispatch``)
claims them per marketplace and enqueues them on the queue of the deployment
that may call the provider (``LiveOfferCheck_<MP>`` on that marketplace's
SP-API server, ``LiveOfferCheck_EBAY_US`` for eBay) → that worker's
``LiveOfferCheckProcessor`` checks them and posts normalized results back to
em-products → em-ops reads them.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from em_tasks.live_offers.dispatch import (  # noqa: F401
  DispatchSettings,
  DispatchStats,
  QueueDispatcher,
  catalog_queue,
  dispatch_offer_checks,
  offer_queue,
)
from em_tasks.live_offers.job import WorkerJob  # noqa: F401
from em_tasks.live_offers.models import (  # noqa: F401
  AVAILABILITIES,
  ENDED,
  IN_STOCK,
  LIMITED,
  OOS,
  UNKNOWN,
  OfferCheck,
  OfferCheckResult,
  ProviderAuthError,
  ProviderThrottled,
)
from em_tasks.live_offers.processor import (  # noqa: F401
  CycleStats,
  LiveOfferCheckProcessor,
)


def build_client(config: Mapping[str, Any]):
  """em-products client from the ``[em_products]`` section."""
  from em_tasks.live_offers.em_products_api import Client

  em_products = config.get("em_products") or {}
  return Client(
    base_url=em_products.get("base_url"),
    token=em_products.get("token"),
    timeout=float(em_products.get("timeout", 30)),
  )


def build_processor(
  config: Mapping[str, Any],
  spapi_products_api_factory: Callable[[str], Any] | None = None,
) -> LiveOfferCheckProcessor:
  """Processor with the providers this worker can serve: SP-API when a
  products API factory is given (the ``[spapi]`` credentials of this
  marketplace's deployment), eBay when ``[ebay]`` credentials are set.
  ``[live_offer_check] spapi_enabled / ebay_enabled`` switch them off."""
  from em_tasks.live_offers.providers.ebay import EbayBrowseOfferProvider
  from em_tasks.live_offers.providers.spapi import SpapiOfferProvider

  settings = config.get("live_offer_check") or {}
  ebay_cfg = config.get("ebay") or {}

  providers: dict[str, Any] = {}
  if spapi_products_api_factory is not None and _enabled(
    settings.get("spapi_enabled", "true")
  ):
    providers["spapi"] = SpapiOfferProvider(spapi_products_api_factory)
  if (
    ebay_cfg.get("client_id")
    and ebay_cfg.get("client_secret")
    and _enabled(settings.get("ebay_enabled", "true"))
  ):
    providers["ebay"] = EbayBrowseOfferProvider(
      ebay_cfg["client_id"],
      ebay_cfg["client_secret"],
      base_url=ebay_cfg.get("base_url") or "https://api.ebay.com",
    )
  return LiveOfferCheckProcessor(build_client(config), providers)


def _enabled(value: Any) -> bool:
  return str(value).strip().lower() not in ("0", "false", "no", "off", "")
