import { afterEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'

import i18n from '@/i18n'
import GarminCard from '@/features/integrations/components/GarminCard.vue'
import {
  retrieveGarminActivities,
  retrieveGarminGear,
  retrieveGarminHealth,
} from '@/features/integrations/services/garmin'
import { followJob, listOpenJobs } from '@/services/jobStatus'

vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  followJob: vi.fn<typeof followJob>(),
  listOpenJobs: vi.fn<typeof listOpenJobs>(),
}))
vi.mock('@/features/integrations/services/garmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/integrations/services/garmin')>()),
  retrieveGarminActivities: vi.fn<typeof retrieveGarminActivities>(),
  retrieveGarminGear: vi.fn<typeof retrieveGarminGear>(),
  retrieveGarminHealth: vi.fn<typeof retrieveGarminHealth>(),
}))

const passthrough = { template: '<div><slot /></div>' }
const mounted: VueWrapper[] = []

/** A date-range activity refresh job, as `GET /jobs?kind=activity_refresh` lists it. */
function refreshJob(overrides: Record<string, unknown> = {}) {
  return {
    id: '00000000-0000-4000-8000-0000000000b1',
    kind: 'activity_refresh',
    provider: 'garmin',
    status: 'running',
    window_start: '2024-01-01T00:00:00Z',
    window_end: '2024-03-31T23:59:59.999999Z',
    retry_after: null,
    activity_ids: [],
    ...overrides,
  }
}

function healthJob(overrides: Record<string, unknown> = {}) {
  return {
    id: '00000000-0000-4000-8000-0000000000c1',
    kind: 'health_sync',
    provider: 'garmin',
    recent: false,
    status: 'running',
    retry_after: null,
    start_date: '2024-01-01',
    end_date: '2024-03-31',
    ...overrides,
  }
}

/** Answers the two open-job reads of the card by kind. */
function openJobs(byKind: { activity_refresh?: unknown[]; health_sync?: unknown[] }) {
  vi.mocked(listOpenJobs).mockImplementation(((kind: string) =>
    Promise.resolve(byKind[kind as keyof typeof byKind] ?? [])) as typeof listOpenJobs)
}

async function mountCard() {
  const wrapper = mount(GarminCard, {
    props: { linked: true, linkMethod: 'password', resume: null },
    global: {
      plugins: [
        createPinia(),
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: {
        DropdownMenu: passthrough,
        DropdownMenuContent: passthrough,
        DropdownMenuTrigger: passthrough,
        DropdownMenuSeparator: { template: '<hr />' },
        DropdownMenuItem: {
          emits: ['select'],
          template: '<div role="menuitem" @click="$emit(\'select\')"><slot /></div>',
        },
        RetrieveRangeDialog: {
          props: ['open', 'title'],
          emits: ['submit'],
          template:
            "<button :data-title=\"title\" @click=\"$emit('submit', { startDate: '2024-01-01', endDate: '2024-01-31' })\" />",
        },
      },
    },
  })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

afterEach(() => {
  mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  vi.clearAllMocks()
})

describe('GarminCard open date-range syncs', () => {
  it('shows an open date-range activity sync with its dates', async () => {
    openJobs({ activity_refresh: [refreshJob()] })
    const wrapper = await mountCard()

    expect(wrapper.get('[data-testid="open-range-syncs"]').text()).toBe(
      'Retrieving activities from Jan 1, 2024 to Mar 31, 2024…',
    )
  })

  it('shows the wait for the rate limit with the time it continues', async () => {
    openJobs({
      activity_refresh: [refreshJob({ status: 'queued', retry_after: '2026-12-18T10:30:00Z' })],
    })
    const wrapper = await mountCard()

    const text = wrapper.get('[data-testid="open-range-syncs"]').text()
    expect(text).toContain("Waiting for Garmin Connect's rate limit; continues at")
    expect(text).toContain('Dec 18, 2026')
  })

  it('shows nothing for a default refresh or another provider', async () => {
    openJobs({
      activity_refresh: [
        refreshJob({ window_start: null, window_end: null }),
        refreshJob({ id: '00000000-0000-4000-8000-0000000000b2', provider: 'strava' }),
      ],
    })
    const wrapper = await mountCard()

    expect(wrapper.find('[data-testid="open-range-syncs"]').exists()).toBe(false)
  })

  it('shows an open health range sync with its dates, and its rate-limit wait', async () => {
    openJobs({ health_sync: [healthJob()] })
    const wrapper = await mountCard()
    expect(wrapper.get('[data-testid="open-range-syncs"]').text()).toBe(
      'Retrieving health data from Jan 1, 2024 to Mar 31, 2024…',
    )
    wrapper.unmount()

    openJobs({
      health_sync: [healthJob({ status: 'queued', retry_after: '2026-12-18T10:30:00Z' })],
    })
    const waiting = await mountCard()
    expect(waiting.get('[data-testid="open-range-syncs"]').text()).toContain(
      "Waiting for Garmin Connect's rate limit; continues at",
    )
  })

  it("shows nothing for the scheduled health pull or another provider's health sync", async () => {
    openJobs({
      health_sync: [
        healthJob({ recent: true, start_date: null, end_date: null }),
        healthJob({ id: '00000000-0000-4000-8000-0000000000c2', provider: 'acme' }),
      ],
    })
    const wrapper = await mountCard()

    expect(wrapper.find('[data-testid="open-range-syncs"]').exists()).toBe(false)
  })

  it('does not follow a date-range retrieval but still follows gear', async () => {
    openJobs({})
    vi.mocked(retrieveGarminActivities).mockResolvedValue({ id: 'a' } as never)
    vi.mocked(retrieveGarminHealth).mockResolvedValue({ id: 'h' } as never)
    vi.mocked(retrieveGarminGear).mockResolvedValue({ id: 'g' } as never)
    vi.mocked(followJob).mockResolvedValue({ status: 'succeeded' } as never)
    const wrapper = await mountCard()

    for (const button of wrapper.findAll('button[data-title]')) {
      await button.trigger('click')
    }
    await flushPromises()
    expect(retrieveGarminActivities).toHaveBeenCalledOnce()
    expect(retrieveGarminHealth).toHaveBeenCalledOnce()
    expect(followJob).not.toHaveBeenCalled()

    const gear = wrapper
      .findAll('[role="menuitem"]')
      .find((item) => item.text() === 'Retrieve gear')
    await gear?.trigger('click')
    await flushPromises()
    expect(followJob).toHaveBeenCalledWith('g', { until: expect.any(Function) })
  })

  it('refetches the open syncs after a retrieval is accepted', async () => {
    openJobs({})
    vi.mocked(retrieveGarminActivities).mockResolvedValue({ id: 'a' } as never)
    const wrapper = await mountCard()
    vi.mocked(listOpenJobs).mockClear()

    await wrapper.findAll('button[data-title]')[0]!.trigger('click')
    await flushPromises()

    expect(listOpenJobs).toHaveBeenCalledWith('activity_refresh', expect.anything())
  })
})
