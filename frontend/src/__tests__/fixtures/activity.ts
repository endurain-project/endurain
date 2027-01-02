import type {
  Activity,
  ActivityPrivacy,
  ActivitySummary,
  TrimPreview,
} from '@/features/activities/types'

/** Builds a stable activity-scoped UUID from a small number so ids stay readable in assertions. */
export function activityUuid(n: number): string {
  return `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
}

/** Builds a stable user-scoped UUID from a small number so ids stay readable in assertions. */
export function userUuid(n: number): string {
  return `00000000-0000-4000-9000-${String(n).padStart(12, '0')}`
}

/** All-false privacy flags (nothing hidden). */
export const NO_PRIVACY: ActivityPrivacy = {
  hideStartTime: false,
  hideLocation: false,
  hideMap: false,
  hideHr: false,
  hidePower: false,
  hideCadence: false,
  hideElevation: false,
  hideSpeed: false,
  hidePace: false,
  hideLaps: false,
  hideWorkoutSetsSteps: false,
  hideGear: false,
  hidePhotos: false,
  hideCalories: false,
}

/**
 * Builds an activity domain fixture with overridable fields for tests.
 *
 * @param overrides - Fields to override on the default running activity.
 * @returns A complete {@link Activity}.
 */
export function makeActivity(overrides: Partial<Activity> = {}): Activity {
  return {
    id: activityUuid(1),
    userId: userUuid(7),
    version: 1,
    name: 'Morning run',
    description: null,
    privateNotes: null,
    excludedFromThresholds: false,
    sourceKinds: [],
    upload: null,
    activityType: 'run',
    visibility: 'public',
    isHidden: false,
    gearIds: [],
    parentActivityId: null,
    startTime: '2024-05-01T07:00:00Z',
    timezone: 'Europe/Lisbon',
    city: 'Lisbon',
    town: null,
    country: 'Portugal',
    distance: 10000,
    pace: 0.3,
    averageSpeed: null,
    maxSpeed: null,
    averageHr: 150,
    maxHr: 175,
    averagePower: null,
    maxPower: null,
    normalizedPower: null,
    averageCadence: 85,
    maxCadence: 95,
    elevationGain: 120,
    elevationLoss: 110,
    totalElapsedTime: 3600,
    totalTimerTime: 3500,
    calories: 600,
    caloriesMethod: 'recorded',
    totalCycles: null,
    poolLength: null,
    poolLengthUnit: null,
    lengthCount: null,
    swimStroke: null,
    stravaActivityId: null,
    workoutRpe: null,
    workoutFeeling: null,
    garminActivityId: null,
    mapThumbnailUrl: null,
    media: [],
    social: null,
    personalRecords: [],
    completedGoals: [],
    trimStartMs: null,
    trimEndMs: null,
    ...overrides,
    privacy: { ...NO_PRIVACY, ...overrides.privacy },
  }
}

/**
 * Builds what a trim preview would answer for a stretch, overridable for tests. Its defaults are half
 * of {@link makeActivity}'s figures, so a test can tell a previewed tile from the activity's own.
 *
 * @param overrides - Fields to override on the default stretch.
 * @returns A complete {@link TrimPreview}.
 */
export function makeTrimPreview(overrides: Partial<TrimPreview> = {}): TrimPreview {
  return {
    distance: 5000,
    totalElapsedTime: 1800,
    totalTimerTime: 1750,
    pace: 0.35,
    averageSpeed: null,
    maxSpeed: null,
    elevationGain: 60,
    elevationLoss: 55,
    averageHr: 152,
    maxHr: 168,
    averagePower: null,
    maxPower: null,
    normalizedPower: null,
    averageCadence: 84,
    maxCadence: 90,
    totalCycles: null,
    calories: 300,
    caloriesMethod: 'heart_rate',
    ...overrides,
  }
}

/**
 * Builds an activity summary fixture, the shape every list response returns: a full activity
 * without the owner's fields.
 *
 * @param overrides - Fields to override on the default running activity.
 * @returns A complete {@link ActivitySummary}.
 */
export function makeActivitySummary(overrides: Partial<ActivitySummary> = {}): ActivitySummary {
  const {
    privateNotes: _privateNotes,
    excludedFromThresholds: _excludedFromThresholds,
    sourceKinds: _sourceKinds,
    upload: _upload,
    ...summary
  } = makeActivity(overrides)
  return summary
}
