import type { GeoPoint } from '@/composables/useMapProvider'
import type { PublicUser } from '@/features/users/types'
import type { Schemas } from '@/types'
import type { ClientApp } from '@/utils/clientApp'
import type { PeriodRange } from '@/utils/datetime'

/**
 * Wire shapes from the generated OpenAPI schema. Kept as the boundary types so a
 * backend contract change surfaces here as a TypeScript error rather than a
 * silent runtime mismatch; the mappers in `services/activities.ts` translate
 * them into the camelCase domain models below.
 */
export type ActivityDto = Schemas['ActivityRead']
export type ActivitySummaryDto = Schemas['ActivitySummaryRead']
export type ActivitySamplesDto = Schemas['ActivitySamplesRead']
export type ActivityLapDto = Schemas['ActivityLapsRead']
export type ActivityEditDto = Schemas['ActivityEdit']
export type ManualActivityDto = Schemas['ManualActivityCreate']
export type ActivityMediaDto = Schemas['ActivityMediaRead']
export type ActivityWorkoutStepDto = Schemas['ActivityWorkoutStepsRead']
export type ActivitySetDto = Schemas['ActivitySetsRead']
export type ActivityClimbDto = Schemas['ActivityClimbsRead']
export type ActivityLengthDto = Schemas['ActivityLengthsRead']
export type RecordEffortDto = Schemas['BestEffortRead'] | Schemas['ActivityRecordEmbedded']
export type BestEffortDto = Schemas['BestEffortRead']
export type ActivityBestEffortDto = Schemas['ActivityBestEffortRead']
export type ActivityTrackDto = Schemas['TrackOverviewRead']
export type ActivityTrackPageDto = Schemas['TrackOverviewPage']

/** The sport an activity records, as the backend names it. */
export type ActivityType = Schemas['ActivityType']

/** A record, as the backend names it. */
export type RecordType = Schemas['RecordType']

/**
 * A goal of its owner an activity completed. The target and the total stay with the owner.
 *
 * @property interval - The period of the goal.
 * @property activityType - The group of activity types the goal counts.
 * @property metric - What the goal adds up.
 */
export interface CompletedGoal {
  interval: Schemas['ActivityCompletedGoalEmbedded']['interval']
  activityType: Schemas['ActivityCompletedGoalEmbedded']['activity_type']
  metric: Schemas['ActivityCompletedGoalEmbedded']['goal_type']
}

/** A sport that has records, as the backend names it. */
export type RecordSport = Schemas['RecordSport']

/**
 * What an effort for a record measured. Only the values the record measures are set, and one the owner hides is `null`.
 *
 * @property recordType - The record.
 * @property activityId - The activity the effort is from.
 * @property elapsedSeconds - The time over the distance of a fastest-distance record.
 * @property distanceMeters - The distance of a fastest-distance record, or that of the longest-distance one.
 * @property averagePowerWatts - The mean power of a power record.
 * @property elevationGainMeters - The elevation gain of the most-elevation record.
 */
export interface RecordEffort {
  recordType: RecordType
  activityId: string
  elapsedSeconds: number | null
  distanceMeters: number | null
  averagePowerWatts: number | null
  elevationGainMeters: number | null
}

/**
 * A place an activity, or a leg of it, took in its owner's records when it was done.
 *
 * @property rankWhenSet - The place, 1 to 3, among the efforts the viewer may see.
 * @property startOffsetSeconds - Where in the activity that holds it the effort starts; `null` for a record of the
 *   whole activity.
 * @property endOffsetSeconds - Where in that activity it ends.
 * @property thumbnailPosition - Where the effort ends on the map thumbnail; only on the first place of an
 *   activity, and `null` when the viewer is not served a thumbnail that shows it.
 */
export interface ActivityRecord extends RecordEffort {
  rankWhenSet: number
  startOffsetSeconds: number | null
  endOffsetSeconds: number | null
  thumbnailPosition: ThumbnailPosition | null
}

/** A point of an activity's map thumbnail, as shares of its width from the left and of its height from the top. */
export interface ThumbnailPosition {
  x: number
  y: number
}

/**
 * One activity's effort for a record.
 *
 * @property activityStartAt - When the activity started, or `null` when the viewer is not told.
 * @property timezone - The IANA zone it was recorded in, to show its date in; `null` when unknown or not told.
 */
export interface BestEffort extends RecordEffort {
  activityStartAt: string | null
  timezone: string | null
}

/**
 * A best effort on the page of the activity that holds it.
 *
 * @property startOffsetSeconds - Where in the activity the effort starts.
 * @property endOffsetSeconds - Where in the activity it ends.
 * @property rankWhenSet - The place (1 to 3) it took when it was set, among the efforts the viewer may see; `null`
 *   for a lower one or when the owner hides what it takes.
 */
export interface ActivityBestEffort extends BestEffort {
  startOffsetSeconds: number | null
  endOffsetSeconds: number | null
  rankWhenSet: number | null
}

/**
 * One record and the efforts that hold its places.
 *
 * @property recordType - The record.
 * @property efforts - At most three efforts, best first.
 */
export interface UserRecord {
  recordType: RecordType
  efforts: BestEffort[]
}

/**
 * One keyset slice of the efforts of a record.
 *
 * @property items - The efforts, newest activity first.
 * @property nextCursor - Cursor for the next slice, or `null` at the end.
 * @property detailDays - How many days back the account sees detail, for the owner; `null` without a limit.
 */
export interface BestEffortHistorySlice {
  items: BestEffort[]
  nextCursor: string | null
  detailDays: number | null
}

/** The scale a climb's grade is on, as the backend names it. */
export type ClimbGradeScale = Schemas['ClimbGradeScale']

/** The stroke of a pool length or of a whole pool swim, as the backend names it. */
export type SwimStroke = Schemas['SwimStroke']

/** The unit a pool is measured in. */
export type PoolLengthUnit = Schemas['PoolLengthUnit']

/** Where an activity's calories came from: the recording, or an estimate from power, heart rate or MET. */
export type CaloriesMethod = Schemas['CaloriesMethod']

/** A format the server writes an activity as for download. */
export type ActivityExportFormat = Schemas['ExportFormat']

/** Who may see an activity. */
export type ActivityVisibility = Schemas['ActivityVisibility']

/**
 * Per-sport aggregated stats for a timeframe (this week / this month). Keys are
 * sport names (`run`, `bike`, `swim`, …); each value is a {@link ActivitySportStats}.
 * Used by the home dashboard's distance/time/calories summary. The wire shape is
 * already clean (sport-keyed, numeric defaults), so the domain model reuses it.
 */
export type ActivityStats = Schemas['ActivityStatsRead']

/** Aggregated distance (m), time (s), and calories (kcal) for one sport. */
export type ActivitySportStats = Schemas['ActivitySportStats']

/** A sport key present in {@link ActivityStats}. */
export type ActivitySportKey = keyof ActivityStats

/** A metric kind that can be rendered as a stream chart. */
export type StreamMetric =
  'hr' | 'power' | 'cadence' | 'elevation' | 'velocity' | 'pace' | 'temperature'

/** Time spent in one zone of a heart-rate, power or pace breakdown. */
export interface ZoneBucket {
  /** Zone number, 1 for the easiest zone. */
  zone: number
  /** Share of time spent in the zone, 0–100. */
  percent: number
  /** Lower bound, inclusive (bpm, watts or metres per second); `null` for zone 1. */
  low: number | null
  /** Upper bound, exclusive (bpm, watts or metres per second); `null` for the last zone. */
  high: number | null
  /** Seconds spent in the zone. */
  timeSeconds: number
}

/** One sampled channel: a value per sample, `null` where a sample has none. */
export type StreamChannel = (number | null)[]

/**
 * An activity's samples on one timeline. Every channel is aligned with `offsetsMs`; a channel is
 * `null` when the activity has none or the server hides it from the viewer.
 */
export interface ActivityStreams {
  /** Each sample's time in milliseconds from the activity start. */
  offsetsMs: number[]
  /** Latitude in decimal degrees. */
  latitude: StreamChannel | null
  /** Longitude in decimal degrees. */
  longitude: StreamChannel | null
  /** Elevation in metres. */
  elevation: StreamChannel | null
  /** Heart rate in bpm. */
  heartRate: StreamChannel | null
  /** Power in watts. */
  power: StreamChannel | null
  /** Cadence (rpm; steps per minute on foot: running, walking, hiking, snowshoeing). */
  cadence: StreamChannel | null
  /** Speed in metres per second. */
  speed: StreamChannel | null
  /** Pace in seconds per metre. */
  pace: StreamChannel | null
  /** Temperature in degrees Celsius. */
  temperature: StreamChannel | null
  /** Distance from the activity start in metres. */
  distance: StreamChannel | null
  /** Heart-rate zone buckets, or `null` when none are available. */
  hrZones: ZoneBucket[] | null
  /** Power zone buckets, or `null` when none are available. */
  powerZones: ZoneBucket[] | null
  /** Pace zone buckets (bounds in metres per second), or `null` when none are available. */
  paceZones: ZoneBucket[] | null
  /**
   * Aerobic decoupling of a long, steady effort in percent, negative when the second half gave more
   * output per heartbeat; `null` when there is none.
   */
  decouplingPercent: number | null
}

/** A single lap/split within an activity. */
export interface ActivityLap {
  id: string
  /** Distance in metres. */
  totalDistance: number | null
  /** Elapsed (wall-clock) time in seconds. */
  totalElapsedTime: number | null
  /** Moving time in seconds. */
  totalTimerTime: number | null
  /** Average pace in seconds per metre. */
  enhancedAvgPace: number | null
  /** Average speed in metres per second. */
  enhancedAvgSpeed: number | null
  /** Ascent in metres. */
  totalAscent: number | null
  /** Average heart rate in bpm. */
  avgHeartRate: number | null
  /** Average cadence (raw). */
  avgCadence: number | null
  /** Total cycles (e.g. strides, pedal revolutions, or swim strokes). */
  totalCycles: number | null
  /** Lap intensity label (e.g. `active`, `rest`). */
  intensity: string | null
}

/**
 * One planned step of a structured workout (strength reps, swim stroke, etc.).
 * `repeat_until_steps_cmplt` steps are expanded before display.
 */
export interface ActivityWorkoutStep {
  /** Duration kind: `time`, `reps`, `repeat_until_steps_cmplt`, etc.; null when the file named none. */
  durationType: string | null
  /** Duration value: seconds for `time`, repetition count for `reps`. */
  durationValue: number | null
  /** FIT exercise category code (pairs with {@link exerciseName}). */
  exerciseCategory: number | null
  /** Canonical FIT profile key of the category (e.g. `bench_press`); `null` when unknown. */
  exerciseCategoryKey: string | null
  /** FIT exercise name code. */
  exerciseName: number | null
  /** Canonical FIT profile key of the exercise (e.g. `barbell_bench_press`); `null` when unknown. */
  exerciseNameKey: string | null
  /** Prescribed weight (raw units). */
  exerciseWeight: number | null
  /** Step intensity label (e.g. `active`, `rest`, `warmup`). */
  intensity: string | null
  /** Backend message index (ordering / repeat target). */
  messageIndex: number
  /** The step's own custom name from the file; plain user text, never HTML. */
  name: string | null
  /** Secondary target value (e.g. the swim stroke when `targetType` is `swim_stroke`). */
  secondaryTargetValue: string | null
  /** Target kind (e.g. `swim_stroke`). */
  targetType: string | null
  /** Target value (e.g. repeat count for `repeat_until_steps_cmplt`). */
  targetValue: number | null
}

/** One performed set of a strength/structured workout. */
export interface ActivityWorkoutSet {
  id: string
  /** FIT exercise category code (pairs with {@link categorySubtype}). */
  category: number | null
  /** Canonical FIT profile key of the category; `null` when unknown. */
  categoryKey: string | null
  /** FIT exercise name code. */
  categorySubtype: number | null
  /** Canonical FIT profile key of the exercise; `null` when unknown. */
  categorySubtypeKey: string | null
  /** Set duration in seconds. */
  duration: number
  /** Repetition count. */
  repetitions: number | null
  /** Set type label (e.g. `active`, `rest`). */
  setType: string
  /** Weight lifted (raw units). */
  weight: number | null
}

/** One climb of a climbing activity: a route or boulder problem tried once. */
export interface ActivityClimb {
  id: string
  /** Climb duration in seconds; `null` when not recorded. */
  duration: number | null
  /** The scale the grade is on; `null` when not recorded. */
  gradeScale: ClimbGradeScale | null
  /** The grade as climbers write it (e.g. `V5`, `6a+`); `null` for an ungraded climb. */
  grade: string | null
  /** The grade's place within its scale, higher for harder; comparable on the same scale only. */
  gradeRank: number | null
  /** Whether the climb was completed; `null` when not recorded. */
  completed: boolean | null
  /** Whether the device marked the climb as sent; `null` when not recorded. */
  sent: boolean | null
  /** Falls during the climb; `null` when not recorded. */
  falls: number | null
}

/** One length of the pool in a pool swim, rests left out. */
export interface ActivityLength {
  id: string
  /** The place of the length in the swim, from 1. */
  number: number
  /** The place of its lap in the activity's laps, from 1; `null` when the device recorded no laps. */
  lapNumber: number | null
  /** Duration in seconds; `null` when not recorded or hidden. */
  duration: number | null
  /** Strokes; `null` when not recorded, as in a drill, or hidden. */
  strokes: number | null
  /** The stroke swum; `null` when not recorded. */
  swimStroke: SwimStroke | null
}

/**
 * Per-field privacy flags. For non-owners (and unauthenticated viewers) a `true`
 * flag hides the corresponding metric/section; owners always see everything.
 */
export interface ActivityPrivacy {
  hideStartTime: boolean
  hideLocation: boolean
  hideMap: boolean
  hideHr: boolean
  hidePower: boolean
  hideCadence: boolean
  hideElevation: boolean
  hideSpeed: boolean
  hidePace: boolean
  hideLaps: boolean
  hideWorkoutSetsSteps: boolean
  hideGear: boolean
  hidePhotos: boolean
  hideCalories: boolean
}

/**
 * The stretch of a recording to keep, in milliseconds from the instant the recording began: what
 * `POST /activities/{id}/trim` asks for, and `null` bounds on the body mean keep every sample.
 */
export interface TrimWindow {
  startMs: number
  endMs: number
}

/**
 * What an activity would say about itself if it kept a stretch of its recording, as the server
 * computes it from the samples the stretch holds. Each field means what the field of the same name
 * on {@link ActivitySummary} means, so an open trim strip hands these to the tiles in place of the
 * activity's own.
 */
export interface TrimPreview {
  distance: number
  totalElapsedTime: number | null
  totalTimerTime: number | null
  pace: number | null
  averageSpeed: number | null
  maxSpeed: number | null
  elevationGain: number | null
  elevationLoss: number | null
  averageHr: number | null
  maxHr: number | null
  averagePower: number | null
  maxPower: number | null
  normalizedPower: number | null
  averageCadence: number | null
  maxCadence: number | null
  totalCycles: number | null
  calories: number | null
  caloriesMethod: CaloriesMethod | null
}

/**
 * The social summary of an activity.
 *
 * @property likeCount - How many likes the activity received.
 * @property commentCount - How many comments are on the activity.
 * @property viewerLikeId - The id of the viewer's own like, or `null` when they have not liked it.
 * @property isLikeListVisible - Whether the viewer may list who liked (the owner and accepted followers).
 * @property recentLikers - Up to three of the latest likers, newest like first; empty unless the viewer may list who liked.
 */
export interface ActivitySocial {
  likeCount: number
  commentCount: number
  viewerLikeId: string | null
  isLikeListVisible: boolean
  recentLikers: PublicUser[]
}

/**
 * Clean camelCase activity as the list responses return it (the list, the feed, a user's week and
 * the search): everything except the owner-only private notes. Decoupled from the wire DTO via
 * {@link mapActivitySummary} so views never touch snake_case and a schema change is caught at the
 * mapper boundary.
 */
export interface ActivitySummary {
  id: string
  userId: string | null
  name: string
  description: string | null
  activityType: ActivityType
  visibility: ActivityVisibility
  isHidden: boolean
  gearIds: string[]
  /**
   * The multisport activity this activity is a leg of, or `null` for every other activity (a
   * multisport activity included).
   */
  parentActivityId: string | null

  /**
   * Row version behind the `ETag`. Sent back as `If-Match` on save so an edit
   * built from a stale copy is refused instead of overwriting whoever saved in
   * between. `null` when the activity came from a response that omits it.
   */
  version: number

  /**
   * Activity start as a UTC instant (ISO 8601 with offset), or `null` when the
   * owner hid it. Always render it through `useDateTimeFormat` with
   * {@link Activity.timezone} — never with the viewer's local zone — so the
   * activity reads in the timezone it was recorded in.
   */
  startTime: string | null
  /**
   * IANA timezone the activity was recorded in, resolved from its GPS track at
   * import time (or the server default for GPS-less indoor activities).
   */
  timezone: string | null
  city: string | null
  town: string | null
  country: string | null

  /** Total distance in metres. */
  distance: number
  /** Average pace in seconds per metre. */
  pace: number | null
  /** Average speed in metres per second. */
  averageSpeed: number | null
  /** Max speed in metres per second. */
  maxSpeed: number | null
  averageHr: number | null
  maxHr: number | null
  averagePower: number | null
  maxPower: number | null
  normalizedPower: number | null
  averageCadence: number | null
  maxCadence: number | null
  /** Elevation gain in metres. */
  elevationGain: number | null
  /** Elevation loss in metres. */
  elevationLoss: number | null
  /** Elapsed (wall-clock) time in seconds. */
  totalElapsedTime: number | null
  /** Moving time in seconds. */
  totalTimerTime: number | null
  calories: number | null
  /** Where the calories came from, or `null` when there are none. */
  caloriesMethod: CaloriesMethod | null
  /** Total cycles (e.g. jump-rope jumps, strides, pedal revolutions, or strokes). */
  totalCycles: number | null
  /** Length of the pool of a pool swim in metres, or `null` when not recorded. */
  poolLength: number | null
  /** The unit the pool is measured in, or `null` when not recorded. */
  poolLengthUnit: PoolLengthUnit | null
  /** Pool lengths swum, rests left out, or `null` unless the device timed each. */
  lengthCount: number | null
  /** The stroke of a pool swim, `mixed` for several, or `null` when not recorded. */
  swimStroke: SwimStroke | null

  stravaActivityId: number | null
  garminActivityId: number | null

  /** The athlete's perceived exertion (10 to 100); `null` when unset and for anyone but the owner. */
  workoutRpe: number | null
  /** The athlete's feeling (0 to 100); `null` when unset and for anyone but the owner. */
  workoutFeeling: number | null

  /**
   * Servable URL of the pre-rendered static map thumbnail, when one exists and
   * the viewer may see the map. The home
   * feed renders this lightweight image instead of mounting a live map per card.
   */
  mapThumbnailUrl: string | null

  /**
   * The activity's photos as embedded by the feed, a user's activities, the legs and the detail, so
   * a card needs no request of its own. Empty on every other response, and while the activity hides
   * them from the viewer.
   */
  media: ActivityMedia[]

  /**
   * Offset of the first sample the activity keeps, in milliseconds from the instant its recording
   * began, or `null` together with {@link trimEndMs} when it keeps every sample. Both arrive on the
   * owner's reads, where the trim route is available.
   */
  trimStartMs: number | null
  /** Offset of the last sample the activity keeps; see {@link trimStartMs}. */
  trimEndMs: number | null

  /**
   * The likes and comment counts and the viewer's own like. Set on the feeds, another user's
   * activity list and the signed-in detail; `null` on every other response.
   */
  social: ActivitySocial | null

  /**
   * The places the activity and its legs took in its owner's records, the one that says the most
   * first. Set where {@link social} is, empty elsewhere.
   */
  personalRecords: ActivityRecord[]

  /**
   * The goals of its owner the activity and its legs completed, the longest period first. Set where
   * {@link social} is and empty elsewhere, and for another user unless the owner shares them.
   */
  completedGoals: CompletedGoal[]

  privacy: ActivityPrivacy
}

/** What a source of an activity is: an imported file, a Garmin or Strava activity, an entry by hand or unknown. */
export type ActivitySourceKind = Schemas['ActivitySourceRead']['kind']

/**
 * The upload an activity's data comes from.
 *
 * @property app - The app that sent the file.
 * @property origin - The label of the app that recorded it, when the sending app relayed it; otherwise null.
 */
export interface ActivityUpload {
  app: ClientApp
  origin: string | null
}

/**
 * The full activity a single read returns: the {@link ActivitySummary} plus the private notes, whether
 * it is left out of the thresholds, the kind of each source and the upload, which only the owner's
 * single-activity read carries.
 */
export interface Activity extends ActivitySummary {
  privateNotes: string | null
  /** Whether no training threshold is detected from the activity; `false` for anyone but the owner. */
  excludedFromThresholds: boolean
  /** The kind of each source the activity's data came from, oldest first; empty for anyone but the owner. */
  sourceKinds: ActivitySourceKind[]
  /** How the activity was uploaded; `null` when it was not, and for anyone but the owner. */
  upload: ActivityUpload | null
}

/** One page of the activities of a period of the profile's week browser. */
export interface WeekActivitiesPage {
  /** The activities on the page, mapped to the clean model. */
  items: ActivitySummary[]
  /** The number of the page after it, or `null` on the last one. */
  nextPage: number | null
}

/** One page of a user's activities plus the server-reported total count. */
export interface ActivitiesPage {
  /** The activities on the current page, mapped to the clean model. */
  records: ActivitySummary[]
  /** Total activities matching the active filters across all pages. */
  total: number
}

/**
 * A photo attached to an activity. `url` is the servable image URL the backend
 * resolved from its storage key; the key itself is not addressable.
 */
export interface ActivityMedia {
  id: string
  activityId: string
  url: string
  /** Latitude it was taken at, or `null` when unknown, hidden from the viewer or locked. */
  latitude: number | null
  /** Longitude it was taken at, set and withheld with the latitude. */
  longitude: number | null
  /** When it was taken (ISO 8601 instant), or `null` when unknown or hidden from the viewer. */
  takenAt: string | null
}

/** Minimal owner identity shown in the activity header. */
export interface ActivityOwner {
  name: string
  avatarUrl: string | null
}

/**
 * The fields an edit sends. The type, the threshold switch and the privacy fields are left out
 * (`undefined`) where the server refuses them: the first two of a multisport activity, the privacy of
 * a leg.
 */
export interface ActivityEditInput {
  name: string
  activityType?: ActivityType
  description: string
  privateNotes: string
  visibility?: ActivityVisibility
  isHidden?: boolean
  excludedFromThresholds?: boolean
  hideStartTime?: boolean
  hideLocation?: boolean
  hideMap?: boolean
  hideHr?: boolean
  hidePower?: boolean
  hideCadence?: boolean
  hideElevation?: boolean
  hideSpeed?: boolean
  hidePace?: boolean
  hideLaps?: boolean
  hideWorkoutSetsSteps?: boolean
  hideGear?: boolean
  hidePhotos?: boolean
  hideCalories?: boolean
  /** Distance in metres; set only for an activity entered by hand, which the edit then changes. */
  distance?: number
  /** Start as an ISO 8601 string with an offset; set only for an activity entered by hand. */
  startTime?: string
  /** Duration in seconds; set only for an activity entered by hand. */
  durationSeconds?: number
  /** Elevation gain in metres; set only for an activity entered by hand. */
  elevationGain?: number
  /** Calories in kilocalories; set only for an activity entered by hand. */
  calories?: number
  /** Perceived exertion (10 to 100); `null` clears it, `undefined` leaves it as it is. */
  workoutRpe?: number | null
  /** Feeling (0 to 100); `null` clears it, `undefined` leaves it as it is. */
  workoutFeeling?: number | null
}

/**
 * What creating an activity by hand sends. Each optional member is `null` when the athlete left it empty,
 * and is then left out of the request so the server applies its default.
 */
export interface ManualActivityInput {
  name: string
  activityType: ActivityType
  /** Start as an ISO 8601 string with the offset of {@link ManualActivityInput.timezone} at that moment. */
  startTime: string
  /** IANA timezone the start is a wall clock in. */
  timezone: string
  durationSeconds: number
  /** Distance in metres; `0` for none. */
  distance: number
  elevationGain: number | null
  calories: number | null
  workoutRpe: number | null
  workoutFeeling: number | null
  description: string
  privateNotes: string
  /** `null` for the athlete's privacy default. */
  visibility: ActivityVisibility | null
  /** The gear to use, `[]` for none, or `null` for the default gear of the sport. */
  gearIds: string[] | null
}

/**
 * Whether an activity is older than the days its owner's account sees in detail, so its streams,
 * laps, pool lengths, workout sets and steps, climbs, and files are not served.
 *
 * @property locked - Whether the detail is not served.
 * @property days - How many days back detail is served, for the owner of a locked activity; `null`
 *   otherwise.
 * @property laps - Whether the activity has laps that are left out.
 * @property lengths - Whether the activity has pool lengths that are left out.
 * @property workout - Whether the activity has workout sets or steps that are left out.
 * @property climbs - Whether the activity has climbs that are left out.
 * @property bestEfforts - Whether the activity has best efforts that are left out.
 */
export interface ActivityDetailLock {
  locked: boolean
  days: number | null
  laps: boolean
  lengths: boolean
  workout: boolean
  climbs: boolean
  bestEfforts: boolean
}

/**
 * An activity with the child collections the detail view shows, as one response carries them.
 *
 * @property activity - The activity.
 * @property laps - Every lap, or `null` when the response held only the first page of them.
 * @property lengths - Every pool length, or `null` when the response held only the first page of them.
 * @property sets - Every performed workout set, or `null` when the response held only the first page.
 * @property climbs - Every climb, or `null` when the response held only the first page of them.
 * @property bestEfforts - Every best effort, or `null` when the response held only the first page of them or, for a
 *   signed-out viewer, none at all.
 * @property workoutSteps - Every planned workout step, or `null` when the response held only the
 *   first page.
 * @property legs - Every leg of a multisport activity, or `null` when the response held only the
 *   first page.
 * @property originalFileFormat - The format of the activity's original file (`fit`, `gpx` or `tcx`),
 *   for its owner; `null` when it has none or the detail is locked, and for anyone else.
 * @property detailLock - Whether the activity's detail is served, and which tables are left out.
 */
export interface ActivityDetail {
  activity: Activity
  laps: ActivityLap[] | null
  lengths: ActivityLength[] | null
  sets: ActivityWorkoutSet[] | null
  climbs: ActivityClimb[] | null
  bestEfforts: ActivityBestEffort[] | null
  workoutSteps: ActivityWorkoutStep[] | null
  legs: ActivitySummary[] | null
  owner: ActivityOwner | null
  originalFileFormat: string | null
  detailLock: ActivityDetailLock
}

/**
 * The files the owner can download from the activity's page.
 *
 * @property originalFormat - The format of the original file, or `null` when there is none.
 * @property canExportGpx - Whether the activity has a position, which a GPX file needs.
 * @property canRefetchFromGarmin - Whether a missing original file can be fetched from Garmin
 *   Connect again: the activity was synced from it, is not a leg, and the owner is linked.
 */
export interface ActivityDownloads {
  originalFormat: string | null
  canExportGpx: boolean
  canRefetchFromGarmin: boolean
}

/**
 * One keyset slice of the following feed.
 *
 * @property items - The slice's activities, newest first.
 * @property nextCursor - Cursor for the next slice, or `null` at the end.
 * @property owners - The owner of each activity on the slice, by user id, as the same response
 *   carries them; `null` for an owner the server left out (inactive, or awaiting approval).
 */
export interface ActivityFeedSlice {
  items: ActivitySummary[]
  nextCursor: string | null
  owners: Map<string, ActivityOwner | null>
}

/**
 * One line of a track on the global map, drawn in the sport of the activity it was recorded on.
 *
 * @property activityType - The type of the activity the line was recorded on: the track's own, or a leg's.
 * @property points - The simplified route.
 */
export interface TrackLine {
  activityType: ActivityType
  points: GeoPoint[]
}

/**
 * One of the viewer's own activities as the global map draws and lists it, its track simplified.
 *
 * @property activityId - The activity.
 * @property activityType - The activity's type.
 * @property name - The activity's name.
 * @property distance - The activity's distance in metres.
 * @property totalTimerTime - The activity's moving time in seconds.
 * @property startTime - When the activity started (ISO 8601 instant).
 * @property endTime - When the activity ended (ISO 8601 instant).
 * @property startDate - The local date it started on (`YYYY-MM-DD`).
 * @property endDate - The local date it ended on (`YYYY-MM-DD`).
 * @property lines - Its own line, or one per leg of a multisport activity that has a track, in start order.
 * @property legTypes - The type of every leg of a multisport activity, with or without a track, in start order;
 *   empty for any other activity.
 * @property detailLocked - Whether it is older than the days the viewer sees in detail, so it has no line.
 */
export interface ActivityTrack extends PeriodRange {
  activityId: string
  activityType: ActivityType
  name: string
  distance: number
  totalTimerTime: number
  startTime: string
  endTime: string
  lines: TrackLine[]
  legTypes: ActivityType[]
  detailLocked: boolean
}

/**
 * One slice of the viewer's tracks for the global map.
 *
 * @property tracks - The slice's tracks, newest first; none when no activity it covers has a track.
 * @property nextCursor - The cursor of the next slice, or `null` on the last one.
 * @property detailDays - How many days back the viewer sees detail; `null` without a limit.
 */
export interface ActivityTrackSlice {
  tracks: ActivityTrack[]
  nextCursor: string | null
  detailDays: number | null
}

/**
 * Consecutive activities where each starts near where the previous one ended, seen as one outing.
 *
 * @property id - Stable identifier (the first activity's id).
 * @property activityIds - Its activities, in order.
 * @property startDate - The local date its first activity started on.
 * @property endDate - The local date its last activity ended on.
 */
export interface Journey extends PeriodRange {
  id: string
  activityIds: string[]
}

/**
 * One outing on the global map: a journey with its activities, or a single activity.
 *
 * @property id - Stable key (the journey id, or the activity id).
 * @property journey - The journey, or `null` for a single activity.
 * @property activities - The activities to list, in order.
 */
export interface Outing {
  id: string
  journey: Journey | null
  activities: ActivityTrack[]
}
