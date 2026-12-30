# Endurain

Self-hosted fitness tracking application.
Backend: Python 3.15, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL, and the `jasil` platform package.
Frontend: Vue 3, TypeScript, Vite, Tailwind CSS v4, shadcn-vue, TanStack Query, Pinia.
Deployment: Docker multi-stage image (amd64, arm64).

## Where the detail lives

| Working on | Read |
| --- | --- |
| Backend code or tests | `.agents/skills/endurain-backend/SKILL.md` |
| Frontend code or tests | `.agents/skills/endurain-frontend/SKILL.md` |
| Fixing a bug, failing test or CI failure | `.agents/skills/debugging/SKILL.md` |
| Commit messages and PRs | `.agents/skills/conventional-commits/SKILL.md` |
| Writing or editing a skill | `.agents/skills/skill-authoring/SKILL.md` |
| Module rules and file roles | `docs/developer-guide/module-structure.md` |
| Identity and auth boundary | `docs/developer-guide/auth-boundary.md` |
| Events, subscribers and reconciliation nets | `docs/developer-guide/events-and-subscribers.md` |
| HTTP API shape (URLs, status codes, headers, bodies, client docs) | `docs/developer-guide/http-api.md` |
| Versioned writes (`ETag`, `If-Match`) | `docs/developer-guide/optimistic-concurrency.md` |
| Audit trail (what to record and how) | `docs/developer-guide/audit-trail.md` |
| Account limits (what a feature must follow, adding a limit) | `docs/developer-guide/account-limits.md` |
| Calendar (what a feature adds to it, adding a day metric) | `docs/developer-guide/calendar.md` |
| Activity ingestion pipeline | `docs/developer-guide/activity-ingestion.md` |
| Health data ingestion, adding a health provider | `docs/developer-guide/health-ingestion.md` |
| Adding or changing a provider integration | `docs/developer-guide/activity-ingestion.md` (Adding a provider) |
| Visual design | `docs/developer-guide/brand-and-ux-guidelines.md` |
| Scaling, jobs, storage settings | `docs/getting-started/scaling-and-background-jobs.md` |

Skills are plain Markdown; read the relevant `SKILL.md` and the reference files it points to when your tool does not load skills itself.

## Layout

```text
backend/        FastAPI app (app/), tests (tests/), pyproject.toml, .importlinter
frontend/       Vue app (src/), package.json
docs/           Documentation site (mkdocs)
docker/         Dockerfile and start.sh
.agents/skills/ Agent skills (symlinked into .claude/skills)
```

## Commands

Backend (from `backend/`, Python 3.15, `uv`):

```bash
uv sync
PYTHONPATH=app uv run lint-imports
uv run pytest tests/<area> -q -n auto   # always parallel: the suite is ~17k tests, a serial full pass takes ~1h
uv run hatch run test --no-cov          # whole suite, parallel; drop --no-cov for the coverage gate CI runs
uv run ruff format --check . && uv run ruff check .
uv run mypy && uv run ty check
```

Frontend (from `frontend/`, Node 26):

```bash
npm install
npm run dev
npm run check        # type-check + lint + format + tests (CI gate)
npm run gen:api      # after backend API changes
```

## Rules for every change

- Do only what was asked; no extra docs, summaries, READMEs or "helpful" files.
- Prefer existing patterns, utilities and files over new ones.
- KISS: pick the simplest design that solves the underlying problem; no indirection, abstraction layer or option without a current need. Simple means few moving parts, not a small diff or a patch over the symptom.
- YAGNI: build only what the task needs now; no speculative parameters, flags, hooks, config or extension points. What you do build must be complete and proper, not a stub or shortcut.
- DRY: reuse an existing helper, schema, composable or primitive before writing another; extract shared code at the second repetition, and only when the copies change for the same reason.
- Do not change Dockerfiles, CI workflows, port numbers, environment variables or framework versions unless asked.
- Never run `git commit` (or any commit-creating command) unless the user explicitly asks; staging for inspection is fine.
- Commit messages and PR titles follow Conventional Commits (enforced in CI); see the `conventional-commits` skill.
- Local-only notes go in `devdocs/`, helper scripts in `devscripts/` (both gitignored).
- All `UploadFile` handling goes through `backend/app/core/file_uploads.py`; never build filesystem paths from user filenames.
- No hardcoded secrets; read configuration from environment variables.
- Ask for clarification when scope is unclear instead of assuming extra deliverables.
- A change touching more than one module or both stacks starts with a short task list in chat for approval; keep plans in chat or `devdocs/`, never in tracked files.
- Bug fixes and new behavior start with a failing test.
- An API change is done only when `npm run gen:api` was run and `npm run check` passes, so both stacks agree.
- Done means the checks that apply to what changed ran and their output was read; say which ran and which did not (stack checks do not apply to docs, `AGENTS.md` or skill-only changes).
- Before reporting a larger change done, compare the diff to the request and remove anything not asked for.

## Fixing problems

- Fix the root cause, not the symptom. Before changing code, state the cause you found and the evidence for it.
- Do not add workarounds: no special-case branches, swallowed exceptions, retries or sleeps to hide a failure, `type: ignore` / `# noqa`, test skips or loosened assertions, or defensive checks that mask bad state upstream.
- If the proper fix is larger than the request (touches other modules, changes a boundary, needs a refactor), stop and ask before editing. Present the options:
  1. Proper fix: what it changes and why it is the right one.
  2. Minimal fix: what it leaves broken or the debt it creates.

  Recommend one. Never apply the minimal option without the user's choice.
- If unsure whether a fix is a workaround, treat it as one and ask.

## Building features

- Build the feature the way the architecture intends: correct module, layering and boundaries per the developer guide, even when a shortcut would be quicker.
- Do not take shortcuts: no placeholder or stubbed logic, hardcoded values, TODOs standing in for required behavior, copy-pasted code instead of reuse, logic in the wrong layer, or skipped tests, validation, error handling, migrations, i18n or generated API types.
- Before writing code, state the approach and the files it touches. If more than one reasonable design exists, or the proper design is larger than the request implies, stop and ask. Present the options:
  1. Proper design: what it involves and why it fits the architecture.
  2. Simpler design: what it cuts or defers, and the debt it creates.

  Recommend one. Never apply the simpler option without the user's choice.
- State with the approach which account limits the feature follows, or that none apply (`docs/developer-guide/account-limits.md`, "Which limit a new feature follows").
  If none fits or it is unclear, ask; never add a limit on your own.
- State with the approach what the feature adds to the calendar, or that it adds nothing (`docs/developer-guide/calendar.md`, "What a new feature decides").
- Scope still applies: complete means done properly, not bigger. Do not add features, options or files that were not requested.

## Backend invariants

- Module boundaries, layering, transactions and identity follow `docs/developer-guide/module-structure.md` and `docs/developer-guide/auth-boundary.md`; they are not restated here.
- `crud` raises `core.exceptions`, not `HTTPException`; `service` owns transactions and publishes events.
- Storage, events, jobs and geocoding come from `jasil` ports; resolve a provider at the entry point and pass it down.
- Comments state what the code does now, not what it used to do.
- Enforced by `backend/.importlinter` and `backend/tests/architecture/`.
- A client-editable resource is versioned: reads carry an `ETag`, `PUT`/`PATCH` require `If-Match` (`core_dependencies.IfMatch`), a stale write is 412, and an HTTP route never accepts `*` (`docs/developer-guide/optimistic-concurrency.md`).
- Nothing blocks an API request: provider calls, large uploads, exports and bulk deletes run as a job or bounded pool and answer 202, and no database session stays open across a network call.
- A data migration longer than seconds is a background `migrations.walk.Walk` with the API open; it closes the API (`migrations/upgrade_service.py` `WALKS_CLOSING_THE_API`) only when its half-done state would mislead a user (`docs/developer-guide/module-structure.md#data-migrations`).
- A route that names another user (`{user_id}`) requires an admin scope or checks ownership against `CurrentUserId`; `users:read` and `account` belong to every user.
- State shared across requests or replicas (rate limits, OAuth state, tickets, claims) goes through the platform `StateProvider`, never a module-level dict, lock or cache; review against `.agents/skills/endurain-backend/references/scaling-review.md`.
- A security-relevant change or refusal (auth, credentials, admin actions, integrations, data leaving or entering, who can see data) writes an audit row as `docs/developer-guide/audit-trail.md` says; `details` never hold a value or a secret.
- An account limit is read through `users_integration.get_account_limits` or the helpers built on it, never from the columns.
  It applies to what is served, stored or imported, never to what is calculated, and an account without a limit sees no change (`docs/developer-guide/account-limits.md`).
- A provider rate-limit response becomes `TooManyRequestsError` with `retry_at`, so ingestion defers the work instead of burning retries.
  A provider declares a `WindowLimit` per data kind and never writes its own range chunking, deferral redispatch, give-up rule or token-refresh claim.
  Those live in `core.sync_range` (`walk_days`, `walk_instants`), `core.sync_runner` (`ranged_pass`, `redispatch_deferred`, `deferrals_exhausted`) and `core.refresh_claim`.
- A route follows `docs/developer-guide/http-api.md`; `backend/tests/architecture/test_api_contract.py` enforces it, and its registers of existing violations only shrink.
- A request schema never accepts a field the server owns: `id`, `user_id`, `version`, `created_at`, `updated_at`, `source` or a provider id.
- An API change updates `docs/integrate/` in the same change; a privacy or security default stated in `docs/features/` is pinned by a test.
- Python 3.15 syntax, 120-character lines, Google-style PEP 257 docstrings (`Args`, `Returns`, `Raises` where applicable; ruff `D` enforces them). An endpoint docstring is the public API description and has no sections.

## Frontend invariants

- Code lives in `src/features/<feature>/`; server state through TanStack Query, client state in Pinia, HTTP through `src/services/http.ts`.
- Types come from the generated API client (`src/types/api.generated.ts`, never hand-edited).
- Semantic Tailwind tokens and shadcn-vue primitives; no hardcoded hex values; every string through vue-i18n.
- Never use `v-html` on user data.
- Data an account limit leaves out is shown with `LockedPlaceholder`, a chart's `locked` option or a message; never blur or hide real values.
- A write to a versioned resource sends the `ETag` it read as `If-Match` (`src/services/ifMatch.ts`), never `*`; handle 412 by refetching.
