# -*- coding: utf-8 -*-
"""Worker queue parsing accepts the dedicated single-ASIN offer queue."""

import os
import unittest
from unittest import mock

from em_celery.runtime import (
  _split_queues_by_type,
  _normalize_worker_queues,
  get_worker_settings,
)


class WorkerQueueRuntimeTest(unittest.TestCase):

  def test_split_routes_single_offer_queue_to_offer(self):
    catalog, offer = _split_queues_by_type(
      'SpapiCatalogItemsUpdate_US,SpapiItemOffersUpdate_US,'
      'SpapiSingleItemOfferUpdate_US,SpapiSingleItemOfferUpdate_UK'
    )
    self.assertEqual('SpapiCatalogItemsUpdate_US', catalog)
    self.assertEqual(
      'SpapiItemOffersUpdate_US,SpapiSingleItemOfferUpdate_US,SpapiSingleItemOfferUpdate_UK',
      offer,
    )

  def test_offer_worker_default_queues_include_single_queue(self):
    with mock.patch.dict(os.environ, {}, clear=True):
      settings = get_worker_settings('offer')
    self.assertEqual(
      'SpapiItemOffersUpdate_US,SpapiSingleItemOfferUpdate_US',
      settings['queues'],
    )

  def test_priority_suffixes_are_stripped_for_single_queue(self):
    self.assertEqual(
      'SpapiSingleItemOfferUpdate_US',
      _normalize_worker_queues('SpapiSingleItemOfferUpdate_US:0,SpapiSingleItemOfferUpdate_US:9'),
    )

  def test_combined_env_keeps_single_queue_for_offer_worker(self):
    env = {
      'CELERY_QUEUES': 'SpapiCatalogItemsUpdate_US,SpapiSingleItemOfferUpdate_US:9',
    }
    with mock.patch.dict(os.environ, env, clear=True):
      settings = get_worker_settings('offer')
    self.assertEqual('SpapiSingleItemOfferUpdate_US', settings['queues'])


if __name__ == '__main__':
  unittest.main()
