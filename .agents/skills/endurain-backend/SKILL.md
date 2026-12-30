---
name: endurain-backend
description: Endurain backend conventions (FastAPI, SQLAlchemy 2, module structure). Use when adding, moving, refactoring or reviewing code in backend/app or backend/tests.
---

# Endurain backend

The module guide `docs/developer-guide/module-structure.md` is authoritative.
For identity use `docs/developer-guide/auth-boundary.md`.
Where this skill and a guide disagree, the guide wins.

## Core rules (always apply)

What peers may import, the layering, and who owns the transaction are stated once, in the guide
(Visibility, Layering inside a module, Transaction ownership). They are not copied here, so they
cannot drift. What an agent most often gets wrong:

- A file's name is its role; a misnamed file silently escapes the rules, so name it for what it does.
- `__init__.py` is a docstring and nothing else; never register contributors, subscribers or providers as an import side effect.
- If a rule blocks you, add the operation to the owner's `integration_service`; do not widen an allowlist.
- Resolve providers (`get_active_platform()`) only at entry points; below that, take the provider as an argument.
- Never import `jasil.backends` or `jasil._core`; request identity comes from `modules.auth.dependencies`, while behavior crosses auth package boundaries through the owning child's `integration_service.py`.
- A security-relevant write stages a `jasil.audit` row in the transaction that commits it, and a refusal uses `record_detached`; `docs/developer-guide/audit-trail.md` says what to audit and how. A new write route goes into `_AUDITED_WRITES` or `_UNAUDITED_WRITES` in `tests/architecture/test_audit_trail.py`, or that test fails.
- A route follows `docs/developer-guide/http-api.md`; `tests/architecture/test_api_contract.py` fails a new violation, and its registers only shrink, so never add an entry to make it pass.
- A feature that serves, sends, stores or imports a user's data follows the account limits in `docs/developer-guide/account-limits.md`; decide which before writing code, and test both sides of the limit. A new route goes into `_LIMITED_ROUTES` or `_OPEN_ROUTES` in `tests/architecture/test_account_limits.py`, or that test fails.
- A new editable resource follows `docs/developer-guide/optimistic-concurrency.md` ("Adding a versioned resource"); `TestVersionedAndOwnedRoutes` fails a `PUT`/`PATCH` without `IfMatch`.
- Never block a request or hold a database session across a provider or network call; hand the work to a job or `core.local_pool` and answer 202.
- KISS, YAGNI, DRY: search the module and `core` for an existing helper first; add no parameter, wrapper, base class or `integration_service` operation without a current caller; extract on the second repetition.
- Comments and docstrings say what the code does now and why; history goes in the commit message.

## Read on demand

| When you are | Read |
| --- | --- |
| Creating a module, deciding where code goes, wiring contributors | `references/modules.md` |
| Storage, events, subscribers, durable jobs, reconciliation nets, scheduled work | `references/platform-jasil.md` |
| Writing models, schemas, endpoints, docstrings, logging | `references/code-standards.md` |
| Raising errors, endpoints, pagination, rate limits, API changes | `references/errors-and-api.md` |
| Adding or changing a provider integration (link, sync, ranges, rate limits) | `docs/developer-guide/activity-ingestion.md` (Adding a provider) |
| Handling uploads, access control, secrets, outbound requests | `references/security.md` |
| Serving, exporting, syncing, storing or importing activity or health data; adding an account limit | `docs/developer-guide/account-limits.md` |
| Adding a read that serves values or events by day | `docs/developer-guide/calendar.md` |
| Writing or fixing tests | `references/testing.md` |
| Reviewing code for horizontal scaling (replicas, shared state, durable work) | `references/scaling-review.md` |
| Adding, changing or reviewing a route (data exposure, auth flows, uploads, async, client docs) | `references/api-review.md` |

## Before finishing a structural change

```bash
cd backend
PYTHONPATH=app uv run lint-imports
uv run pytest tests/architecture -q
uv run ruff format --check . && uv run ruff check .
```

CI runs the whole suite with the branch coverage gate set by `fail_under` in `backend/pyproject.toml` (`uv run hatch run test`); run that before a PR.
CI also gates on `uv run mypy` and `uv run ty check`: both must report no issues, without `# type: ignore` or casts.

## Repo hygiene

- Do only what was asked: no extra docs, summaries or READMEs.
- Prefer existing patterns and utilities over new files; keep it simple, build only what is needed now, do not repeat existing code.
- Do not touch Dockerfiles, CI, ports, env vars or framework versions unless asked.
- Local notes go in `devdocs/`, helper scripts in `devscripts/` (gitignored).
- Never run `git commit` unless asked; use the `conventional-commits` skill for messages.
