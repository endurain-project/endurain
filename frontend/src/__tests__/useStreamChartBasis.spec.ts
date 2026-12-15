import { beforeEach, describe, expect, it } from 'vitest'

import { ref } from 'vue'

import type { ChartBasis } from '@/features/activities/utils/streams'

import { useStreamChartBasis } from '@/features/activities/composables/useStreamChartBasis'
import { clearUserScopedStorage, getStorageItem, setStorageItem } from '@/lib/storage'

const BOTH: ChartBasis[] = ['distance', 'time']

describe('useStreamChartBasis', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('starts on the first basis the activity has when no choice is stored', () => {
    expect(useStreamChartBasis(ref(BOTH)).value).toBe('distance')
    expect(useStreamChartBasis(ref<ChartBasis[]>(['time'])).value).toBe('time')
  })

  it('remembers the choice on the device for the next activity', () => {
    useStreamChartBasis(ref(BOTH)).value = 'time'

    expect(getStorageItem('activityChartBasis')).toBe('time')
    expect(useStreamChartBasis(ref(BOTH)).value).toBe('time')
  })

  it('charts against time when the activity has no distance, and keeps the stored choice', () => {
    setStorageItem('activityChartBasis', 'distance')
    const bases = ref<ChartBasis[]>(['time'])
    const basis = useStreamChartBasis(bases)

    expect(basis.value).toBe('time')
    bases.value = BOTH
    expect(basis.value).toBe('distance')
  })

  it('ignores a stored value that is no basis', () => {
    setStorageItem('activityChartBasis', 'speed')

    expect(useStreamChartBasis(ref(BOTH)).value).toBe('distance')
  })

  it('keeps the choice when the user signs out, as a device preference', () => {
    useStreamChartBasis(ref(BOTH)).value = 'time'

    clearUserScopedStorage()

    expect(getStorageItem('activityChartBasis')).toBe('time')
  })
})
