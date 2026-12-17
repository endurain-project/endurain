# Training thresholds

A threshold is a value that marks a limit of your effort, such as the heart rate you can hold for an hour or the power you can sustain. Endurain stores them on the **Training** page, in the main menu. The values give your activities their heart-rate zones.

## What you can record

| Threshold | Meaning | Unit | Sports |
| --------- | ------- | ---- | ------ |
| Maximum heart rate | The highest heart rate you reach | bpm | All sports, or one |
| Resting heart rate | Your heart rate at rest | bpm | All sports |
| Threshold heart rate | Lactate threshold heart rate (LTHR) | bpm | All sports, or one |
| FTP | Functional threshold power | W | One sport |
| Threshold pace | The pace you hold at threshold | per km or per mile; per 500 m for rowing and stand-up paddling | One sport, but not swimming |
| CSS | Critical swim speed | per 100 m or per 100 yd | Swimming |

A value for all sports applies to every sport on the days when that sport has no value of its own in force. A value for one sport applies to that sport only, from its start date.

A value you enter for all sports also overrides the values Endurain detected for one sport, from its start date on: once your threshold heart rate for all sports is in force, a detected running threshold heart rate no longer applies to your runs. The detected values before that date still apply.

## Values are dated

Each value has a start date. It applies from that day until you record a newer one. Recording a new FTP today does not change the FTP your older activities were measured against, because they fall before the new start date. A value cannot start in the future.

If no value was in force on the day of an activity, the value with the earliest start date is used for it. A single maximum heart rate for all sports that you enter once therefore applies to all your activities.

## Heart-rate zones

Heart-rate zones use your maximum heart rate. The boundaries are 60, 70, 80 and 90 % of it, and each activity uses the value in force on its day and for its sport. See [Activities](activities.md#heart-rate-zones).

## When you enter nothing

Endurain fills in what it can, and the Training page shows where each value came from: entered, detected, measured or estimated.

- **Detected** values come from your activities (see [Detected from your activities](#detected-from-your-activities)).
- **Resting heart rate** is the median of the resting heart rate from your [sleep](health.md) over the last 14 days. It needs at least 3 nights with one.
- **Maximum heart rate** is 220 minus your age on the day it is used. It needs your birthdate in your profile.

Critical swim speed (CSS) has no fallback: it stays manual only. A value you enter always wins. Delete your entries to go back to the detected, measured or estimated value.

## Detected from your activities

Endurain reads your activities and records the best value they show for these thresholds. You do not have to do anything.

| Threshold | Sports | Detected as |
| --------- | ------ | ----------- |
| Maximum heart rate | All sports | The best mean heart rate over 5 seconds, from every activity except a multisport transition, once it is above the 220 minus age estimate on that day (when your birthdate is set) |
| Threshold heart rate | Running and cycling | The higher of the best 60-minute mean heart rate and 95 % of the best 20-minute one |
| FTP | Cycling and running | The higher of the best 60-minute normalized power and 95 % of the best 20-minute mean power |
| Threshold pace | Running | The best 45-minute mean pace |

- **A value only goes up by itself.** An activity records a value only when it beats the value in use on its day. For threshold pace that means a faster pace. Each increase starts on the day of the activity. If several activities on one day improve the value, the best one is kept.
- **Pauses and dropouts are left out.** A window never runs across a pause, and a heart rate of 0 counts as a lost reading, not as a value. A value outside the accepted range (see the bounds in [Training thresholds](../integrate/training.md#what-a-threshold-is)) is ignored.
- **Your own value resets the baseline.** A value you enter is in use from its date, higher or lower than the detected one, and later activities raise it again only when they beat it. Enter a lower value after a break, and your progression from there is detected. A value for a sport is the baseline of that sport; a value for all sports is the baseline of a sport that has no value of its own. On the day you enter a value, yours counts and that day's activities do not. Recording or moving a value you enter deletes the detected values on or after its date, and detection runs again in the background when you record, change or delete one of your values.
- **You cannot edit or delete a detected value.** Record your own value instead, with the date from which it should apply.
- **The history shows what set each increase.** Each detected value in the history on the Training page links to the activity that set it.

### Limits

- A false high stays. If a sensor gave a wrong reading, for example an optical sensor that locked on your cadence, the detected value stays high and later activities cannot lower it. Record your own value from that date to correct it.
- Detection runs in the background. It starts shortly after an activity is imported or you change your birthdate, and a daily pass catches what that missed, so a new value can take a little while to appear.
- After you upgrade to v0.23, Endurain analyses your existing activities in the background, so detected values for your past activities appear gradually.

Your thresholds are part of your [data export](export-import.md). For the API, see [Training thresholds](../integrate/training.md).
