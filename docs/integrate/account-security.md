# Account security

## Step-up Authentication

Certain sensitive account operations require the user to re-prove possession of their credentials even when they already hold a valid access token. This is called **step-up verification**.

### Operations That Require Step-up

| Operation | Endpoint |
| --------- | -------- |
| Change own password | `POST /profile/password/change` |
| Change own email | `POST /profile/email/change` |
| Change own username | `POST /profile/username/change` |
| Enable MFA | `POST /profile/mfa/enable` (`409` when MFA is already enabled or no setup is in progress) |
| Disable MFA | `POST /profile/mfa/disable` (answers `204`; `409` when MFA is not enabled) |
| Regenerate MFA backup codes | `POST /profile/mfa/backup-codes` |
| Create API key | `POST /profile/api-keys` |
| Start IdP link | `POST /profile/identity-providers/{idp_id}/link` |
| Complete a native app's IdP link | `POST /profile/identity-providers/{idp_id}/link/complete` |
| Remove IdP link | `POST /profile/identity-providers/{idp_id}/unlink` |
| Delete own account | `POST /profile/delete-account` |
| Export own profile data | `POST /profile/export` |
| Forget own known device | `POST /profile/devices/{device_id}/delete` |
| Forget every known device but the current one | `POST /profile/devices/delete-others` |
| Forget every known device, the current one included | `POST /profile/devices/delete-all` |
| Set another user's password (administrators) | `POST /users/{user_id}/password/change` |
| Reset another user's MFA (administrators) | `POST /users/{user_id}/mfa/reset` |
| Require another user to change their password at the next sign-in (administrators) | `POST /users/{user_id}/password/require-change` |
| Change another user's email, access type, active flag, username or email-verified flag (administrators) | `PATCH /users/{user_id}`, in its `step_up` object |
| Delete another user's account (administrators) | `POST /users/{user_id}/delete` |
| Unlink another user's identity provider (administrators) | `POST /users/{user_id}/identity-providers/{idp_id}/unlink` |
| Create an administrator account (administrators) | `POST /users`, in its `step_up` object |
| Add or edit an identity provider (administrators) | `POST /identity-providers` and `PATCH /identity-providers/{idp_id}`, in their `step_up` object |
| Delete an identity provider (administrators) | `POST /identity-providers/{idp_id}/delete` |
| End another user's sessions (administrators) | `POST /users/{user_id}/sessions/{session_id}/revoke` and `POST /users/{user_id}/sessions/revoke` |
| Revoke another user's API keys (administrators) | `POST /users/{user_id}/api-keys/{api_key_id}/revoke` and `POST /users/{user_id}/api-keys/revoke` |
| Edit the mail server settings (administrators) | `PUT /server-settings/email/settings`, in its `step_up` object |
| Change a security-relevant server setting (administrators) | `PUT /server-settings`, in its `step_up` object |
| Clear the server log (administrators) | `POST /server-settings/logs/clear` |
| Delete another user's activity comment (administrators) | `POST /users/{user_id}/activity-comments/{comment_id}/delete` |
| Start a Strava link through your Strava application | `POST /strava/state`, in its `step_up` object |
| Link Garmin Connect | `POST /garmin/link` and `POST /garmin/link/api-key`, in their `step_up` object |
| Disconnect Strava | `POST /strava/unlink` |
| Disconnect Garmin Connect | `POST /garmin/unlink` |

The administrator operations verify the **administrator's own** credentials, never the target user's, so a stolen access token alone cannot set a password, hand over, lock out or delete an account, create an administrator, add, edit or delete an identity provider (a rogue provider can claim accounts, and deleting one can lock out the users who sign in through it), weaken the sign-up, sign-in or session settings, make public links reveal their owners, point the geocoding or tile requests at another server, have the original activity files, the files that failed in a bulk import or the audit trail deleted for good, or point outgoing mail at another server (which exposes every password-reset link). `PATCH /users/{user_id}` needs step-up only when the edit submits an email, an access type, an active flag, a username or an email-verified flag that differs from the stored one; a new username does not end the user's sessions but sends the user a security notice; it carries the fields in a `step_up` object next to the user fields, and an edit of anything else needs none. `POST /users` needs it only when `access_type` is `admin`; creating a regular user needs none. Send `step_up` on both whenever the change needs one: a request that needs it and omits it is verified as empty credentials, so for an administrator with a local password it counts as a failed step-up attempt (`403` and the [lockout](#step-up-lockout-policy) counter), and for one without a local password it is the `idp-reauth-required` challenge, which is not counted. `POST /identity-providers` and `PATCH /identity-providers/{idp_id}` always need a `step_up` object, which is required in their body and is never a provider field; `PATCH` keeps its `If-Match`. Both answer `409` with `urn:endurain:error:issuer-in-use` when the `issuer_url` is already used by another provider (a trailing slash is ignored; a null `issuer_url` never conflicts), and `PATCH` also answers `409` with `urn:endurain:error:identity-provider-locked` when it would change, set or clear the `slug`, `client_id`, `provider_type`, `issuer_url`, `authorization_endpoint`, `token_endpoint` or `userinfo_endpoint` of a provider that users are linked to (a field sent with its stored value, or a change of only the issuer's trailing slash, is allowed). `POST` requires `client_id` and `client_secret`. A slug already in use is a plain `409` with `urn:endurain:error:conflict`. `PATCH` is a partial update: every provider field is optional and an omitted field keeps its stored value, so `{"enabled": false, "step_up": {...}}` changes only `enabled`. Sending `null` for `name`, `slug`, `provider_type`, `enabled`, `scopes`, `client_id`, `client_secret` or one of the boolean options is a `422`, so an edit never clears a stored credential; `issuer_url`, the endpoints, `icon` and `user_mapping` are cleared with `null`. A rule that spans fields is checked on the stored provider with the changes applied, so a change to `oidc` with no stored `issuer_url`, or a change that removes `openid` from an `oidc` provider's `scopes`, is `400` `urn:endurain:error:invalid-input`; a `POST` body that breaks the same rule fails validation with `422`. `POST /identity-providers/{idp_id}/delete` takes the `{ "step_up": { ... } }` body and its `If-Match`, answers `204`, and answers `409` while users are linked to the provider. `PUT /server-settings/email/settings` always needs a `step_up` object too, required in its body and never a mail setting; it keeps its `If-Match`. `PUT /server-settings` always carries a `step_up` key, which is `null` when the save changes no security-relevant setting and is never a server setting. It is required when the save changes the stored value of any of `signup_enabled`, `signup_sso_enabled`, `signup_require_admin_approval`, `signup_require_email_verification`, `sso_enabled`, `sso_auto_redirect`, `local_login_enabled`, `password_length_regular_users`, `password_length_admin_users`, `password_breach_check_enabled`, `require_mfa`, `session_idle_timeout_enabled`, `session_idle_timeout_hours`, `session_absolute_timeout_hours`, `access_token_expire_minutes`, `refresh_token_expire_days`, `api_key_max_lifetime_days`, `public_shareable_links_user_info`, `geocoding_service`, `geocoding_host`, `geocoding_path`, `geocoding_use_https`, `geocoding_api_key_header`, `tileserver_url`, `activity_file_retention`, `activity_file_retention_days`, `audit_retention_days` and `audit_legal_hold`; a save that only re-sends those values unchanged, or changes any other setting, needs none. The admin read of the settings (`GET /server-settings` and the answer to the save) lists those settings in its read-only `step_up_fields` array, so a client does not keep its own copy; the field is never accepted in the request body. A save that needs it and sends `null` is verified as empty credentials, like the conditional operations above, and a step-up that does not verify saves nothing. The step-up is checked once `If-Match` holds, before the settings are validated or written. A save is refused with `422` when the idle timeout is enforced and `access_token_expire_minutes` is at or above the idle timeout in minutes, because the idle timeout counts from the last refresh. `POST /users/{user_id}/sessions/{session_id}/revoke` and `POST /users/{user_id}/sessions/revoke` (which keeps the optional `exclude_session_id` query parameter) take only the `{ "step_up": { ... } }` body and answer `204`. `POST /users/{user_id}/mfa/reset` and `POST /users/{user_id}/password/require-change` take the same `{ "step_up": { ... } }` body and answer `204`; both refuse the administrator's own account (`403`), end all of the user's sessions and notify the user. The MFA reset removes the user's MFA secret and backup codes and answers `409` when the user has no MFA. The password-change requirement keeps the user's current password and answers `409` when the user has no local password. An account created with a password, and an account whose password an administrator sets through `POST /users/{user_id}/password/change`, must choose a new password at its next password sign-in; an invited account chooses its own password from the link; see [Password change at sign-in](authentication.md#password-change-at-sign-in). A step-up that does not verify creates, changes or ends nothing. `POST /server-settings/logs/clear`, `POST /strava/unlink` and `POST /garmin/unlink` take the `{ "step_up": { ... } }` body, and `POST /strava/state` takes a `step_up` object next to `client_id` and `client_secret`; the first needs the `server-settings:logs-clear` scope and the others `account:integrations`. They need a signed-in session, so an API key is refused with `403`, and a step-up that does not verify clears, disconnects or issues nothing. `POST /strava/unlink` answers `202` with a `strava_unlink` job, `POST /strava/state` answers `201` with the state, and the others `204`. `POST /strava/state` stores nothing: the Strava application's id and secret are held with the state and stored only when `POST /strava/link` completes, together with the tokens issued through them, so a sign-in the user abandons, or one Strava refuses, leaves the account's link and application as they were. `POST /users/{user_id}/activity-comments/{comment_id}/delete` takes the `{ "step_up": { ... } }` body, needs the `activity-comments:write` scope and answers `204`. Approving a user needs no step-up; it answers `409` when sign-up requires email verification and the user's email is not verified.

Removing an identity provider link, yourself or as an administrator, also ends every session of that user that signed in through the provider, the caller's own session included when it did. A client holding such a session gets `401` on its next request and refreshes no further. The link responses carry no `idp_access_token_expires_at` or `idp_refresh_token_updated_at`: Endurain keeps provider tokens per session, not per link.

### Scopes

The routes of this page that change the account's credentials or close it need the `account:security` scope: password and email change, account deletion, MFA, API keys, sessions, known devices and identity provider links. Profile export and import need `account:export`. Both are held by every user's tokens, as `account` is, and a token can be issued with fewer scopes: a route checks the scopes the token carries, never more than the user's role holds. See [Security scopes](auth-reference.md#security-scopes).

### Step-up Request Body

Every step-up operation takes the credentials in a `step_up` object of its JSON request body, next to any operation-specific fields. A request that needs nothing else is `{ "step_up": { ... } }`. No other field of a request carries `current_password` or `idp_reauth`. The `step_up` object has these fields:

| Field | Required | Description |
| ----- | -------- | ----------- |
| `current_password` | Conditionally | Required for accounts with a local password |
| `idp_reauth` | Conditionally | Required for accounts without a local password: `{"ticket": "...", "code_verifier": "..."}`, proof of a fresh sign-in with a linked identity provider. See [Step-up for accounts without a password](#step-up-for-accounts-without-a-password) |
| `mfa_code` | Conditionally | Required when MFA is enabled on the account. Accepts TOTP codes or backup codes |

**Example:**

```json
{
  "step_up": {
    "current_password": "current-password",
    "mfa_code": "123456"
  }
}
```

Account deletion, profile export, identity provider unlink, forgetting known devices and an administrator's API key revocation send exactly this body. The other operations add their own fields next to `step_up`: `password` and `revoke_other_sessions` for the password change, `email` and `revoke_other_sessions` for the email change, `username` and `revoke_other_sessions` for the username change, `totp_code` (the code of the authenticator being enrolled) and `revoke_other_sessions` for MFA enable, `revoke_other_sessions` for MFA disable and backup-code regeneration, `redirect` and `revoke_other_sessions` for an identity provider link, and `name`, `scopes` and `expires_at` for an API key. MFA disable sends the code in `step_up.mfa_code`. Password change (`POST /profile/password/change`) needs a local password and is answered `403` for an account without one; an administrator sets the first password through `POST /users/{user_id}/password/change`, which refuses the administrator's own account and takes the administrator's `step_up` next to `password`.

### Known devices

`GET /profile/devices` lists one page of the devices the account is known to sign in from, latest sign-in first, with the same `page_number` and `num_records` parameters and page envelope as `GET /profile/sessions`. Only devices known now are listed, so a security change empties the list until the devices sign in again. Each item has `id`, `browser`, `operating_system`, `device_type`, `created_at`, `last_seen_at` and `is_current`, which is true for the device the request names in its `endurain_device` cookie or `X-Device-Id` header. The three descriptions come from the user agent of the last sign-in and can be `null`. The device id itself is never returned.

`POST /profile/devices/{device_id}/delete` forgets one device. It takes the `{ "step_up": { ... } }` body, verifies the step-up first (`403` when it fails, counted by the [lockout](#step-up-lockout-policy)), answers `204` and writes an `auth.device.forget` audit row. A device of another user, one that is no longer known and an unknown id answer `404`; an id that is not a UUID answers `422`. The device the request names in its `endurain_device` cookie or `X-Device-Id` header answers `409` with `urn:endurain:error:conflict`, as the current session cannot be revoked one at a time: forget every device to leave it. The next sign-in from a forgotten device is announced as one from a new device.

Forgetting a device also signs it out: in the same transaction, the sessions that signed in from it end, with their rotated refresh tokens and provider tokens, as any other session end does. The audit row carries `sessions_revoked`, the number of sessions it ended. All four routes need the `account:security` scope.

`POST /profile/devices/delete-others` forgets every known device of the account, whatever security generation it was registered under, but the one the request names in its `endurain_device` cookie or `X-Device-Id` header, and ends the sessions that signed in from them as above, so the caller stays signed in. A request that names no valid device forgets them all, its own session's device included. It takes the same `{ "step_up": { ... } }` body, answers `204` (also when there is nothing to forget) and writes one `auth.devices.forget_others` audit row whose details carry `sessions_revoked`.

`POST /profile/devices/delete-all` forgets every known device of the account, whatever security generation it was registered under and the one the request comes from included, and ends the sessions that signed in from them as above, the caller's own with them. The browser's refresh-token cookie is cleared on the response and the caller's next request with that session is refused with `401`, so a client treats it as a sign-out. It takes the same `{ "step_up": { ... } }` body, answers `204` (also when there is nothing to forget) and writes one `auth.devices.forget_all` audit row whose details carry `sessions_revoked`.

### Ending other sessions after a change of an authentication factor

Changing a factor ends the caller's other sessions, and keeps the session that made the change. `revoke_other_sessions` is a boolean that defaults to `true` on these operations: the password change, the email change, the username change, MFA enable, MFA disable, backup-code regeneration and the identity provider link. Send `false` to keep the other sessions. Unlinking a provider ends the sessions that signed in through it, whatever the body says.

The sessions end in the same transaction as the change. A request whose step-up is refused changes nothing and ends no session. The audit row of the change carries `sessions_revoked`, the number of sessions it ended (`0` when the client sent `false`); this applies to `auth.password.change`, `auth.mfa.enable`, `auth.mfa.disable` and `auth.backup_codes.generate`. A link completes in the provider callback, which ends the sessions then and records them as an `auth.session.revoke` row next to the link's own row.

Some changes end sessions with no `revoke_other_sessions` choice. They end every session of the account:

- An administrator's `PATCH /users/{user_id}` that changes the email, the access type or the active flag (an administrator editing their own account keeps their sessions).
- An administrator setting a password with `POST /users/{user_id}/password/change`.
- A password-reset confirmation, `POST /public/password-reset/confirm`.
- A sign-up confirmation, `POST /public/sign-up/confirm`, which carries the chosen `password` (see [Public endpoints](public-endpoints.md#confirming-a-link)).
- Deleting the account, `POST /profile/delete-account`, or `POST /users/{user_id}/delete` as an administrator.

### Step-up Refusal

A step-up that does not verify is `403` with `urn:endurain:error:step-up-failed` and the detail `Step-up verification failed`, with no `WWW-Authenticate` header. The answer is the same for a wrong password, a wrong or missing MFA code and a ticket that does not match, so it never confirms a correct password. It is not a dead token: do not refresh the tokens or sign the user out; show the credentials form again. A request that does not match the schema is `422`. Failures count towards the lockout.

The step-up challenge is the `401` with `WWW-Authenticate: Bearer error="insufficient_user_authentication"` ([RFC 9470](https://datatracker.ietf.org/doc/html/rfc9470)). Its problem type names the method that proves the caller's identity. Today there is one, `urn:endurain:error:idp-reauth-required`, described [below](#step-up-for-accounts-without-a-password). A client that meets a type it does not know does not support that method: it stops and tells the user to make the change in a client that does (see [Open sets](compatibility.md#open-sets)). A new first factor arrives as a new optional field of the `step_up` object, next to `current_password` and `idp_reauth`, which are already optional in the schema.

### Step-up for accounts without a password

An account without a local password cannot prove a password, and MFA alone does not pass step-up for it. It must prove a fresh sign-in with an identity provider linked to the account. This covers API key creation, IdP link, IdP unlink, email change, username change, account deletion, profile export, MFA enable, MFA disable, backup-code regeneration, forgetting a known device and the administrator operations above, where it is the administrator's own account that has no password.

1. The sensitive request arrives without `idp_reauth`. The API answers `401` with problem type `urn:endurain:error:idp-reauth-required` and `WWW-Authenticate: Bearer error="insufficient_user_authentication", max_age="60"` ([RFC 9470](https://datatracker.ietf.org/doc/html/rfc9470)). A missing proof is not counted as a failed attempt.
2. The client generates a PKCE verifier and starts the sign-in with `POST /profile/identity-providers/{idp_id}/step-up`:

    ```json
    {
      "code_challenge": "<S256 challenge>",
      "action": "api_key_create",
      "redirect": "/settings?tab=security"
    }
    ```

    The start answers `409` with `urn:endurain:error:conflict` when the account has a local password, because it steps up with the password instead. `action` is one of `api_key_create`, `idp_link`, `idp_unlink`, `email_change`, `username_change`, `account_delete`, `profile_export`, `profile_device_forget`, `profile_devices_forget_others`, `profile_devices_forget_all`, `mfa_enable`, `mfa_disable`, `mfa_backup_codes`, `admin_credential_reset`, `admin_mfa_reset`, `admin_credential_change_require`, `admin_user_edit`, `admin_user_delete`, `admin_idp_unlink`, `admin_user_create`, `admin_idp_create`, `admin_idp_edit`, `admin_sessions_revoke`, `admin_api_keys_revoke`, `admin_mail_settings_edit`, `admin_server_settings_edit`, `admin_idp_delete`, `admin_server_log_clear`, `admin_activity_comment_delete`, `strava_unlink`, `strava_client_set`, `garmin_unlink`, `garmin_link`. A ticket pays only for the action it was started for, and stops paying once a security change of the account (a password or MFA change, a sign-out everywhere) comes after the step-up started; the callback then returns `step_up_error=failed`, and a ticket redeemed after the change is refused like any other mismatched ticket. `redirect` is a relative path, or a native address listed in `ALLOWED_REDIRECT_URIS`; any other value is `400`. The response is `{"authorization_url": "..."}` and, for a relative `redirect`, sets the HttpOnly, `SameSite=Lax` cookie `endurain_idp_binding` (`__Host-endurain_idp_binding` in production and demo, path `/`), which ties the flow to that browser.
3. The browser opens `authorization_url`. Endurain asks the provider for a new sign-in (`prompt=login`, `max_age=60`, PKCE). The callback verifies the ID token (signature, `iss`, `aud`, `azp`, `exp`/`iat` with 60 seconds of leeway, `nonce`) and requires `auth_time` to be no earlier than 60 seconds before the step-up started. The userinfo endpoint is not used, and the provider account must be the one linked to the user.
4. The callback redirects to `redirect` with the result in the URL fragment: `#step_up_ticket=<ticket>` on success, or `#step_up_error=failed` or `#step_up_error=not_fresh`. `not_fresh` means the provider did not make the user sign in again. A native `redirect` receives the same parameters in its query instead.
5. The client repeats the sensitive request with `idp_reauth`:

    ```json
    {
      "step_up": {
        "idp_reauth": { "ticket": "<ticket>", "code_verifier": "<PKCE verifier>" },
        "mfa_code": "123456"
      }
    }
    ```

    `step_up.mfa_code` is also required when MFA is enabled. The ticket is single use, valid for 300 seconds, and bound to the user, the session, the action and the PKCE verifier. A wrong MFA code does not consume it.

A native app uses the same flow, with these differences:

- It sends a native `redirect`, such as `com.endurain.endurain:/auth/sso/callback`. The response sets no cookie, and `authorization_url` is an Endurain address, `GET /public/idp/link?ticket=...`, whose single-use ticket lives two minutes. A second request with the same ticket answers `400`.
- It opens `authorization_url` in the system browser (`ASWebAuthenticationSession`, a Custom Tab), never in an embedded WebView. That browser receives the binding cookie there and is redirected to the provider.
- The callback opens the app's `redirect` with `?step_up_ticket=<ticket>` or `?step_up_error=<code>`. The app ignores a result it is not waiting for, and sends the ticket with its verifier from the session that started the step-up.

Providers without an issuer URL (OAuth2 only) cannot do step-up. See [Single Sign-On](../features/single-sign-on.md#confirming-sensitive-changes-without-a-password).

### Step-up Lockout Policy

Failed step-up verifications are tracked per user and session with progressive lockout, independent of login lockout counters. A session that locks itself out does not lock the same user's other sessions, so someone holding only a stolen session cannot block the owner from sensitive changes:

| Failed Attempts | Lockout Duration |
|-----------------|------------------|
| 5 failures | 5 minutes |
| 10 failures | 30 minutes |
| 15 failures | 2 hours, and the session ends |

The per-session count is kept for 30 days after the session's last failure, like the account-wide count, so spacing failures out does not avoid the session end. At the 15th failure the session is ended, as if it had signed out: its access and refresh tokens stop working, so the next request answers `401` and a client signs the user out. The failing request itself is refused like any other failed step-up. The owner gets one email and one in-app notification (`account_security_changed` with the change `step_up_session_ended`), and an `auth.session.step_up_end` audit row that holds only the number of sessions ended.

Failures also count against the account across all of its sessions. After **100 failed step-ups in a row** for one account, step-up is locked for **30 days** in every session, whatever the credentials sent:

- The count restarts on a successful step-up, a completed password reset or an administrator setting the user's password, and expires after 30 days without a failure. A locked account cannot step up, so only the last two lift the lock before it expires.
- When the 100th failure locks the account, its owner gets one email and one in-app notification (`account_security_changed` with the change `step_up_locked`) and an `auth.lockout.apply` audit row with the counter `step_up_account`.
- The refusal is the same `429`, with `Retry-After`, as the per-session lockout.
- When the shared state that holds the counters is unavailable, the request is refused with `503` before any credential is checked.

The lockout check happens **before** any password or MFA comparison, so the number of guesses is bounded even when an attacker has a valid access token.

**Lockout Response (HTTP 429):**

```json
{
  "type": "urn:endurain:error:too-many-requests",
  "title": "Too Many Requests",
  "status": 429,
  "detail": "Too many failed step-up attempts. Try again later.",
  "instance": "/api/v1/profile/mfa/disable",
  "request_id": "5f0d3c1e8b7a4c9d",
  "scope": "step-up"
}
```

The body is an [RFC 9457 problem document](errors-and-limits.md#error-responses). The response also includes a `Retry-After` header indicating how many seconds remain before the lockout expires.

The counter resets automatically on a successful step-up verification.

A locked session can still end the user's other sessions, and the password can still be reset by email. Ending a session discards its counter.

## Username Change

`POST /profile/username/change` (step-up required, scope `account:security`) changes the account's username, which is the name it signs in with. The body is `{ "username": "...", "revoke_other_sessions": true, "step_up": { ... } }`; the username follows the rules of sign-up (letters, digits, dots, hyphens and underscores, up to 250 characters) and is stored in lower case. It answers `200` with the updated profile and its `ETag`. Another account's username answers `409` with `urn:endurain:error:conflict`, a failed step-up `403` (counted by the [lockout](#step-up-lockout-policy)) and a username that breaks the rules `422`. Sending the account's current username changes nothing and writes no audit row.

The change writes an `users.username.change` audit row, whose details only say whether the other sessions were ended, and sends the account's email address and its notifications a security notice (`account_security_changed` with the change `username_changed`), which does not name the username. `revoke_other_sessions` defaults to `true`, as for the other changes here. A username is not a credential, so the change leaves the account's security generation alone and a step-up started before it stays valid.

`PATCH /profile` does not accept `username`: a body that carries it is `422`. An administrator edits another user's username with `PATCH /users/{user_id}`, and a profile import never changes the username.

## Email Change

`POST /profile/email/change` (step-up required) does not replace the account's address. It creates a pending change and answers `200` with the profile and its `ETag`: `pending_email` is set while the change awaits confirmation, and `email` already holds the new address when the server applied it at once (no outgoing mail). A later request replaces an earlier one. Entering the current address cancels the pending change. Each request also emails the account's current address a notice with a cancel link (also for a held address), built when the mail is sent, so a change already ended by a security change sends none. The link is opened at `/cancel-email-change#token=…` on the frontend, which posts the token to `POST /public/email-change/cancel`. The token names the stored change, not the account's security generation, so it keeps working whatever happened to the change since: it works once, for 7 days after the request, whether the change was confirmed, is still pending, was replaced by a later request or expired unconfirmed after its 24 hours. The notice mailed to the previous address when the change is confirmed carries the same link. A change applied by an administrator or a sign-in provider has no such link, and its notice has none. The answer is `200` with `{"change_applied": bool, "email_restored": bool}`. The link reverts its own change and every later change of the account that is still inside its 7-day window and not yet reverted, and voids every unused sign-up or email-change link of the account, so a pending change cannot be confirmed afterwards; the links of the reverted later changes then answer `400`. When any change of that run was confirmed, it puts the address the link was mailed to back as the verified address (`email_restored` is `true`), whatever the account's address is by then; `email_restored` is `false` when none was confirmed, or when another account holds the address now, in which case the account keeps its current address. `change_applied` is `true` when that change or a later one the link reverted had been confirmed. Every accepted link secures the account: it advances the security generation, ends every session, revokes every API key and revokes the unused password-reset tokens; the password is not changed. The `auth.email_change.cancel` audit row carries `reset_tokens_revoked: true` on every accepted link. A malformed or forged token, a link used more than 7 days after the request, and a link that names a change already reverted (a second use) are `400` `invalid-input`. From the moment a change is confirmed until its revert window ends (7 days after the request), the previous address is reserved for the account it came from and every path that gives an account an address treats it like an address another account holds: a sign-up with it gets the answer a held address gets, `POST /users` and `PATCH /users/{user_id}` with it answer `409`, a change of another account to it is staged like a held address (the reserving account is the one emailed the notice), and sign-in provider creation or email sync does not take it. The reserving account may still set it, and the revert releases it. The answer does not depend on whether another account holds the address: a held address is answered, staged and read back exactly like a free one (`200`, the profile with `pending_email` set, the same `GET /profile` afterwards, the same `204` from the resend route), so the request cannot be used to find out which addresses are registered. No confirmation link is ever mailed for a held address; its holder is emailed a notice instead, at most once an hour (a request and a resend share that limit), and the change can never be confirmed. The one exception is a server that cannot send mail: a free address would change at once there, so a held address answers `409`. The address switches when the link emailed to the new address is confirmed: the frontend opens it at `/confirm-email-change#token=…` and posts the token to `POST /public/email-change/confirm` (valid 24 hours; the body is `{"token"}` and the answer is `204` with no body; a token that is not an email-change token is refused like an unknown one). Confirmation answers `409` when another account has taken the address in the meantime, and then nothing changes. Until the change is confirmed, sign-in and password reset keep using the current address.

| What | URL | Method | Description |
| ---- | --- | ------ | ----------- |
| **Resend Confirmation** | `/profile/email/change/resend` | POST | Sends the confirmation for the pending address, at most once an hour. Requires scope `account:security`, no step-up. Answers `204` whether or not an email was sent |
| **Cancel Pending Change** | `/profile/email/change` | DELETE | Cancels the pending change, so its confirmation link stops working. Requires scope `account:security`, no step-up. Answers `204` |

The profile (`GET /profile`) and the admin user reads (`GET /users/{user_id}`) include `pending_email`, the address awaiting confirmation, and `pending_email_expires_at`, when its link expires. Both are `null` when no change is pending.

## Progressive Account Lockout

Endurain implements progressive brute-force protection to prevent credential stuffing attacks. Password login failures use this policy:

| Failed Attempts | Lockout Duration |
|-----------------|------------------|
| 5 failures | 5 minutes |
| 10 failures | 30 minutes |
| 20 failures | 24 hours |

MFA verification failures use a separate policy. Each username and client network counts separately (an IPv6 address by its /64), like the password lock, so wrong codes from one network never hold the owner back on another:

| Failed Attempts | Lockout Duration |
|-----------------|------------------|
| 5 failures | 5 minutes |
| 10 failures | 30 minutes |
| 15 failures | 2 hours |

MFA verification failures also count against the account across every address, on `/auth/mfa/verify` and on the SSO token exchange. After **100 wrong MFA codes in a row** for one account, MFA sign-in is locked for **30 days**. The count belongs to the account, not to its username, so changing the username neither drops it nor resets it:

- The count restarts on a successful MFA sign-in and expires after 30 days without a failure.
- A sign-in from a **known device** of the account (defined in the password lock below) is not refused by this lock. It still needs the right code and is still held by the tiered MFA lockout of its network above, and its wrong codes still count.
- The tiered count of a network is cleared by a successful MFA sign-in from that network and otherwise expires after 2 hours without a failure. The account lock and its count are cleared by a successful MFA sign-in, the user turning MFA off or setting it up again from a signed-in session, an administrator resetting the user's MFA, a completed password reset, the user changing their password, or an administrator setting the user's password.
- When the 100th wrong code locks it, the owner gets one email and one in-app notification (`account_security_changed` with the change `mfa_locked`) and an `auth.lockout.apply` audit row with the counter `mfa_account`. The audit row holds no username.
- The refusal is the same `429`, with `Retry-After`, as the tiered MFA lockout.

Password login failures also count against the account across every address. After **100 failed sign-ins in a row** for one account the account is locked for **30 days**. The count belongs to the account, not to its username, so changing the username neither drops it nor resets it (the per-client counters above are kept per username, so a rename restarts those). A username that names no account is counted and locked the same way under its own name:

- The count restarts on a successful sign-in and expires after 30 days without a failure.
- A sign-in from a **known device** of the account is not refused by this lock. A device is known when the `endurain_device` cookie (web) or the `X-Device-Id` header (mobile) holds an id the account has signed in with since its last security change: every security change (a password, email or MFA change, an identity provider unlink, a sign-out everywhere, an administrator setting the password, requiring a password change, ending the sessions or editing the account) advances the account's security generation, and a device registered under an earlier one is unknown until it signs in again, which is announced as a sign-in from a new device. Such a sign-in still needs the right password, MFA and the per-client lockout above, and its wrong passwords still count.
- The lock and the count are cleared by a successful sign-in, a completed password reset, the user changing their password, or an administrator setting it.
- When the 100th failure locks the account, its owner gets one email and one in-app notification (`account_security_changed` with the change `account_locked`) and an `auth.lockout.apply` audit row with the counter `login_account`. The audit row holds no username.
- A locked account and an unknown username are refused with the same `429` answer.

The per-client counters key an IPv6 address by its /64 network and an IPv4 address (or IPv4-mapped IPv6 address) as is.

**Features:**

- Failures count per username and client network (an IPv6 address by its /64), so one client cannot lock a user out for everyone; the account-wide locks below count failures from every address
- Lockout persists through MFA flow (prevents bypass)
- Counter resets on successful authentication
- Graceful error messages with remaining lockout time

## Required MFA

The server setting `require_mfa` (`off`, `administrators` or `everyone`; `off` by default; part of `GET` and `PUT /server-settings`, never of the public settings) makes the accounts it covers have MFA. Changing it needs a [step-up](#step-up-authentication) like the other security settings, so an administrator with no MFA of their own can still turn it on with their password.

An account the setting covers that has no MFA enrolled signs in as usual, and every authenticated request it makes is then refused with `403` and the problem type `urn:endurain:error:mfa-enrolment-required`, whether it sends an access token or an API key, except the requests it needs to set MFA up:

| Request | Used for |
| ------- | -------- |
| `GET /profile` | The signed-in account, to show who is setting MFA up and whether it has a local password |
| `GET /profile/mfa/status` | Whether MFA is enrolled |
| `POST /profile/mfa/setup` and `POST /profile/mfa/enable` | Setting MFA up; `enable` is the step-up-checked call and ends the other sessions unless asked not to |
| `GET /profile/identity-providers` and `POST /profile/identity-providers/{idp_id}/step-up` | The step-up of an account without a local password, which signs in again with a linked provider |

Signing out and refreshing the tokens are not authenticated requests with an access token, so they are never refused. The refusal is decided on every request from the stored account and setting, not from the token: enrolling MFA, or an administrator changing the setting, applies to the next request with the same access token, and nothing needs refreshing. The refusal is audited as `auth.mfa_enrolment.denied` at most once a day per access-token session or API key.

## Managing MFA

The routes under `/profile/mfa` manage the account's TOTP authenticator and its backup codes. They need the `account:security` scope.

| What | URL | Description |
| ---- | --- | ----------- |
| **MFA status** | `GET /profile/mfa/status` | `{"mfa_enabled": true, "factors": [{"id", "type", "created_at", "last_used_at"}]}`. `mfa_enabled` is `true` while the account has any second factor, and `factors` lists them oldest first (empty when `mfa_enabled` is `false`). `type` is `totp` today; it is an open set, so show an unknown type generically. `last_used_at` is `null` until the factor verified a sign-in or step-up |
| **Start setup** | `POST /profile/mfa/setup` | No step-up and no body. Answers `201` with `secret`, `qr_code` (a base64 image) and `app_name`, and keeps the secret as the pending setup. `409` when MFA is already enabled. The response is not cacheable |
| **Enable** | `POST /profile/mfa/enable` | Step-up, `totp_code` from the new authenticator and `revoke_other_sessions`. Answers the first backup codes |
| **Disable** | `POST /profile/mfa/disable` | Step-up with an MFA code. Turns the second factor off: the TOTP secret and the backup codes are removed |
| **Backup codes** | `POST /profile/mfa/backup-codes` and `GET /profile/mfa/backup-codes/status` | See [MFA Backup Codes](#mfa-backup-codes) |

`mfa_enabled`, here and on the user reads (`GET /profile`, `GET /users/{user_id}`), means that a second factor is required at sign-in. It is read-only: a user is never edited into or out of MFA through the user fields. An administrator's `POST /users/{user_id}/mfa/reset` resets the TOTP secret and the backup codes of another user (see [Operations That Require Step-up](#operations-that-require-step-up)). A second factor other than TOTP and backup codes does not extend `/profile/mfa`; it gets routes of its own (see [Reserved paths](compatibility.md#reserved-paths)).

## MFA Authentication Flow

When Multi-Factor Authentication (MFA) is enabled for a user, the authentication process requires two steps:

### Step 1: Initial Login Request
Make a standard login request to `/auth/login`:

**Request:**
```http
POST /api/v1/auth/login
Content-Type: application/x-www-form-urlencoded
X-Client-Type: web|mobile

username=user@example.com&password=userpassword
```

**Response (when MFA is enabled):** HTTP 200 OK for web and mobile clients. `mfa_challenge` names this login; send it with the code in step 2.

```json
{
  "next_step": "mfa",
  "mfa_challenge": "<opaque challenge>",
  "methods": ["totp", "backup_code"]
}
```

`methods` lists the kinds of code the account can answer with: one entry per enrolled factor type (`totp`), then `backup_code`. Send the code as `mfa_code` to `POST /auth/mfa/verify`. The set is open, so a client that sees a method it does not know offers the ones it knows.

Every sign-in answer carries a `next_step`; see [Sign-in steps](authentication.md#sign-in-steps). A client that receives a `next_step` it does not know must stop and ask the user to update the app.

### Step 2: MFA Verification
Complete the login by providing the MFA code (TOTP or backup code) to `/auth/mfa/verify`:

**Request:**
```http
POST /api/v1/auth/mfa/verify
Content-Type: application/json
X-Client-Type: web|mobile

{
  "mfa_challenge": "<mfa_challenge from the login response>",
  "mfa_code": "123456"
}
```

The challenge lives 5 minutes. The server accepts it only from the network of the password step (the same IPv4 address, or an address in the same IPv6 /64) and from the same client type, and it ends after 3 wrong codes or when the account's security changes before it is used (a password, MFA or email change, a sign-out everywhere, a deactivation). A wrong code on a live challenge is `400`. An unknown, expired, ended or mismatched challenge is `401`: start again at `POST /auth/login`.

!!! note "A TOTP code works once"
    The server accepts each authenticator code a single time. Submitting the same code again, on this endpoint or on any other that asks for an MFA code, fails like an invalid code until the next 30-second code appears.

!!! tip "Backup Code Format"
    Users can also use a backup code instead of a TOTP code. Backup codes are in `XXXX-XXXX` format (e.g., `A3K9-7BDF`). See [MFA Backup Codes](#mfa-backup-codes) for details.

**Response (successful verification):** `next_step` is `tokens`, or `exchange` for a mobile client after a password sign-in (see [Sign-in steps](authentication.md#sign-in-steps)). When an administrator set the account's password the answer is `{"next_step": "password_change", "password_change_challenge": "..."}` and no session exists yet; see [Password change at sign-in](authentication.md#password-change-at-sign-in).

- **Web clients**: Access token in response body, refresh token as httpOnly cookie

```json
{
  "next_step": "tokens",
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "access_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 900,
  "refresh_token_expires_in": 604800
}
```

- **Mobile clients** finishing the token exchange of an SSO session: all tokens returned in response body

```json
{
  "next_step": "tokens",
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "access_token": "eyJ...",
  "refresh_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 900,
  "refresh_token_expires_in": 604800,
  "device_id": null
}
```

### Error Handling

The bodies below show only the `detail` member. Every error is an RFC 9457 problem document with more members (`type`, `title`, `status`, `request_id`); see [Errors, concurrency and rate limits](errors-and-limits.md).

- **Invalid MFA code**: HTTP 400 Bad Request with `urn:endurain:error:invalid-mfa-code`. The same answer covers a wrong code and a used backup code on a challenge that is still live

```json
{
  "detail": "Invalid MFA code, backup code or backup code already used."
}
```

- **Dead `mfa_challenge`**: HTTP 401 Unauthorized with `urn:endurain:error:session-ended` and `WWW-Authenticate: Session`. The challenge is unknown, expired (5 minutes), ended after 3 wrong codes, or presented from another client network or client type. The answer is the same for each cause. Do not refresh or retry: send the user back to `POST /auth/login`

```json
{
  "detail": "Unable to authenticate with provided credentials"
}
```

- **Account locked out (too many failures)**: HTTP 429 Too Many Requests

```json
{
  "detail": "Too many failed MFA attempts. Account locked for 300 seconds."
}
```

### Important Notes
- The pending MFA login is temporary and expires after 5 minutes. It is accepted only from the client network and client type of the password step, and ends after 3 wrong codes
- After successful MFA verification, the pending login is automatically cleaned up
- The user must still be active at the time of MFA verification
- If no MFA is enabled for the user, the standard single-step authentication flow applies

## MFA Backup Codes

Backup codes provide a recovery mechanism when users lose access to their authenticator app. When MFA is enabled, users receive 10 one-time backup codes that can be used instead of TOTP codes.

### Backup Code Format

- Format: `XXXX-XXXX` (8 alphanumeric characters with hyphen)
- Example: `A3K9-7BDF`
- Characters: Uppercase letters and digits (excluding ambiguous: 0, O, 1, I)
- One-time use: Each code can only be used once

### When Backup Codes Are Generated

1. **Automatically on MFA Enable**: When a user enables MFA, 10 backup codes are generated and returned in the response, in the same `{"codes": [...], "created_at": "..."}` body as `POST /profile/mfa/backup-codes`
2. **Manual Regeneration**: Users can regenerate all backup codes via `POST /profile/mfa/backup-codes` (invalidates all previous codes). This endpoint requires step-up verification and MFA must already be enabled on the account (`409` when it is not).

### API Endpoints

| What | URL | Method | Description |
| ---- | --- | ------ | ----------- |
| **Get Backup Code Status** | `/profile/mfa/backup-codes/status` | GET | Returns count of unused/used codes |
| **Regenerate Backup Codes** | `/profile/mfa/backup-codes` | POST | Generates new codes (invalidates old). Requires a step-up JSON body, `{"step_up": {...}}`, and takes the optional `revoke_other_sessions` (default `true`): `current_password` for local-password accounts, `idp_reauth` for accounts without one, and `mfa_code` when MFA is enabled |

### Regenerate Backup Codes Request

```http
POST /api/v1/profile/mfa/backup-codes
Authorization: Bearer {access_token}
Content-Type: application/json

{
  "step_up": {
    "current_password": "current-password",
    "mfa_code": "123456"
  },
  "revoke_other_sessions": true
}
```

Accounts without a local password send `step_up.idp_reauth` instead of `step_up.current_password`. If MFA is enabled, `step_up.mfa_code` is required. `revoke_other_sessions` is optional and defaults to `true`: the user's other sessions end, and the current one stays.

### Backup Code Status Response

```json
{
  "has_codes": true,
  "total": 10,
  "unused": 8,
  "used": 2,
  "created_at": "2025-12-21T10:30:00Z"
}
```

### Regenerate Backup Codes Response

```json
{
  "codes": [
    "A3K9-7BDF",
    "X2M5-9NPQ",
    "..."
  ],
  "created_at": "2025-12-21T10:30:00Z"
}
```

### Using Backup Codes for Login

Backup codes can be used in the MFA verification step instead of TOTP codes:

```http
POST /api/v1/auth/mfa/verify
Content-Type: application/json
X-Client-Type: web|mobile

{
  "mfa_challenge": "<mfa_challenge from the login response>",
  "mfa_code": "A3K9-7BDF"
}
```

!!! warning "Important"
    - Backup codes are shown only once when generated - users must save them securely
    - Each backup code can only be used once
    - Regenerating codes invalidates ALL previous backup codes
    - Store backup codes in a secure location separate from your authenticator device

## Responses that carry a secret

A response that carries a secret is sent with `Cache-Control: no-store` and `Pragma: no-cache`, so no browser or proxy cache keeps it. These are the token responses, `POST /profile/api-keys`, `POST /profile/mfa/setup`, `POST /profile/mfa/enable`, `POST /profile/mfa/backup-codes`, `POST /auth/logout` (it answers the ID token hint), `POST /ws/ticket`, `POST /strava/state` and the profile export download, `GET /profile/export/download`.

## Profile export

`POST /profile/export` requires [step-up](#step-up-authentication) in its JSON body, so a stolen access token cannot take the account's data. It queues an export and answers `202` with a `profile_export` job; a refused step-up answers `403` and queues nothing. The job, read at `GET /jobs/{job_id}`, reports `status` (`queued`, `running`, `succeeded` or `failed`), `error_code`, `size_bytes` and `expires_at`. Once the export has `succeeded`, `expires_at` is the instant after which `GET /profile/export/download` stops working (two hours after it finished). It is `null` for an export that has not succeeded, and the job read is `404` once the job has expired. Request a new export then. Only the session that requested the export, and passed step-up for it, can download it: the user's other sessions get `404`, as when nothing is finished. Refreshing that session's tokens does not change this. See [Background operations](background-operations.md#profile-export-and-import).
