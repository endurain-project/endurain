# Errors, concurrency and rate limits

Behaviour that applies to every endpoint of the API.

## Error responses

Every error the API returns is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem document with the media type `application/problem+json`. This holds whatever raised the error: a domain error, a request validation failure, an authentication failure or a rate-limit rejection. A client needs only one error path.

```json
{
  "type": "urn:endurain:error:not-found",
  "title": "Not Found",
  "status": 404,
  "detail": "Activity not found",
  "instance": "/api/v1/activities/7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "request_id": "5f0d3c1e8b7a4c9d"
}
```

| Member | Meaning |
| ------ | ------- |
| `type` | Stable URN for the kind of error. **Branch on this.** It is not a URL. A `type` keeps its URN and its meaning between releases, and a later release may give a case its own more specific `type` with the same status; see [Compatibility between releases](compatibility.md#refusals). `about:blank` means the status code says everything. |
| `title` | Short summary of the kind. The same for every occurrence of a `type`. |
| `status` | The HTTP status code, repeated in the body. |
| `detail` | Explanation of this occurrence. Safe to show to a user and never contains internal diagnostics. |
| `instance` | The request path. |
| `request_id` | The `X-Request-ID` of the request. Quote it in a bug report or to your server operator, who can find the exact log line with it. |
| `missing_scopes` | The scopes the credential lacks. Present only for a `403` caused by a missing scope. |
| `errors` | Field-level problems. Present only for a validation failure (`422`). |

Clients that only read `detail` keep working. Some errors carry extra members, such as `code` for a machine-readable subtype. A `409` with `urn:endurain:error:same-effort-exists` carries `activity_id`, the activity of yours that already records the effort. A `400` from [`POST /health/import`](health-and-streams.md#importing-a-batch) carries `record`, the `kind` and `date` of the record that refused the batch.

A `403` for a missing scope also sends `WWW-Authenticate: Bearer error="insufficient_scope", scope="a b"`, with the scopes the route requires separated by spaces ([RFC 6750](https://datatracker.ietf.org/doc/html/rfc6750#section-3.1)). An unknown path under `/api/v1` is `404` for every method; a known path with a method it does not offer is `405` with `Allow`. Every `GET` route also answers `HEAD` with the same headers and no body. `OPTIONS` is answered for CORS preflight only.

### Error types

<!-- generated:error-types -->

A request validation failure is `422` with `urn:endurain:error:validation-failed` and an `errors` list. An id that is not a UUID, in a path, query or body, is such a failure, so a malformed session, API key, device or other id is `422`, and only an unknown well-formed id is `404`. So is text the server cannot store: a NUL character in the path, the query string, a form field or a JSON string, and a lone surrogate (`\ud800` to `\udfff` not part of a pair, escaped or in the raw bytes) in a JSON string or object key; the entry in `errors` has the type `nul_character` or `surrogate_character`. Every `429` is `urn:endurain:error:too-many-requests`, whatever limit was reached; its `scope` member says which (see [Rate limits](#rate-limits)). A sensitive request from an account without a local password that carries no `idp_reauth` is `401` with `urn:endurain:error:idp-reauth-required` and a `WWW-Authenticate: Bearer error="insufficient_user_authentication", max_age="60"` header. A missing, expired or malformed access token, or one whose session has ended or whose user was deleted or deactivated, is `401` with `urn:endurain:error:invalid-token` on a resource route: refresh the tokens once and send the request again. Every refusal of `/auth/refresh`, and a dead pending sign-in at `/auth/mfa/verify` or `/auth/password-change`, is `401` with `urn:endurain:error:session-ended` and `WWW-Authenticate: Session`: the sign-in is over, so clear the local session and sign in again. A failed password sign-in is a plain `401` with `WWW-Authenticate: Session`. Any other `401` is final, so do not refresh or retry it. A [step-up](account-security.md#step-up-refusal) whose password, MFA code or ticket does not verify is `403` with `urn:endurain:error:step-up-failed`, one answer for every failure. A password the [password rules](../features/accounts-and-sign-in.md#password-rules) refuse is `422` with `urn:endurain:error:password-too-short`, `password-too-common`, `password-breached` (found in a known data breach; only while the administrator turned the [breach check](../features/server-settings.md#password-policy) on), `password-matches-account` (the password equals, ignoring case, the username, the email, the email's local part or "endurain"), `password-blank` (only whitespace) or `password-unchanged` (the new password is the current one; password change and reset only), on every endpoint that sets a password. A Strava link whose granted scopes lack one the link needs (`read`, `profile:read_all`, `activity:read_all`) is `400` with `urn:endurain:error:provider-scope-insufficient`; send the `scope` Strava returned on the callback with `POST /strava/link`. An administrator's identity provider save refused because another provider already uses the issuer is `409` with `urn:endurain:error:issuer-in-use`, and one that changes the slug, client id, provider type, issuer or an endpoint of a provider with linked users is `409` with `urn:endurain:error:identity-provider-locked`, whose `detail` names the changed fields. A `PATCH /gears/{gear_id}` that changes `gear_type` while the gear has components the new type does not allow is `409` with `urn:endurain:error:components-outside-gear-type`; remove those components first. One that changes `gear_type` while an activity or default gear assignment holding the gear does not take the new type, or already holds another gear of that type, is `409` with `urn:endurain:error:gear-type-in-use`; remove the gear from them first. Creating an API key while the account already holds the [maximum number of active keys](api-keys.md#managing-api-keys) is `409` with `urn:endurain:error:api-key-limit`. An administrator's `PATCH /users/{user_id}` that sets `active` to `true` on a user awaiting approval is `409` with `urn:endurain:error:approval-pending`; approve the user with `POST /users/{user_id}/approve`. Unlinking the identity provider that is the account's only way to sign in (no local password the account may sign in with, and no link to another enabled provider), through `POST /profile/identity-providers/{idp_id}/unlink` or the administrator's `POST /users/{user_id}/identity-providers/{idp_id}/unlink`, is `409` with `urn:endurain:error:last-sign-in-method`: set a password or link another provider first. An authenticated request from an account the [server requires to have MFA](account-security.md#required-mfa) that has not set it up is `403` with `urn:endurain:error:mfa-enrolment-required`, whatever the credential (an access token or an API key). Send the user to set MFA up, or sign them out, and send the request again once they have. Confirming a pending self sign-up with `POST /public/sign-up/confirm` while the server has email verification turned off is `403` with `urn:endurain:error:email-verification-disabled`; retrying does not help; an administrator's invitation link is confirmed whatever that setting is. A bulk import or a profile import from an account an administrator does not let [import in bulk](api-reference.md#account-limits) is `403` with `urn:endurain:error:bulk-import-not-allowed`; retrying does not help. A photo upload from an account whose activity media has reached its [quota](api-reference.md#account-limits) is `409` with `urn:endurain:error:quota-exceeded`; delete media first. A download of an activity older than the days its account sees in [detail](api-reference.md#account-limits) is `403` with `urn:endurain:error:activity-detail-locked`; the activity itself is still served. An error raised without a specific type uses a slug of the HTTP status phrase. The user search (`GET /users?username_contains=`) is stricter than other lists: a `username_contains` term needs at least 3 characters (an exact `username` has no minimum), and `num_records` defaults to and may not exceed the server's page size (`num_records_per_page`, at most 100), so a shorter term or a larger page is `422`. A token without `users:read-all` must send `username` or `username_contains`; a list with neither is `422`. A `503` with `urn:endurain:error:service-unavailable` means the server cannot reach something the request needs right now, such as its database, its file storage or its shared state; when trying again can succeed it carries `Retry-After`. A write may still have been stored if the connection was lost while it was being saved, so repeat a create with the same [`Idempotency-Key`](#repeating-a-create-with-idempotency-key) and an edit with the `If-Match` you sent. A `503` with `urn:endurain:error:upgrade-in-progress` means the server is [upgrading its stored data](#upgrade-in-progress).

### A missing parent on a list

A resource that does not exist and one you may not see look the same, so an id cannot be probed. What you see depends on the route:

- **The parent itself is `404`:** `GET /activities/{activity_id}`, `GET /gears/{gear_id}`, and the activity's streams `GET /activities/{activity_id}/streams`, one object and not a list.
- **The collections of an activity are `404` too** when the activity does not exist or is not visible to you: its `climbs`, `laps`, `lengths`, `legs`, `sets` and `workout-steps`, and the public routes `GET /public/activities/{activity_id}/climbs`, `/laps`, `/lengths`, `/legs`, `/sets` and `/workout-steps`. An activity that exists and hides a collection (`hide_laps`, `hide_workout_sets_steps`) answers an empty page, and so does one that has none. An activity whose detail is [locked](api-reference.md#account-limits) answers an empty page with `detail_locked` `true`.
- **The other lists under a parent are an empty page, not `404`,** when the parent is missing or not visible to you: an activity's `media` and a gear's `components` (`GET /gears/{gear_id}/components`) answer `200` with `items` empty and `total` `0`, and an activity's `likes` and `comments` (`GET /activities/{activity_id}/likes` and `/comments`), whose pages carry a cursor and no `total`, answer `200` with `items` empty and `next_cursor` `null`; so do the likes and comments of a leg of a multisport activity. An empty page therefore means "none", "does not exist" or "not yours".
- **Another user's lists are `404`** when that user does not exist, is inactive or awaits approval: `GET /users/{user_id}/activities` and `GET /users/{user_id}/activities/stats`.

Read the parent first when you need to tell the cases apart.

### Upgrade in progress

After a release that changes stored data starts for the first time, the server upgrades that data in the background, and until it is done every route but `GET /about`, `GET /health`, `GET /health/live`, `GET /health/ready`, `GET /public/client-config` and `GET /public/upgrade` answers `503` with `urn:endurain:error:upgrade-in-progress` and `Retry-After`. Nothing is read or stored, so send the request again later; `GET /public/upgrade` answers `{"in_progress", "step", "remaining"}` while you wait, and `in_progress` turns `false` once the rest of the API answers again. An upgrade that recomputes every stored activity can take from seconds to hours depending on how many activities the server holds.

### Authentication errors

Authentication and authorization failures use the same shape. Typical causes:

| Status | Common causes |
| ------ | ------------- |
| `400` | A request the server refuses (missing or malformed fields are `422`), a malformed `Idempotency-Key` (`urn:endurain:error:idempotency-key-invalid`), a wrong MFA or backup code (problem type `urn:endurain:error:invalid-mfa-code`, on a live sign-in challenge and `POST /profile/mfa/enable`) |
| `401` | Invalid credentials (a password sign-in also answers this when a security change on the account such as a password reset commits while its password is being checked), an unknown, expired, used or mismatched sign-in challenge, or one started before a security change on the account such as a password, MFA or email change or a sign-out everywhere (an `mfa_challenge` also ends after 3 wrong codes, is accepted only from the client network and client type of the step that answered it, and ends when the SSO session it finishes expired or was used; a `password_change_challenge` is accepted only for its client type), expired or invalid token |
| `403` | Insufficient permissions, missing required scope, a [health import](health-and-streams.md#importing-a-batch) from Endurain's web app or from a session that names no app (`urn:endurain:error:app-identity-required`), a web request to `/auth/refresh` or `/auth/logout` from an origin the server does not allow |
| `404` | Unknown session ID, user not found |
| `409` | A conflict with the current state: an MFA operation that does not fit the account's MFA state (already enabled, not enabled, no setup in progress), a user approval while the user's email is not verified, a username already taken, an activity upload while the user already has 10 uploads open, a manual activity that overlaps one you already have (`urn:endurain:error:same-effort-exists`, with the existing activity's id in `activity_id`), an edit of the distance, start, duration, elevation or calories of an activity a recording measured (`urn:endurain:error:measured-by-recording`), a health record that needs a 41st app or API key [data source](health-and-streams.md#data-sources) (`urn:endurain:error:health-data-source-limit`), a create whose `Idempotency-Key` belongs to a request that is still running (`urn:endurain:error:idempotency-key-in-flight`, with `Retry-After`) |
| `429` | Too many login or OAuth attempts, or too many failed [step-ups](account-security.md#step-up-lockout-policy): per session (the 15th failure also ends the session) and across the account (100 failures lock step-up for 30 days) |

The `/auth/login` form takes a `username` (not an email address) and a `password` of at most 256 characters each; a longer one, like a NUL character, is `422` (`urn:endurain:error:validation-failed`). Every request that carries a password, new or current (including a step-up `current_password`), takes at most 256 characters.

## Concurrent edits with `ETag` and `If-Match`

Two clients that read the same record and then save it would silently overwrite each other: the second save wins and the first edit is gone, with no error. This happens in ordinary use, with the app open on a phone and a laptop. To prevent it, every record you can edit carries a **version**. You tell the API which version you read, and it refuses the edit if the record has moved on.

```mermaid
sequenceDiagram
    participant A as Client A
    participant API
    participant B as Client B
    A->>API: GET /gears/7c9e6679-7425-40de-944b-e07fc1f90ae7
    API-->>A: 200, version 3, ETag "3"
    B->>API: GET /gears/7c9e6679-7425-40de-944b-e07fc1f90ae7
    API-->>B: 200, version 3, ETag "3"
    A->>API: PATCH /gears/7c9e6679-7425-40de-944b-e07fc1f90ae7, If-Match "3"
    API-->>A: 200, ETag "4"
    B->>API: PATCH /gears/7c9e6679-7425-40de-944b-e07fc1f90ae7, If-Match "3"
    API-->>B: 412 precondition-failed
    B->>API: GET /gears/7c9e6679-7425-40de-944b-e07fc1f90ae7, then retry with If-Match "4"
```

### Where to read the version

- **The `version` field** of every record in a response, including each item of a list. It is an integer that goes up by one whenever the record changes.
- **The `ETag` header** of a response that returns a single record, of every write that returns the updated record, and of every `201` that creates a record. It is the same number in quotes, such as `"7"`.

Every record you can edit or delete by id can also be read by id (`GET /health/weight/{id}`, `GET /gear-components/{id}`, `GET /profile/goals/{id}`, `GET /identity-providers/{id}` and so on). A `201` that creates one of them also sends a `Location` header with the path of that read. After a `412`, read the record again to get its current `ETag`. The exceptions are items you only revoke or remove, such as API keys, sessions, follow requests and identity links.

Use whichever is convenient. They always agree.

### Sending it back

Add the header to the write:

```http
PATCH /api/v1/gears/7c9e6679-7425-40de-944b-e07fc1f90ae7
If-Match: "3"
```

`If-Match` is **required** on an edit of a versioned resource. The outcomes:

| Situation | Status | `type` |
| --------- | ------ | ------ |
| The header is missing | `428` | `urn:endurain:error:precondition-required` |
| The header names a version that is no longer current | `412` | `urn:endurain:error:precondition-failed` |
| The header is `*`, alone or in a list | `400` | `urn:endurain:error:invalid-input` |
| The header is not a list of quoted tags (`If-Match: 3`) | `400` | `urn:endurain:error:invalid-input` |
| The header names the current version | `200` or `204` | The edit applies and the version goes up. |

Send the `ETag` you read, never `*`. The wildcard would match any version and so defeat the check, so the API refuses it on every route. A client that wants to overwrite what is there must read the record first and send the `ETag` it got.

On a `412`, read the record again, apply your change on top of what is there now and retry with the new version. Do not retry the same request: it will fail the same way.

A list of tags is accepted (`If-Match: "3", "4"`). A weak tag (`W/"3"`) never matches, as the HTTP standard requires for `If-Match`. Send the `ETag` with its quotes: a tag is always quoted, so a quoted `"*"` is an ordinary tag that matches no version, not the wildcard.

### Which requests need it

| Resource | Requests |
| -------- | -------- |
| Activities | `PATCH /activities/{id}` and `DELETE /activities/{id}` (the bulk edit of `PATCH /activities` has no single record and does not need it) |
| Gears and gear components | `PATCH` and `DELETE /gears/{id}`, `PATCH` and `DELETE /gear-components/{id}` |
| Health records | `PATCH` and `DELETE /health/{weight,water,steps,sleep,poop,fasting}/{id}`, and `POST /health/fasting/{id}/complete`, which changes the session it ends |
| Health targets | `PATCH /health/targets` |
| Training load settings | `PUT /training/load/settings` |
| Your profile | `PATCH /profile`, using the profile's `ETag` or `version` |
| Your privacy settings | `PATCH /profile/privacy`, using the `ETag` of `GET /profile/privacy` (the privacy settings have their own version, also sent as `privacy_settings_version` by `GET /profile`) |
| Your default gear | `PATCH /profile/default-gear` |
| Your weekly streak settings | `PUT /profile/streak-settings` |
| Your goals | `PUT` and `DELETE /profile/goals/{id}` |
| Users (administrators) | `PATCH /users/{id}` and `POST /users/{id}/delete`, which answers `202` because the account is erased by a [background job](background-operations.md#delete-a-user-administrators) |
| Identity providers (administrators) | `PATCH /identity-providers/{idp_id}` and `POST /identity-providers/{idp_id}/delete` |
| Server and mail settings (administrators) | `PUT /server-settings`, `PUT /server-settings/email/settings` |

Creating and the action endpoints (approve a user, change a password, link an account) do not take `If-Match`, except the administrator's user and identity provider deletions above. Neither does deleting anything not listed above, such as an API key, a session, an activity photo or the login photo. Deleting your own account (`POST /profile/delete-account`) is confirmed with step-up instead; see [Background operations](background-operations.md#delete-your-account).

`PATCH /profile` and `PATCH /profile/privacy` answer `200` with the updated record and its new `ETag`, so the next edit needs no extra read.

!!! note
    A change made by the server itself also moves the version. For example, approving a user, a Garmin Connect sync that updates a day, or adding a water intake all change a record, so a form you opened before that gets a `412` on save. That is the intended behaviour: it tells you the record is not what you were looking at.

## Repeating a create with `Idempotency-Key`

Send an `Idempotency-Key` header with a create, and a repeat of the request after a lost answer returns the first answer instead of creating the record twice. A key used for another request is `422` with `urn:endurain:error:idempotency-key-reused`; a repeat while the first request runs is `409` with `urn:endurain:error:idempotency-key-in-flight` and `Retry-After`. The routes, the lifetimes and the limits are on [Idempotency keys](idempotency.md).

## Caching and correlation

- A JSON response that sets no `Cache-Control` of its own is `Cache-Control: private, no-cache`: a browser may keep it but must ask the server before it reuses it. A response that carries a token or a secret is `no-store`.
- The `ETag` of a record is its version, for `If-Match` on writes. It is not a cache validator: a `GET` answers `304` to `If-None-Match` only on the two public image routes, `GET /public/idp/{slug}/icon` and `GET /public/server-settings/login-photo` (see [Public endpoints](public-endpoints.md)); every other `GET` ignores it, because a response can carry data the version does not cover.
- Send `X-Request-ID` (letters, digits and hyphens, up to 64 characters) or a W3C `traceparent` header, and the server logs every line of the request under that id. Without `X-Request-ID` the trace id of a valid `traceparent` is the request id. The response repeats `X-Request-ID`, and `traceparent` and `tracestate` as sent. The server starts no spans of its own.

## Upload size limits

Every route that takes a file has its own limit on the request body: the largest file the route accepts plus 1 MiB for the multipart framing and form fields. The limit is published in the OpenAPI document as the `x-max-body-bytes` extension of the route's operation, so a client can read it instead of hard-coding a number. A body over the limit is refused with `413` and `urn:endurain:error:payload-too-large` before the route runs, whether the request declares a `Content-Length` or streams the body. A request to a route under `/auth/` or `/public/` (the login, token, password reset, sign-up and onboarding routes, which take only small JSON or form bodies) is limited to 64 KiB, whatever its content type. Every other request body is limited to 10 MiB. A reverse proxy in front of Endurain must allow at least the largest of these limits. The limit of each upload and the formats it accepts are listed in [Background operations](background-operations.md#upload-limits-and-formats).

## Rate limits

Limits are counted per caller. A request with a valid, unexpired access token is counted per user (the token's `sub`), so users behind the same network address do not share a bucket and a token refresh does not reset it. Any other request, including one with a refresh token, a malformed or expired token or an API key, is counted per client network, and an IPv6 address by its `/64` network, so a client cannot get a fresh bucket by changing address within its block. The limit of a route that does not take an access token, such as the sign-in, the password reset, the public share links and the signed file URLs, is always counted per client network, even when the request carries one.

<!-- generated:rate-limits -->

When you exceed a limit the API answers `429` with the problem type `urn:endurain:error:too-many-requests`, and sets these headers:

| Header | Meaning |
| ------ | ------- |
| `Retry-After` | Seconds until the window you are counted in ends. It counts down: a caller late in the window is told less than its length. |
| `X-RateLimit-Limit` | The limit you hit. |
| `X-RateLimit-Remaining` | Always `0` on a `429`. |

The problem document of every `429` carries a `scope` member that says what was exhausted:

| `scope` | What was exhausted |
| ------- | ------------------ |
| `requests` | The request rate limit of the caller or of the route, the limits above |
| `sign-in` | The account's lockout after failed password sign-ins |
| `mfa` | The account's lockout after failed MFA codes at sign-in |
| `step-up` | The session's or account's lockout after failed [step-ups](account-security.md#step-up-lockout-policy) |
| `provider` | A limit of Strava or Garmin Connect, relayed |
| `follow-request` | The cooldown after a user declined a follow request |

The set is open: treat a `scope` you do not know like any other `429` and wait for `Retry-After`; clients that only need to wait read `Retry-After` and ignore `scope`.

A lockout after failed sign-in, MFA or step-up attempts, also send `Retry-After` with the seconds until the lockout ends, and so does a `429` that relays a limit of Strava or Garmin Connect when the server knows when that limit ends. If a `429` carries no `Retry-After`, wait a minute before you try again. A `503` that asks you to try again later sends it too. Browsers can read `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `Content-Location`, `ETag` and `X-Request-ID` on cross-origin requests.

A route with a tier of its own also protects itself from floods the authentication layer refuses. Every response of such a route with status `401` or `403` counts against the default limit (120 per minute) of the same caller, in a budget kept for that route whatever its path parameters (so varying an id in the URL does not start a new budget), and apart from the route's own limit, so nothing is counted twice. Once that budget is spent, every further request from that caller to that route is answered `429`, a valid one included, with `Retry-After`, `X-RateLimit-Limit` and `X-RateLimit-Remaining` as above, until the window resets. A `401` or `403` that the route's own logic answers, such as a failed sign-in, counts the same way. Valid requests do not count against this budget, and the route's own limit is unchanged.

Each endpoint uses one tier, and an endpoint with no tier of its own uses the default. The rate limits listed per endpoint in the authentication pages are these tiers, and the full API documentation shows the rest. Polling a job with `GET /jobs/{job_id}` has its own, higher tier, so a client that polls every second or two stays within it. The files and pages of the web app are not rate limited, but a `GET` or `HEAD` of an unknown path under `/api/v1` or `/.well-known` counts against the default. Another method on an unknown path (`404`) or on a known path that does not offer it (`405`) is not counted.
