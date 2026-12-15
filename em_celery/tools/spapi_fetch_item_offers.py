# -*- coding: utf-8 -*-
"""Enqueue a single-ASIN offer fetch task (getItemOffers) onto the offer queue."""

import sys

import click
from dropshipping.utils.utils import is_asin_valid

from em_celery import logger
from em_celery.tasks.spapi_update_item_offers_task import spapi_update_single_item_offer
from em_celery.tools._sender_common import (
  broker_connection,
  broker_option,
  configure_sender,
  normalize_broker,
)


@click.command('Send a single-ASIN offer fetch task to the offer worker.')
@broker_option()
@click.option('-m', '--marketplace', type=str, default='us', show_default=True,
              help='Amazon marketplace.')
@click.option('-c', '--condition', type=str, default='new', show_default=True,
              help='Offer condition.')
@click.option('-a', '--asin', 'asin', required=True,
              help='The single ASIN to fetch.')
def fetch_item_offers(broker_url, marketplace, condition, asin):
  """Enqueue one single-ASIN offer task onto SpapiSingleItemOfferUpdate_{MP}.

  The task name is spapi_update_single_item_offer and runs getItemOffers (not
  the batch API). It has its own queue, so the offer worker must subscribe to
  SpapiSingleItemOfferUpdate_{MP} (add it to CELERY_OFFER_QUEUES). The worker
  writes the same ES document shape as the batch path.

  Example:

    spapi_fetch_item_offers -m us -a B012345678
  """
  configure_sender('em_celery.tools.spapi_fetch_item_offers',
                   'spapi_fetch_item_offers.log')
  asin = asin.strip().upper()
  if not is_asin_valid(asin):
    logger.error('[InvalidASIN] %s', asin)
    sys.exit(1)

  broker_url = normalize_broker(broker_url)
  queue = 'SpapiSingleItemOfferUpdate_{}'.format(marketplace.upper())
  connection = broker_connection(broker_url)

  result = spapi_update_single_item_offer.apply_async(
    args=(marketplace.lower(), asin, condition),
    queue=queue,
    connection=connection,
  )
  logger.info(
    '[SingleOfferTaskSent] queue=%s marketplace=%s asin=%s task_id=%s',
    queue, marketplace.lower(), asin, result.id,
  )


if __name__ == '__main__':
  fetch_item_offers()
