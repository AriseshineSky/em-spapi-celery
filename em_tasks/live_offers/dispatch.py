"""Hands claimed work to the Celery queue of the deployment that may do it.

Each SP-API deployment serves its own marketplaces, so live offer checks and
catalog fetches of marketplace ``MP`` go to ``LiveOfferCheck_<MP>`` and
``SpapiCatalogFill_<MP>``, never to the bulk ``SpapiItemOffersUpdate_<MP>`` /
``SpapiCatalogItemsUpdate_<MP>`` queues. eBay checks go to
``LiveOfferCheck_EBAY_US``. The dispatcher itself runs anywhere with
em-products and broker access; it never calls SP-API or eBay.

Per queue and cycle: skip when the queue already holds more than
``low_water`` messages (that deployment is behind or down; its work stays
pending in em-products), else claim ``chunk_size × chunks`` rows of that one
marketplace and enqueue them in chunks that expire a minute before their
lease. Rows that could not be enqueued are released at once.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

logger = logging.getLogger("em_tasks.live_offers")

SPAPI_CHUNK = 20
EBAY_CHUNK = 8
OFFER_LEASE_SECONDS = 600
CATALOG_LEASE_SECONDS = 1800
EBAY_QUEUE = "LiveOfferCheck_EBAY_US"
OFFER_SPAPI_TASK = "live_offer_check_spapi"
OFFER_EBAY_TASK = "live_offer_check_ebay"

Rows = list[Mapping[str, Any]]


def offer_queue(marketplace: str) -> str:
  return f"LiveOfferCheck_{marketplace.upper()}"


def catalog_queue(marketplace: str) -> str:
  return f"SpapiCatalogFill_{marketplace.upper()}"


def _bool(value: Any, default: bool = False) -> bool:
  if value is None or str(value).strip() == "":
    return default
  return str(value).strip().lower() not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class DispatchSettings:
  """``[live_dispatch]`` of the dispatcher host's config."""

  spapi_marketplaces: tuple[str, ...] = ()
  offer_chunks_per_cycle: int = 2
  catalog_chunks_per_cycle: int = 3
  ebay_enabled: bool = False
  ebay_checks_per_cycle: int = 24
  low_water: int = 2

  @classmethod
  def from_config(cls, config: Mapping[str, Any]) -> "DispatchSettings":
    cfg = config.get("live_dispatch") or {}
    marketplaces = tuple(
      m.strip().upper()
      for m in str(cfg.get("spapi_marketplaces") or "").replace(";", ",").split(",")
      if m.strip()
    )
    return cls(
      spapi_marketplaces=tuple(dict.fromkeys(marketplaces)),
      offer_chunks_per_cycle=int(cfg.get("offer_chunks_per_cycle", 2)),
      catalog_chunks_per_cycle=int(cfg.get("catalog_chunks_per_cycle", 3)),
      ebay_enabled=_bool(cfg.get("ebay_enabled"), False),
      ebay_checks_per_cycle=int(cfg.get("ebay_checks_per_cycle", 24)),
      low_water=int(cfg.get("low_water", 2)),
    )


@dataclass
class DispatchStats:
  queues: dict[str, dict[str, Any]] = field(default_factory=dict)
  errors: list[str] = field(default_factory=list)

  def queue(self, name: str) -> dict[str, Any]:
    return self.queues.setdefault(
      name, {"claimed": 0, "enqueued": 0, "released": 0, "skipped": None}
    )

  def as_dict(self) -> dict[str, Any]:
    return {"queues": self.queues, "errors": self.errors[:20]}


class QueueDispatcher:
  def __init__(
    self,
    queue_length: Callable[[str], int],
    enqueue: Callable[[str, str, tuple, int], Any],
    low_water: int = 2,
  ):
    """``queue_length(queue)`` → messages waiting (0 for a missing queue);
    ``enqueue(task_name, queue, args, expires_seconds)``."""
    self.queue_length = queue_length
    self.enqueue = enqueue
    self.low_water = int(low_water)

  def dispatch(
    self,
    stats: DispatchStats,
    *,
    queue: str,
    task: str,
    claim: Callable[[int], Rows],
    release: Callable[[Rows, str], Any],
    args: Callable[[Rows], tuple],
    chunk_size: int,
    chunks: int,
    lease_seconds: int,
  ) -> int:
    """One queue's turn; returns the rows enqueued."""
    entry = stats.queue(queue)
    if chunks <= 0:
      entry["skipped"] = "disabled"
      return 0
    try:
      waiting = int(self.queue_length(queue))
    except Exception as error:  # unknown backlog: do not claim
      logger.exception("[LiveDispatch] queue length of %s failed", queue)
      stats.errors.append(f"length {queue}: {error}")
      entry["skipped"] = "length unknown"
      return 0
    if waiting > self.low_water:
      entry["skipped"] = f"backlog {waiting}"
      return 0

    try:
      rows = list(claim(chunk_size * chunks) or [])
    except Exception as error:
      logger.exception("[LiveDispatch] claim for %s failed", queue)
      stats.errors.append(f"claim {queue}: {error}")
      return 0
    entry["claimed"] += len(rows)

    expires = max(60, int(lease_seconds) - 60)
    failed: Rows = []
    last_error: Exception | None = None
    for start in range(0, len(rows), chunk_size):
      chunk = rows[start : start + chunk_size]
      try:
        self.enqueue(task, queue, args(chunk), expires)
        entry["enqueued"] += len(chunk)
      except Exception as error:
        logger.exception("[LiveDispatch] enqueue to %s failed", queue)
        failed.extend(chunk)
        last_error = error
    if failed:
      stats.errors.append(f"enqueue {queue}: {last_error}")
      try:
        release(failed, f"enqueue failed: {last_error}")
        entry["released"] += len(failed)
      except Exception as error:  # the lease runs out instead
        stats.errors.append(f"release {queue}: {error}")
    return entry["enqueued"]


def _release_offer_checks(client: Any, rows: Rows, error: str) -> None:
  client.submit_offer_check_results(
    [
      {"id": row["id"], "availability": "unknown", "release": True, "error": error}
      for row in rows
    ]
  )


def dispatch_offer_checks(
  client: Any,
  dispatcher: QueueDispatcher,
  settings: DispatchSettings,
  worker: str | None = None,
  stats: DispatchStats | None = None,
) -> DispatchStats:
  """Live offer checks: one queue per configured SP-API marketplace, plus
  eBay when enabled."""
  stats = stats or DispatchStats()

  def release(rows: Rows, error: str) -> None:
    _release_offer_checks(client, rows, error)

  for marketplace in settings.spapi_marketplaces:
    dispatcher.dispatch(
      stats,
      queue=offer_queue(marketplace),
      task=OFFER_SPAPI_TASK,
      claim=lambda n, mp=marketplace: client.claim_offer_checks(
        providers=["spapi"],
        marketplaces=[mp],
        limit=n,
        worker=worker,
        lease_seconds=OFFER_LEASE_SECONDS,
      ),
      release=release,
      args=lambda chunk, mp=marketplace: (mp, list(chunk)),
      chunk_size=SPAPI_CHUNK,
      chunks=settings.offer_chunks_per_cycle,
      lease_seconds=OFFER_LEASE_SECONDS,
    )

  if settings.ebay_enabled and settings.ebay_checks_per_cycle > 0:
    dispatcher.dispatch(
      stats,
      queue=EBAY_QUEUE,
      task=OFFER_EBAY_TASK,
      claim=lambda n: client.claim_offer_checks(
        providers=["ebay"], limit=n, worker=worker, lease_seconds=OFFER_LEASE_SECONDS
      ),
      release=release,
      args=lambda chunk: (list(chunk),),
      chunk_size=EBAY_CHUNK,
      chunks=math.ceil(settings.ebay_checks_per_cycle / EBAY_CHUNK),
      lease_seconds=OFFER_LEASE_SECONDS,
    )
  logger.info("[LiveDispatch] offer checks %s", stats.as_dict())
  return stats
