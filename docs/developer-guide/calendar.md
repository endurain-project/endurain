# Calendar

The calendar (`frontend/src/features/calendar/`) shows a month of the user's own activities with their training and health metrics, day by day, and the totals of each week. This page explains what belongs on it, so that a new feature is added to it, or left out on purpose.

## What a new feature decides

Before building a feature that stores or calculates something with a date, decide which of these it is, and say so with the approach:

| The feature adds | On the calendar |
| ---------------- | --------------- |
| One value per day about the user's body, training or habits, such as a recovery score | A day metric |
| Something the user did or planned at a moment, such as a planned workout | An entry in the day, next to the activities. Agree the design first: a day has room for three lines |
| A detail of one activity, such as a new chart | Nothing: the day links to the activity |
| A value of a period or of the whole history, such as a goal or a record | Nothing |
| Data of other people, or about the server | Nothing: the calendar is the user's own |

## Adding a day metric

1. Serve the values by day from a read that takes `start_date` and `end_date`, one value per day, in one request for the whole month. A health metric does so with its `/chart` route.
2. Add an entry to `DAY_METRICS` in `dayMetrics.ts`. The day cells, the week totals, the day panel and the metric picker all follow that list.
3. When the values come from a new read, add it to `DayMetricSource` and read it in `useDayMetricValues`.
4. Name the read and the metric in `ON_THE_CALENDAR` in `frontend/src/__tests__/calendarCoverage.spec.ts`.
5. Mention the metric in the Calendar entry of `docs/features/activities.md`.

Each entry decides:

| Field | How to choose |
| ----- | ------------- |
| `week` | `sum` for what adds up (load, steps), `last` for a running state (fitness, form), `average` for the rest |
| `optIn` | `true` for what a user may not want on a screen others can see, such as fasting and bowel movements. It is neither read nor shown until the user picks it |
| `format` | The value and its unit apart, because a day has no room for the unit |

The metrics shown by default are `DEFAULT_SHOWN` in `useCalendarMetrics.ts`. A new metric does not join them without approval. The choice is stored on the device, not in the account.

## Days that are not served

An [account limit](account-limits.md) can leave days out of a metric. Such a day is shown as locked, never as empty, and the day panel says how many days are available. A week that has a locked day shows no total for that metric. A new source sets `locked` in `useDayMetricValues` when it follows a limit. While the limits cannot be read, the health metrics count as not loaded, because a missing day could be a locked one.

## What the test catches

`calendarCoverage.spec.ts` lists every read of the API that takes a `start_date`. A new one fails the test until it is either in `ON_THE_CALENDAR`, with the metrics it feeds, or in `LEFT_OUT`, with the reason. A feature whose reads take no dates is not caught, so the decision above is made for every feature, not only when the test fails.
