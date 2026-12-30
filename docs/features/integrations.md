# Integrations

Endurain works with other apps and services. For building your own integration, see the [Integrate](../integrate/authentication.md) section.

## RunnerUp

[RunnerUp](https://github.com/jonasoreland/runnerup), an app for tracking your sport activities with your Android phone, can automatically sync your activities recorded with it to your Endurain instance.

RunnerUp currently **does not** support login with MFA.

RunnerUp signs in through the first-party `/auth/login` route, which is meant for Endurain's own apps. [API keys](../integrate/api-keys.md) are the supported path for other applications; see the [first-party sign-in note](../integrate/authentication.md).

## Gadgetbridge

[Gadgetbridge](https://gadgetbridge.org/) is an Android app for wearables. It signs in to Endurain through the system browser using SSO and a custom redirect scheme. An administrator must allow its redirect address by adding it to `ALLOWED_REDIRECT_URIS` (`nodomain.freeyourgadget.gadgetbridge://endurain/oauth/callback` for the release build; other builds, such as nightly, use their own application ID as the scheme). Keep `com.endurain.endurain:/auth/sso/callback` in the list, because setting the variable replaces the default and the Endurain mobile app needs it; see [advanced setup](../getting-started/advanced-setup.md) and [OAuth/SSO and PKCE](../integrate/oauth-sso-pkce.md).

The SSO hand-off through `ALLOWED_REDIRECT_URIS` is a first-party protocol for Endurain's own apps. [API keys](../integrate/api-keys.md) are the supported path for other applications; see the [first-party sign-in note](../integrate/authentication.md).

Signed in with SSO, Gadgetbridge appears by its name in your list of sessions and on the activities it uploads, whichever version you use. All versions share one [health source](health.md). It can also sign in with your username and password; its session then reads **Unknown app** and its uploads name none, unless Gadgetbridge says which app it is.

## Garmin Connect

Garmin Connect sync imports activities, gear and health data (body composition, daily steps and sleep). You can connect in two ways:

- **Username and password.** Endurain uses the [python-garminconnect](https://github.com/cyberjunky/python-garminconnect) module to sign in. It supports everything below.
- **Personal API key.** You create a key in your Garmin Connect account and give it to Endurain, which calls Garmin's official Personal API with it through its own client. It imports activities and health data, but not gear.

### Connecting with a username and password

Open **Settings → Integrations → Garmin Connect → Connect**, confirm with your Endurain password (and MFA code, if enabled) or a fresh identity-provider sign-in, and sign in with your Garmin Connect email or username and password. Tick the China option if your account is on connect.garmin.cn.

```mermaid
sequenceDiagram
    participant You
    participant E as Endurain
    participant G as Garmin Connect
    You->>E: Username and password
    E-->>You: Accepted, the login runs in the background
    E->>G: Sign in
    alt The account has MFA
        G-->>E: Code needed
        E-->>You: Ask for the authentication code
        You->>E: Code from your authenticator app or SMS
        E->>G: Code
    end
    G-->>E: Tokens
    E-->>You: Connected
```

- Endurain signs in through Garmin's unofficial login. Your password is relayed to Garmin once, for that sign-in, and is **never stored**. Endurain keeps the authentication tokens Garmin returns, encrypted, similar to the Strava integration. The login is sent from the browser to the server as plain text inside the request, so use HTTPS. Because it carries your Garmin password and MFA code, linking is limited to 10 attempts per minute, counted separately for the link request, the MFA code and the personal API key link.
- The login runs in the background, and the page follows its progress. Only one attempt per user can run at a time, with either method. A second one is refused until the first finishes.
- A failed attempt says why: wrong credentials, wrong MFA code, a key Garmin refused, too many requests (wait a while) or an internal error.
- If Garmin later rejects the stored tokens, Endurain unlinks the account, sends you a [notification](notifications.md) and you connect again. Your imported data is kept.

### Linking with a personal API key

Garmin lets you create a personal API key for your own account. Endurain stores the key, encrypted, and exchanges it with Garmin when it syncs. Your Garmin password is not involved, and the key is never shown again.

1. Open `https://connect.garmin.com/app/settings/personalApiToken` while signed in to Garmin Connect.
2. Choose **Create Key**, accept the terms and choose when the key expires: 30, 90 or 180 days, or one year.
3. Create the key and copy it. Garmin shows it once.
4. In Endurain open **Settings → Integrations → Garmin Connect → Connect**, choose the personal API key method, confirm with your Endurain password (and MFA code, if enabled) or a fresh identity-provider sign-in, paste the key and tick the China option if your account is on connect.garmin.cn.

The link runs in the background like the other method, with the same limit of one attempt at a time, but has no MFA step. A key Garmin refuses fails the attempt as an invalid key.

- **Expiry.** A key stops working when it expires or when you delete it in Garmin Connect. Endurain notices at the next sync, unlinks the account, sends you a [notification](notifications.md) and you connect again with a new key. Garmin emails you about a week before a key expires. Your imported data is kept.
- **No gear.** Garmin's Personal API has no gear, so an account linked with a key has no **Retrieve gear** and its gear sync setting stays off. To retrieve gear, connect with a username and password instead.
- **Less sleep detail.** Garmin's Personal API sends a night's times, durations, heart rate, SpO2, respiration, stress, scores, resting heart rate, HRV status and average overnight HRV, but not its sleep stages, skin temperature or restless moments, so those stay empty for nights synced with a key. A night you synced before with a username and password keeps them.
- **Passwords still work.** Linking with a key is an alternative, not a replacement. You can disconnect and connect again with the other method at any time.

### What syncs and when

| What | Automatically | On request |
| ---- | ------------- | ---------- |
| Activities | On startup and every hour, the last 24 hours | **Retrieve activities**, for the last N days or a date range |
| Health data | After you connect, the last 90 days. On startup and every 4 hours, the last 3 days | **Retrieve health data**, for the last N days or a date range |
| Gear | Never | **Retrieve gear** (username and password only) |

The buttons start a background job and return at once. A sync of a kind that is already pending is refused, and you can start only a few syncs per minute, because each one makes several calls to Garmin. **Retrieve gear** also links the gear to the activities Garmin recorded it on: every gear Garmin lists for an activity, the first of each gear type the activity takes. Health data is imported as it is: Endurain does not calculate [sleep scores](sleep-scoring.md) for sleep that comes from Garmin Connect.

A range has no length limit, but it cannot start before 2000-01-01 or end in the future. For an account that [may not import in bulk](../getting-started/advanced-setup.md#account-limits) it can start only as many days ago as the account sees activity detail, or health data for a retrieval of health data, or 30 when that is not limited. Endurain fetches a long range in parts, 30 days of activities or 28 days of health data at a time, so a long history is one retrieval, and you can only have one **Retrieve activities** running at a time. When Garmin limits the account, the retrieval of activities or health data waits and continues by itself from the part it was in. What it already fetched is kept. If it is limited 12 times in a row without getting further, it stops, and you get a notification that it failed. The cards on **Settings → Integrations** show a retrieval that is open, and you get a [notification](notifications.md) when a retrieval of a range ends, so you can leave the page. A restart of a server without [durable jobs](../getting-started/scaling-and-background-jobs.md) and with one web worker resumes a retrieval of activities, but a retrieval of health data is lost and you start it again.

The last 3 days are read each time because a watch can sync a day or two late. Until v2027.1 it was 2 days, so with a username and password each pull now makes 5 calls to Garmin instead of 4; with a personal API key it makes 5, as before. The 90 days after you connect are about 100 calls with a username and password, one per night of sleep, and about 20 with a key. They count as a retrieval of a range: they wait when Garmin limits the account, and you get a notification when they end. If you connect again while a retrieval of health data is still open, that one stops, you get a notification that it failed, and the last 90 days are fetched instead. Start the other one again afterwards if you still need it.

Duplicates are skipped by Garmin's activity id, so retrieving the same range twice is safe. See [Importing data](importing.md#duplicate-detection).

Body composition, steps and sleep from Garmin Connect are stored next to what you or an app entered for the same day, and [the order of your sources](health.md#data-sources) decides which record is used. Before v2027.1 a sync skipped a day that already had a record from another source. To get those days back, run **Retrieve health data** for that range.

Nights synced before v2027.1 have no average overnight HRV and no restless moments, and their respiration is a whole number. Endurain does not fetch them again by itself. There are two ways to complete them:

- **Retrieve health data** for those dates. It also replaces the respiration with its decimal value. An account linked with a key gets no restless moments.
- **[Import your Garmin export](importing.md#health-history)**, which suits a long history because it makes no calls to Garmin. It adds the HRV and restless moments the export has, and leaves the respiration as it is.

A sync updates a night with what Garmin sends and keeps the values Garmin leaves out. On a day with several weigh-ins, the last one is stored.

### Disconnecting

**Disconnect** asks for your password (and MFA code, if enabled), or a fresh sign-in with your identity provider, then removes the stored tokens or key and the gear sync setting. Everything already imported is kept.

## Strava

!!! warning
    Due to Strava API changes, expect changes in the Strava integration in a future release.

Strava needs an API application of your own, because Strava limits each application. Every Endurain user connects with their own application's client ID and secret.

### Before you connect

1. Your Endurain must be reachable from the internet over **HTTPS**, and `ENDURAIN_HOST` must be that public address. Strava sends your browser back to `ENDURAIN_HOST/strava/callback`.
2. Create an API application in your Strava settings (see Strava's [getting started guide](https://developers.strava.com/docs/getting-started/)). Set its **Authorization Callback Domain** to the host of your Endurain, for example `endurain.example.com`.
3. Copy the application's **Client ID** and **Client Secret**.

### Connecting

```mermaid
sequenceDiagram
    participant You
    participant E as Endurain
    participant S as Strava
    You->>E: Client ID and secret
    E-->>You: A one-time state value, the ID and secret held with it
    You->>S: Authorize Endurain (read-only scopes)
    S-->>You: Redirect to ENDURAIN_HOST/strava/callback with a code
    You->>E: The code and the state
    E->>S: Exchange the code for tokens
    S-->>E: Access and refresh tokens
    E-->>You: Connected, ID, secret and tokens stored encrypted
```

Open **Settings → Integrations → Strava → Connect**, enter the client ID and secret, confirm with your password (and MFA code, if enabled) or a fresh identity-provider sign-in, and authorize on Strava. You return to Endurain, which finishes the connection. Endurain asks only for read access (`read`, `profile:read_all`, `activity:read_all`). Strava's consent screen lets you untick permissions: if you do, Endurain refuses the connection and asks you to connect again and keep every permission ticked. Your client ID and secret are stored, encrypted, only once the connection succeeds, together with the tokens Strava issued through them. If you stop on Strava's page, or the exchange fails, nothing is stored and a Strava connection you already had keeps working, with its own client ID and secret. Connect again to retry: the code from the failed attempt is used up, so you enter the credentials again.

### What syncs and when

| What | Automatically | On request |
| ---- | ------------- | ---------- |
| Activities | On startup and every hour, the last 24 hours | **Retrieve activities**, for the last N days or a date range |
| Gear | Never | **Retrieve gear** |

Strava's rate limits are per application. When one is hit, Endurain stops calling Strava with that application (client ID) until it expires. **Retrieve activities**, **Retrieve gear** and **Disconnect** wait for the limit to clear (the short limit 15 minutes after it is hit, the daily one at midnight UTC) and carry on by themselves, and Endurain tells you when. One that has waited 12 times in a row without getting further fails, and you start it again. Connecting while a limit is active fails, and you try again later. Each user connects with their own application, so only that user's syncs pause. Duplicates are skipped by Strava's activity id. To bring in your whole history, use a [Strava bulk export](importing.md#importing-data-from-a-strava-bulk-export-beta) instead of syncing.

### Disconnecting

**Disconnect** asks for your password (and MFA code, if enabled), or a fresh sign-in with your identity provider, because it deletes imported data. It then asks Strava to revoke Endurain's access, and goes ahead even if Strava cannot be reached, and **deletes the gear and activities that were synced from Strava**, in line with Strava's [API Agreement](https://www.strava.com/legal/api). It also clears the stored tokens, client ID and secret. Activities from other sources, such as an upload, a [Strava bulk export](importing.md#importing-data-from-a-strava-bulk-export-beta) or Garmin Connect, stay. While Strava's rate limit is active the disconnection waits for it and finishes by itself; Strava shows as connected until then. While a disconnect waits for Strava's rate limit, you can't connect Strava again. Connect once the disconnect has finished.

!!! warning
    Disconnecting Strava cannot be undone. [Export your data](export-import.md) first if you want a copy of what was imported.

### When you revoke access on Strava

If you withdraw Endurain's access in your Strava settings, Endurain notices at the next sync. When Strava refuses the access token, Endurain tries once to refresh it. A token that has merely expired is refreshed and the sync carries on. If Strava refuses the refresh token, or refuses the new access token as well, access counts as revoked. Strava's answer must name the refresh token as the problem. A refusal that points at the application, such as a wrong or changed client ID or secret, is not a revocation: nothing is unlinked or scheduled for deletion, the error is logged, and you should check the credentials in your Strava settings. A refresh that fails for another reason, such as Strava being unreachable, changes nothing and is tried again at the next sync. Endurain then:

1. clears the stored tokens, keeps your client ID and secret and sends you a [notification](notifications.md) that gives the day your Strava-synced activities and gear will be deleted. The Strava card in **Settings → Integrations** shows the same dates;
2. keeps your data for 7 days. Connect Strava again within that time and nothing is deleted;
3. after the 7 days, deletes the activities and gear that were synced from Strava, as **Disconnect** does, and sends you a second notification. Endurain checks for due deletions every hour.

Only what the Strava API synced is deleted. Activities from your own [Strava bulk export](importing.md#importing-data-from-a-strava-bulk-export-beta) and from other sources stay, and so do your client ID and secret.

!!! note "Known gap"
    An activity you delete on Strava is not removed from Endurain. Strava's API Policy (section 6.3) asks for this within 48 hours, so delete the activity in Endurain as well.
