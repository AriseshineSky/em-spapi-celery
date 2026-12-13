from __future__ import annotations

from em_tasks.catalog_fill.dispatch import dispatch_catalog_fetches
from em_tasks.live_offers.dispatch import DispatchSettings, QueueDispatcher


class FakeClient:
  def __init__(self, pending):
    self.pending = list(pending)
    self.claims = []
    self.released = []

  def claim_catalog_fetches(
    self, marketplaces=None, limit=100, worker=None, lease_seconds=None
  ):
    self.claims.append((marketplaces, limit, worker, lease_seconds))
    out = [r for r in self.pending if r["marketplace"] in marketplaces][:limit]
    for r in out:
      self.pending.remove(r)
    return out

  def submit_catalog_fetch_results(self, results):
    self.released.extend(results)
    return {"updated": len(results)}


def rows(marketplace, ids):
  return [
    {"id": i, "marketplace": marketplace, "source_product_id": f"B{i:09d}"} for i in ids
  ]


def test_catalog_fetches_go_to_their_marketplace_fill_queue():
  sent = []
  client = FakeClient(rows("UK", range(1, 71)) + rows("JP", [100]))
  dispatcher = QueueDispatcher(
    lambda q: 0, lambda t, q, a, e: sent.append((t, q, a[0], len(a[1]), e))
  )
  dispatch_catalog_fetches(
    client, dispatcher, DispatchSettings(spapi_marketplaces=("UK", "JP")), worker="d1"
  )
  assert sent == [
    ("spapi_catalog_fill", "SpapiCatalogFill_UK", "UK", 20, 1740),
    ("spapi_catalog_fill", "SpapiCatalogFill_UK", "UK", 20, 1740),
    ("spapi_catalog_fill", "SpapiCatalogFill_UK", "UK", 20, 1740),
    ("spapi_catalog_fill", "SpapiCatalogFill_JP", "JP", 1, 1740),
  ]
  assert client.claims[0] == (["UK"], 60, "d1", 1800)


def test_enqueue_failure_releases_catalog_rows():
  client = FakeClient(rows("UK", [1]))

  def enqueue(*args):
    raise ConnectionError("down")

  dispatch_catalog_fetches(
    client,
    QueueDispatcher(lambda q: 0, enqueue),
    DispatchSettings(spapi_marketplaces=("UK",)),
  )
  assert client.released == [
    {"id": 1, "outcome": "unknown", "release": True, "error": "enqueue failed: down"}
  ]
