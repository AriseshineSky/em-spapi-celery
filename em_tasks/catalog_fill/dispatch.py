"""Catalog fill dispatch: claim pending fetches of each configured
marketplace and enqueue them on ``SpapiCatalogFill_<MP>`` (see
``em_tasks.live_offers.dispatch`` for the rules)."""

from __future__ import annotations

import logging
from typing import Any

from em_tasks.live_offers.dispatch import (
  CATALOG_LEASE_SECONDS,
  SPAPI_CHUNK,
  DispatchSettings,
  DispatchStats,
  QueueDispatcher,
  Rows,
  catalog_queue,
)

logger = logging.getLogger("em_tasks.catalog_fill")

CATALOG_FILL_TASK = "spapi_catalog_fill"


def dispatch_catalog_fetches(
  client: Any,
  dispatcher: QueueDispatcher,
  settings: DispatchSettings,
  worker: str | None = None,
  stats: DispatchStats | None = None,
) -> DispatchStats:
  stats = stats or DispatchStats()

  def release(rows: Rows, error: str) -> None:
    client.submit_catalog_fetch_results(
      [
        {"id": row["id"], "outcome": "unknown", "release": True, "error": error}
        for row in rows
      ]
    )

  for marketplace in settings.spapi_marketplaces:
    dispatcher.dispatch(
      stats,
      queue=catalog_queue(marketplace),
      task=CATALOG_FILL_TASK,
      claim=lambda n, mp=marketplace: client.claim_catalog_fetches(
        marketplaces=[mp], limit=n, worker=worker, lease_seconds=CATALOG_LEASE_SECONDS
      ),
      release=release,
      args=lambda chunk, mp=marketplace: (mp, list(chunk)),
      chunk_size=SPAPI_CHUNK,
      chunks=settings.catalog_chunks_per_cycle,
      lease_seconds=CATALOG_LEASE_SECONDS,
    )
  logger.info("[LiveDispatch] catalog fetches %s", stats.as_dict())
  return stats
