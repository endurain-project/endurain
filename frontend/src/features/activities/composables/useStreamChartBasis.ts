import { computed, ref, type Ref, type WritableComputedRef } from 'vue'

import type { ChartBasis } from '@/features/activities/utils/streams'

import { getStorageItem, setStorageItem } from '@/lib/storage'

/** Storage key of the chosen basis, kept on the device across activities and sign-outs. */
export const CHART_BASIS_STORAGE_KEY = 'activityChartBasis'

const CHART_BASES: readonly ChartBasis[] = ['distance', 'time']

/**
 * What the stream charts plot against: the basis last chosen on this device when the activity has
 * it, else the activity's first basis.
 *
 * @param bases - The bases the activity offers (see `chartBases`); never empty.
 * @returns The basis in use; setting it remembers the choice on the device.
 */
export function useStreamChartBasis(bases: Ref<ChartBasis[]>): WritableComputedRef<ChartBasis> {
  const stored = getStorageItem<string>(CHART_BASIS_STORAGE_KEY)
  const chosen = ref<ChartBasis | null>(CHART_BASES.find((basis) => basis === stored) ?? null)

  return computed({
    get: () =>
      chosen.value !== null && bases.value.includes(chosen.value)
        ? chosen.value
        : (bases.value[0] ?? 'time'),
    set: (basis) => {
      chosen.value = basis
      setStorageItem(CHART_BASIS_STORAGE_KEY, basis)
    },
  })
}
