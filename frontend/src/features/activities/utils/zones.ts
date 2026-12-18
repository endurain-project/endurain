import type { ActivityType, ZoneBucket } from '@/features/activities/types'

import { formatPace, type Units } from '@/features/activities/utils/format'
import { useTheme } from '@/composables/useTheme'
import { themeColor, type ThemeColorToken } from '@/lib/themeColor'

const { theme } = useTheme()

/** The bounds of a zone, which is all the range formatters read. */
type ZoneBounds = Pick<ZoneBucket, 'low' | 'high'>

/** The zone colour ramp, easiest zone first (blue → green → amber → orange → red). */
const ZONE_RAMP: readonly ThemeColorToken[] = [
  '--color-info',
  '--color-goal',
  '--color-effort',
  '--color-hr-zone-4',
  '--color-hr',
]

/**
 * Resolves the colour of a zone on the five-stop ramp. Five zones read the ramp tokens as they
 * are; any other count places each zone along the ramp and mixes the two neighbouring tokens in
 * oklch. The tokens are read live, so a computed or template that calls this tracks the theme
 * and recolours when it switches.
 *
 * @param zone - Zone number, 1 for the easiest zone (clamped to `1..count`).
 * @param count - How many zones the breakdown has.
 * @returns The zone's colour.
 */
export function zoneColor(zone: number, count: number): string {
  // Reading the theme makes the caller's reactive effect depend on it; the value is not used.
  void theme.value
  const last = ZONE_RAMP.length - 1
  const position = count < 2 ? 0 : (Math.min(Math.max(zone, 1), count) - 1) / (count - 1)
  const stop = position * last
  const index = Math.min(Math.floor(stop), last)
  const share = stop - index
  const from = themeColor(ZONE_RAMP[index] ?? '--color-hr')
  if (share === 0 || index === last) {
    return from
  }
  const fromPercent = Math.round((1 - share) * 10000) / 100
  return `color-mix(in oklch, ${from} ${fromPercent}%, ${themeColor(ZONE_RAMP[index + 1] ?? '--color-hr')})`
}

/**
 * Formats a heart-rate or power zone's range as whole numbers: the zone holds `low` up to but not
 * including `high`, so the label runs from `ceil(low)` to `ceil(high) - 1`. A zone narrower than one
 * whole number may hold a single value, shown alone, or none, shown with no label.
 *
 * @param zone - The zone bucket.
 * @returns The label, such as `120 - 139`, `< 102` for the first zone or `≥ 153` for the last.
 */
export function formatWholeRange(zone: ZoneBounds): string {
  const { low, high } = zone
  if (low === null) {
    return high === null ? '' : `< ${Math.ceil(high)}`
  }
  if (high === null) {
    return `≥ ${Math.ceil(low)}`
  }
  const first = Math.ceil(low)
  const last = Math.ceil(high) - 1
  if (first > last) {
    return ''
  }
  return first === last ? `${first}` : `${first} - ${last}`
}

/**
 * Formats a pace zone's range from its speed bounds (metres per second), slowest bound first:
 * zone 1 is the slowest.
 *
 * @param zone - The zone bucket, with speed bounds.
 * @param activityType - Activity type, which picks the pace unit's distance.
 * @param units - The user's unit system.
 * @returns The label, such as `6:40 - 5:33`, `> 6:40` for the first zone or `≤ 4:10` for the last, whose bound is
 *   included.
 */
export function formatPaceRange(
  zone: ZoneBounds,
  activityType: ActivityType,
  units: Units,
): string {
  const pace = (speed: number): string => formatPace(1 / speed, activityType, units).value
  const { low, high } = zone
  if (low === null) {
    return high === null ? '' : `> ${pace(high)}`
  }
  if (high === null) {
    return `≤ ${pace(low)}`
  }
  return `${pace(low)} - ${pace(high)}`
}
