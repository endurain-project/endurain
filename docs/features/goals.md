# Goals

A goal is a target for a period, such as "run 40 km every week" or "ride 4 times a month". Endurain measures it against your activities and shows how far along you are. Manage goals under **Settings → My goals and streak**; progress also appears on your profile page.

## What a goal is made of

| Part | Choices |
| ---- | ------- |
| Interval | Daily, weekly, monthly or yearly |
| Activity group | Run, bike, swim, walk, strength or cardio |
| Metric | Calories, number of activities, distance, elevation gain or duration |
| Target | A number for the chosen metric |

You can have several goals, for example a weekly distance goal and a monthly activities goal for the same group.

## Which activities count

Each group counts a set of [activity types](../integrate/supported-types.md):

| Group | Counts |
| ----- | ------ |
| Run | Run, trail run, virtual run, track run, treadmill run |
| Bike | Road, gravel, MTB, virtual, commuting, mixed surface, indoor, e-bike and e-mountain bike rides |
| Swim | Indoor and open water swimming |
| Walk | Walk, indoor walk, hike, mountaineering and snow shoeing |
| Strength | General workout and strength training |
| Cardio | Crossfit, cardio training, HIIT and jump rope |

An activity you [hid from everyone](activities.md#visibility-and-hiding-details) does not count.

## How progress is measured

Progress is the total of the metric over the current period divided by the target, rounded down and capped at 100 %, so 100 % always means you reached the target.

- **Calories, distance, elevation gain:** the sum over the period.
- **Number of activities:** the count.
- **Duration:** the sum of the activities' elapsed time, which includes pauses.

The period follows your calendar:

```mermaid
flowchart LR
    T[Your today, in your timezone] --> I{Interval}
    I -- daily --> D[Today]
    I -- weekly --> W[From your first day of the week]
    I -- monthly --> M[Calendar month]
    I -- yearly --> Y[Calendar year]
```

Both the day and the start of the week come from your profile: the **timezone** and the **first day of the week**. Weekly goals reset on that day, and daily goals roll over at your midnight, not the server's.

Distance and elevation targets are entered in your units (km or miles, metres or feet) and stored in whole metres. Swim distances are entered in metres or yards instead of km or miles.

## When an activity completes a goal

The activity that brings the period's total to the target says so in a banner on its card in the feed and at the top of its page. A period has one such activity per goal, counted in the order the activities started. An activity that completes several goals names the one with the longest period and how many more there are, and a multisport activity shows the goals its legs completed.

The banner is worked out from your activities and goals each time it is shown, so it follows every change:

- Delete, hide or edit an activity, or change its type, and the banner moves to the activity that now reaches the target, or goes away when none does.
- Import an older activity and the target can be reached earlier.
- Change a goal's target and past periods are measured against the new one. Delete the goal and its banners go too.

Periods that ended before you created the goal show no banner.

Only you see these banners, unless you [share them](sharing-and-privacy.md#completed-goals).

## Weekly streak

The weekly streak counts how many weeks in a row you reached your weekly target, in active days or in activities. It is off until you turn it on. Then it appears on Home, on the Summary page and on your profile page, with your longest streak, this week day by day and the last 12 weeks. On a phone, Home shows the streak and this week only. Only you see it, unless you [share it](sharing-and-privacy.md#weekly-streak).

Set it up under **Settings → My goals and streak**:

| Setting | Choices | At the start |
| ------- | ------- | ------------ |
| Track my weekly streak | On or off | Off |
| What counts | Active days, or activities | Active days |
| Active days or activities per week | 1 to 7 days, or 1 to 21 activities | 1 |
| Activity types that count | Every type, or the ones you choose | Every type |

- **Active days:** the days with at least one activity. Two runs on Monday are one active day.
- **Activities:** every activity, also several on a day. Two runs on Monday are two activities.

A multisport activity counts for its own type and for the types of its legs, and always as one activity. An activity you [hid from everyone](activities.md#visibility-and-hiding-details) does not count.

The current week joins the streak as soon as it reaches your target. Until then your streak stands as it was at the end of last week; it ends only when the week is over.

The ring around the flame fills as you get closer to the target. Each day with an activity that counts shows the icon and colour of its sport, of the latest one when there are several, with their number.

Your streak shows as at risk once you need every day the week has left: today, unless you were active already, and the days after it. With a target of 3 and nothing done yet, a week that starts on Monday is at risk from Friday.

### Which day and which week

- **Day:** an activity counts on the date it started, in the activity's own timezone, or UTC when it has none.
- **Week:** weeks start on the **first day of the week** of your profile, and a new one begins at midnight in the **timezone** of your profile.

### When past weeks change

The streak is worked out from your activities each time it is shown, so it follows every change: an imported, edited or deleted activity, another target, a change between days and activities, or other activity types. Your current and longest streaks can go up or down.

Changing the first day of the week regroups past weeks too. Say you aim for 3 active days and were active on a Saturday, the Sunday after it and the Monday after that:

| First day of the week | Weeks | Result |
| --------------------- | ----- | ------ |
| Saturday | All three days are in one week | The week reaches the target |
| Monday | Saturday and Sunday end one week, Monday starts the next | Neither week reaches the target |

Changing it back brings the first result back.

### Turning it off

Turn off **Track my weekly streak** and the streak disappears everywhere, also for people you share it with. Your target and activity types are kept, and turning it on again counts your past weeks too.
