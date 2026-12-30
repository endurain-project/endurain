# Exporting and importing your data

You can download a copy of your data and restore it later, on the same server or on another one. This is useful for backups, for moving to a new instance, and for keeping your own archive.

Open **Settings → My profile** and find the **Your data** card. It has an **Export data** and an **Import data** button.

## Export

Export asks you to confirm your identity first: enter your password (or sign in again with your identity provider if your account has no password) and, when MFA is on, an MFA code. This keeps a stolen session from taking your data. Export then builds a ZIP archive named `user_<your id>_export.zip` in the background, so you can leave the page while it runs. When it is ready a **Download export** button appears, and the archive stays available for two hours. The archive contains:

- your profile, privacy settings, goals, weekly streak settings, default gear and integration settings
- gear and gear components
- activities with their laps, sets, streams, workout steps and other detail, and the app each was uploaded with
- the original activity files that are still kept (an administrator can remove them after a number of days or not keep them, see [Data retention](server-settings.md#data-retention)) and activity media
- weight, sleep, steps, water, fasting and bowel movement records, and health targets
- the [sources of your health data](health.md#data-sources) with their names, but not their API keys or their order
- your [training thresholds](training.md), including the ones detected from your activities, and the sports you measure by heart rate first
- your [training zones](training.md#zones): the sets you saved, not the defaults
- the comments you wrote and the likes you gave, on any activity, including other people's. They are never other users' comments or likes, and an import skips them (see below)
- your profile photo

The archive does **not** include your password, MFA configuration, or other security settings. It also does not include your account's access level or status, so importing cannot be used to change them.

!!! note
    Large accounts take a while to export. If the server runs low on memory or the export takes too long, it stops with an error instead of producing a broken archive.

## Import

Choose **Import data** and select a `.zip` archive created by an export. An account that an administrator does not let [import in bulk](../getting-started/advanced-setup.md#account-limits) is refused. An archive exported from a different account is refused (`wrong_account`): the archive's username or email must match your account's, and nothing is imported. An archive imports only in the Endurain release that exported it, such as v2027.1: one exported by an older release is refused (`older_version`), and so is one exported by a newer release (`newer_version`) until you update this server, before anything is imported. After an upgrade, export again. The import:

- **adds** the data to your current account. It does not replace or delete what you already have.
- creates new gear and activities, and relinks activities to the imported gear.
- adds the sources of your health data. The source of an app that signs in goes on as before once you sign in to the app. The source of an API key arrives without one, so choose a key under **Health → Sources** if it goes on writing. The order of the sources is not in the archive: a new account starts with the default one.
- adds health records. Weight, steps, sleep and water replace the record of the same source and date; fasting sessions and bowel movements you already have at the same time are skipped.
- updates your profile fields, goals, weekly streak settings and privacy settings from the archive.
- replaces your default gear with that of the archive. An activity type the archive has no default gear for is left without one.
- adds your training thresholds. One you already have for the same threshold, sport and start date is skipped. Detected thresholds in the archive are not imported: they are detected again from the activities. A threshold you enter replaces the detected ones it overrides.
- replaces the sports you measure by heart rate first with those of the archive, when it has them.
- adds your training zones. A set you already have for the same kind and sport is skipped, and so is one this version would refuse.
- sets the Strava and Garmin Connect gear sync settings from the archive only for an integration that is connected when the import runs, since disconnecting clears that setting. Connect the integration before importing to restore the setting. **Retrieve gear** does not restore it: it turns gear sync on, whatever the archive says.
- skips your comments and likes: they point at other people's activities and users, so they stay in the archive as a record only and an import never recreates them.
- finishes with a count of what was imported. An archive with nothing importable is rejected with an error.

Because an import cannot be undone, back up your database first if you are unsure. See [Updates and backups](../getting-started/operations.md).

### Limits

Whatever the machine, an archive can be at most 500 MB, 8 GB once uncompressed, and hold at most 100,000 files. The other limits depend on the memory available when the import starts, so a larger machine accepts more activities and has more time.

| Available memory | Maximum activities | Time limit |
| ---------------- | ------------------ | ---------- |
| More than 2 GB | 20,000 | 2 hours |
| More than 1 GB | 10,000 | 1 hour |
| 1 GB or less | 5,000 | 30 minutes |

An archive over the limit, a corrupt ZIP or a file that is not an Endurain export is refused with an explanation. To move more activities than the limit allows, use a [bulk import](importing.md) of the original files instead.
