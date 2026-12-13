from __future__ import annotations

from em_tasks.live_offers.dispatch import (
  EBAY_QUEUE,
  DispatchSettings,
  QueueDispatcher,
  dispatch_offer_checks,
)


class FakeClient:
  def __init__(self, pending):
    self.pending = list(pending)
    self.claims = []
    self.released = []

  def claim_offer_checks(
    self, providers, marketplaces=None, limit=100, worker=None, lease_seconds=None
  ):
    self.claims.append(
      dict(
        providers=providers,
        marketplaces=marketplaces,
        limit=limit,
        worker=worker,
        lease=lease_seconds,
      )
    )
    out = [
      r
      for r in self.pending
      if r["provider"] in providers
      and (not marketplaces or r["marketplace"] in marketplaces)
    ][:limit]
    for r in out:
      self.pending.remove(r)
    return out

  def submit_offer_check_results(self, results):
    self.released.extend(results)
    return {"updated": len(results), "ignored": []}


def rows(provider, marketplace, ids):
  return [
    {
      "id": i,
      "provider": provider,
      "marketplace": marketplace,
      "source_product_id": f"B{i:09d}",
    }
    for i in ids
  ]


class Broker:
  def __init__(self, lengths=None, fail_queues=()):
    self.lengths = lengths or {}
    self.fail_queues = set(fail_queues)
    self.sent = []

  def length(self, queue):
    value = self.lengths.get(queue, 0)
    if isinstance(value, Exception):
      raise value
    return value

  def enqueue(self, task, queue, args, expires):
    if queue in self.fail_queues:
      raise ConnectionError("broker down")
    self.sent.append((task, queue, args, expires))


def test_settings_from_config():
  s = DispatchSettings.from_config(
    {
      "live_dispatch": {
        "spapi_marketplaces": "de, uk,DE ,jp",
        "ebay_enabled": "true",
        "low_water": "5",
      }
    }
  )
  assert s.spapi_marketplaces == ("DE", "UK", "JP")
  assert s.ebay_enabled is True and s.low_water == 5 and s.offer_chunks_per_cycle == 2
  assert DispatchSettings.from_config({}).spapi_marketplaces == ()


def test_each_marketplace_goes_to_its_own_queue_in_chunks_of_20():
  client = FakeClient(
    rows("spapi", "DE", range(1, 51))
    + rows("spapi", "JP", range(100, 105))
    + rows("spapi", "US", [900])
  )
  broker = Broker()
  settings = DispatchSettings(spapi_marketplaces=("DE", "JP"), offer_chunks_per_cycle=2)
  stats = dispatch_offer_checks(
    client, QueueDispatcher(broker.length, broker.enqueue), settings, worker="d1"
  )
  queues = [(task, q, mp, len(chunk)) for task, q, (mp, chunk), _ in broker.sent]
  assert queues == [
    ("live_offer_check_spapi", "LiveOfferCheck_DE", "DE", 20),
    ("live_offer_check_spapi", "LiveOfferCheck_DE", "DE", 20),
    ("live_offer_check_spapi", "LiveOfferCheck_JP", "JP", 5),
  ]
  assert all(expires == 540 for *_, expires in broker.sent)
  assert client.claims[0] == dict(
    providers=["spapi"], marketplaces=["DE"], limit=40, worker="d1", lease=600
  )
  assert stats.queues["LiveOfferCheck_DE"]["enqueued"] == 40
  assert len(client.pending) == 11  # 10 DE left for the next cycle, US never claimed


def test_backlogged_or_unknown_queue_is_not_claimed():
  client = FakeClient(rows("spapi", "DE", [1]) + rows("spapi", "UK", [2]))
  broker = Broker(
    lengths={"LiveOfferCheck_DE": 3, "LiveOfferCheck_UK": RuntimeError("no broker")}
  )
  stats = dispatch_offer_checks(
    client,
    QueueDispatcher(broker.length, broker.enqueue, low_water=2),
    DispatchSettings(spapi_marketplaces=("DE", "UK")),
  )
  assert client.claims == [] and broker.sent == []
  assert stats.queues["LiveOfferCheck_DE"]["skipped"] == "backlog 3"
  assert stats.queues["LiveOfferCheck_UK"]["skipped"] == "length unknown"


def test_enqueue_failure_releases_the_rows():
  client = FakeClient(rows("spapi", "DE", [1, 2]))
  broker = Broker(fail_queues={"LiveOfferCheck_DE"})
  stats = dispatch_offer_checks(
    client,
    QueueDispatcher(broker.length, broker.enqueue),
    DispatchSettings(spapi_marketplaces=("DE",)),
  )
  assert [(r["id"], r["release"], r["availability"]) for r in client.released] == [
    (1, True, "unknown"),
    (2, True, "unknown"),
  ]
  assert stats.queues["LiveOfferCheck_DE"]["released"] == 2 and stats.errors


def test_ebay_only_when_enabled():
  client = FakeClient(rows("ebay", "US", range(1, 31)))
  broker = Broker()
  dispatch_offer_checks(
    client, QueueDispatcher(broker.length, broker.enqueue), DispatchSettings()
  )
  assert broker.sent == []
  dispatch_offer_checks(
    client,
    QueueDispatcher(broker.length, broker.enqueue),
    DispatchSettings(ebay_enabled=True, ebay_checks_per_cycle=20),
  )
  assert [(t, q, len(a[0])) for t, q, a, _ in broker.sent] == [
    ("live_offer_check_ebay", EBAY_QUEUE, 8),
    ("live_offer_check_ebay", EBAY_QUEUE, 8),
    ("live_offer_check_ebay", EBAY_QUEUE, 8),
  ]
  assert client.claims[-1]["providers"] == ["ebay"] and client.claims[-1]["limit"] == 24


def test_claim_failure_is_recorded():
  class Broken(FakeClient):
    def claim_offer_checks(self, **kwargs):
      raise RuntimeError("em-products down")

  broker = Broker()
  stats = dispatch_offer_checks(
    Broken([]),
    QueueDispatcher(broker.length, broker.enqueue),
    DispatchSettings(spapi_marketplaces=("DE",)),
  )
  assert broker.sent == [] and "claim LiveOfferCheck_DE" in stats.errors[0]
