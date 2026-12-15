# -*- coding: utf-8 -*-
"""Fetch offers for a single ASIN via the getItemOffers API and save to ES."""

import json
import sys

import click
from dropshipping.utils.utils import is_asin_valid
from em_tasks.tasks.spapi_update_item_offers_task import SpapiUpdateItemOffersTask

from em_celery import logger, get_offer_service, get_spapi


@click.command('Fetch offers for a single ASIN via SP-API and save to ES.')
@click.option('-m', '--marketplace', type=str, default='us', show_default=True,
              help='Amazon marketplace.')
@click.option('-c', '--condition', type=str, default='new', show_default=True,
              help='Offer condition.')
@click.option('-a', '--asin', 'asin', required=True,
              help='The single ASIN to fetch.')
def fetch_item_offers(marketplace, condition, asin):
  """Fetch offers immediately for one ASIN and write to offer_service (ES).

  Uses the non-batch getItemOffers operation (0.5 req/s, burst 1) instead of
  getItemOffersBatch. The converted document shape is identical to the batch
  path, and the converted offers are printed as JSON for inspection.

  Example:

    spapi_fetch_item_offers -m us -a B012345678
  """
  asin = asin.strip().upper()
  if not is_asin_valid(asin):
    logger.error('[InvalidASIN] %s', asin)
    sys.exit(1)

  spapi = get_spapi()
  offer_service = get_offer_service()

  logger.info('[SingleOfferFetchStart] marketplace=%s asin=%s', marketplace, asin)
  task = SpapiUpdateItemOffersTask(
    spapi, offer_service, marketplace, [asin], condition, single=True)
  offers = task.run()
  if offers is None:
    logger.error('[SingleOfferFetchFailed] marketplace=%s asin=%s', marketplace, asin)
    sys.exit(1)

  logger.info('[SingleOfferFetchDone] marketplace=%s asin=%s', marketplace, asin)

  click.echo(json.dumps(offers, ensure_ascii=False, indent=2, default=str))


if __name__ == '__main__':
  fetch_item_offers()
