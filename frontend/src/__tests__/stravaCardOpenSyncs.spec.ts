import { afterEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'

import i18n from '@/i18n'
import StravaCard from '@/features/integrations/components/StravaCard.vue'
import {
  retrieveStravaActivities,
  retrieveStravaGear,
  unlinkStrava,
} from '@/features/integrations/services/strava'
import { useToasts } from '@/composables/useToasts'
import { HttpError } from '@/services/http'
import { followJob, listOpenJobs } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'

vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  followJob: vi.fn<typeof followJob>(),
  listOpenJobs: vi.fn<typeof listOpenJobs>(),
}))
vi.mock('@/features/integrations/services/strava', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/integrations/services/strava')>()),
  retrieveStravaActivities: vi.fn<typeof retrieveStravaActivities>(),
  retrieveStravaGear: vi.fn<typeof retrieveStravaGear>(),
  unlinkStrava: vi.fn<typeof unlinkStrava>(),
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

async function mountCard(
  props: { linked?: boolean } = {},
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const wrapper = mount(StravaCard, {
    props: { linked: true, revokedAt: null, dataDeletionAt: null, resume: null, ...props },
    global: {
      plugins: [createPinia(), i18n, [VueQueryPlugin, { queryClient }]],
      stubs: {
        DropdownMenu: passthrough,
        DropdownMenuContent: passthrough,
        DropdownMenuTrigger: passthrough,
        DropdownMenuSeparator: { template: '<hr />' },
        DropdownMenuItem: {
          emits: ['select'],
          template: '<div role="menuitem" @click="$emit(\'select\')"><slot /></div>',
        },
        StepUpDialog: {
          emits: ['confirm'],
          template:
            '<button data-testid="unlink-confirm" @click="$emit(\'confirm\', { currentPassword: \'pw\', mfaCode: null })" />',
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
    expect(listOpenJobs).toHaveBeenCalledWith('activity_refresh', expect.anything())
    expect(listOpenJobs).toHaveBeenCalledWith('strava_unlink', expect.anything())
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
      refreshJob({ id: '00000000-0000-4000-8000-0000000000b2', provider: 'garmin' }),
    ] as never)
    const wrapper = await mountCard()

    expect(wrapper.find('[data-testid="open-range-syncs"]').exists()).toBe(false)
  })

  it.each([true, false])(
    'shows nothing for a Garmin Connect health sync another card has read, linked: %s',
    async (linked) => {
      vi.mocked(listOpenJobs).mockResolvedValue([])
      const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      queryClient.setQueryData(queryKeys.jobs.open('health_sync'), [
        {
          id: '00000000-0000-4000-8000-0000000000b3',
          kind: 'health_sync',
          provider: 'garmin',
          recent: false,
          status: 'running',
          start_date: '2024-01-01',
          end_date: '2024-03-31',
          retry_after: null,
        },
      ])
      const wrapper = await mountCard({ linked }, queryClient)

      expect(wrapper.find('[data-testid="open-range-syncs"]').exists()).toBe(false)
    },
  )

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
    expect(followJob).toHaveBeenCalledWith('g', { until: expect.any(Function) })
  })
})

describe("StravaCard waiting for Strava's rate limit", () => {
  it('says when a disconnect that waits continues', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([])
    vi.mocked(unlinkStrava).mockResolvedValue('2026-12-19T12:00:00Z')
    const wrapper = await mountCard()

    await wrapper.get('[data-testid="unlink-confirm"][action="strava_unlink"]').trigger('click')
    await flushPromises()

    const toast = useToasts().toasts.value.slice(-1)[0]
    expect(toast?.kind).toBe('info')
    expect(toast?.message).toContain('Disconnecting continues by itself at')
    expect(toast?.message).toContain('Dec 19, 2026')
  })

  it('says a disconnect already in progress on a 409 that names it', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([])
    vi.mocked(unlinkStrava).mockRejectedValue(
      new HttpError(
        409,
        'Conflict',
        null,
        null,
        null,
        [],
        null,
        '00000000-0000-4000-8000-0000000000a9',
      ),
    )
    const wrapper = await mountCard()

    await wrapper.get('[data-testid="unlink-confirm"][action="strava_unlink"]').trigger('click')
    await flushPromises()

    const toast = useToasts().toasts.value.slice(-1)[0]
    expect(toast?.kind).toBe('info')
    expect(toast?.message).toBe(i18n.global.t('settings.integrations.strava.unlinkAlreadyRunning'))
  })
})

describe('StravaCard while a disconnect is open', () => {
  const unlinkJob = {
    id: '00000000-0000-4000-8000-0000000000c1',
    kind: 'strava_unlink',
    status: 'queued',
    retry_after: '2026-12-19T12:00:00Z',
  }

  it('blocks Connect and says why while an unlink job is open', async () => {
    vi.mocked(listOpenJobs).mockImplementation((kind) =>
      Promise.resolve(kind === 'strava_unlink' ? ([unlinkJob] as never) : []),
    )
    const wrapper = await mountCard({ linked: false })

    const connect = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('settings.integrations.connect'))
    expect(connect?.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain(i18n.global.t('settings.integrations.strava.linkBusy'))
  })

  it('leaves Connect enabled when no unlink is open', async () => {
    vi.mocked(listOpenJobs).mockResolvedValue([])
    const wrapper = await mountCard({ linked: false })

    const connect = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('settings.integrations.connect'))
    expect(connect?.attributes('disabled')).toBeUndefined()
  })
})
