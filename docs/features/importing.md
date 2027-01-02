# Importing data

Endurain lets you upload single files from the web interface. To import many files at once there are three bulk options:

- *Generic bulk import* - activity files such as .fit, .tcx, .gpx and .gz.
- *Importing from a Strava bulk export* - activities, activity metadata (name, description, gear) and photos from a Strava export, plus bikes and shoes.
- *Importing from a Garmin data export* - activities from a Garmin account export, with the name, type, description and ratings they have in Garmin Connect, plus gear and the history of your steps, sleep and weight.

Nike Run Club data can be imported with the generic bulk import after converting it, see [Importing data from a Nike Run Club export](#importing-data-from-a-nike-run-club-export).

Each can be started two ways:

- **Upload a ZIP.** Works everywhere, including a hosted instance where you have no access to the server. The ZIP may be at most 500 MiB, hold at most 100,000 files, each at most 200 MiB, and unpack to at most 2 GiB. A ZIP over those limits is refused; use your folder for it.
- **Import from your folder on the server.** For self-hosted installs, and for exports too large to upload: the folder may hold up to 100,000 files, each at most 200 MiB, 8 GiB in all. Put the files in your own folder on the server and start the import from the page. The files you put there are packed and staged first, and the activity files are removed from the folder only once they are safely staged, so a failure leaves them where you left them. A provider export's `activities.csv` and photos (`media/`), and a Garmin export's activity summary, gear list and health files, stay in the folder, so you can import the rest of the activity files later; delete them yourself after the last import. A folder that is not the export you chose, such as a Strava export without its `activities.csv` or a Garmin export without its activity summary, fails the import before anything is staged and stays as it was.

While a ZIP uploads, the page shows how much of it is sent. Keep the tab open until the upload is done, as closing it cancels the upload; you can go to another page in Endurain meanwhile.

An administrator can [stop an account from importing in bulk](../getting-started/advanced-setup.md#account-limits). Such an account can still upload activity files one at a time.

Both start a background import and show its progress on the page. When it finishes, the page shows how many files were imported, how many were already present and how many failed, out of the total, and names the failed files (up to 100) with why each failed: its type is not supported, it is damaged or has values that are not valid, it has no recorded activity (a planned route, for example), or something else went wrong, which the server's log describes. It also says how many files were left out because they hold no activity: a watch writes `.fit` files of its sleep, daily monitoring, courses and settings too, and those are neither imported nor counted as failed. You can leave the page; the import continues. A bulk import sends no notification for each activity it imports, and one when it ends: how many files were imported, already present and failed, or why the import failed as a whole. Only one bulk import runs per user at a time.

## Undoing an import

*Settings > Import* lists your past bulk imports under **Past imports**. Open one to see the activities, gear, gear components and health records it added, the activities and health records you already had that it added to, and the files that failed. An import with failed files shows their number in the list. Each activity and gear links to its page, where you can delete that one alone.

**Undo import** deletes everything the import created, after showing you how much will be deleted and kept. It runs in the background, so you can leave the page.

- **Activities you changed since the import are deleted too.** The confirmation says how many there are.
- **What you had before the import is kept.** An activity the import only added a recording to, recomputed from a better file or made a leg of a multisport activity stays as the import left it: undoing does not bring its earlier values back.
- **What something else depends on is kept**, and the list says why: an activity that also came from an upload, a sync or a later import, one that is now a leg of a multisport activity, gear another activity uses, and gear with a component the import did not create, with all its components.
- **A health record is deleted only if nothing changed it since.** One a Garmin Connect sync or a later import added to is kept, and so is one you already had. A sync that brought exactly what the import had stored leaves no trace, so that record is deleted; run **Retrieve health data** for those days to get it back.
- **A deleted activity cannot be restored.** You can import the same files again.
- **An import can be undone for as long as its record is kept**, 90 days by default. The page shows the date. An administrator can change it: see [job retention](../getting-started/advanced-setup.md#event-log-and-job-history-retention).
- **Imports made before v2027.1 cannot be undone**, because Endurain did not record what they added.

An upload of a single file, a Garmin Connect or Strava sync and a [profile import](export-import.md) are not listed here.

## Duplicate detection

Endurain checks every imported activity, whatever the source (upload, bulk import, Garmin Connect or Strava), so importing the same data twice is safe.

- **The same file or the same provider activity:** one you already have is recognised and nothing new is created. A file is recognised by its content plus the activity's start time, and a Garmin Connect or Strava activity by its id. Re-running a bulk import, or uploading the same file twice, does not create duplicates. A multi-activity `.fit` file is handled per activity.
- **The same effort from another device or provider:** when what you import overlaps an activity you already have, and the sports are compatible, it is the same effort recorded twice, and Endurain adds it to that activity instead of storing a second one. The recordings must overlap by at least 80% of the shorter one, and a multisport activity matches any sport. You get one activity, and no notification about a duplicate. An activity you hid (as v0.21 hid duplicates) is matched only when no visible one is.
- **A multisport file of activities you already have:** when you import a multisport file (a triathlon) and you already have some of its legs as activities of their own, such as the ride from Strava, you get the multisport activity with all its legs, and each activity you had becomes its leg: it keeps its id, your edits (except whether it was a race, which a leg does not hold), photos, comments and gear, and the multisport activity and every leg take the most private of its privacy and your defaults, so nothing becomes more visible. The file's leg replaces the activity's data when it is the better source, as above. An activity at the same time that no leg matches (a different sport) stays as it was, and the file is stored as a multisport activity of its own.
- **Each source records how it arrived.** An activity keeps a record of every source that reached it: the file, Garmin Connect activity or Strava activity, and whether it came by upload, bulk import, Garmin Connect sync or Strava sync. An activity restored from a profile archive or stored before v0.22 may not know how a source arrived.
- **The best source supplies the data.** A file from a device (`.fit`, or a Garmin Connect sync) ranks above a `.tcx` or `.gpx` file, which ranks above Strava. A better source that arrives later recomputes the activity's values (distance, heart rate, laps, streams and the rest) from it; a worse or equal one is only attached, and the activity keeps its data. Your edits stay either way: name, description, privacy, gear and the rest.
- **A Strava activity upgraded by a file** also takes the file's name and description, replacing the Strava text and any edit you made to it, so that nothing imported from Strava stays on an activity other people may see. An activity that a file already recorded keeps its own text.
- **Two real recordings can merge.** Two genuinely different recordings that overlap by 80% or more, such as a warm-up and the race it led into, are taken for one effort and merge. This is rare; it is the price of not storing every effort twice.
- **Strava activities:** an activity that comes only from Strava stays visible to you alone, as Strava's terms require. One a file also recorded is a normal activity of yours, with the privacy you gave it, and so is an activity whose origin Endurain does not know (one restored from an archive with no file and no provider id, or stored before v0.22 with neither) that Strava turned out to have too: unlinking Strava keeps it.
- **Importing a profile archive** skips what you already have, by the same rules, together with its laps, media and the rest, and reports how many it skipped. An archive that lists the same effort twice still restores both. When you already have a leg of an archived multisport activity as an activity of its own, the multisport activity is restored around it, and all of it takes the most private of their settings.

## Generic bulk import

Choose "Import" in the settings menu, then either upload a ZIP of activity files, or place them in your folder first:

- Folder: `data/activity_files/bulk_import/<your user id>/`, where `<your user id>` is your account's UUID, shown in the address of your profile page (`/user/<id>`). The Import page shows no folder path

The folder is chosen by the account that starts the import, so each user only ever imports the files in their own folder. Files placed in another user's folder are never read. Links, files with a second hard link, files on another mounted disk and anything that is not a plain file are skipped and left where they are, so a folder can never import or remove a file that lives elsewhere on the server.

Files with the extensions .fit, .tcx, .gpx and .gz are imported; other files are ignored and left alone. Folders inside the ZIP or the import folder are fine.

A file that changes while the folder is being imported, such as one that is still being copied, is not removed. Import the folder again once the copy is complete.

### Importing the folder automatically

An administrator can switch on **Import new files from the users' import folders every hour** in [Server settings](server-settings.md#bulk-import). It is off by default. Endurain then looks at every active user's folder about once an hour and imports what is there, exactly as if the user had started the import, so another program can deliver activities by saving files there.

- **Only this folder is read.** The Strava and Garmin export folders are always imported by hand.
- **A file has to be unchanged for 2 minutes.** A newer one waits for the next scan, so a file that is still being copied is not imported half-written. A program that needs longer should write to a name that starts with a dot, which is ignored, and rename the file when it is complete.
- **Imported files are removed from the folder**, so keep your own copy if you need one. A file that cannot be read as an activity is removed too and kept in `bulk_import_errors`, as described below.
- **Files that stay behind are not imported over and over.** When an import fails as a whole, for example because the folder is too large or a file cannot be opened, the files stay and the folder is tried again when something in it changes, or after 24 hours. When the files cannot be removed because the folder is read-only, they are imported once and then left until something changes.

### Notes on the generic bulk import

.fit files are preferred. Strava and Garmin Connect's conversion of .fit to .gpx introduces additional data into the file, leading to minor variances such as extra meters of distance and elevation gain.

If an administrator keeps no original files, or removes them after a number of days, an import still stores the activity; only its original file is not kept. Importing the same file again later is recognised as the same activity and does not bring the file back; see [Data retention](server-settings.md#data-retention).

An import can be [undone](#undoing-an-import).

A file that could not be imported does not stop the others: it is counted as failed, and its bytes are kept in the `bulk_import_errors` storage area under `<user id>/<import id>/<file name>`. They are deleted after the [job retention](../getting-started/advanced-setup.md#event-log-and-job-history-retention) (90 days by default). A finished import with failed files still shows as completed, with the failure count, and *Past imports* keeps the list of those files.

Values the file records, such as distance, timer time and elevation gain, are kept as they are; what it lacks is computed as [How the numbers are computed](activities.md#how-the-numbers-are-computed) describes. Importing an activity that already exists is skipped as a duplicate and does not replace it.

Reverse geocoding services may rate limit large imports; locations that could not be resolved are filled in by a scheduled job later.

### File limits

A file over one of these limits is refused, and nothing is stored from it.

| In one file | Most |
| ----------- | ---- |
| Samples (trackpoints or records) | 500,000 |
| Sessions | 100 |
| Laps, recorded or automatic | 10,000 |
| Pool lengths | 50,000 |
| Workout sets | 50,000 |
| Climbs (.fit) | 10,000 |
| Workout steps | 10,000 |
| Timer start and stop events (.fit) | 100,000 |
| Exercise titles (.fit) | 10,000 |
| Split summaries (.fit) | 10,000 |
| Developer field descriptions (.fit) | 1,000 |
| Nested element levels (.gpx, .tcx) | 100 |

A file is also refused when reading it takes longer than 5 minutes or needs more than 1.5 GiB of memory. A file at the sample limit takes well under a minute and about 700 MB, so only a damaged or crafted file reaches these.

## Importing data from a Strava bulk export (BETA)

Strava lets you request a bulk export of your history from its website. The export is a ZIP with `activities.csv`, an `activities` folder of GPS files, and a `media` folder of photos. Strava writes the export in the language of your account, and Endurain reads it in any language, as long as its columns are in Strava's usual order. The dates are read in every language Strava offers. Sport names, gear sports and component types are only known in English, so in an export in another language:

- an activity with a file has the sport of its file, and an activity without one has the sport of the export's files that Strava gives the same sport name, or Workout when there is none,
- your gear does not become the default gear of the sports its file lists, and
- a component whose type is not in English is skipped.

An activity without a file fails when its date cannot be read, because nothing else says when it took place.

Recommended procedure:

1. Back up your database.
2. Optionally, import or create gear the export does not hold, or import its gear files on their own (see below). The [activity import](#activities-and-photos) imports `bikes.csv`, `shoes.csv` and `components.csv` itself, before the activities. Activities are linked to gear by name, so gear has to exist first.
3. Import the export, ideally after a small test import.

### Gear (bikes and shoes)

In the settings "Import" page, choose "Import bikes" or "Import shoes" and upload the `bikes.csv` or `shoes.csv` from your export. The file needs a header row with `Bike Name`, `Bike Brand`, `Bike Model` (bikes) or `Shoe Name`, `Shoe Brand`, `Shoe Model` (shoes). In another language, the same columns in the same order are read. When it is done, Endurain tells you how many were imported and how many rows were skipped.

- Gear is screened for duplicates by nickname, case-insensitively and across bikes and shoes, so existing gear with the same nickname prevents the import of that item, and uploading the same file again imports nothing and skips every row.
- All gear is imported as active.
- A file with a name, brand or model longer than 250 characters is refused, and none of its gear is imported.
- Names are kept as written, `+` characters included, with only surrounding spaces removed, so an activity's gear in `activities.csv` finds them.
- Strava allows shoes with no name, Endurain does not: such a shoe is named after its brand and model, "Brand Model", and "Brand Model (2)", "Brand Model (3)" and so on when a shoe of the file has that name or an earlier nameless shoe took it (whatever the case). A nameless shoe with neither brand nor model is named "Unnamed Shoe N". The name depends on the file alone, so importing it again skips the shoe, as does gear you already have of that name. Activities still find such a shoe by the brand and model Strava writes for it in `activities.csv`.
- Gear that is already present because you linked Strava is not imported again.
- A bike or shoe becomes your default gear for the activity types its `Bike Default Sport Types` or `Shoe Default Sport Types` column lists (for example, `Ride|Virtual Ride`), also when you already had that gear. Defaults only fill gaps: an activity type that already has a default gear of that gear type keeps it, and an activity type that two of the file's gears list gets neither. Sports Endurain has no type for, and activity types that do not take that kind of gear, are ignored.

### Components

Choose "Import components" and upload the `components.csv` from your export, after importing or creating your bikes. The file needs a header row with `Bike Name`, `Component Type`, `Component Brand` and `Component Model`. In another language, the same columns in the same order are read. Each row becomes a component of the bike it names, active, with the brand and model of the row.

Strava's component types become these Endurain types:

| Strava | Endurain |
|--------|----------|
| Frame, Fork, Headset, Handlebar, Stem, Seatpost, Saddle, Pedals | Frame, Fork, Headset, Handlebar, Stem, Seatpost, Saddle, Pedals |
| Front Wheel, Rear Wheel, Front Tire, Rear Tire | Front wheel, Back wheel, Front tire, Back tire |
| Chain, Cassette, Crankset, Chainrings, Bottom Bracket | Chain, Cassette, Crankset, Chainrings, Bottom bracket |
| Front Derailleur, Rear Derailleur, Shift Levers, Front Shifter Cable, Rear Shifter Cable | Front derailleur, Rear derailleur, Shift levers, Front shifter cable, Rear shifter cable |
| Front Brake, Rear Brake, Front Brake Lever, Rear Brake Lever, Front Brake Cable, Rear Brake Cable, Front Brake Pads, Rear Brake Pads, Front Brake Rotor, Rear Brake Rotor | The same, with "Rear" shown as "Back" |
| Front Shock, Rear Shock | Front shock, Rear shock |

A row is skipped, and counted as skipped, when:

- its bike is not one of your bikes, or two of your bikes have that name (names are compared ignoring case and extra spaces),
- its component type is not in the table,
- the bike already has a component of the same type, brand and model (ignoring case), which also means uploading the file again imports nothing, or
- a brand or model is longer than 250 characters.

The file has no purchase date, so each component is dated the day you import it. Its wear counts only the activities from that day on, not the rides you did before; set the purchase date of a component to the day you fitted it to count earlier activities.

### Activities and photos

Upload the Strava export ZIP as it came from Strava, with `activities.csv`, `activities/` and `media/` at its top level. If you zip the export yourself, zip its contents, not the folder that holds them: a ZIP whose `activities.csv` is inside a folder, or that has no `activities.csv`, is refused before the import starts, and so is a folder in which `activities.csv` is missing. Only `activities/<file>` at the top level counts as an activity file; `__MACOSX` entries are ignored. Or extract the export into:

- Folder: `data/activity_files/strava_import/<your user id>/`

The import:

- first imports the gear in `bikes.csv`, `shoes.csv` and then `components.csv` at the top level, each if present, as the [gear](#gear-bikes-and-shoes) and [component](#components) imports above do. A gear file that cannot be read (missing columns, a malformed row, a value too long, over 2 MiB) fails the import before any activity is imported, with nothing of the gear stored,
- reads each file in `activities/`,
- applies the name, description, private note and gear listed in `activities.csv`, and the activity type where it adds to what the file says (see below),
- sets the perceived exertion you gave the activity on Strava (1 to 10, stored as 10 to 100) when the file records none; a value outside 1 to 10 is ignored,
- keeps the Strava activity id as a Strava source of the activity, so a later Strava sync recognises it; unlinking Strava keeps the activity and its Strava id, also when a Strava sync stored the activity before the export, except for an activity the export lists without a file that only the sync stored,
- attaches the photos listed for each activity from `media/` (images only, not videos).

Activities that Strava lists without a file (ones you entered by hand, or logged without a recording) are imported too, after the files, as manual activities: they take the name, type (Workout for a sport Endurain has no type for), start, elapsed and moving time, distance, average and maximum heart rate, average and maximum speed, elevation gain and loss, description, private note, perceived exertion, gear and photos listed for them in `activities.csv`, and keep the Strava activity id as a Strava source like the others. They have no streams, laps or map, and their calories are estimated from the activity type, as for any activity entered by hand. An activity you already have (the same Strava activity, or one of the same time and sport) is not imported again and is counted as already present; the Strava activity id it lacked is added to it (except to an activity only a Strava sync stored, which stays as it is), and so are any photos it lacked, so repeating an import that failed halfway completes it. A recording of the same effort that you import later replaces the numbers of the manual activity, as for one you entered yourself. A row whose date, elapsed time or distance cannot be read, or whose values are beyond what an activity holds (an elapsed time over one week, as for an activity you enter by hand, a moving time over the elapsed time, a distance, elevation or heart rate over 2,147,483,647, or a speed or pace of 10,000,000,000 or more), is counted as failed, and the import goes on. An export that holds only activities without a file is imported; the export must still contain `activities.csv` at the top level.

Strava privacy zones and per-activity visibility aren't imported. Imported activities use your Endurain privacy defaults, so review your privacy settings before you import.

The activity type in `activities.csv` does not replace the type Endurain reads from the file when they are the same sport, because the file is more precise: a Strava "Run" stays a trail run or a treadmill run, a "Ride" stays a mountain bike ride, and a "Virtual Ride" stays an indoor ride. Strava's "Workout" never replaces the file's type, as Strava uses it for anything without a sport of its own. A type that is another sport replaces the file's, because it is your correction on Strava: a "Walk" recorded as a run becomes a walk, and a "Crossfit" recorded as a workout becomes Crossfit. A multisport activity keeps its type. A Strava sport Endurain has no type for leaves the file's type as it is.

The private note of an activity is imported as its private note, which only you can see. The gear named in `activities.csv` is matched to your gear by name, ignoring case and extra spaces. A name that two of your gear items answer to (for example one item's nickname that is also another's brand and name together) matches neither, and the activity gets no gear from the file.

A multisport file, a triathlon for example, is one activity with its legs in Endurain, while Strava lists each leg as an activity of its own with a copy of the file. Every copy of the file is read and the group is stored once. Each leg takes the name, description, private note, type and gear of the row that lists it, the multisport activity takes the name and description of the first leg's row, and it keeps the Strava id and the photos of every row. A row is matched to a leg by its date, which must be the leg's start to the second, and to the file by its copy: a row whose copy is missing from the export, or holds another file, gives its leg nothing, and a row dated at none of the file's legs is left out and counted as not matched when the import finishes. Groups you imported before this change gain the Strava ids and photos they lacked when you import the export again, but their legs keep their names, gear and the edits you made to them.

To do a small test import, put only a few files into `activities/`, together with the full `activities.csv` and `media/`. When you import from your folder, only the activity files are removed afterwards: `activities.csv`, the gear files and `media/` stay, so you can add more files to `activities/` and import again until you have imported them all.

### Editing the CSV files

You can correct the CSV files before you import them, for example to rename activities, name their gear or give a sport in English. Endurain reads these columns of `activities.csv` and ignores the rest:

| Column | Position | What it holds |
|--------|----------|---------------|
| `Activity ID` | 1 | Strava's number of the activity. Do not change it: it is how a later import or sync recognises the activity |
| `Activity Date` | 2 | The start in UTC, such as `Oct 21, 2023, 8:13:28 PM`. An activity with a file starts when its file says; the date only matches the legs of a multisport file |
| `Activity Name` | 3 | The name, cut at 250 characters |
| `Activity Type` | 4 | The sport in English, such as `Ride`, `Trail Run` or `Weight Training` |
| `Activity Description` | 5 | The description |
| `Activity Private Note` | 11 | The private note |
| `Activity Gear` | 12 | The name of one bike or shoe, as `bikes.csv`, `shoes.csv` or your gear in Endurain has it |
| `Filename` | 13 | The activity's file, such as `activities/123.fit.gz`; empty for an activity without one |
| `Elapsed Time` (second) | 16 | Seconds |
| `Moving Time` | 17 | Seconds, at most the elapsed time |
| `Distance` (second) | 18 | Metres |
| `Max Speed`, `Average Speed` | 19, 20 | Metres per second |
| `Elevation Gain`, `Elevation Loss` | 21, 22 | Metres |
| `Max Heart Rate` (second) | 31 | Beats per minute; the first is used when this one is empty |
| `Average Heart Rate` | 32 | Beats per minute |
| `Perceived Exertion` | 44 | 1 to 10 |
| `Media` | Last | The photos, such as `media/1.jpg`, separated by a vertical bar; at most 50 per activity |

- The times, distance, speeds, elevation and heart rates are used only for an activity without a file. Otherwise they come from the file.
- Strava writes `Elapsed Time`, `Distance` and `Max Heart Rate` twice. Change the second: the first is a copy for display.
- Write numbers with a point for decimals and no thousands separator or unit, such as `12500.5`. Any other number is ignored.
- With English headers, columns are found by header. They can be in any order and you can delete those not in the table, but `Activity ID`, `Activity Date`, `Activity Name`, `Activity Type`, `Activity Description`, `Activity Gear`, `Filename` and `Media` have to be there. Keep both copies of a column that is there twice, or its second copy is not found.
- With headers in another language, columns are found by position, so do not add, delete, move or rename any. Values can still be changed: a sport written in English in `Activity Type`, in the default sports of `bikes.csv` and `shoes.csv`, or a component type in English in `components.csv`, is recognised.
- Save the file as UTF-8 with commas between the columns. A spreadsheet application can change dates and long numbers when it opens the file, or save it with semicolons, so import the columns as text or use a text editor, and keep a copy of the original.

Importing again does not change the name, sport, gear or other values of an activity you already have, so edit the files before you import.

### Limitations

An import can be [undone](#undoing-an-import), but values it changed on an activity you already had stay changed.

Large exports take a while: each file is parsed, enriched and stored, and the import works through them in batches. You can follow the count on the page.

Comments on media are not imported (Endurain does not have comments on media).

If you had several unnamed shoes with the same brand and model in Strava, `activities.csv` names them all the same way, so their activities are all linked to one of them.

## Importing data from a Garmin data export

Garmin lets you request an export of your account data from its website. The export is a ZIP whose activity files sit in further ZIPs, `DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_*.zip`, and whose activity list, with each activity's name and Garmin Connect id, is in `DI_CONNECT/DI-Connect-Fitness/*_summarizedActivities.json` (one or more parts). The files carry generic names such as "Ride Workout"; the list has the names you see in Garmin Connect.

Upload the ZIP as Garmin sent it; the import opens the `UploadedFiles_*.zip` files inside it. Or extract the export into your folder and import from there, with or without extracting the `UploadedFiles_*.zip` files as well:

- Folder: `data/activity_files/garmin_import/<your user id>/`

The import:

- creates the gear in the export's `*_gear.json`, with its name, type (bike or shoes), start date and whether it is retired. Gear you already have, by its Garmin Connect id or its name, is skipped,
- makes the gear Garmin Connect uses by default for an activity type your default for that type, where you have none yet, once the activities are in: an activity Garmin Connect lists without gear is not given it. When two pieces of one kind are the default of a type, neither is taken,
- reads every .fit, .tcx, .gpx and .gz file, in any folder and in the `UploadedFiles_*.zip` files. Most of the .fit files in an export are the watch's sleep, monitoring and settings; they are left out and counted,
- finds each activity in the summary by its start time: the entry that starts in the same second, or else the only entry that starts within a minute of it,
- applies that entry's name and description, links the gear you used, and keeps its Garmin Connect id, so a later Garmin Connect sync recognises the activity and does not download it again,
- applies the perceived exertion and feeling you gave the activity in Garmin Connect, where the file has none,
- adds the health history once the activities are in: see [Health history](#health-history),
- applies the type the activity has in Garmin Connect, such as trail running for a run you corrected there. A general type (running, cycling, swimming, walking) does not replace a more exact one of the same sport in the file, and a type Endurain does not have leaves the file's.

An activity no entry matches, or that two entries could both be, keeps what its file says and has no Garmin Connect id. A multisport activity takes its own entry, and each of its legs the entry of the leg that starts in the same second, with that leg's name and gear. An export with neither a `*_summarizedActivities.json` nor a file of [health history](#health-history) is refused before anything is imported. With health files but no `*_summarizedActivities.json`, any activity files are imported too and keep what they say.

### Health history

The import reads your health history from the export too, whether or not your account is linked to Garmin Connect. An export with health history and no activities, from a watch you use for health only, is imported the same way:

| Data | From | What is stored |
| ---- | ---- | -------------- |
| Steps | `UDSFile_*.json` | The total of each day |
| Sleep | `*_sleepData.json` | Each night's start and end, the time in each stage, awakenings, restless moments, stress, SpO2, respiration and overall sleep score |
| Sleep | `UDSFile_*.json`, `*_healthStatusData.json` | The resting heart rate and the average heart rate variability of the night. A day without a night has no record to keep them in, so they are left out |
| Weight | `*_userBioMetrics.json` | The last weigh-in of each day, with body fat, body water, bone and muscle mass where the scale measured them |

The records belong to the [data source](health.md#data-sources) Garmin Connect, as if a sync had fetched them, so what you or an app entered for the same day stays. A day that already has a Garmin Connect record keeps it: the import only fills in the values it lacks. So the order in which you sync and import does not matter, and importing the same export again changes nothing.

When it ends, the page shows for each kind how many days were added, completed or already present, and how many entries were skipped because their values are not valid. A health file that cannot be read is counted and the rest is imported.

### Limitations

An import can be [undone](#undoing-an-import), but values it changed on an activity you already had stay changed.

The export has less about a night than Garmin Connect does: no timeline of the sleep stages, no skin temperature and no heart rate other than the resting one. If you link your account, **Retrieve health data** adds them for the days it covers. The export's other health data (body battery, stress through the day, hydration and the like), courses, workouts and personal records are not imported.

Activities you already imported, from the files or from an earlier import, keep what they have.

Photos are not imported either, because the export does not say which activity a photo belongs to. It holds no photo files, only a list of download links in `DI_MEDIA_GDPR_SERVICE/Media-MEDIA-1.json`, each with an id but no activity, date or caption, and the photos themselves rarely keep the time they were taken. To keep them:

1. Open each `exportUrl` of that file in a browser and save the photo. Do it soon after you get the export, as Garmin may stop serving the links.
2. [Add the photo](activities.md#changing-an-activity) to its activity in Endurain.

The links open without signing in to Garmin, so anyone who has your export can see the photos. Do not share it.

## Importing data from a Nike Run Club export

Nike Run Club has no export button in the app, but Nike sends your data on request: sign in at <https://www.nike.com/member/settings/privacy> and click "Request Data" under "Download Your Data". The export is a ZIP with one .tcx file per run. These files can't be imported directly: the values are wrapped in whitespace, heart rate is stored in trackpoints without GPS, and pauses and run names are lost.

Convert them to .fit first with the third-party tool [nrc2fit](https://github.com/ycanerol/nrc2fit):

```sh
uvx --from git+https://github.com/ycanerol/nrc2fit nrc2fit nikeuserdata.zip nrc-fit/
```

Then import the .fit files with the generic bulk import: zip the `nrc-fit` folder and upload it from the "Import" page, or copy its files into your folder, `data/activity_files/bulk_import/<your user id>/`. Run names, moving time, heart rate, cadence, treadmill runs, and NRC's mood and perceived effort are carried over.

## Developer notes

While most of the import processes are documented over in the features / importing area, this document houses notes specifically targeted to developers.

### Upload validation

All multipart import uploads are validated through `backend.app.core.file_uploads` before they are parsed or persisted. Use `read_validated_upload_sync(file, kind=...)` for uploads that are consumed in memory or handed to the storage provider, and `save_validated_upload_sync(file, kind=..., upload_dir=..., filename=...)` for uploads that are written to disk, such as the profile ZIP import. Every entry point is synchronous: the `safeuploads` validators refuse a thread that runs an event loop, so call them from a synchronous route, a job or a worker pool.

Activity uploads use server-generated filenames and `UploadKind.ACTIVITY` or `UploadKind.GZIP`; decompressed gzip payloads are re-validated as `UploadKind.ACTIVITY` before parsing. Validation failures are raised as `core.exceptions` domain errors: `PayloadTooLargeError` (413) for a size violation, `InvalidInputError` (400) for content the validators reject and `ProcessingError` (500) otherwise. They are rendered as problem documents (see [Errors, concurrency and rate limits](../integrate/errors-and-limits.md)); the `safeuploads` error code is logged, not returned.

### Bulk import

Each activity records where its data came from as sources: an imported file, a Garmin Connect or Strava activity, or an unknown origin. A source says how it arrived (`upload`, `bulk_import`, `strava_sync` or `garmin_sync`) and when, and an uploaded file also says which app sent it. A file from a bulk import has a source that arrived by `bulk_import`.

A Strava export import also keeps the Strava activity id the export lists the file under, as a Strava source of the activity beside its file source. The activity is not linked to Strava as a service: the file keeps it yours, and unlinking Strava keeps it. Its Strava id lets you open it on Strava, and a later Strava sync recognises the activity by that id and does not store it again.

A Garmin export's activity files are in ZIPs inside it. A format names the ZIPs its import opens (`BulkImportFormat.nested_archives`), and the upload check inspects the content of those and no others: any other ZIP inside an archive is accepted unread and never opened.

A Garmin export import keeps the Garmin Connect activity id its summary lists the activity under, as a Garmin source of the activity that arrived by `bulk_import`, with the start a Garmin Connect sync stores (the recording's start in whole seconds, none for a multisport activity). A later Garmin Connect sync finds that id and skips the activity. The source brings no data of its own, so it ranks with the imported file, and a better file of the same effort still recomputes the activity.
