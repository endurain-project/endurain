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

## Values are dated

Each value has a start date. It applies from that day until you record a newer one. Recording a new FTP today does not change the FTP your older activities were measured against, because they fall before the new start date. A value cannot start in the future.

If no value was in force on the day of an activity, the value with the earliest start date is used for it. A single maximum heart rate for all sports that you enter once therefore applies to all your activities.

## Heart-rate zones

Heart-rate zones use your maximum heart rate. The boundaries are 60, 70, 80 and 90 % of it, and each activity uses the value in force on its day and for its sport. See [Activities](activities.md#heart-rate-zones).

## When you enter nothing

Endurain fills in what it can, and the Training page shows where each value came from: entered, measured or estimated.

- **Resting heart rate** is the median of the resting heart rate from your [sleep](health.md) over the last 14 days. It needs at least 3 nights with one.
- **Maximum heart rate** is 220 minus your age on the day it is used. It needs your birthdate in your profile.

Other thresholds have no fallback. A value you enter always wins. Delete your entries to go back to the measured or estimated value.

Your thresholds are part of your [data export](export-import.md). For the API, see [Training thresholds](../integrate/training.md).
