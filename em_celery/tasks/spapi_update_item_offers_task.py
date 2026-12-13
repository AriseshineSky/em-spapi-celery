# -*- coding: utf-8 -*-
"""Bulk SP-API offer refresh (queues ``SpapiItemOffersUpdate_<MP>``).

After the offers are written to ES, a summary of each fetched ASIN can be
reported to em-products (contract: source offer events v1). Off unless
configured; a report never fails or retries the task:

  [source_offers]
  report_enabled = true
  timeout = 5                ; optional, seconds per em-products call (default 5)

  [em_products]              ; must be set too
  base_url = https://<em-products host>
  token = <EM_PRODUCTS_API_TOKEN>
"""

import json

from sp_api.base.exceptions import *
from sp_api.auth.exceptions import AuthorizationError

from em_tasks.live_offers import build_client
from em_tasks.source_offers import SourceOfferReporter
from em_tasks.tasks.spapi_update_item_offers_task import SpapiUpdateItemOffersTask
from em_tasks.spapi import exceptions_to_retry, exceptions_not_retry
# from sp_api.base.exceptions import (
#   SellingApiForbiddenException,
#   SellingApiException
# )

from celery.exceptions import Ignore
from celery.exceptions import Reject
from celery.utils.log import get_task_logger

from em_celery.tasks.base import BaseTask
from em_celery.tasks.worker_meta import build_worker_meta
from em_celery.worker import app

logger = get_task_logger(__name__)

DEFAULT_REPORT_TIMEOUT = 5.0
# Built once per worker process, on first use (after the fork).
_reporter_cache = {}


def source_offer_reporter(task):
  """The process's SourceOfferReporter, or None when reporting is off, not
  configured, or its client could not be built (logged)."""
  if 'reporter' not in _reporter_cache:
    _reporter_cache['reporter'] = _build_source_offer_reporter(task)
  return _reporter_cache['reporter']


def _build_source_offer_reporter(task):
  try:
    cfg = task.cfg
    settings = cfg.get('source_offers') or {}
    if not _enabled(settings.get('report_enabled', 'false')):
      return None
    if not (cfg.get('em_products') or {}).get('base_url'):
      logger.warning('[SourceOfferReport] [source_offers] report_enabled is set but [em_products] base_url is not; not reporting')
      return None
    client = build_client(cfg)
    client.timeout = float(settings.get('timeout', DEFAULT_REPORT_TIMEOUT))
    return SourceOfferReporter(client)
  except Exception:
    logger.exception('[SourceOfferReport] building the em-products client failed; not reporting')
    return None


def _enabled(value):
  return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


@app.task(base=BaseTask, bind=True, acks_late=True, rate_limit='6/m')
def spapi_update_item_offers(self, marketplace, asins, condition='new', ttl=24, force=False, callback=None):
  task = SpapiUpdateItemOffersTask(
    self.spapi,
    self.offer_service,
    marketplace,
    asins,
    condition,
    product_service=self.product_service,
    worker=build_worker_meta(self.request),
    reporter=source_offer_reporter(self),
  )
  try:
    task.run()
  except (SellingApiForbiddenException, AuthorizationError) as e:
    logger.exception(e)
    app.control.broadcast('shutdown', destination=[self.request.hostname])
    try:
      self.bot.send_message(
        self.group_chat_id,
        "[SellingApiForbidden] Host: {}, API: GetItemOffersBatch\n".format(self.request.hostname)
      )
    except:
      pass

    raise Reject(str(e), requeue=True)
  except exceptions_to_retry as e:
    # TODO: Record rejected tasks
    self.rejected_tasks_cnt += 1
    if self.rejected_tasks_cnt > 250:
      try:
        message = "[SpapiItemOffersRejectedReset] Host: {}, API: GetItemOffersBatch, Error: {}\n".format(
          self.request.hostname, str(e))
        self.bot.send_message(self.group_chat_id, message)
      except:
        pass

      self.rejected_tasks_cnt = 0

    raise Reject(str(e), requeue=True)
  except exceptions_not_retry as e:
    # TODO: Record why not retry
    logger.exception(e)
    raise Ignore()
  except Exception as e:
    logger.exception(e)
    raise Ignore()
