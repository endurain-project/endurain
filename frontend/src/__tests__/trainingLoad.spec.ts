import { beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch } from '@/services/http'
import {
  fetchActivityTrainingLoad,
  fetchTrainingLoad,
  mapActivityTrainingLoad,
  mapTrainingLoadSeries,
} from '@/features/training/services/load'
import { loadRangeFor } from '@/features/training/utils/loadRange'
import { shiftDays } from '@/utils/datetime'

vi.mock('@/services/http', () => ({ apiFetch: vi.fn<typeof apiFetch>() }))

const activityId = '00000000-0000-4000-8000-0000000000a1'
const week = {
  detail_locked: false,
  load: 320.5,
  change_percent: 8.2,
  previous_loads: [240.1, 330.9, 0, 180.4],
}
const trend = { detail_locked: false, change_percent: -4.6, average_load: 41.3 }
/** The week and the trend of an athlete without any load. */
const noWeek = {
  detail_locked: false,
  load: 0,
  change_percent: null,
  previous_loads: [],
}
const noTrend = { detail_locked: false, change_percent: null, average_load: null }

describe('mapTrainingLoadSeries', () => {
  it('maps the window and every day', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-03-02',
      days: [
        {
          date: '2026-03-01',
          load: 80,
          by_type: [
            { activity_type: 'run', load: 50 },
            { activity_type: 'yoga', load: 30 },
          ],
          fitness: 2,
          fatigue: 11.4,
          form: 0,
        },
        { date: '2026-03-02', load: 0, by_type: [], fitness: 1.9, fatigue: 9.8, form: -9.4 },
      ],
      updating: false,
      locked_through: null,
      detail_days: null,
      week,
      trend,
    })

    expect(series.startDate).toBe('2026-03-01')
    expect(series.endDate).toBe('2026-03-02')
    expect(series.updating).toBe(false)
    expect(series.lockedDays).toBe(0)
    expect(series.detailDays).toBeNull()
    expect(series.days[0]!.byType).toEqual([
      { activityType: 'run', load: 50 },
      { activityType: 'yoga', load: 30 },
    ])
    expect(series.days[1]).toEqual({
      date: '2026-03-02',
      load: 0,
      byType: [],
      fitness: 1.9,
      fatigue: 9.8,
      form: -9.4,
    })
  })

  it('counts the days of the window that are left out as older than the detail', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-04-10',
      days: [],
      updating: false,
      locked_through: '2026-03-10',
      detail_days: 30,
      week,
      trend,
    })

    expect(series.lockedDays).toBe(10)
    expect(series.detailDays).toBe(30)
  })

  it('says whether the days are being recomputed after a change', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-03-01',
      days: [],
      updating: true,
      locked_through: null,
      detail_days: null,
      week,
      trend,
    })

    expect(series.updating).toBe(true)
  })

  it('maps the week and the trend', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-03-01',
      days: [],
      updating: false,
      locked_through: null,
      detail_days: null,
      week,
      trend,
    })

    expect(series.week).toEqual({
      detailLocked: false,
      load: 320.5,
      changePercent: 8.2,
      previousLoads: [240.1, 330.9, 0, 180.4],
    })
    expect(series.trend).toEqual({
      detailLocked: false,
      changePercent: -4.6,
      averageLoad: 41.3,
    })
  })

  it('keeps the mark of a week and a trend that are not served', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-03-01',
      days: [],
      updating: false,
      locked_through: '2026-03-01',
      detail_days: 30,
      week: { ...noWeek, detail_locked: true, load: null, previous_loads: null },
      trend: { ...noTrend, detail_locked: true },
    })

    expect([series.week, series.trend]).toEqual([
      expect.objectContaining({ detailLocked: true, load: null, previousLoads: null }),
      expect.objectContaining({ detailLocked: true }),
    ])
  })

  it('keeps no change, and no previous week, with a short history', () => {
    const series = mapTrainingLoadSeries({
      start_date: '2026-03-01',
      end_date: '2026-03-01',
      days: [],
      updating: false,
      locked_through: null,
      detail_days: null,
      week: noWeek,
      trend: noTrend,
    })

    expect(series.week).toEqual({
      detailLocked: false,
      load: 0,
      changePercent: null,
      previousLoads: [],
    })
    expect(series.trend).toEqual({
      detailLocked: false,
      changePercent: null,
      averageLoad: null,
    })
  })
})

describe('mapActivityTrainingLoad', () => {
  it('groups the threshold the load was measured against', () => {
    const load = mapActivityTrainingLoad({
      activity_id: activityId,
      detail_locked: false,
      load: 72.5,
      intensity_factor: 0.85,
      method: 'power',
      threshold_metric: 'ftp',
      threshold_value: 250,
      threshold_source: 'entered',
      missing_thresholds: [],
    })

    expect(load).toEqual({
      activityId,
      detailLocked: false,
      load: 72.5,
      intensityFactor: 0.85,
      method: 'power',
      threshold: { metric: 'ftp', value: 250, source: 'entered' },
      missingThresholds: [],
    })
  })

  it('collapses absent fields to null and keeps the missing thresholds', () => {
    const load = mapActivityTrainingLoad({
      activity_id: activityId,
      detail_locked: false,
      missing_thresholds: ['threshold_pace', 'threshold_hr'],
    })

    expect(load.load).toBeNull()
    expect(load.intensityFactor).toBeNull()
    expect(load.method).toBeNull()
    expect(load.threshold).toBeNull()
    expect(load.missingThresholds).toEqual(['threshold_pace', 'threshold_hr'])
  })
})

describe('load services', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('reads the series for the window and maps it', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      start_date: '2026-03-01',
      end_date: '2026-03-31',
      days: [],
      updating: false,
      locked_through: null,
      detail_days: null,
      week,
      trend,
    })
    const signal = new AbortController().signal

    const series = await fetchTrainingLoad({ startDate: '2026-03-01' }, signal)

    expect(apiFetch).toHaveBeenCalledWith('/training/load?start_date=2026-03-01', { signal })
    expect(series.days).toEqual([])
  })

  it('reads the load of one activity', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      activity_id: activityId,
      detail_locked: false,
      missing_thresholds: [],
    })

    const load = await fetchActivityTrainingLoad(activityId)

    expect(apiFetch).toHaveBeenCalledWith(`/training/load/activities/${activityId}`, {
      signal: undefined,
    })
    expect(load.activityId).toBe(activityId)
  })
})

describe('loadRangeFor', () => {
  it('starts so that the window, ending today, spans the named number of days', () => {
    expect(loadRangeFor('weeks6', '2026-03-10')).toEqual({
      startDate: shiftDays('2026-03-10', -41),
    })
    expect(loadRangeFor('months3', '2026-03-10').startDate).toBe('2025-12-11')
    expect(loadRangeFor('year1', '2026-03-10').startDate).toBe('2025-03-11')
  })
})
