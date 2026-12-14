# AGENTS.md

Orientation for coding agents working in **em-spapi-celery**. Read this first; it tells you
where things live, how data flows, which commands actually work, and which traps have already
bitten someone.

Depth lives in `docs/`, which is **authoritative** and written in Chinese — read it as-is, do not
rely on paraphrases, and do not translate it. `README.md` is human-facing (also Chinese) and
covers install/usage only; it is not the source of truth for behaviour.

---

## 1. What this repo is

The SP-API half of the old `em-celery` monolith: two Celery workers (catalog + offer) that pull
from Amazon's Selling Partner API and write into Elasticsearch, plus Click CLIs that push work
onto the Redis broker.

Scope boundaries — check these before "improving" anything:

- **This repo only fetches and stores.** Downstream consumers (listing/PRP/backoffice) live
  outside. Never add read logic for them here.
- **Amazon SP-API is the only external write target.** No writes to other teams' services.
- `em_tasks.spapi` owns the SP-API client wrapper and exception taxonomy. Rate limiting and auth
  isolation rules are documented in `docs/SPAPI_RATE_LIMITING.md` and
  `docs/SPAPI_AUTH_ISOLATION.md`; they are not negotiable local choices.

---

## 2. Repo map

| Path | Responsibility |
|---|---|
| `em_celery/` | **Celery layer.** `worker.py` (app + fork init), `config.py` (all Celery settings), `runtime.py` (queue/concurrency env parsing, CLI logging), `paths.py` (config/log/data dirs), `scheduling/` (priority + dispatch), `tasks/` (task wrappers = adapters), `tools/` (sender CLIs), `utils/` (config loader, Telegram). |
| `em_tasks/` | **Business logic, framework-free.** `tasks/spapi_update_catalog_items_task.py`, `tasks/spapi_update_item_offers_task.py`, `spapi/` (client + parser), `utils/product_service.py` (ES access). Importable and unit-testable without Celery. |
| `vendor/` | Privately vendored deps, editable installs: `dropshipping` (offer services, `invalid_asin` signal), `cmutils`. Change only when you mean to change the shared package. |
| `tests/` | `tasks/`, `scheduling/`, `tools/`, `integration/`. Split mirrors source layout. |
| `deploy/` | VPS production path: `install.sh`, systemd units, `/etc/conf.d/em_celery` template. |
| `local_dev/` | docker-compose (Redis + ES 7.17.10), sample config, `smoke_test_dispatch.py`. Start here for local work. |
| `docs/` | The real documentation (Chinese). Start with `docs/ENTRY_POINTS.md` (entry points, call chains) and `docs/TECHNICAL.md` (§3 data flow, §8 ES indices). |

**The division that matters:** `em_celery/tasks/*` are thin adapters — they bind Celery, map
exceptions to `Reject`/`Ignore`, and build worker metadata. All actual fetching, parsing, stats
and ES writes belong in `em_tasks/tasks/*`. Putting business logic in the wrapper is the most
common review rejection here.

---

## 3. Data flow

```
ASIN source                    Producer                        Broker                      Consumer                Store
──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
ES amz_asins_{mp}_no_info ─┐
ES amz_asins_{mp}_no_offer ┤→  spapi_*_task_send_from_es  ─┐
ASIN file (CLI arg)  ──────┘   spapi_*_task_sender         ─┴→  Redis list  ──→  Celery worker  ──→  ES
                                                                SpapiCatalogItemsUpdate_{MP}       (em_tasks/tasks)
                                                                SpapiItemOffersUpdate_{MP}
```

### Queue naming — the rule that breaks silently

- Catalog: `SpapiCatalogItemsUpdate_{MARKETPLACE_UPPER}`
- Offer: `SpapiItemOffersUpdate_{MARKETPLACE_UPPER}`
- Derived from `marketplace.upper()` in the senders. Adding a marketplace means adding its queue
  to `CELERY_CATALOG_QUEUES` / `CELERY_OFFER_QUEUES` on the consuming host, or the task sits in
  the broker forever with no consumer. Nothing errors — it just never runs.

### Priority

Celery/Kombu Redis semantics: **0 = highest → base queue name** (`..._US`), **9 = lowest/bulk →
`..._US:9`**. `em_celery/scheduling/priority.py` is the single source of truth.

- **In practice everything this repo produces is bulk (`:9`).** No sender passes `priority`; they
  call `apply_async(queue=...)` directly, so `task_default_priority = PRIORITY_BULK` (`config.py:18`)
  applies. `dispatch_task()` exists for explicit priority but is currently used only by tests.
  Don't "fix" a sender by hard-coding `priority=0`.

- **Never list `:0`–`:9` suffixes in a worker's queue config.** `runtime._normalize_worker_queues()`
  strips them, and Kombu consumes the whole priority range from the base name.
- Anything that counts backlog must sum every sub-queue — use
  `redis_priority_queue_depth()`, never `LLEN <base>`.

### ES indices

Inputs (read by senders): `amz_asins_{mp}_no_info`, `amz_asins_{mp}_no_offer`.

Outputs (written by tasks): `amz_products_api_{mp}_v2`, `amz_products_missing` (unified, one
index for all marketplaces, `_id = "{mp}:{asin}"`), `lowest_offer_listings_{mp}_{condition}`,
`spapi_item_catalog_task_stats`, `spapi_item_offers_task_stats`.

`amz_products_missing_{mp}` (per-marketplace) is **legacy and no longer written** — see commit
`a224acf`. Do not reintroduce a dual-write "for safety". Full table in `docs/TECHNICAL.md` §8.

---

## 4. Environment and config

```bash
uv sync                       # Python 3.12 (pinned in .python-version); 3.11–3.13 supported
docker compose -f local_dev/docker-compose.yml up -d   # local Redis + ES 7.17.10
```

Two config channels, and they are not interchangeable:

| Channel | What goes there |
|---|---|
| `~/.em_celery/config.ini` | `[spapi]` LWA creds, `[product_service]` / `[offer_service]` ES endpoints, `[telegram]`, per-marketplace offer filters. Path is fixed by `em_celery/paths.py`. |
| Environment | `BROKER_URL` (mandatory — never in `config.ini`), worker queues/concurrency, log level, Telegram overrides. |

Frequently used env vars: `BROKER_URL`, `CELERY_CATALOG_QUEUES`, `CELERY_OFFER_QUEUES`,
`CELERY_CATALOG_CONCURRENCY`, `CELERY_OFFER_CONCURRENCY`, `CELERY_LOGLEVEL`,
`EM_SPAPI_CELERY_LOG_LEVEL`, `EM_SPAPI_CELERY_LOG_TO_FILE`, `EM_SPAPI_CELERY_LOG_DIR`,
`EM_SPAPI_CELERY_DATA_DIR`, `ENV`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_GROUP_CHAT_ID`.
Canonical list: `deploy/conf.d/em_celery.example`; parsing: `em_celery/runtime.py`.

Write them as files on the box, not as flags in a service file, so restarts stay reproducible.

---

## 5. Tests

`pytest` is the only dev dependency (`pyproject.toml`), tests are `unittest.TestCase` style.

```bash
uv run pytest tests/tasks tests/scheduling -q     # 32 passed — the reliable subset
```

**Three modules fail at collection today. They are pre-existing breakage, not your change:**
`tests/integration/`, `tests/tools/test_offer_services.py`,
`tests/tools/test_offer_services_v2.py` — all import `em_tasks.utils.offer_services.AmzOfferService`,
which moved to `dropshipping.utils.offer_services.EsOfferService`. Do not fix this as a drive-by
unless asked; do not "make tests pass" by deleting them.

Given that, the useful contract for any change is: **the subset above stays green**, plus a new
test in `tests/tasks/` or `tests/scheduling/` for new logic. Existing tests show the pattern —
fake service objects (`FakeProductService`), no network, no real ES.

Verify behaviour by unit test, not by running a worker against production ES/SP-API.

---

## 6. Coding conventions actually in use

- **Indentation: 2 spaces** everywhere — except `em_celery/scheduling/*`, which is 4 spaces.
  Match the file you are editing; there is no formatter to save you.
- `# -*- coding: utf-8 -*-` header stays on Python files.
- Class-with-parens style: `class SpapiUpdateCatalogItemsTask():`.
- Type hints are the exception (`em_celery/runtime.py`, `paths.py`, `scheduling/*` use
  `from __future__ import annotations`). Don't retrofit hints into files that have none.
- Logging: inside Celery task wrappers `get_task_logger(__name__)`; in `em_tasks` use the shared
  `from em_tasks import logger`; in CLIs use `setup_cli_logging()` from `em_celery/runtime.py`.
  Log messages carry a bracketed tag — `[MissingASINSaveError] marketplace=%s count=%s` — keep it
  when editing that code path, since alerts and greps key off it.
- Failures on secondary writes are **log-only** (`try/except` + `logger.exception`), so a stats or
  missing-ASIN write never blocks the main catalog write. Preserve that asymmetry.
- Docstrings explain *why*, in prose, with the constraint that made the decision. See
  `save_missing_asins()` or `priority.py`'s module docstring for the house style.
- No unused imports or commented-out import blocks (there are some in `em_celery/tasks/*`; don't
  add more).

---

## 7. Traps

- **Databases and ES are production. Read-only.** `SELECT`/`SHOW`/`DESCRIBE`/`EXPLAIN` and
  read-only ES queries only. No writes, no migrations, no "quick test insert", no
  `db:reset`. If a task seems to need a write, stop and ask, and hand over a reviewed script
  instead.
- **Do not run a worker, sender, or `spapi_fetch_item_offers_sync` against production
  broker/ES/SP-API to "see if it works".** Those paths write documents and consume SP-API quota.
  Validate with unit tests or `local_dev/`.
- **Never start a tmux session on the default socket**, and never touch the user's long-lived
  tmux server. Use `TMUX_TMPDIR=/tmp tmux -L agent-test-$$ ...` and clean up your own socket.
- **`.gitignore` has a global `*.yml` rule** (from the old `config.ini`/CI era). New YAML must be
  re-included explicitly with a negation, placed *before* any ignore rule that should still win:
  `!ansible/**/*.yml` then `ansible/secrets/`. Get the order wrong and either your playbooks are
  invisible to git or credentials become committable. Verify with `git check-ignore -v <path>`
  and `git add -An <dir>` before committing.
- **Secrets never enter git.** `ansible/secrets/`, `config.ini`, `.env*` are ignored. If you
  create a new secrets location, ignore it in the same commit that creates it.
- **`SellingApiForbiddenException` / `AuthorizationError` broadcast a worker `shutdown`** — that is
  deliberate circuit-breaking for a broken credential, not something to "make resilient". See
  `docs/SPAPI_AUTH_ISOLATION.md` before touching it.
- **Marketplace list is not centralised.** `US`/`UK`/`DE`/… appear in defaults, docs, senders and
  deploy files. Adding one (`SG`, most recently) touches all of them.

---

## 8. Committing

History style: imperative subject line, sentence case; a body explaining *why* and the constraint
that drove the choice, followed by bullet points for the concrete changes and the docs/tests
touched. Look at `git log -3` before writing one.

```
Stop writing the legacy per-market missing-ASIN indices
<why this is safe / what replaces it>
- save_missing_asins() writes amz_products_missing only ...
- docs/TECHNICAL.md: single index in the index tables
- tests/tasks/test_missing_asins_write.py covers the id shape
```

Before committing: `git status`, review the full diff, run the green test subset, and confirm no
secrets or machine-specific absolute paths were added.
