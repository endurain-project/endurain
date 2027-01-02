import { themeColor } from '@/lib/themeColor'

export { default as ActivityTypeBadge } from './ActivityTypeBadge.vue'

/** Activity categories that have a dedicated badge colour, in the order a key lists them. */
export const ACTIVITY_BADGE_TYPES = [
  'running',
  'cycling',
  'swimming',
  'hiking',
  'multisport',
  'other',
] as const

/** An activity category that has a dedicated badge colour. */
export type ActivityBadgeType = (typeof ACTIVITY_BADGE_TYPES)[number]

/**
 * Maps an activity category to its badge colour utilities. Full literal class
 * strings are required so Tailwind's scanner can see them (do not build these
 * names dynamically).
 */
export const activityBadgeClasses: Record<ActivityBadgeType, string> = {
  running: 'bg-activity-running-bg text-activity-running-text',
  cycling: 'bg-activity-cycling-bg text-activity-cycling-text',
  swimming: 'bg-activity-swimming-bg text-activity-swimming-text',
  hiking: 'bg-activity-hiking-bg text-activity-hiking-text',
  multisport: 'bg-activity-multisport-bg text-activity-multisport-text',
  other: 'bg-activity-other-bg text-activity-other-text',
}

/**
 * Maps an activity category to the background utility of its track colour, the
 * badge's text colour, for a legend swatch. Full literal class strings, as for
 * {@link activityBadgeClasses}.
 */
export const activitySwatchClasses: Record<ActivityBadgeType, string> = {
  running: 'bg-activity-running-text',
  cycling: 'bg-activity-cycling-text',
  swimming: 'bg-activity-swimming-text',
  hiking: 'bg-activity-hiking-text',
  multisport: 'bg-activity-multisport-text',
  other: 'bg-activity-other-text',
}

/**
 * Resolves the colour each activity category's tracks are drawn in, the badge's
 * text colour, from the live theme, for a map canvas that cannot use utilities.
 *
 * @returns The track colour of each category.
 */
export function activityTrackColors(): Record<ActivityBadgeType, string> {
  return activityBadgeRecord((type) => themeColor(`--color-activity-${type}-text`))
}

/**
 * Resolves the colour of each activity category as a series stacked on a card, from the live
 * theme because multisport and other have a dark value. Not those of
 * {@link activityTrackColors}, which share one lightness and whose red reads almost black in
 * some red-green colour-blind vision; no series colour is red.
 *
 * @returns The series colour of each category.
 */
export function activitySeriesColors(): Record<ActivityBadgeType, string> {
  return activityBadgeRecord((type) => themeColor(`--chart-sport-${type}`))
}

/**
 * Builds a record with one value per activity category.
 *
 * @param valueOf - The value of a category.
 * @returns The value of each category.
 */
export function activityBadgeRecord<T>(
  valueOf: (type: ActivityBadgeType) => T,
): Record<ActivityBadgeType, T> {
  return Object.fromEntries(ACTIVITY_BADGE_TYPES.map((type) => [type, valueOf(type)])) as Record<
    ActivityBadgeType,
    T
  >
}
