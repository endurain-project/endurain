import { afterEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'

import i18n from '@/i18n'
import StravaCard from '@/features/integrations/components/StravaCard.vue'
import {
  retrieveStravaActivities,
  retrieveStravaGear,
} from '@/features/integrations/services/strava'
import { followJob, listOpenJobs } from '@/services/jobStatus'

vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  followJob: vi.fn<typeof followJob>(),
  listOpenJobs: vi.fn<typeof listOpenJobs>(),
}))
vi.mock('@/features/integrations/services/strava', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/integrations/services/strava')>()),
  retrieveStravaActivities: vi.fn<typeof retrieveStravaActivities>(),
  retrieveStravaGear: vi.fn<typeof retrieveStravaGear>(),
}))

const passthrough = { template: '<div><slot /></div>' }
const mounted: VueWrapper[] = []

function refreshJob(overrides: Record<string, unknown> = {}) {
  return {
    id: '00000000-0000-4000-8000-0000000000b1',
    kind: 'activity_refresh',
    provider: 'strava',
    status: 'running',
    window_start: '2024-01-01T00:00:00Z',
    window_end: '2024-03-31T23:59:59.999999Z',
    retry_after: null,
    activity_ids: [],
    ...overrides,
  }
}

async function mountCard() {
  const wrapper = mount(StravaCard, {
    props: { linked: true, revokedAt: null, dataDeletionAt: null, resume: null },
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
            "<button data-testid=\"range-submit\" @click=\"$emit('submit', { startDate: '2024-01-01', endDate: '2024-01-31' })\" />",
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

describe('StravaCard open date-range syncs', () => {
  it('shows an open date-range activity sync with its dates', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([refreshJob()] as never)
    const wrapper = await mountCard()

    expect(wrapper.get('[data-testid="open-range-syncs"]').text()).toBe(
      'Retrieving activities from Jan 1, 2024 to Mar 31, 2024…',
    )
    expect(listOpenJobs).toHaveBeenCalledTimes(1)
    expect(listOpenJobs).toHaveBeenCalledWith('activity_refresh', expect.anything())
  })

  it('shows the wait for the rate limit with the time it continues', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([
      refreshJob({ status: 'queued', retry_after: '2026-12-18T10:30:00Z' }),
    ] as never)
    const wrapper = await mountCard()

    const text = wrapper.get('[data-testid="open-range-syncs"]').text()
    expect(text).toContain("Waiting for Strava's rate limit; continues at")
    expect(text).toContain('Dec 18, 2026')
  })

  it('shows nothing for a default refresh or another provider', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([
      refreshJob({ window_start: null, window_end: null }),
      refreshJob({ id: '00000000-0000-4000-8000-0000000000b2', provider: 'garminconnect' }),
    ] as never)
    const wrapper = await mountCard()

    expect(wrapper.find('[data-testid="open-range-syncs"]').exists()).toBe(false)
  })

  it('does not follow a date-range retrieval but still follows gear', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([])
    vi.mocked(retrieveStravaActivities).mockResolvedValue({ id: 'a' } as never)
    vi.mocked(retrieveStravaGear).mockResolvedValue({ id: 'g' } as never)
    vi.mocked(followJob).mockResolvedValue({ status: 'succeeded' } as never)
    const wrapper = await mountCard()

    await wrapper.get('[data-testid="range-submit"]').trigger('click')
    await flushPromises()
    expect(retrieveStravaActivities).toHaveBeenCalledOnce()
    expect(followJob).not.toHaveBeenCalled()

    const gear = wrapper
      .findAll('[role="menuitem"]')
      .find((item) => item.text() === 'Retrieve gear')
    await gear?.trigger('click')
    await flushPromises()
    expect(followJob).toHaveBeenCalledWith('g')
  })
})
