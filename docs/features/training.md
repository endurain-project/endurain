# Training

The **Training** section, in the main menu, has a sidebar with four pages. **Dashboard** shows today's fitness, fatigue and form, their curve over the last three months and the thresholds in use today. **Training load** shows your load, fitness, fatigue and form over a range you choose, with your last 7 days and your 4-week trend. **Thresholds** and **Zones** hold your training thresholds and zones.

## Training thresholds

A threshold is a value that marks a limit of your effort, such as the heart rate you can hold for an hour or the power you can sustain. Endurain stores them on the Thresholds page. The values give your activities their heart-rate, power and pace [zones](#zones) and their [training load](#training-load).

### What you can record

| Threshold | Meaning | Unit | Sports |
| --------- | ------- | ---- | ------ |
| Maximum heart rate | The highest heart rate you reach | bpm | All sports, or one |
| Resting heart rate | Your heart rate at rest | bpm | All sports |
| Threshold heart rate | Lactate threshold heart rate (LTHR) | bpm | All sports, or one |
| FTP | Functional threshold power | W | Cycling or running (running power) |
| Threshold pace | The pace you hold at threshold | per km or per mile | Running |
| CSS | Critical swim speed | per 100 m or per 100 yd | Swimming |

Power is a cycling threshold, and also a running one for athletes with a running power meter. Pace is a running threshold, and swimming has its own, CSS. Other sports have heart-rate thresholds only. This is how Strava, Polar and TrainingPeaks split them. An FTP, a threshold pace or a CSS is never for all sports, and Endurain refuses one for any other sport. For running, enter the critical power (CP) your running power meter, such as Stryd, reports.

A value for all sports applies to every sport on the days when that sport has no value of its own in force. A value for one sport applies to that sport only, from its start date. There is one exception: without a threshold heart rate for all sports, the [training load](#training-load) of an activity whose type belongs to no sport uses the threshold heart rate of one of your sports when its type belongs to no sport, or its sport has no threshold heart rate of its own.

A value you enter for all sports also overrides the values Endurain detected for one sport, from its start date on: once your threshold heart rate for all sports is in force, a detected running threshold heart rate no longer applies to your runs. The detected values before that date still apply.

### Values are dated

Each value has a start date. It applies from that day until you record a newer one. Recording a new FTP today does not change the FTP your older activities were measured against, because they fall before the new start date. A value cannot start in the future.

If no value was in force on the day of an activity, the value with the earliest start date is used for it. A single maximum heart rate for all sports that you enter once therefore applies to all your activities.

### When you enter nothing

Endurain fills in what it can, and the Thresholds page shows where each value came from: entered, detected, measured or estimated.

- **Detected** values come from your activities (see [Detected from your activities](#detected-from-your-activities)).
- **Resting heart rate** is the median of the resting heart rate from your [sleep](health.md) over the last 14 days. It needs at least 3 nights with one.
- **Maximum heart rate** is 220 minus your age on the day it is used. It needs your birthdate in your profile.

Critical swim speed (CSS) has no fallback: it stays manual only. A value you enter always wins. Delete your entries to go back to the detected, measured or estimated value.

### Detected from your activities

Endurain reads your activities and records the values they show for these thresholds. You do not have to do anything. Each value starts on the day of its activity. An activity you [hid from everyone](sharing-and-privacy.md#hiding-details) does not count: a value that came from it goes away, and comes back when you show the activity again.

To leave out one activity without hiding it, open its edit dialog and turn on **Don't use for thresholds**. Use it when the activity says little about your fitness: a faulty heart-rate sensor or power meter, a very hot day, or a run with a pushchair. No threshold is then detected from it, and those it set go away shortly after. It still counts in your totals, your records and your training load. Turn the switch off to count it again. In a multisport activity, each leg has its own switch.

| Threshold | Sports | Detected as |
| --------- | ------ | ----------- |
| Maximum heart rate | All sports | The best mean heart rate over 5 seconds, from every activity except a multisport transition. Before the first value for all sports, entered or detected, takes effect, it must be above the 220 minus age estimate on that day (when your birthdate is set) |
| Threshold heart rate | Running and cycling | The higher of the best 60-minute mean heart rate and 95 % of the best 20-minute one, from every running or cycling activity except those of type trail run |
| FTP | Cycling and running | The higher of the best 60-minute normalized power and 95 % of the best 20-minute mean power |
| Threshold pace | Running | The pace your road and track runs of the last 90 days show at your threshold heart rate, or your best 45-minute mean pace on the road or on a track that day when it is faster. When those runs do not hold enough heart-rate data, the best 45-minute mean pace, from every running activity except those of type trail run |

- **FTP only gets better by itself.** An activity records one only when it beats the value in use on its day. If several activities on one day do, the best one is kept.
- **Your threshold pace follows your last three months.** It is worked out from your heart rate, so it can get slower as well as faster. Endurain takes your runs of the last 90 days, on the road or on a track, and looks at how fast you run at each heart rate, adjusted for the slope. The runs of a multisport activity are left out, because the swim or ride before them changes your heart rate. The pace it records is the one at your threshold heart rate for running, entered or detected. As soon as one of those runs has an external heart-rate sensor, only the runs with one count. A run records a new pace when it differs from the last detected one by at least 2 seconds per kilometer.
- **A faster 45 minutes wins on its day.** When you hold a pace for 45 minutes on the road or on a track, and it is faster than the one worked out from your heart rate, that day records the pace you held, even without a heart rate, under the same conditions: at least 2 seconds per kilometer from the last detected one, and faster than a pace you entered. The pace you held is not adjusted for the slope. Your next run with heart rate goes back to the pace worked out from your heart rate, so your threshold pace can then get slower again, unless you entered a pace that the worked-out one does not beat: the pace you held then stays. Record your own value again to correct it. A run of a multisport activity counts here; a trail, treadmill or virtual run does not.
- **Without enough heart-rate data, your best 45 minutes stand in on any run but a trail.** This is the case when you have no threshold heart rate for running, when the runs of those 90 days hold too little time or too few heart rates around it, when your speed does not rise with your heart rate in them, or when the pace worked out is outside the accepted range. Your best 45-minute mean pace then counts, on a treadmill or a virtual run too, but only when it is faster than the pace in use.
- **A heart rate needs a second activity.** A maximum or threshold heart rate counts only when another activity, on an earlier day, gave one within 3 bpm of it, for a threshold heart rate in the same sport. The other activity must come from a source that ranks at least as high: an external heart-rate sensor ranks above everything else, which is a wrist sensor, a mix of the two or an unknown source. A first activity alone therefore records no heart rate. Of each day, only the highest heart rate from an external sensor and the highest from any other source count, both to be recorded and to confirm a later one; for a threshold heart rate, that is the highest of the day in each sport.
- **A detected heart rate comes down with age.** The value in use is lowered a little for the time since it was measured: 0.7 bpm a year for a heart rate of 190 bpm, and in proportion for others. Your zones and the load of each activity use it lowered to the day of the activity. A value you enter does not come down.
- **A heart rate replaces another from its day on.** Between sources of the same rank, a new one replaces the one in use when it is above what that one has come down to, so a detected heart rate can be lower than the one before it. A value from an external heart-rate sensor replaces one from another source even when it is lower, down to 90 % of what that one has come down to. Another source never replaces a value from an external sensor. On a day with both, the one from the external sensor is tried first.
- **The type you give an activity decides.** An activity of type trail run gives no threshold heart rate and no threshold pace, whatever ground it was on, but it gives a maximum heart rate like any other. When you change the type of an activity, the detected values follow shortly after.
- **Pauses and dropouts are left out.** A window never runs across a pause, and a heart rate of 0 counts as a lost reading, not as a value. A value outside the accepted range (see the bounds in [Training thresholds](../integrate/training.md#what-a-threshold-is)) is ignored.
- **Your own value resets the baseline.** A value you enter is in use from its date, higher or lower than the detected one, and the next value detected in its place must beat it. Every heart rate detected after that must be above it too, whatever sensor it comes from, until you enter another. The same goes for threshold pace: only a pace faster than the one you entered is recorded until you enter another. Enter a lower value after a break, and your progression from there is detected. A value for a sport is the baseline of that sport; a value for all sports is the baseline of a sport only when that sport has no value of its own, entered or detected. While a value you entered for all sports is in force, the values detected for one sport are recorded but not used (see [What you can record](#what-you-can-record)). On the day you enter a value, yours counts and that day's activities do not. Recording or moving a value you enter deletes the detected values on or after its date, and detection runs again in the background when you record, change or delete one of your values.
- **You cannot edit or delete a detected value.** Record your own value instead, with the date from which it should apply.
- **The history shows what was found on the day.** Each detected value in the history on the Thresholds page is the one found on its day, not lowered with age, and links to the activity that set it. Under the latest detected heart rate, while it is still the one in use, the page also shows the value in use today when it rounds to another number.

#### Limits

- A false high can stay. One wrong reading is enough for FTP: the detected value stays, and later activities cannot lower it. A wrong speed can also give a threshold pace that is too fast: it stays until your next road or track run with heart rate, once your recent runs hold enough heart-rate data to work a pace out, or longer if you entered a pace that the worked-out one does not beat. For a heart rate, a single wrong reading does not count, but two close to each other on different days confirm each other. A wrong reading can also hide a lower heart rate from another activity of the same day, when both come from an external sensor or neither does. Neither detection nor the load leaves out a heart rate that followed your cadence. Record your own value from that date to correct it.
- Another source never replaces a heart rate that came from an external heart-rate sensor. If you stop wearing the sensor, you keep that value, which comes down with age, until you enter your own.
- After a long break, or for as long as you run too little near your threshold heart rate, your old threshold pace stays until you hold a faster one for 45 minutes, even if you have become slower. Record your own value to correct it.
- Your threshold pace is only as good as the heart rates behind it. The slope is taken into account, but heat and tiredness are not: they raise your heart rate, so the pace can come out slower than you are. A threshold heart rate that is wrong gives a wrong pace too.
- The 3 bpm, the 90 % and the 0.7 bpm a year, and for threshold pace the 90 days, the 2 seconds and how much data is enough, are values chosen for Endurain, not measured on you.
- Detection runs in the background. It starts shortly after an activity is imported or changes type, or you change your birthdate, and a daily pass catches what that missed, so a new value can take a little while to appear. A new run may count towards your threshold pace only from that daily pass.
- After you upgrade to v2027.1, Endurain analyses your existing activities in the background, so detected values for your past activities appear gradually.

Your thresholds and zones are part of your [data export](export-import.md). For the API, see [Training thresholds and zones](../integrate/training.md).

## Zones

Zones split an effort into bands, from the easiest (zone 1) to the hardest. Endurain has three kinds: **heart rate**, **power** and **pace**. Each activity shows the time you spent in each zone; see [Activities](activities.md#zones). Zones have their own page, **Zones** in the Training sidebar, with one card per kind. Each card shows the zones in force today for the sport you pick, in your units and with the zone colours. A **Default** badge marks zones you have not set yourself. When the method's threshold is unknown, the card names the threshold it needs in place of the zones.

You choose a **method** and the **edges** between the zones. The edges are whole percentages of a threshold from [above](#what-you-can-record), so the zones follow your thresholds: each activity uses the thresholds in force on its own day and for its own sport, a [detected](#detected-from-your-activities) heart rate lowered to that day. Recording a new FTP changes the power zones of the activities from its start date on, and leaves older ones as they were.

| Kind | Method | Edges are a percentage of | Sports |
| ---- | ------ | ------------------------- | ------ |
| Heart rate | `percent_max_hr` | Maximum heart rate | All sports, or one |
| Heart rate | `percent_hrr` | Heart-rate reserve: resting heart rate plus that share of (maximum minus resting) | All sports, or one |
| Heart rate | `percent_threshold_hr` | Threshold heart rate | All sports, or one |
| Power | `percent_ftp` | FTP | All sports, cycling or running |
| Pace | `percent_threshold_pace` | Threshold pace, as a time per km | Running |
| Pace | `percent_css` | CSS, as a time per 100 m | Swimming |

A set has 2 to 9 edges, so 3 to 10 zones, and zones are numbered 1 to n. Edges go from 1 % up to 100 % for maximum heart rate and heart-rate reserve, and up to 300 % for the other methods. Heart-rate and power edges increase with the zone number. Pace edges are percentages of a *pace*, so a harder zone has a smaller percentage and the edges decrease: 110 % of your threshold pace is slower than your threshold pace, not faster. X % of a pace is not X % of a speed.

### Changing zones

Pick a sport on a card and choose **Edit zones**. Heart-rate cards offer **All sports** as well as each sport; power cards offer **All sports**, Bike and Run; pace cards offer Run and Swim, starting on Run. In the form you pick the method the sport allows and type the edges, adding or removing edges between 2 and 9. The form refuses edges that are not whole numbers, are out of bounds for the method, or do not increase (decrease, for pace). A preview shows the zones in your units from the thresholds in force today for the sport.

Saving creates the set for that kind and sport, or replaces the one you already saved. If the set changed elsewhere in the meantime, nothing is saved and the current zones are loaded. **Reset** deletes your set for the selected sport, after you confirm, so the next setting in [Which setting applies](#which-setting-applies) takes over. It appears only when you saved a set for that exact sport.

### Which setting applies

For an activity of a sport, Endurain uses the first of these:

1. The set you saved for that sport.
2. For heart rate and power, the set you saved for all sports.
3. The default below.

Pace zones are always set for one sport, since the pace thresholds are never for all sports, so a pace set never carries over to another sport.

### Defaults

When you saved nothing, these apply:

| Kind | Method | Edges | Applies to | Source |
| ---- | ------ | ----- | ---------- | ------ |
| Heart rate | Maximum heart rate | 60, 70, 80, 90 % | Every sport | [Garmin](https://www.garmin.com/en-SG/blog/fitness/train-by-heart-rate-zones-using-garmin/) and [Polar](https://www.polar.com/en/guide/heart-rate-zones) |
| Power | FTP | 56, 76, 91, 106, 121, 151 % | Cycling | [Coggan power levels](https://www.trainingpeaks.com/learn/articles/power-training-levels/) |
| Power | FTP | 80, 90, 100, 115 % | Running | [Stryd running power zones](https://the5krunner.com/wp-content/uploads/2018/08/stryd-power-manual-3.pdf) |
| Pace | Threshold pace | 129, 113, 105, 100, 96, 89 % | Running | [Friel's run pace zones](https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/) |

- **Only cycling and running have default power zones, and only running has default pace zones.** Coggan's levels are a cycling standard, Stryd's zones a running power standard and Friel's pace zones a running standard. Stryd bases its zones on critical power, and Endurain reads them from your running FTP. Swimming has no default pace zones, and a set for all sports is never a default, so those zones appear once you save your own set. Every other sport has heart-rate zones only.
- **The cycling power default and the pace default have seven zones, the running power default and the heart-rate default five.** Friel's zones 5a, 5b and 5c are numbered 5, 6 and 7 outside the Training zones page.
- **Zone names show on the Training zones page** for Coggan, Stryd and the standard maximum heart-rate zones, for example "Zone 1 · Active Recovery". Friel's zones are numbered 1 to 4, 5a, 5b and 5c there. Custom edges show plain zone numbers.
- **Zones show their model name.** A default shows as, for example, "Default: Coggan", and a set you saved shows the name of the preset its edges match, or "Custom" when they match none.
- **A zone edge belongs to the harder zone.** A value exactly on an edge counts in the zone above it. Published tables are in whole percentages with gaps between them (Friel gives 85-89 % and 90-94 %). The edge is the easiest whole percentage of the harder zone, so a value between two published ranges, such as 89.5 %, goes to the easier zone.

### Presets

The zones dialog offers named presets for the selected method. Choosing one fills the edges:

- **Heart rate, % of maximum heart rate and % of heart-rate reserve:** "Standard", 5 zones.
- **Heart rate, % of threshold heart rate:** "Friel (run)" and "Friel (bike)", 7 zones each (cycling 81, 90, 94, 100, 103, 107 %, running 85, 90, 95, 100, 103, 107 %).
- **Power, % of FTP:** "Coggan", 7 zones, and "Stryd", 5 zones.
- **Pace, % of threshold pace:** "Friel", 7 zones.
- **Pace, % of critical swim speed:** no preset, so you start from an empty list.

Edges that match no preset show as "Custom".

There is no published default for heart-rate reserve. Its preset reuses the maximum heart rate edges, 60, 70, 80 and 90 %, which on a reserve are not the same effort, so check them against the zones you want.

### When a threshold is unknown

A method whose threshold is unknown on the day of an activity gives that kind no zones for the activity. Endurain never switches to another method to fill the gap.

- **Heart-rate reserve needs two values.** A resting heart rate you enter, or else one measured from your sleep in the 14 nights before the activity (see [When you enter nothing](#when-you-enter-nothing)), together with a maximum heart rate. Activities older than your sleep data therefore have no heart-rate reserve zones. Enter a resting heart rate with an early start date to fix them.
- **Power zones need an FTP for the activity's sport**, cycling or running. An FTP has no fallback, so a set for all sports gives power zones only to the activities of a sport with an FTP.
- **Pace zones need a threshold pace for running**, or a CSS for swimming.

## Training load

Training load says how much an activity asked of you. Every activity gets a number on one scale: **one hour at your threshold is 100**. Half an hour at threshold is 50, and two hours at threshold is 200. Easier work gives less per hour and harder work gives more, so a short hard session can outweigh a longer easy one. The loads of the activities of one day add up to the load of the day.

Endurain measures an activity by the first method that has both the data and your thresholds for it:

1. **Power.** Normalized power against your FTP. The load is the hours times the square of (normalized power over FTP), times 100. It needs a cycling or running activity, the sports an FTP is recorded for.
2. **Swimming.** Swim speed (distance over time) against your critical swim speed. The intensity is cubed instead of squared, because water resistance grows faster than speed.
3. **Pace.** Running speed against your threshold pace, in the same way as power: hours times the square of (speed over threshold speed), times 100. The speed is adjusted for the slope, so a climb counts for more than the same pace on the flat, and normalized as power is, so fast repeats count for more than the average speed of the run would give them. Only the time you are moving counts, both for the speed and for the hours, so time stopped at a crossing adds no load even when your watch kept running. It needs a running activity, the sport a threshold pace is recorded for.
4. **Heart rate.** A heart-rate stress score in the style of HRSS. Each second counts more the closer your heart rate is to your maximum, using your resting and maximum heart rate, and the total is scaled so that an hour at your threshold heart rate is 100. The weighting differs slightly for women, using the gender in your profile, and is the same for everyone else.

   Readings that are not your heart rate do not count: a sudden jump and, on foot, a strap that reads too high at the start. A heart rate that stays on one value, or that follows your steps, counts as it was read. A gap of up to 30 seconds is filled from the readings around it. Other recorded time without a usable heart rate (a reading left out, a longer gap, a sensor that drops out) counts at the average load per hour of the rest of the activity. When less than 60 % of the recorded time has a usable heart rate, whatever the reason, the activity's heart rate is not used at all: another method measures the activity when it can, and otherwise its load is estimated. The activity's average heart rate is used only when its samples have no heart rate, or have not been read yet. Heart-rate zones still count every reading.

   A reading more than 8 bpm above your maximum heart rate on the activity's day is not usable either, and its time counts in the same way; one between your maximum and that limit counts as your maximum. When an average heart rate used instead of the samples is above the limit, the activity's heart rate is not used at all, as above. This applies only to a maximum you entered or one detected from your activities, not to one estimated from your age, which can be well below your own. Entering your maximum heart rate is what makes the limit fit you.

   An activity whose sport has no threshold heart rate of its own, such as walking when you have one for running only, or whose type belongs to no sport, such as yoga or strength training, is measured against your threshold heart rate for all sports. If you have none, the highest threshold heart rate of your sports on that day is used, and a sport with no value in force yet counts with its earliest one. Only the threshold heart rate is borrowed in this way.

When none of them can measure an activity, Endurain estimates its load from its active time, so that a session without data still counts:

- **Perceived exertion.** When your watch recorded how hard the session felt, the heart-rate load per hour that goes with that feeling for you, times the hours. Endurain draws the line from your activities of the 180 days before, all sports together, that have both a perceived exertion and a heart-rate load from their samples, and needs at least 10 of them, at more than one level of exertion, the load rising with the exertion. The line is read at the session's exertion even outside the range of the activities it is drawn from, as long as it gives a load above zero there; otherwise the next estimate below applies.
- **Usual for the sport.** Your usual load per hour in that sport, times the hours. The usual load is the median of your measured activities of the sport in the 180 days before the activity, and needs at least 3 of them. An activity type that belongs to no sport, such as yoga or tennis, is compared with the same type only. An estimated load never counts towards the usual one, nor towards the perceived exertion line.
- **Approximate value.** Without that history, 50 per hour for running, cycling, swimming and rowing, and 20 per hour for everything else.

A multisport activity has the sum of the loads of its legs.

An activity you [hid from everyone](sharing-and-privacy.md#hiding-details) adds no load to its day, so it does not count in your fitness, fatigue and form, and no other activity's load is estimated from it. Its own page still shows its load.

The page of each of your activities shows its load, the method and the threshold it used. When the load is an estimate, the page says so and, when the activity's data allow it, names the thresholds that would measure it. Enter them and the measured load replaces the estimate. A multisport activity shows the sum of its legs, without a method. Only an activity without active time that no method can measure has no load, and a multisport activity none of whose legs has one.

### Measure a sport by heart rate first

On the Training load page you can choose to measure running, cycling or swimming by heart rate first. For a sport you choose, Endurain tries heart rate, then power, swimming and pace in the order above. An activity without a usable heart rate, or without the heart-rate thresholds, still gets its load from the next method. The other sports are not in the list, because heart rate is their only method.

No sport is chosen at the start. The choice applies to all your activities of the sport, past ones included: the load of each activity changes at once, and your fitness, fatigue and form [shortly after](#when-the-curve-follows-a-change).

## Fitness, fatigue and form

From the daily loads, Endurain draws three lines. A day without activity has a load of 0.

| Line | What it is |
| ---- | ---------- |
| Fitness | An average of your daily load over about 42 days. It rises slowly with steady training and falls slowly when you rest |
| Fatigue | An average of your daily load over about 7 days. It reacts fast to a hard week |
| Form | Fitness minus fatigue, both of the **previous day**. Positive means you are fresher than your recent training; negative means you are carrying fatigue |

Fitness and fatigue are calculated from your first activity with a load, not from the start of the window you look at, so a window shows the same values as the full history would. A window can span up to 1096 days and defaults to the last 90.

On the Training load page, the **Daily load** chart under the curve shows the load of each day as a bar, colored by sport. When the range has more than one sport, a legend names them.

### Last 7 days and 4-week trend

Under today's fitness, fatigue and form, the Training load page has two more tiles. They count the loads of all your sports and stay the same whatever range you choose.

**Last 7 days** compares the load of the 7 days up to yesterday with your average week over the 28 days before them, or over the days since your first load when there are fewer. Under that number, bars on one scale that starts at 0 show the load of the weeks before, oldest first, then the load of the 7 days, each with its number above it. Only the weeks that are whole since your first load have a bar, up to 4 of them, so there are fewer while your history is short.

- When your first load is less than 14 days ago, or the days compared with have no load, the tile shows the load of the 7 days instead of a percentage.
- When your first load is less than 14 days ago, there are no bars either.
- A week without any load after your first one is a thin line with 0 above it.

**4-week trend** is the change of your average daily load over the 28 days up to yesterday. The average is the one behind fitness, taken over the days since your first load only, while fitness starts from 0. The two come together as your history grows, so during your first months the trend does not follow the fitness curve. The line under it gives the average today. The tile shows "–" in any of three cases:

- your first load is less than 42 days ago;
- fewer than 6 of the 42 days before today have a load;
- fewer than 6 of the 42 days that end 29 days before today have a load, as in the first weeks after a long break.

When an administrator [limits how far back](../getting-started/advanced-setup.md#account-limits) you see activity detail, a tile whose numbers need an older day shows "–" and how many days are available. The 7 days need up to 35 days of detail, fewer while your history is short. The trend needs 29, to reach the day it compares with. A tile that is shown has the same numbers as without a limit.

After a long break, both percentages compare with days of little training, so they can be very high for a while.

## What you need to enter

Endurain needs these thresholds for each method. A method is tried in this order (heart rate comes first for the [sports you chose](#measure-a-sport-by-heart-rate-first)), so with a power meter and an FTP you get the power load, and without them the next method that can be measured.

| Method | Thresholds it needs |
| ------ | ------------------- |
| Power | FTP for cycling or running |
| Swimming | CSS |
| Pace | Threshold pace for running |
| Heart rate | Threshold heart rate, resting heart rate and maximum heart rate |
| Perceived exertion | None for the activity itself; the line comes from activities with a heart-rate load from their second-by-second samples, so from your heart-rate thresholds |
| Usual for the sport | None for the activity itself; the usual load comes from measured activities of the sport, so from the thresholds of their methods |
| Approximate value | None |

Most of these need not be entered. Resting heart rate can be measured from your sleep and maximum heart rate estimated from your age (see [When you enter nothing](#when-you-enter-nothing)), and maximum heart rate, threshold heart rate, FTP and threshold pace are detected from your activities (see [Detected from your activities](#detected-from-your-activities)). CSS is the only one you always enter yourself.

Thresholds are dated, so the load of each activity uses the values in force on its day, a detected heart rate lowered to that day. A load estimated from perceived exertion or from the usual load comes from the activities of the 180 days before, so from the thresholds in force on their days. When you record, change or delete a threshold, or one is detected, the loads, fitness, fatigue and form follow. Back-dating a threshold changes the loads of the activities from that date on.

## When the curve follows a change

The load of one activity, on its page, is calculated each time you open it. The daily loads behind your fitness, fatigue and form are stored, so the curve opens fast however long your history is. They are calculated again from your whole history, in the background, after anything they depend on changes: an activity added, edited or deleted, a threshold recorded or detected, a night's sleep (its resting heart rate), your birthdate or gender, or the choice of sports measured by heart rate first. This usually takes a few seconds. Until it is done, the Training load page and the Dashboard show the curve from before the change and say that it is updating, and they show the new curve once it is ready.

A change made in a way that sends no notice of it, such as a profile import, reaches the curve within a day, when Endurain checks every curve again. So does an activity dated after the day you stored it.

## Activities stored before v2027.1

What an activity's samples say about its effort (the time held at each heart rate, the normalized speed adjusted for the slope with the moving time it covers and, on foot, the distance covered at each heart rate, adjusted in the same way) is stored once for each activity, in the background, when it is created or reprocessed. After the upgrade to v2027.1, a background step does this for the activities you already have; see [Background work](../getting-started/background-work-by-module.md#training-load). Until it has reached an activity, the activity has a load from its summary alone: the heart-rate method uses its average heart rate over its timer time, and the pace method uses its distance over its timer time, so a hilly run has no slope adjustment and an uneven one no normalization yet. Power and swimming loads use the summary in every case. Once the step has run, the load uses the detail.

The daily loads are stored from v2027.1 on. Until they are stored for you the first time, which the hourly check does in the first hours after the upgrade, the curve is calculated from your activities when you open it, so it shows the same values, only more slowly.

## Who can see it

Only you. Your training load, fitness, fatigue and form, and the load of each activity, are not shown to other users, even for a public activity or to a follower. For the API, see [Training](../integrate/training.md).
