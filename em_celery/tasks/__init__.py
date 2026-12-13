# -*- coding: utf-8 -*-
"""Celery task registry — explicit exports for autodiscover."""

from em_celery.tasks.spapi_update_catalog_items_task import spapi_update_catalog_items
from em_celery.tasks.spapi_update_item_offers_task import spapi_update_item_offers
from em_celery.tasks.live_tasks import live_offer_check_spapi, spapi_catalog_fill

__all__ = [
  'spapi_update_catalog_items',
  'spapi_update_item_offers',
  'live_offer_check_spapi',
  'spapi_catalog_fill',
]
