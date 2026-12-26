import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartLockedDays } from '@/composables/useChartProvider'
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
 *   `locked`, the part of the interval that is left out, for its chart, or `undefined` when there is none. All time
 *   counts as left out in full, because how far back the records go is not known.
 */
export function useHealthDetailWindow(interval: MaybeRefOrGetter<HealthInterval>) {
  const { t } = useI18n()
  const { data: limits } = useAccountLimitsQuery()

  const detailDays = computed(() => {
    const served = limits.value?.healthDetailDays ?? null
    const asked = INTERVAL_DAYS[toValue(interval)]
    return served !== null && (asked === null || asked > served) ? served : null
  })
  const locked = computed<ChartLockedDays | undefined>(() => {
    const days = detailDays.value
    if (days === null) return undefined
    const asked = INTERVAL_DAYS[toValue(interval)]
    return {
      // An interval of N days starts N days back and includes today.
      share: asked === null ? 1 : (asked - days) / (asked + 1),
      message: t('health.detailDays', { count: days }, days),
    }
  })

  return { detailDays, locked }
}
