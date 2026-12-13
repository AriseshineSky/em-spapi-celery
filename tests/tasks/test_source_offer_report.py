# -*- coding: utf-8 -*-
"""Source offer reports from the bulk SP-API offer refresh task
(``SpapiItemOffersUpdate_<MP>``): off unless configured, and what reaches
em-products. The real SpapiUpdateItemOffersTask and SourceOfferReporter run;
SP-API, ES and em-products are faked."""

from __future__ import annotations

from unittest import mock

import pytest

from em_celery.tasks import spapi_update_item_offers_task as offers_task
from em_celery.tasks.spapi_update_item_offers_task import spapi_update_item_offers
from em_tasks.source_offers import SourceOfferReporter

OFFERS = {
  'B000000001': {'asin': 'B000000001', 'offers': [{'price': 12.5, 'currency': 'EUR', 'is_buybox_winner': True}],
                 'summary': '', 'time': 't'},
  # Default fill of an ASIN missing from the response: not reported.
  'B000000002': {'asin': 'B000000002', 'offers': [], 'summary': '', 'time': 't', 'missing': True},
  'B000000003': {'asin': 'B000000003', 'offers': [], 'summary': '', 'time': 't',
                 'errors': [{'code': 'InvalidInput', 'message': 'B000000003 is an invalid ASIN'}]},
  # Returned with no New offers (the converter's summary is always ''): oos.
  'B000000004': {'asin': 'B000000004', 'offers': [], 'summary': '', 'time': 't'},
}
EM_PRODUCTS = {'base_url': 'https://em-products.test', 'token': 't'}


@pytest.fixture(autouse=True)
def fresh_reporter():
  offers_task._reporter_cache.clear()
  yield
  offers_task._reporter_cache.clear()


def task_self(cfg):
  self = mock.MagicMock()
  self.cfg = cfg
  self.request.hostname = 'offer-worker@mi01eu'
  self.spapi.get_item_offers_batch.return_value = OFFERS
  self.offer_service.save_item_offers.return_value = True
  return self


def run(self, *args):
  return spapi_update_item_offers._get_current_object().run.__func__(self, *args)


@pytest.mark.parametrize('cfg', [
  {},
  {'source_offers': {'report_enabled': 'false'}, 'em_products': EM_PRODUCTS},
  {'source_offers': {'report_enabled': 'true'}},  # no [em_products] base_url
])
def test_no_reporter_unless_enabled_and_configured(cfg):
  assert offers_task.source_offer_reporter(task_self(cfg)) is None


def test_reporter_uses_the_configured_timeout():
  cfg = {'source_offers': {'report_enabled': 'true', 'timeout': '3'}, 'em_products': EM_PRODUCTS}
  reporter = offers_task.source_offer_reporter(task_self(cfg))
  assert isinstance(reporter, SourceOfferReporter)
  assert reporter.client.timeout == 3.0
  assert offers_task.source_offer_reporter(task_self(cfg)) is reporter  # once per process


def test_reports_what_the_refresh_fetched():
  client = mock.MagicMock()
  client.report_source_offers.return_value = {'recorded': 3, 'events': 1, 'ignored': []}
  cfg = {'source_offers': {'report_enabled': 'true'}, 'em_products': EM_PRODUCTS}
  self = task_self(cfg)
  with mock.patch.object(offers_task, 'build_client', return_value=client):
    run(self, 'de', list(OFFERS))

  self.offer_service.save_item_offers.assert_called_once()
  rows, = client.report_source_offers.call_args[0]
  assert client.report_source_offers.call_args[1] == {'origin': 'bulk'}
  by_asin = {r['source_product_id']: r for r in rows}
  assert set(by_asin) == {'B000000001', 'B000000003', 'B000000004'}
  assert (by_asin['B000000001']['source'], by_asin['B000000001']['availability'],
          by_asin['B000000001']['price'], by_asin['B000000001']['currency']) == ('AMZ_DE', 'in_stock', 12.5, 'EUR')
  assert by_asin['B000000003']['availability'] == 'ended'
  assert by_asin['B000000004']['availability'] == 'oos'


def test_em_products_down_does_not_fail_the_refresh():
  client = mock.MagicMock()
  client.report_source_offers.side_effect = RuntimeError('em-products down')
  cfg = {'source_offers': {'report_enabled': 'true'}, 'em_products': EM_PRODUCTS}
  self = task_self(cfg)
  with mock.patch.object(offers_task, 'build_client', return_value=client):
    run(self, 'de', list(OFFERS))
  self.offer_service.save_item_offers.assert_called_once()
