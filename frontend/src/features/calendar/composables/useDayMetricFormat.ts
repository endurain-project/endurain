import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import type { DayMetric, MetricUnits } from '@/features/calendar/dayMetrics'

/**
 * Writes day metrics in the units of the signed-in user.
 *
 * @returns `metricLabel`, the name of a metric; `metricValue`, a value with its unit apart; and `metricText`, the value
 *   and its unit together.
 */
export function useDayMetricFormat() {
  const { t } = useI18n()
  const { data: currentUser } = useCurrentUser()
  const { unitLabel, formatMetric } = useUnitFormat()

  const units = computed<MetricUnits>(() => ({
    units: currentUser.value?.units ?? 'metric',
    weightUnits: currentUser.value?.weightUnits ?? 'metric',
  }))

  /**
   * Names a metric.
   *
   * @param metric - The metric.
   * @returns Its localized name.
   */
  function metricLabel(metric: DayMetric): string {
    return t(metric.labelKey)
  }

  /**
   * Formats a value for a place that writes the unit apart, or only for a screen reader.
   *
   * @param metric - The metric.
   * @param value - Its value, in the stored unit.
   * @returns The value and its localized unit, empty when it has none.
   */
  function metricValue(metric: DayMetric, value: number): { value: string; unit: string } {
    const formatted = metric.format(value, units.value)
    return { value: formatted.value, unit: formatted.unit ? unitLabel(formatted.unit) : '' }
  }

  /**
   * Formats a value with its unit.
   *
   * @param metric - The metric.
   * @param value - Its value, in the stored unit.
   * @returns The text, such as `62 ms`.
   */
  function metricText(metric: DayMetric, value: number): string {
    return formatMetric(metric.format(value, units.value))
  }

  return { metricLabel, metricValue, metricText }
}
