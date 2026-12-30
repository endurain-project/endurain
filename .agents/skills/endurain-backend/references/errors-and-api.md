# Errors and API conventions

## Raising errors

- Application layers (`service`, `crud`, pipeline, parsers) raise `core.exceptions.DomainError` subclasses, never `fastapi.HTTPException`.
- The app registers one handler that renders every error as an RFC 9457 problem document, so the durable-job worker and unit tests need no FastAPI.
- Pass a caller-safe message or nothing; the subclass supplies a default.
- Never put SQL, paths or stack detail in `detail` (it is returned verbatim); log diagnostics with `exc_info`.

| Exception | Status | Use when |
| --- | --- | --- |
| `NotFoundError` | 404 | Missing, or not visible to the caller and the code cannot tell which (prefer 404 over 403 to avoid confirming existence) |
| `AccessConcealedError` | 404 | The code *knows* it is refusing the caller and answers like a missing resource (invalid capability token, a follower network the caller may not view). Same response as `NotFoundError`; log a WARNING in the same function |
| `PermissionDeniedError` | 403 | Authenticated but not allowed |
| `InvalidInputError` | 400 | Well-formed but semantically unusable |
| `ConflictError` | 409 | Conflicts with current state (duplicates, races) |
| `PreconditionFailedError` | 412 | `If-Match` precondition failed |
| `UnsupportedFormatError` | 406 | Do not use for an upload: an unsupported file is `UnsupportedMediaTypeError` (415); the existing uses are being replaced |
| `UnsupportedMediaTypeError` | 415 | File media type not accepted |
| `PayloadTooLargeError` | 413 | Payload exceeds the accepted size (upload caps) |
| `ServiceUnavailableError` | 503 | A capability the request depends on is not configured or not reachable |
| `UpstreamError` | 502 | An external system the server called (mail relay, provider) failed |
| `ProcessingError` | 500 | Internal failure the caller cannot fix |

- New kind: subclass `DomainError` with `status_code`, `code`, `title`, `default_detail`.
- `code` becomes the response `type` URN (`urn:endurain:error:<code>`); clients match on it, so a released `code` never changes.
- Modules raise domain exceptions from services and persistence; the application exception handler renders them as problem documents.
- Persistence modules may not import `fastapi` (enforced by `TestLayerRules.test_persistence_raises_domain_errors_not_http_ones`).

## Problem document shape

- Members: `type` (URN), `title`, `status`, `detail`, `instance` (request path), `request_id`.
- `request_id` is the `X-Request-ID` the logging middleware assigned, so a user can quote it and you find the log line.
- The OpenAPI schema is patched so generated clients see the problem schema, not FastAPI's `HTTPValidationError`.
- The frontend reads it through `HttpError` (`status`, `type`, `detail`, `requestId`).

## Endpoints

- URLs, methods, status codes, headers, request and response bodies follow `docs/developer-guide/http-api.md`, which wins on conflict; `tests/architecture/test_api_contract.py` enforces the checkable rules.
- `response_model` on every JSON route (bytes routes declare `responses=` with the media type).
- Routers validate and delegate; domain rules live in `service`.
- Authorization through `dependencies=[Security(auth_dependencies.check_scopes, scopes=[...])]` on the route decorator; the caller's id through `auth_dependencies.CurrentUserId`.
- Path ids use the shared aliases (`core_dependencies.PositiveId` for an integer id, `core_dependencies.UuidId` for a UUID id, `auth_dependencies.AuthSessionId` and the module's own in its `dependencies.py`), never a local `Annotated[..., Path()]`.
- Blob routes addressed by a signed capability token answer 404, not 403, for a bad token, and log a WARNING.

## Versioned writes and long work

- A client-editable resource has a `version`; reads set `ETag` with `core_etag.set_etag(response, version)`, `PUT`/`PATCH` take `IfMatch`, and a stale tag is 412 (missing header 428). `IfMatch` refuses `*`: only in-process callers pass `if_match="*"`. Creates, deletes and actions are not versioned.
- Slow work starts with `POST` and answers 202 with a status the client polls (headers in the guide).
- An action is `POST /{id}/<verb>` (`TestRouteConventions.test_an_action_is_a_post`).
- Link, sync and unlink routes of a provider mirror each other (`POST /link`, `DELETE /link`, status via a polled route); a new provider copies Garmin and Strava rather than inventing names.
  The pools, the claim-start-release step, the queue-a-sync step, the run-and-record state machine, the ranged pass (`ranged_pass`), the redispatch of deferred syncs (`redispatch_deferred`), the give-up rule (`MAX_DEFERRALS_WITHOUT_PROGRESS`, `deferrals_exhausted`), the pass budget (`pass_deadline`) and the durable job with its dead-letter hook live in `core/sync_runner.py`; a provider passes in what its work is and keeps only what differs.
  The range walk lives in `core/sync_range.py` (`WindowLimit`, `walk_days`, `walk_instants`) and the token-refresh claim in `core/refresh_claim.py` (an owner token, released with `delete_if_equals`).
  The full checklist for a new provider is `docs/developer-guide/activity-ingestion.md` (Adding a provider).
- A provider rate-limit response is raised as `TooManyRequestsError(retry_at=...)`; ingestion defers the job until then.

## Pagination

- Offset lists return `core.pagination.Page[T]`, built with `Page.build(items, total, page, num_records)`; `next` is derived server-side.
- A list route declares its window as `page: core_pagination.ListPage` (`ChildPage` for a child collection).
- Defaults: 25 per page, maximum 200; child collections default to the maximum.
- `total` carries the same filters and access scoping as `items`.
- Lists that grow at the head (feeds) use `CursorPage` keyset pagination, not offset, so concurrent inserts cannot duplicate or skip rows.
- Batch sizes for maintenance and external I/O have their own constants (500 and 200); do not reuse the page size.

## Rate limiting

- Decorate with `@core_rate_limit.limiter.limit(<tier>)` and take `request: Request` as the first parameter.
- Tiers: `DEFAULT` 120/min, `WRITE` 30/min, `SENSITIVE` 10/min (auth, secrets), `UPLOAD` 20/min, `PROVIDER_SYNC` 6/min, `EXPENSIVE_READ` 30/min (summaries, streams, dashboards, goal progress), `PUBLIC_READ` 120/min (cheap unauthenticated reads, keyed by IP), `EXPENSIVE_PUBLIC_READ` 30/min (unauthenticated streams).
- Reads take the global default (`DEFAULT`, applied by the middleware); every write, upload or provider sync names its own tier, which `TestRouteConventions` enforces.
- Pick the tier by what the endpoint costs or exposes; an authenticated write of caller-supplied bytes is `UPLOAD`.
- Counters live in the shared state backend, so they hold across workers.

## After changing the API

- Regenerate the frontend client: `npm run gen:api` (see the `endurain-frontend` skill).
- Update `docs/integrate/**`, the contract client authors build against, in the same change; `docs/reference/**` is generated from docstrings.
- Treat a changed response shape or error `code` as a breaking change in the commit (`!`).
