# Server settings

Administrators configure the instance in **Settings → Server settings**. The page is visible only to administrators, and the settings apply to everyone on the server. Changes are saved together with **Save changes** and take effect without a restart. The email settings have their own **Save mail settings** button, and the login photo is uploaded or removed at once.

If someone else changed the settings while you were editing, your save is refused with a message to reload, so you never overwrite their change by accident.

Saving a change to a setting that decides who can sign up or sign in, whether two-step verification is required, how long a session or token lives, whether public links show who shared them, how private a new account starts, or where the server sends its own requests (the reverse geocoding service, host, path, HTTPS switch and API key header, and the tile server URL) asks for your own password and MFA code (or a fresh identity-provider sign-in if your account has no password), so a stolen session cannot weaken them. These are the sign-up and sign-in switches (including **Allow local username and password login**, single sign-on and its auto-redirect), the two-step verification requirement, the password rules and breach check, the session and token lifetimes, the API key lifetime, showing the owner's info on public links, the [privacy defaults for new accounts](#privacy-defaults-for-new-accounts), the reverse geocoding service, host, path, HTTPS switch and API key header, and the tile server URL, because the server calls those addresses with the stored API keys. Changing how long the original activity files are kept needs it too, because a shorter retention deletes files for good, and so does storing activity photos as WebP, because it cannot be undone. Changing any other setting, such as units, the geocoding rate limit, an API key or notification retention, needs no confirmation.

## Sections

### General

| Setting | Meaning |
| ------- | ------- |
| Units | Metric or imperial |
| Currency | Euro, dollar or pound, used for gear values |
| Records per page | How many rows lists show, from 1 to 100 |

### Registration

| Setting | Meaning |
| ------- | ------- |
| Allow new user sign-ups | Whether the sign-up form is available. When off, confirming a verification link of a pending sign-up and asking for a new one are refused too, so accounts still unconfirmed stay pending until sign-up is turned on again or you activate them; an account you activated without a password can still choose one from its link |
| Allow new user sign-ups through single sign-on | Whether an identity provider may create an account at the first sign-in of someone no account matches (off by default). The provider must also have **Auto-create users** on. Independent of **Allow new user sign-ups** |
| Require email verification for new sign-ups | New users must open an emailed link first |
| Require admin approval for new sign-ups | An administrator must approve new users |

How these work together is in [Accounts, sign-up and password reset](accounts-and-sign-in.md#signing-up). While email verification is required, you can approve only a user who has verified their email. With approval alone no verification email is sent, so the new user's email stays unverified and you approve or reject them without it (see [Approving sign-ups](user-management.md#approving-sign-ups)); turn on email verification as well if you want the address proven before you approve. Email verification and approval notices need [email](#email) to be configured.

### Authentication

| Setting | Meaning |
| ------- | ------- |
| Enable SSO / single sign-on | Shows the configured identity providers on the login page. Providers are managed under **Settings → Identity providers**; see [Single Sign-On](single-sign-on.md) |
| Allow local username and password login | Turn it off to force SSO. Turning it off ends password sign-in, and password resets, for everyone except administrators, who keep them as the way back in when the identity provider is down. Make sure SSO works first |
| Auto-redirect to SSO | Skip the login page when one provider is configured and local login is off |

### Two-step verification

| Setting | Notes |
| --- | --- |
| Require two-step verification | **Not required** by default. **Administrators only** or **Everyone** makes the accounts it covers set up two-step verification (a TOTP authenticator app) before they can do anything else. See [required two-step verification](accounts-and-sign-in.md#required-two-step-verification) |

The requirement is checked on every request, so it applies to a signed-in account at its next request, you included: an account it covers without two-step verification is sent to set it up at once, and an administrator who turns it on without two-step verification of their own is too. Changing it asks for your own password and MFA code, or a fresh identity-provider sign-in if your account has no password, so an administrator without two-step verification can still turn it on. It never signs anyone out, and an account that already has two-step verification is not affected.

### Password policy

A minimum length for regular users and for administrators, from 8 to 128 characters, 15 by default. It applies when a password is set or changed. See [password rules](accounts-and-sign-in.md#password-rules).

| Setting | Notes |
| --- | --- |
| Refuse passwords found in known data breaches | Off by default. When on, each new or changed password is checked against the [Have I Been Pwned](https://haveibeenpwned.com/Passwords) range service. Only the first 5 characters of the password's SHA-1 hash are sent to `api.pwnedpasswords.com`, never the password or the full hash. The check waits at most 2 seconds; if the service cannot be reached or answers with an error, the password is accepted and a warning is logged. The server needs outbound HTTPS access to that host |

### Sessions

| Setting | Range |
| ------- | ----- |
| Access token lifetime | 1 to 1440 minutes |
| Refresh token lifetime | 1 to 365 days |
| API key maximum lifetime | 1 to 3650 days, 365 by default |
| Enforce idle timeout | On or off; on by default |
| Idle timeout | 1 to 8760 hours of inactivity, 72 by default |
| Absolute timeout | 1 to 8760 hours, 720 (30 days) by default, not below the idle timeout |

The refresh token lifetime is how long a login on a device stays valid. When the absolute timeout ends a session before its refresh token expires, the client is told the earlier time. The absolute timeout always applies; the idle timeout applies only when enforced. Both are checked on every request, so a change to these settings applies to signed-in sessions at their next request, not only when they are renewed.

The idle timeout runs from the last time the session's tokens were refreshed, not from the last request: a client refreshes only when its access token has expired. So while the idle timeout is enforced, the access token lifetime must be shorter than it, and the settings are refused otherwise (for example, 60 minutes or more with a 1 hour idle timeout). Otherwise a user who is working could be signed out when the access token expires.

A session that is not used also ends when its refresh token expires (7 days by default). The defaults meet the NIST SP 800-63B reauthentication rule for AAL1: sign in again at least every 30 days. They do not meet AAL2, which asks for a new sign-in at least every 24 hours and after 1 hour of inactivity, even for accounts with MFA. To meet AAL2, set the absolute timeout to 24 hours or less and enforce an idle timeout of 1 hour or less. Users then sign in more often.

Every API key expires. A new key lasts the API key maximum lifetime unless its owner picks an earlier date, and a later date is refused. Changing the maximum does not shorten keys that already exist; lower it and review existing keys under each user's **Settings → Security**.

### Data retention

How many days **read** notifications are kept before they are deleted, from 0 to 3650. 0 keeps them forever. Unread notifications are never deleted.

**Original activity files** says how long the file each activity was imported from is kept. There are three choices:

- **Keep forever** is the default. Every original file is kept until its activity is deleted.
- **Keep for a number of days** deletes a file once it has been stored for that many days, from 1 to 3650. The days count from when Endurain stored the file, not from the activity's date, so an old activity you import today keeps its file for the full period. A file from before v0.22 counts from when the upgrade's background pass gave it a record. A file restored from a profile import counts from the import. Activities that were imported from identical file contents share one stored file, so they share its age: it is counted from when that stored file was first recorded,, and importing the same file again does not restart the count.
- **Do not keep** stores no original file after an import. The import still reads the file, so the activity is complete.

Choosing a shorter retention is not only for new imports. At the next daily run Endurain also deletes the files that are already stored and past the limit, and **Do not keep** deletes every file that is stored, with one exception: a file from before v0.22 that the upgrade's background pass has not yet given a record is not deleted by either choice, and stays until the release that removes the old file layout. The deletion cannot be undone, which is why the change asks for your own password and MFA code. The setting shows a warning while it is not **Keep forever**.

An activity whose file is gone:

- **Is not recomputed after a calculation change.** A later Endurain version that fixes how a value is computed recomputes activities from their original files. An activity without its file keeps the values it has.
- **Has no original file in the profile export.** The export carries the original files that are still kept.
- **Is still recognised when you upload the file again.** Endurain keeps the file's fingerprint with the activity, so the same file is the same activity and is not imported twice. The upload does not bring the file back. A different recording of the same effort that is a better source, for example a `.fit` of an activity you only had as a `.gpx`, recomputes the activity and keeps the new file.

Files of activities that still wait to be recomputed, such as activities imported from a profile archive, are never deleted before that finishes, so choosing a short retention does not stop the recompute. They are deleted at the next daily run after it.

How long the audit trail is kept, and whether a legal hold stops its deletion, are not on this page. They are changed through the API; see [Audit trail](../getting-started/advanced-setup.md#audit-trail). So is how long the event log and the job history are kept; see [Event log and job history retention](../getting-started/advanced-setup.md#event-log-and-job-history-retention).

### Account limits

How far back activity detail and health data are served, how much activity photos may take and whether accounts may import in bulk are not on this page either. Nothing is limited by default, and the limits are changed through the API; see [Account limits](../getting-started/advanced-setup.md#account-limits).

### Bulk import

**Import new files from the users' import folders every hour** makes Endurain import the activity files that users, or programs of theirs, put in their own [bulk import folder](importing.md#importing-the-folder-automatically) on the server, without anyone starting the import. It is off by default, because the imported files are removed from the folders.

### Activity photos

**Store activity photos as WebP** makes activity photos take less storage space. It is off by default, and a photo then keeps the format it was uploaded in.

**There is no going back.** Switching it on shows a warning, and nothing happens until you save the settings and confirm your identity. After that it cannot be switched off, and the original photo files cannot be recovered. Make a [backup](../getting-started/storage-and-backups.md) first if you may want them later.

- **New photos** are stored as WebP, whether they are uploaded or come from a Strava import.
- **Photos already stored** are converted in the background, for every user, while Endurain stays usable. The old file of a photo is deleted about an hour or two after the photo was converted, so a page that is still open keeps showing it.
- WebP loses a little quality, which is hard to see at normal size. Photos keep their dimensions.
- A photo with a side longer than 16,383 pixels, which WebP cannot hold, and a file that cannot be read as an image keep their format. A stored photo that is already WebP is left as it is.
- Photos restored from an older profile export are converted within about an hour.

### Public sharing

Public links and whether they show the owner. See [Sharing, privacy and followers](sharing-and-privacy.md#public-links).

### Privacy defaults for new accounts

The [privacy settings](sharing-and-privacy.md) each new account starts with, however it is created: by sign-up, by an administrator or by single sign-on.

| Setting | Until you change it |
| ------- | ------- |
| Default activity visibility | Private. With **Public** or **Followers**, others see the activities of a new account from its first upload on, unless its owner changes the setting |
| Hide from shared activities | Nothing is hidden, photos included |
| Let others find me in search | On |
| Show others when I complete a goal | Off |
| Show others my weekly streak | Off |

A change applies to the accounts created after it. Existing accounts keep their settings, and every user can change their own under **Settings → My profile → Privacy**. A [profile import](export-import.md) brings its own privacy settings with it.

### Maps

The tile server used for maps in the browser and for map thumbnails, its attribution and the map background colour. Read [Map tile server](../getting-started/advanced-setup.md#map-tile-server) before using a provider that needs an API key, because the URL is public and the key field is write-only.

Changing a tile setting can regenerate every activity thumbnail, and an option next to the tile settings controls whether it does. Regeneration runs in the background and can take a while on a large library. See [Background work and failure handling](../getting-started/background-work-by-module.md#activity-thumbnails).

### Reverse geocoding

Reverse geocoding turns an activity's coordinates into a city and country.

| Setting | Meaning |
| ------- | ------- |
| Service | Nominatim, Photon or Geocode Maps |
| Host | Host and optional port of the service. Empty uses the service's own host. Enter `host[:port]` only, with no scheme or path |
| Path | What comes before `/reverse` in the address of the service, such as `/v1/photon`. Empty for none |
| Use HTTPS | Whether the host is addressed over HTTPS |
| Rate limit | Requests per second for the whole server, every replica and worker together, from 0 (no throttling) to 100 |
| API key | Needed for Geocode Maps, and for a Nominatim or Photon service that asks for one. Stored encrypted and never shown again |
| API key header | The request header a Nominatim or Photon service reads the key from, such as `X-Api-Key`. Without it no key is sent. If the service expects a word before the key, enter it as part of the key, for example `Bearer <key>` with the header `Authorization` |

An API key is only sent over HTTPS, and it belongs to the server you entered it for: when you change the service, host or path, or name a header where there was none, enter the key again or remove it.

For a hosted service that speaks the Photon or Nominatim API, enter its address in parts. [ChibiGeo](https://chibigeo.com/), for example, answers at `https://app.chibigeo.com/v1/photon/reverse`: choose **Photon**, with the host `app.chibigeo.com`, the path `/v1/photon`, your API key and the header `X-Api-Key`, and set the rate limit to what your plan allows.

The public Nominatim and Photon servers expect about one request per second, so keep the rate limit at 1 if you use them, however many replicas and workers you run. When the service answers that it is busy, every process waits for the time it asks. Locations that could not be looked up, for example during a big import, are filled in later by a job that runs every hour.

To keep coordinates on your own network, run a Nominatim or Photon instance, or a server that answers in the same format, such as [GridPin](https://gridpin.dev/reverse-geocoding), which covers one country from a single file. A host on a private network is refused when you save the settings unless it is allowed, so first add it to [`SSRF_ALLOWED_HOSTS`](../getting-started/advanced-setup.md) and recreate the Endurain containers. Then enter its `host:port` in **Host** and turn off **Use HTTPS** if it serves plain HTTP.

### Login photo

The image shown on the login page. Upload a JPEG, PNG or WebP image of up to 5 MB and at least 1000 by 1000 pixels, then drag and zoom to choose the square part of it to show. It is stored as a 1000 by 1000 pixel WebP. Removing it restores the default. The photo is public because the login page needs it before anyone is signed in. See [Image personalization](../getting-started/advanced-setup.md#image-personalization).

### Email

| Setting | Meaning |
| ------- | ------- |
| Host and port | Your mail server. An empty host turns email off |
| Security | `starttls`, `ssl` or none. No encryption is allowed only for a private or loopback host, and not together with a username and password |
| Username and password | Credentials, if the server needs them. The password is write-only and stored encrypted |
| From address | The sender. If empty, the username is used. Some providers (Brevo, for example) require a verified sender that differs from the login |

Saving the email settings asks for your own password and MFA code (or a fresh identity-provider sign-in if your account has no password), because a mail server you point Endurain at receives every password-reset link.

Use **Send test email** to check the settings: it sends a message to you straight away and shows the failure reason if it cannot. Email is used for sign-up verification, approval notices, password resets and the invitation an administrator's new account without a password sends. Without it those flows cannot send mail; see [Accounts, sign-up and password reset](accounts-and-sign-in.md).

When several replicas run, the email and geocoding settings are cached for a few seconds in each process, so a change reaches every replica quickly but not instantly.

### Server logs

A viewer of the newest application log records, with a minimum level, text search, download and clear. Clearing deletes the log file and its rotated backups, so it asks for your own password and MFA code (or a fresh identity-provider sign-in). It is available only when a single process writes the log file, so it is hidden on the public demo and on multi-process deployments, where logs belong in your platform's log collection. See [Monitoring](../getting-started/monitoring.md).
