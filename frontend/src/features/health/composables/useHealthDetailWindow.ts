import { computed, type MaybeRefOrGetter, toValue } from 'vue'

import type { HealthInterval } from '@/features/health/types'

import { useAccountLimitsQuery } from '@/features/profile/composables/useProfile'

/** How many days back each interval starts; `null` for the one without a start. */
const INTERVAL_DAYS: Record<HealthInterval, number | null> = {
  last_7_days: 7,
  last_30_days: 30,
  last_90_days: 90,
  last_year: 365,
  all_time: null,
}

/**
 * Tells how much of an interval the server leaves out, for an account whose health data is served only for a
 * number of days.
 *
 * @param interval - The selected interval.
 * @returns `detailDays`, how many days back health data is served, or `null` when the whole interval is; and
 *   `lockedShare`, the share of the interval that is left out, from 0 to 1. All time counts as 1, because how far
 *   back the records go is not known.
 */
export function useHealthDetailWindow(interval: MaybeRefOrGetter<HealthInterval>) {
  const { data: limits } = useAccountLimitsQuery()

  const detailDays = computed(() => {
    const served = limits.value?.healthDetailDays ?? null
    const asked = INTERVAL_DAYS[toValue(interval)]
    return served !== null && (asked === null || asked > served) ? served : null
  })
  const lockedShare = computed(() => {
    const asked = INTERVAL_DAYS[toValue(interval)]
    if (detailDays.value === null) return 0
    // An interval of N days starts N days back and includes today.
    return asked === null ? 1 : (asked - detailDays.value) / (asked + 1)
  })

  return { detailDays, lockedShare }
}
