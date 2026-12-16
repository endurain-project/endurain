# Training

The **Training** page, in the main menu, holds your training thresholds and shows your training load, fitness, fatigue and form.

## Training thresholds

A threshold is a value that marks a limit of your effort, such as the heart rate you can hold for an hour or the power you can sustain. Endurain stores them on the Training page. The values give your activities their heart-rate zones and their training load.

### What you can record

| Threshold | Meaning | Unit | Sports |
| --------- | ------- | ---- | ------ |
| Maximum heart rate | The highest heart rate you reach | bpm | All sports, or one |
| Resting heart rate | Your heart rate at rest | bpm | All sports |
| Threshold heart rate | Lactate threshold heart rate (LTHR) | bpm | All sports, or one |
| FTP | Functional threshold power | W | One sport |
| Threshold pace | The pace you hold at threshold | per km or per mile; per 500 m for rowing and stand-up paddling | One sport, but not swimming |
| CSS | Critical swim speed | per 100 m or per 100 yd | Swimming |

A value for all sports applies to every sport on the days when that sport has no value of its own in force. A value for one sport applies to that sport only, from its start date.

### Values are dated

Each value has a start date. It applies from that day until you record a newer one. Recording a new FTP today does not change the FTP your older activities were measured against, because they fall before the new start date. A value cannot start in the future.

If no value was in force on the day of an activity, the value with the earliest start date is used for it. A single maximum heart rate for all sports that you enter once therefore applies to all your activities.

### Heart-rate zones

Heart-rate zones use your maximum heart rate. The boundaries are 60, 70, 80 and 90 % of it, and each activity uses the value in force on its day and for its sport. See [Activities](activities.md#heart-rate-zones).

### When you enter nothing

Endurain fills in what it can, and the Training page shows where each value came from: entered, measured or estimated.

- **Resting heart rate** is the median of the resting heart rate from your [sleep](health.md) over the last 14 days. It needs at least 3 nights with one.
- **Maximum heart rate** is 220 minus your age on the day it is used. It needs your birthdate in your profile.

Other thresholds have no fallback. A value you enter always wins. Delete your entries to go back to the measured or estimated value.

Your thresholds are part of your [data export](export-import.md).

## Training load

Training load says how much an activity asked of you. Every activity gets a number on one scale: **one hour at your threshold is 100**. Half an hour at threshold is 50, and two hours at threshold is 200. Easier work gives less per hour and harder work gives more, so a short hard session can outweigh a longer easy one. The loads of the activities of one day add up to the load of the day.

Endurain measures an activity by the first method that has both the data and your thresholds for it:

1. **Power.** Normalized power against your FTP. The load is the hours times the square of (normalized power over FTP), times 100. It needs a sport on the activity, because FTP is entered per sport.
2. **Swimming.** Swim speed (distance over time) against your critical swim speed. The intensity is cubed instead of squared, because water resistance grows faster than speed.
3. **Pace.** Speed against your threshold pace, in the same way as power: hours times the square of (speed over threshold speed), times 100. Running, walking and hiking use a speed adjusted for the slope, so a climb counts for more than the same pace on the flat; other sports use distance over time.
4. **Heart rate.** A heart-rate stress score in the style of HRSS. Each second counts more the closer your heart rate is to your maximum, using your resting and maximum heart rate, and the total is scaled so that an hour at your threshold heart rate is 100. The weighting differs slightly for women, using the gender in your profile, and is the same for everyone else.

A multisport activity has the sum of the loads of its legs.

The page of each of your activities shows its load, the method and the threshold it used, and what is missing when it has no load. An activity has no load when none of the methods that its data allows has the thresholds it needs. Enter the missing thresholds and the load appears.

## Fitness, fatigue and form

From the daily loads, Endurain draws three lines. A day without activity has a load of 0.

| Line | What it is |
| ---- | ---------- |
| Fitness | An average of your daily load over about 42 days. It rises slowly with steady training and falls slowly when you rest |
| Fatigue | An average of your daily load over about 7 days. It reacts fast to a hard week |
| Form | Fitness minus fatigue, both of the **previous day**. Positive means you are fresher than your recent training; negative means you are carrying fatigue |

Fitness and fatigue are calculated from your first activity with a load, not from the start of the window you look at, so a window shows the same values as the full history would. A window can span up to 1096 days and defaults to the last 90.

## What you need to enter

Endurain needs these thresholds for each method. A method is tried in this order, so with a power meter and an FTP you get the power load, and without them the next method that can be measured.

| Method | Thresholds it needs |
| ------ | ------------------- |
| Power | FTP for the sport |
| Swimming | CSS |
| Pace | Threshold pace for the sport |
| Heart rate | Threshold heart rate, resting heart rate and maximum heart rate |

Of the heart-rate thresholds, resting heart rate can be measured from your sleep and maximum heart rate estimated from your age (see [When you enter nothing](#when-you-enter-nothing)), so with your sleep recorded and your birthdate in your profile, your threshold heart rate is the only one you need to enter to get a heart-rate load.

Thresholds are dated, so the load of each activity uses the values in force on its day. The load curve is calculated when you open it, not stored: when you record, change or delete a threshold, the loads, fitness, fatigue and form change at once. Back-dating a threshold changes the loads of the activities from that date on.

## Activities stored before v0.23

What an activity's samples say about its effort (the time held at each heart rate and the speed adjusted for the slope) is stored once for each activity, in the background, when it is created or reprocessed. After the upgrade to v0.23, a background step does this for the activities you already have; see [Background work](../getting-started/background-work-by-module.md#training-load). Until it has reached an activity, the activity has a load from its summary alone: the heart-rate method uses its average heart rate over its timer time, and the pace method uses its distance over its timer time, so a hilly run has no slope adjustment yet. Power and swimming loads use the summary in every case. Once the step has run, the load uses the detail.

## Who can see it

Only you. Your training load, fitness, fatigue and form, and the load of each activity, are not shown to other users, even for a public activity or to a follower. For the API, see [Training](../integrate/training.md).
