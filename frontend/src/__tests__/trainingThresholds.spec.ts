import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { EffectiveThresholdsDto, Threshold, ThresholdDto } from '@/features/training/types'

import { apiFetch } from '@/services/http'
import {
  deleteThreshold,
  fetchEffectiveThresholds,
  fetchThresholds,
  mapEffective,
  mapThreshold,
  updateThreshold,
} from '@/features/training/services/thresholds'
import { TRAINING_SPORTS } from '@/features/training/constants'
import {
  currentThreshold,
  displaySecondsToStoredPace,
  formatThresholdValue,
  paceUnitFor,
  parsePaceClock,
  storedPaceToDisplaySeconds,
} from '@/features/training/utils/thresholdFormat'
import { formatPaceClock } from '@/features/activities/utils/format'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const thresholdDto: ThresholdDto = {
  id: '00000000-0000-4000-8000-000000000003',
  user_id: '00000000-0000-4000-8000-000000000007',
  version: 4,
  metric: 'ftp',
  sport: 'bike',
  value: 250,
  effective_from: '2026-03-01',
  source: 'entered',
  activity_id: null,
}

const mappedThreshold: Threshold = {
  id: '00000000-0000-4000-8000-000000000003',
  version: 4,
  metric: 'ftp',
  sport: 'bike',
  value: 250,
  effectiveFrom: '2026-03-01',
  source: 'entered',
  activityId: null,
}

describe('mapThreshold', () => {
  it('maps a detected value with the activity it came from', () => {
    const activityId = '00000000-0000-4000-8000-000000000009'

    expect(
      mapThreshold({ ...thresholdDto, source: 'detected', activity_id: activityId }),
    ).toMatchObject({ source: 'detected', activityId })
  })

  it('maps the snake-cased DTO to the clean model', () => {
    expect(mapThreshold(thresholdDto)).toEqual(mappedThreshold)
  })

  it('collapses an absent sport to null', () => {
    const { sport: _sport, ...withoutSport } = thresholdDto
    expect(mapThreshold({ ...withoutSport, metric: 'max_hr' }).sport).toBeNull()
  })
})

describe('mapEffective', () => {
  it('maps each metric and collapses unknown ones to null', () => {
    const dto: EffectiveThresholdsDto = {
      date: '2026-03-10',
      max_hr: { value: 185, source: 'estimated', as_of: '2026-03-10' },
      resting_hr: { value: 51.5, source: 'measured', as_of: '2026-03-09' },
      ftp: null,
    }

    expect(mapEffective(dto)).toEqual({
      max_hr: { value: 185, source: 'estimated', asOf: '2026-03-10' },
      resting_hr: { value: 51.5, source: 'measured', asOf: '2026-03-09' },
      threshold_hr: null,
      ftp: null,
      threshold_pace: null,
      css: null,
    })
  })
})

describe('threshold service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('reads every page of the thresholds and maps them', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ items: [thresholdDto], next: null })

    const result = await fetchThresholds()

    expect(apiFetch).toHaveBeenCalledWith(
      '/training/thresholds?num_records=200&page_number=1',
      expect.objectContaining({ signal: undefined }),
    )
    expect(result).toEqual([mappedThreshold])
  })

  it('reads the effective values without a date or sport', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ date: '2026-03-10' })

    await fetchEffectiveThresholds()

    expect(apiFetch).toHaveBeenCalledWith('/training/thresholds/effective', { signal: undefined })
  })

  it('reads the effective values of a sport', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ date: '2026-03-10', sport: 'run' })

    await fetchEffectiveThresholds(undefined, 'run')

    expect(apiFetch).toHaveBeenCalledWith('/training/thresholds/effective?sport=run', {
      signal: undefined,
    })
  })

  it('patches a threshold guarded by If-Match with only the value and date', async () => {
    vi.mocked(apiFetch).mockResolvedValue(thresholdDto)

    await updateThreshold(
      '00000000-0000-4000-8000-000000000003',
      { value: 260, effectiveFrom: '2026-04-01' },
      4,
    )

    expect(apiFetch).toHaveBeenCalledWith(
      '/training/thresholds/00000000-0000-4000-8000-000000000003',
      {
        method: 'PATCH',
        headers: { 'If-Match': '"4"' },
        body: JSON.stringify({ value: 260, effective_from: '2026-04-01' }),
      },
    )
  })

  it('deletes a threshold via a void DELETE guarded by If-Match', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteThreshold('00000000-0000-4000-8000-000000000003', 6)

    expect(apiFetch).toHaveBeenCalledWith(
      '/training/thresholds/00000000-0000-4000-8000-000000000003',
      {
        method: 'DELETE',
        headers: { 'If-Match': '"6"' },
        responseType: 'void',
      },
    )
  })
})

describe('paceUnitFor', () => {
  it('shows a run threshold pace per km in metric and per mile in imperial', () => {
    expect(paceUnitFor('threshold_pace', 'metric').unitKey).toBe('minPerKm')
    expect(paceUnitFor('threshold_pace', 'imperial').unitKey).toBe('minPerMi')
  })

  it('shows css per 100 m in metric and per 100 yd in imperial', () => {
    expect(paceUnitFor('css', 'metric').unitKey).toBe('minPer100m')
    expect(paceUnitFor('css', 'imperial').unitKey).toBe('minPer100yd')
  })
})

describe('pace conversions', () => {
  it('round-trips a run pace in metric', () => {
    const unit = paceUnitFor('threshold_pace', 'metric')
    expect(formatPaceClock(storedPaceToDisplaySeconds('threshold_pace', 240, unit))).toBe('4:00')
    expect(displaySecondsToStoredPace('threshold_pace', 240, unit)).toBe(240)
  })

  it('round-trips a run pace in imperial', () => {
    const unit = paceUnitFor('threshold_pace', 'imperial')
    const display = storedPaceToDisplaySeconds('threshold_pace', 240, unit)
    expect(formatPaceClock(display)).toBe('6:26')
    expect(displaySecondsToStoredPace('threshold_pace', 386, unit)).toBe(240)
  })

  it('round-trips css in imperial', () => {
    const unit = paceUnitFor('css', 'imperial')
    const display = storedPaceToDisplaySeconds('css', 100, unit)
    expect(formatPaceClock(display)).toBe('1:31')
    expect(displaySecondsToStoredPace('css', 91, unit)).toBe(100)
  })
})

describe('parsePaceClock', () => {
  it('parses m:ss and mm:ss', () => {
    expect(parsePaceClock('4:05')).toBe(245)
    expect(parsePaceClock('10:00')).toBe(600)
  })

  it('refuses malformed text', () => {
    expect(parsePaceClock('4:60')).toBeNull()
    expect(parsePaceClock('abc')).toBeNull()
    expect(parsePaceClock('')).toBeNull()
  })
})

describe('formatThresholdValue', () => {
  it('formats heart rates, power and paces with their unit keys', () => {
    expect(formatThresholdValue('resting_hr', 51.5, 'metric')).toEqual({
      value: '51.5',
      unit: 'bpm',
    })
    expect(formatThresholdValue('ftp', 250, 'metric')).toEqual({ value: '250', unit: 'w' })
    expect(formatThresholdValue('threshold_pace', 240, 'metric')).toEqual({
      value: '4:00',
      unit: 'minPerKm',
    })
  })
})

describe('formatThresholdValue of a heart rate', () => {
  it.each(['max_hr', 'threshold_hr'] as const)('shows %s to the whole beat', (metric) => {
    expect(formatThresholdValue(metric, 186.4, 'metric').value).toBe('186')
    expect(formatThresholdValue(metric, 186.6, 'metric').value).toBe('187')
  })
})

describe('currentThreshold', () => {
  const row = (effectiveFrom: string, value: number) => ({
    ...mappedThreshold,
    id: effectiveFrom,
    effectiveFrom,
    value,
  })

  it('takes the latest row that has started', () => {
    const rows = [row('2026-01-01', 1), row('2026-02-01', 2), row('2026-06-01', 3)]
    expect(currentThreshold(rows, '2026-03-01')?.value).toBe(2)
  })

  it('takes the earliest row when every one is later', () => {
    const rows = [row('2026-06-01', 3), row('2026-05-01', 2)]
    expect(currentThreshold(rows, '2026-03-01')?.value).toBe(2)
  })

  it('returns null without rows', () => {
    expect(currentThreshold([], '2026-03-01')).toBeNull()
  })
})

describe('TRAINING_SPORTS', () => {
  it('lists 15 unique sports', () => {
    expect(TRAINING_SPORTS).toHaveLength(15)
    expect(new Set(TRAINING_SPORTS).size).toBe(15)
  })
})
