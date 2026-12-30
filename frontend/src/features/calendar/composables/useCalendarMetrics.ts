import { computed, ref, type WritableComputedRef } from 'vue'

import { DAY_METRICS, type DayMetricId } from '@/features/calendar/dayMetrics'
import { getStorageItem, setStorageItem } from '@/lib/storage'

/** How many metrics a day fits next to its activities. */
export const MAX_SHOWN_METRICS = 4

/** Storage key of the metrics each day shows, kept on the device across sign-outs. */
const SHOWN_STORAGE_KEY = 'calendarMetrics'

/** Storage key of the one metric a day shows on a narrow screen, kept on the device across sign-outs. */
const FOCUSED_STORAGE_KEY = 'calendarMetric'

const DEFAULT_SHOWN: DayMetricId[] = ['load', 'form', 'sleep', 'hrv']

/**
 * The metrics each day of the calendar shows, as last chosen on this device.
 *
 * @returns `shown`, the metrics of a day in display order, at most {@link MAX_SHOWN_METRICS}, and `focused`, the one a
 *   day has room for on a narrow screen. Setting either remembers it.
 */
export function useCalendarMetrics(): {
  shown: WritableComputedRef<DayMetricId[]>
  focused: WritableComputedRef<DayMetricId>
} {
  const storedShown = getStorageItem<unknown>(SHOWN_STORAGE_KEY)
  const shownIds = ref<unknown[]>(Array.isArray(storedShown) ? storedShown : DEFAULT_SHOWN)
  const focusedId = ref(getStorageItem<unknown>(FOCUSED_STORAGE_KEY))

  const shown = computed<DayMetricId[]>({
    get: () =>
      DAY_METRICS.filter((metric) => shownIds.value.includes(metric.id))
        .map((metric) => metric.id)
        .slice(0, MAX_SHOWN_METRICS),
    set: (ids) => {
      shownIds.value = ids
      setStorageItem(SHOWN_STORAGE_KEY, ids)
    },
  })
  const focused = computed<DayMetricId>({
    get: () => DAY_METRICS.find((metric) => metric.id === focusedId.value)?.id ?? 'load',
    set: (id) => {
      focusedId.value = id
      setStorageItem(FOCUSED_STORAGE_KEY, id)
    },
  })
  return { shown, focused }
}
