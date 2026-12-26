import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActivityClimb } from '@/features/activities/types'

import ActivityClimbs from '@/features/activities/components/ActivityClimbs.vue'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import { fetchActivityClimbs, mapActivityClimb } from '@/features/activities/services/activities'
import { climbResult, summarizeClimbs } from '@/features/activities/utils/climbs'
import { activityUuid } from './fixtures/activity'

vi.mock('@/services/http', () => ({ apiFetch: vi.fn<typeof apiFetch>() }))

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

let nextId = 1
function makeClimb(overrides: Partial<ActivityClimb> = {}): ActivityClimb {
  return {
    id: activityUuid(nextId++),
    duration: 60,
    gradeScale: 'vermin',
    grade: 'V3',
    gradeRank: 4,
    completed: true,
    sent: null,
    falls: null,
    ...overrides,
  }
}

describe('climbResult', () => {
  it.each([
    [{ sent: true, completed: true }, 'sent'],
    [{ sent: false, completed: true }, 'completed'],
    [{ sent: null, completed: true }, 'completed'],
    [{ sent: null, completed: false }, 'attempted'],
    [{ sent: false, completed: null }, 'attempted'],
    [{ sent: null, completed: null }, null],
  ] as const)('resolves %o to %s', (recorded, result) => {
    expect(climbResult(makeClimb(recorded))).toBe(result)
  })
})

describe('summarizeClimbs', () => {
  it('counts the climbs and names the hardest completed grade', () => {
    const summary = summarizeClimbs([
      makeClimb({ grade: 'V3', gradeRank: 4 }),
      makeClimb({ grade: 'V5', gradeRank: 6 }),
      makeClimb({ grade: 'V7', gradeRank: 8, completed: false }),
    ])

    expect(summary).toEqual({
      total: 3,
      completed: 2,
      hardest: [{ scale: 'vermin', grade: 'V5' }],
    })
  })

  it('keeps a hardest grade per scale, as ranks do not compare across scales', () => {
    const summary = summarizeClimbs([
      makeClimb({ gradeScale: 'french', grade: '6a', gradeRank: 12 }),
      makeClimb({ grade: 'V5', gradeRank: 6 }),
    ])

    expect(summary.hardest).toEqual([
      { scale: 'french', grade: '6a' },
      { scale: 'vermin', grade: 'V5' },
    ])
  })

  it('gives no completed count when the device recorded no result', () => {
    expect(summarizeClimbs([makeClimb({ completed: null })])).toEqual({
      total: 1,
      completed: null,
      hardest: [],
    })
  })
})

describe('climbs service', () => {
  it('maps a climb, with null for what is missing', () => {
    expect(
      mapActivityClimb({
        id: activityUuid(1),
        activity_id: activityUuid(2),
        start_time: null,
        duration: 41.5,
        grade_scale: 'font',
        grade: '6A+',
        grade_rank: 9,
        completed: true,
        sent: null,
        falls: 0,
      }),
    ).toEqual({
      id: activityUuid(1),
      duration: 41.5,
      gradeScale: 'font',
      grade: '6A+',
      gradeRank: 9,
      completed: true,
      sent: null,
      falls: 0,
    })
  })

  it.each([
    [true, `/activities/${activityUuid(1)}/climbs`],
    [false, `/public/activities/${activityUuid(1)}/climbs`],
  ])('reads the climbs from the endpoint of the session (signed in: %s)', async (auth, path) => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ items: [], next: null })

    await fetchActivityClimbs(activityUuid(1), { authenticated: auth })

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toContain(path)
  })
})

describe('ActivityClimbs', () => {
  const mountClimbs = (climbs: ActivityClimb[]) =>
    mount(ActivityClimbs, { props: { climbs }, global: { plugins: [i18n] } })

  it('shows the summary and a row per climb', () => {
    const wrapper = mountClimbs([
      makeClimb({ grade: 'V5', gradeRank: 6, falls: 0 }),
      makeClimb({ grade: null, gradeScale: null, gradeRank: null, completed: false, falls: 2 }),
    ])

    expect(wrapper.text()).toContain('Hardest (V-scale)')
    const rows = wrapper
      .findAll('tbody tr')
      .map((row) => row.findAll('td').map((cell) => cell.text()))
    expect(rows.map((row) => [row[0], row[2], row[4]])).toEqual([
      ['1', 'Completed', '0'],
      ['2', 'Attempted', '2'],
    ])
    expect(rows[0]?.[1]).toContain('V5')
    expect(rows[1]?.[1]).toBe('--')
  })

  it('leaves out the columns no climb has a value for', () => {
    const wrapper = mountClimbs([
      makeClimb({ grade: null, gradeScale: null, gradeRank: null, completed: null }),
    ])

    expect(wrapper.findAll('th').map((heading) => heading.text())).toEqual(['#', 'Duration'])
  })
})
