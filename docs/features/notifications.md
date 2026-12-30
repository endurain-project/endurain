# Notifications

Notifications tell you that something happened that you did not do yourself on the page you are looking at. They appear in the bell menu in the navigation bar, with a count of the unread ones.

## What you are notified about

| Notification | Who gets it | When |
| ------------ | ----------- | ---- |
| New activity | The activity's owner | An activity has been imported, uploaded or synced and stored |
| New personal record | The activity's owner | An activity you uploaded, synced or added beat one of your [records](activities.md#records-and-best-efforts). One notification covers all the records it beat. Your first effort for a record sends none, nor does an activity done more than 7 days ago or one from a bulk import |
| New follower request | The user being followed | Someone asked to follow you |
| Follower request accepted | The user who asked | Someone accepted your request |
| Garmin Connect disconnected | The account owner | Garmin Connect rejected your stored login or personal API key during a sync, for example because the key expired or was deleted. Endurain unlinked the account, and you must [connect it again](integrations.md#garmin-connect) |
| Strava disconnected | The account owner | Strava rejected your stored token during a sync. Endurain unlinked the account, and you must connect it again. Your Strava client credentials stay. If you withdrew Endurain's access on Strava, the notice also gives the day your Strava-synced activities and gear will be deleted unless you [connect again](integrations.md#when-you-revoke-access-on-strava) |
| Strava data deleted | The account owner | Your Strava-synced activities and gear were deleted because you withdrew Endurain's access on Strava and did not connect again in time |
| Sync finished | The account owner | A sync of a date range you started ended: Garmin Connect or Strava activities, or Garmin Connect health data. The notice names the provider, the range and whether it succeeded or failed. The health data fetched after you connect sends one too. The hourly sync and the pull of the last days of health data send none |
| Import finished, or Import failed | The account owner | A bulk import ended: a ZIP, a folder on the server, a Strava or Garmin export, or an [automatic import of your folder](importing.md#importing-the-folder-automatically). The notice says how many files were imported, already present and failed, or why the import failed. The activities it imported send no notification of their own |
| Identity provider linked | The account owner | An identity provider was linked to your account |
| Account security changed | The account owner | Your password was changed, reset by an emailed link or set by an administrator; two-step verification was turned on or off; new backup codes were generated; your username was changed; a backup code was used (the notice says how many are left); an API key was created; an administrator revoked your API keys, reset your two-step verification or required a password change; an identity provider was unlinked; repeated wrong passwords or two-step verification codes locked the account; a refresh token that had already been used was presented again and ended one of your sessions; repeated wrong confirmations of a sensitive change ended one of your sessions or locked confirming sensitive changes; or an administrator changed your access type or deactivated your account. See [Security notifications](accounts-and-sign-in.md#security-notifications) |
| Like on your activity | The activity's owner | Someone liked one of your activities |
| Comment on your activity | The activity's owner | Someone commented on one of your activities |
| Sign-in from a new device | The account owner | You signed in from a browser or app that was not seen before. The first device of an account created in the last 24 hours does not send it; any other first device does |
| User promoted to administrator | Every other active administrator | An administrator gave a user administrator access, by changing their access type or by creating an administrator account. The notice names the user |
| Sign-up waiting for approval | Every administrator | A new user verified their email, or signed up with email verification off, and needs [approval](user-management.md#approving-sign-ups). It is created only when [email](server-settings.md#email) is configured |

If someone withdraws a follow request, the "new follower request" notification it left behind is removed.

While you have an unread like notification from someone about an activity, their liking it again (after removing the like) adds no notification, and while you have an unread comment notification from them about it, their further comments add none. Likes and comments are kept apart: an unread like notification does not hold back a comment notification, nor the other way round. Removing a like or deleting a comment does not remove the notification, which never contains the comment text. Blocking someone removes the likes and comment notifications between you.

## Reading and clearing

Open a notification to mark it read, or mark them all read from the menu. Read notifications are deleted after the **read notification retention** period, 90 days by default. Unread ones are never deleted. An administrator can change the period, or set it to 0 to keep read notifications forever, in **Settings → Server settings → Data retention**.

## How they reach you

A notification is first saved, and then a small message tells your open browser tab to fetch the list again.

```mermaid
sequenceDiagram
    participant E as Event (activity stored, follow request, ...)
    participant S as Server
    participant DB as Database
    participant B as Your browser
    E->>S: Something happened
    S->>DB: Save the notification
    S-->>B: Live hint over the WebSocket
    B->>S: Fetch notifications
    S-->>B: The list
    Note over B: The unread count is also polled every 5 minutes (every minute without a connection), and the list is refetched when the connection returns
```

The live message is only a hint and is allowed to be lost. The saved notification is the record, so a missed hint delays the bell by at most 5 minutes while the connection is open, and a minute without it. For the message format see [Realtime updates](../integrate/realtime.md).

A notification is created at most once per event. If the event is delivered twice, for example after a restart, you do not get a duplicate.

Notifications are created in the background after the event. On a busy server they can arrive a few seconds late, and if a notification is dropped under load it is not recreated. See [Background work and failure handling](../getting-started/background-work-by-module.md#notifications).
