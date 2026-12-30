# Sharing, privacy and followers

Endurain is private by default: new activities are Private until you choose otherwise, unless your administrator chose [other defaults for new accounts](server-settings.md#privacy-defaults-for-new-accounts). There is no public profile page. Other signed-in users on your server see only your name, username, city and photo, and anonymous visitors of a [public link](#public-links) at most your name and photo, plus the activities you made visible to them, in the ways described here.

## Who can see an activity

Every activity has a **visibility**:

| Visibility | Who sees it |
| ---------- | ----------- |
| Public | Every signed-in user on this server, including on your profile's activity list and stats, and anyone with a link, even without signing in, when the administrator has enabled public links (see below). |
| Followers | You and the users whose follow request you accepted. |
| Private | Only you. |

Set the default for new activities in **Settings → My profile → Privacy → Default activity visibility**. It is Private for new accounts, unless your administrator chose another default. It applies to new activities only. To change the activities you already have, use **Existing activities visibility**, which updates every activity in your account after a confirmation. You can also change one activity from its edit dialog.

## Hiding details

For activities that others can see, you can hide individual details: start time, location, map, heart rate, power, cadence, elevation, speed, pace, laps, workout sets, steps and climbs, gear, photos, and calories. Hiding speed or pace hides both, because either gives the other away, and others then see the charts against time instead of distance, since the distance at each moment gives the speed away too. Laps then show no distance, time, start time, step length or vertical movement, for the same reason. Calories are shown unless you hide them; an estimated figure is worked out from your weight, so it can let others guess it. When the figure was estimated from power or heart rate, hiding that also hides the calories, which would give it away. Hiding cadence also hides the cycle count and, in laps, the step length and vertical movement, for the same reason. The lengths of a pool swim are hidden with its laps, their times with speed or pace and their strokes with cadence; the SWOLF is hidden with any of these three, as it adds the time and the strokes up. Set your defaults under **Hide from shared activities** in your privacy settings. New activities, including imported ones, get these defaults. Each activity can override them in its edit dialog under **Hide from others**.

Hidden details are removed from what followers and public viewers receive. This includes the targets of a planned workout's steps: hiding heart rate also hides the heart rate a step aimed for. The names and notes of steps are text and stay visible unless you hide workout sets, steps and climbs. Hiding the start time also hides the activity's end time and its created and updated times, which would place the start within minutes. Hiding the location also hides the activity's time zone, so times are then shown in the viewer's own zone. Ids that tie an activity to a provider account (Garmin Connect, Strava) and the record of how it was imported are never shown to others, whatever you hide. You always see your own activities in full.

Everyone who can open an activity sees its photos, also through a public link, unless you hide them. Hiding the map or the location also hides where each photo was taken, and hiding the start time also hides when. What a photo shows can still give a place away.

Before v2027.1 only you saw your photos. The upgrade keeps it that way: **Photos** is switched on under **Hide from shared activities** for every account that existed, and under **Hide from others** for every activity already stored. To share the photos of new activities, switch it off in your privacy settings. To share those of an older activity, switch it off in the activity's edit dialog.

Hiding speed or pace does not stop others from working out the average. The activity's distance and moving time stay visible, and its average speed and pace follow from them. The route gives the same figures too, unless you also hide the map.

In the following feed, activities are listed newest first by start time. An activity whose start time is hidden is placed by the time it was added to Endurain instead, so the feed does not show when it started. Activities that share a position are ordered by their id.

An activity can also be hidden from everyone with **Hide this activity from everyone**. You can switch it on or off in the activity's edit dialog. A hidden activity also stops counting in your own week, month and summary totals, goals, records, training load, detected thresholds and heatmap; see [Changing an activity](activities.md#changing-an-activity).

## Records and best efforts

Signed-in users can see your [records and best efforts](activities.md#records-and-best-efforts), taken only from the activities of yours that they can see. Public links show none of them.

- An activity they cannot see does not count for them, and the next best takes its place. That includes an activity whose data comes only from the Strava API, which only you may see.
- An activity hidden from everyone counts for nobody, you included.
- Hiding speed or pace takes the activity out of the fastest times others see. Hiding power takes it out of the power records, and hiding elevation out of most elevation. On the activity's own page they still see the distance or the length of the window, without the time, the power or where in the activity it was. Hiding the map leaves out the marks on it.
- Hiding the start time keeps the record but not its date, and leaves the activity out of the list of all efforts for a record and out of the places below.
- The place an effort took, on the activity and in the feed, is counted for each person among the efforts they can see. A run that is your second best can be shown as your best to someone who cannot see the faster one, and nothing tells them that there is one.

## Completed goals

Your [goals](goals.md) are private. Switch on **Show others when I complete a goal** in your privacy settings to let signed-in users who can see an activity also see [which goal it completed](goals.md#when-an-activity-completes-a-goal). It is off by default. Others see the period, the activity group and the metric, never the target, your total or your progress. Public links never show it.

Goals are counted for each person among the activities of yours that they can see, so the banner can be on a later activity for them than for you, or on none, and nothing tells them that there is more to see. Activities that hide their start time do not count for them, nor do those that hide calories or elevation towards a goal for that metric.

## Weekly streak

Your [weekly streak](goals.md#weekly-streak) is private. Switch on **Show others my weekly streak** in your privacy settings to let signed-in users who open your profile see it. It is off by default, and shows nothing while you do not track a streak. They see your weekly target and the days of this week you were active on with it, but not which activity types you count.

The streak is counted for each person among the activities of yours that they can see, so it can be shorter for them than for you. Activities that hide their start time do not count for them, and their days show as days without an activity.

## The heatmap

On the heatmap, any signed-in user can choose **Everyone I can see**, which adds up their own routes and the ones other people let them see. An activity of yours counts there for the people its visibility lets see it: everyone on the server for a public one, your accepted followers for a followers-only one. The map shows how many activities pass a place, never whose they are.

Your activity is left out of other people's heatmaps when:

- it is private or hidden from everyone,
- its map is hidden,
- its start time is hidden and they filter by date, because the filter would give the date away,
- its data comes only from the Strava API, which only you may see,
- your account is inactive or awaiting approval.

Blocking someone removes the follow between you, so your followers-only activities no longer count for them. Your public activities still do, because every signed-in user can see those.

!!! warning
    The heatmap lets people find a public route by its place, without knowing you or opening your profile. Routes are drawn from their first to their last point, so on a quiet street one activity can point to where you live. Hide the map of an activity, or make it private, if its route starts somewhere you want to keep to yourself.

## Finding people

Signed-in users find each other by username in **Search**. A search by part of a username needs at least 3 characters, a lookup of one exact username has no minimum length, and there is no way to list every user without one of the two. It shows one page of matches, sized by the server's records-per-page setting. Switch off **Let others find me in search** in your privacy settings to stay out of the results; it is on by default. Your profile can still be opened from a direct link, and the activities you made visible still follow the table above. Inactive accounts and accounts awaiting approval are never listed or shown.

## Public links

Public links are controlled by an administrator in **Settings → Server settings → Public sharing**:

- **Enable public shareable links:** off by default. When on, anyone with the link to a *public* activity can view it without signing in.
- **Show user info on public links:** when on, the link also shows the owner's name and profile photo. That is all an anonymous visitor learns about the owner: never the username, city or account id. When off, the link shows nothing about the owner.

An activity is served to anonymous visitors only if all of these hold: public links are enabled, the activity's visibility is public, and the activity is not hidden. Its laps, sets, streams, workout steps and photos are served only if those details are not hidden. For anyone who may not see an activity, Endurain answers as if it did not exist, so nobody can find out which activity ids exist. A shared link names the activity by a random id that cannot be guessed.

!!! warning
    Anyone who has a public link can open it and pass it on. Treat a public activity as published.

## Followers

Following is by request:

1. A user requests to follow you. You get a notification.
2. You accept or reject the request. Until you accept, the request is pending and they see nothing extra.
3. Accepted followers can see your activities with visibility Followers or Public, with your hidden details removed.

You can block a user from their profile or from **Settings → My profile → Blocked users**: they can no longer ask to follow you, every follow between you is removed and they are not told. After you decline a follow request, the same person cannot ask again for 7 days. You can remove a follower at any time. Your follower and following lists are visible only to you and to your accepted followers, and nobody else can list them.

## Likes and comments

Signed-in users can like an activity and comment on it.

- Anyone signed in who can see an activity can like and comment on it. You cannot like your own activity, but you can comment on it, for example to reply.
- A multisport activity is liked and commented on as a whole: its legs have no likes or comments of their own.
- Likes and comments on activities that are later grouped into a multisport activity, for example when you import a multisport recording of activities you had stored on their own, move to the multisport activity. A person who liked several of them keeps one like, the earliest. The same holds when Endurain merges an activity into another of the same effort recorded twice: its likes and comments move to the activity that stays, and the like and comment notifications you got about it now point to that activity.
- A comment shows your name and photo to everyone who can see the activity. If the owner later widens its visibility, for example from Followers to Public, the comments become visible to the wider audience too.
- Only the activity's owner and the owner's accepted followers can see who liked. Everyone else who can see the activity sees the count and whether they liked it themselves, but not the list of who liked, not even their own place in it. The photos of the most recent likers that cards show next to the like count follow the same rule: only the people who may list the likers see them.
- Likes and comments by accounts that are inactive or awaiting approval are not shown, but they stay in the like and comment counts for as long as the account stays so.
- Blocking someone, in either direction, stops new likes and comments between you and deletes the existing ones, with the notifications they caused. They are not told, but may notice. Unblocking does not bring them back. A block covers only the two people's own activities: on a third person's activity, both still see each other's comments.
- Public links show no likes or comments.
- If you lose access to an activity, because you no longer follow its owner or it became private, your comments on it stay. You can no longer list them, and deleting your account removes them.
- You can delete your own comments, and the owner of an activity can delete any comment on it. An administrator can also list and delete the comments any user wrote, after confirming with their own password or identity provider, and the deletion is recorded in the audit trail without the comment's text. A comment cannot be edited, and one person can leave at most 50 comments on one activity.
- On a server with open sign-up, any account can comment on your public activities. Block someone to stop them.
- The time of each like and comment is visible to the people who can see it, even on an activity whose start time is hidden.
- Comments are plain text. [The export](export-import.md) holds the comments you wrote and the likes you gave, never other people's; an import skips them.

## For administrators

- Public links are off until you enable them in server settings. Review the "user info" option before turning it on.
- Sign-up approval, email verification and password rules are in the same settings page.
- Users can export their own data; see [Exporting and importing your data](export-import.md).
