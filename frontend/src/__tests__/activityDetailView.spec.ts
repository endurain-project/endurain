import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type Stubs } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { reactive, ref } from 'vue'

import type { ActivityClimb, ActivityDetail, ActivityWorkoutSet } from '@/features/activities/types'
import { fetchActivityDetail, fetchActivityLegs } from '@/features/activities/services/activities'
import {
  makeActivity,
  makeActivitySummary,
  activityUuid,
  userUuid,
  NO_PRIVACY,
} from './fixtures/activity'

import { fetchComments } from '@/features/activitySocial/services/activitySocial'
import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import {
  mapActivityBestEffort,
  mapActivityRecord,
} from '@/features/activities/services/bestEfforts'
import { makeActivityBestEffortDto, makeActivityRecordDto } from './fixtures/bestEfforts'
import ActivityActionsMenu from '@/features/activities/components/ActivityActionsMenu.vue'
import ActivityMetricsGrid from '@/features/activities/components/ActivityMetricsGrid.vue'
import { Card } from '@/components/ui/card'
import ActivityStreamChart from '@/features/activities/components/ActivityStreamChart.vue'
import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'

const { session, currentUser } = vi.hoisted(() => ({
  session: { isAuthenticated: true },
  currentUser: { value: null as { id: string; name: string; avatarUrl: string | null } | null },
}))

/** Reactive so a test can turn the page, which is how the leg switcher renders another activity. */
const route = reactive({ params: {} as Record<string, unknown>, hash: '' })

/**
 * Stands in for the actions menu, whose real content is a popover only mounted once
 * opened. It carries whether the view let it offer the trim, and makes the click the
 * real item makes. How the item reads is the menu's own test.
 */
const MenuStub = {
  props: ['trimmable', 'trimming'],
  emits: ['update:trimming'],
  template:
    '<button data-testid="trim-toggle" :data-trimmable="String(trimmable)"' +
    ' @click="$emit(\'update:trimming\', !trimming)" />',
}

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
  RouterLink: { template: '<a><slot /></a>' },
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchActivityDetail: vi.fn<typeof fetchActivityDetail>(),
  fetchActivityLegs: vi.fn<typeof fetchActivityLegs>(),
}))
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchComments: vi.fn<typeof fetchComments>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(session.isAuthenticated) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => session }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(currentUser.value) }),
}))

async function mountView(stubs: Stubs = {}) {
  const wrapper = mount(ActivityDetailView, {
    global: {
      plugins: [
        i18n,
        // Retry off, like the shared client's rule for the 4xx answers an API returns on purpose;
        // its default of retrying everything would leave a failed query pending past any wait.
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs,
    },
  })
  await flushPromises()
  return wrapper
}

const unlocked: ActivityDetail['detailLock'] = {
  locked: false,
  days: null,
  laps: false,
  workout: false,
  lengths: false,
  climbs: false,
  bestEfforts: false,
}

/** A single-sample recording with no channels, which the trim card does not offer a stretch for. */
function emptyStreams() {
  return {
    offsets_ms: [0],
    latitude: null,
    longitude: null,
    elevation: null,
    heart_rate: null,
    power: null,
    cadence: null,
    speed: null,
    pace: null,
    temperature: null,
    distance: null,
    heart_rate_zones: null,
    power_zones: null,
    pace_zones: null,
  }
}

/** The owner's training load with no value and no missing thresholds. */
function emptyTrainingLoad(id: string) {
  return { activity_id: id, load: null, missing_thresholds: [] }
}

describe('ActivityDetailView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(fetchActivityDetail).mockReset()
    vi.mocked(fetchActivityLegs).mockReset()
    currentUser.value = null
  })

  it.each(['1', 'abc'])(
    'shows the not-found state without a request when the id %s is not a UUID',
    async (id) => {
      route.params = { id }

      const wrapper = await mountView()

      expect(wrapper.text()).toContain(i18n.global.t('activities.notFound.title'))
      expect(apiFetch).not.toHaveBeenCalled()
    },
  )

  it.each([
    [true, 'offers a way back to a signed-in user'],
    [false, 'offers no way back to a visitor, who has only the shared link'],
  ])('when signed in is %s, %s', async (signedIn) => {
    session.isAuthenticated = signedIn
    route.params = { id: 'abc' }

    const wrapper = await mountView()
    session.isAuthenticated = true

    const labels = wrapper.findAll('button').map((button) => button.text())
    expect(labels.includes(i18n.global.t('activities.back'))).toBe(signedIn)
  })

  it('requests the legs once on a leg page, as the parent detail carries them', async () => {
    const parentId = activityUuid(1)
    const legId = activityUuid(2)
    const legs = [makeActivitySummary({ id: legId, parentActivityId: parentId })]
    vi.mocked(fetchActivityDetail).mockImplementation(async (id) => {
      const detail: ActivityDetail = {
        activity:
          id === legId
            ? makeActivity({ id: legId, parentActivityId: parentId })
            : makeActivity({ id: parentId, activityType: 'multisport' }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: id === parentId ? legs : null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      }
      return detail
    })
    vi.mocked(fetchActivityLegs).mockResolvedValue(legs)
    route.params = { id: legId }

    await mountView()

    expect(fetchActivityLegs).not.toHaveBeenCalled()
  })
  describe('how it felt card', () => {
    const owner = { id: userUuid(7), name: 'Rider', avatarUrl: null }
    // The owner's view also queries the training load; one left mounted would answer the next test's mocks.
    let mounted: Awaited<ReturnType<typeof mountView>> | null = null

    async function mountRated(
      activity: Parameters<typeof makeActivity>[0],
      viewer: { id: string; name: string; avatarUrl: string | null } | null = owner,
    ) {
      const id = activityUuid(1)
      currentUser.value = viewer
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, ...activity }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      // The owner also asks for streams and training load; this recording has neither to trim or load.
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const url = path.split('?')[0] ?? ''
        if (url.endsWith('/streams')) return emptyStreams()
        if (url.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)
      route.params = { id }
      mounted = await mountView()
      return mounted
    }

    afterEach(() => {
      mounted?.unmount()
      mounted = null
      currentUser.value = null
    })

    it('shows the perceived effort and the feeling as text in a card of their own, not under the metrics', async () => {
      const wrapper = await mountRated({ workoutRpe: 70, workoutFeeling: 50 })

      const card = wrapper.find('[data-testid="activity-ratings"]')
      expect(card.text()).toContain(i18n.global.t('activities.ratings.title'))
      expect(card.text()).toContain(i18n.global.t('activities.ratings.rpe'))
      expect(card.text()).toContain('Very hard')
      expect(card.text()).toContain('7/10')
      expect(card.text()).toContain(i18n.global.t('activities.ratings.feeling'))
      expect(card.text()).toContain('Normal')
      const summary =
        wrapper.findComponent(ActivityMetricsGrid).element.parentElement!.parentElement!
      expect(summary.querySelector('[data-testid="activity-ratings"]')).toBeNull()
    })

    it('shows an off-grid value as the nearest level', async () => {
      const wrapper = await mountRated({ workoutRpe: 35, workoutFeeling: 60 })

      const card = wrapper.find('[data-testid="activity-ratings"]')
      expect(card.text()).toContain('Somewhat hard')
      expect(card.text()).toContain('4/10')
      expect(card.text()).toContain('Normal')
    })

    it('shows only the rating that is set', async () => {
      const wrapper = await mountRated({ workoutRpe: null, workoutFeeling: 100 })

      const card = wrapper.find('[data-testid="activity-ratings"]')
      expect(card.text()).not.toContain(i18n.global.t('activities.ratings.rpe'))
      expect(card.text()).toContain('Very strong')
    })

    it('shows nothing when neither is set', async () => {
      const wrapper = await mountRated({ workoutRpe: null, workoutFeeling: null })

      expect(wrapper.find('[data-testid="activity-ratings"]').exists()).toBe(false)
    })

    it('shows nothing to anyone but the owner', async () => {
      const wrapper = await mountRated({ workoutRpe: 70, workoutFeeling: 40 }, null)

      expect(wrapper.find('[data-testid="activity-ratings"]').exists()).toBe(false)
    })

    it('sits in a row with the gear card from the large breakpoint', async () => {
      const wrapper = await mountRated({ workoutRpe: 70, workoutFeeling: 40 })

      const row = wrapper.find('[data-testid="activity-ratings"]').element.parentElement!
      expect(row.className).toContain('lg:flex-row')
      expect(row.className).toContain('flex-col')
      expect(row.querySelector('[data-testid="activity-gear-card"]')).not.toBeNull()
    })

    it('takes the whole row when it is the only card', async () => {
      const wrapper = await mountRated({
        workoutRpe: 70,
        workoutFeeling: 40,
        activityType: 'multisport',
      })

      const card = wrapper.find('[data-testid="activity-ratings"]')
      const row = card.element.parentElement!
      expect(row.querySelector('[data-testid="activity-gear-card"]')).toBeNull()
      expect(card.classes()).toContain('lg:flex-1')
    })
  })

  describe('tables', () => {
    const climb: ActivityClimb = {
      id: activityUuid(20),
      duration: 45,
      gradeScale: 'vermin',
      grade: 'V5',
      gradeRank: 6,
      completed: true,
      sent: null,
      falls: null,
    }
    const set: ActivityWorkoutSet = {
      id: activityUuid(21),
      category: null,
      categoryKey: null,
      categorySubtype: null,
      categorySubtypeKey: null,
      duration: 30,
      repetitions: 10,
      setType: 'active',
      weight: null,
    }

    async function mountTables(
      tables: Partial<Pick<ActivityDetail, 'climbs' | 'lengths' | 'sets'>>,
      activity: Parameters<typeof makeActivity>[0] = {},
    ) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, activityType: 'bouldering', ...activity }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
        ...tables,
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const url = path.split('?')[0] ?? ''
        if (url.endsWith('/streams')) return emptyStreams()
        if (url.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)
      route.params = { id }
      return mountView()
    }

    it('gives a single table a plain title', async () => {
      const wrapper = await mountTables({ climbs: [climb] })

      const card = wrapper.get('[data-testid="activity-tables"]')
      expect(card.get('h2').text()).toBe('Climbs')
      expect(card.findAll('[role="tab"]')).toHaveLength(0)
      expect(card.get('table').text()).toContain('V5')
      wrapper.unmount()
    })

    it('opens on the climbs when there are other tables too', async () => {
      const wrapper = await mountTables({ climbs: [climb], sets: [set] })

      const card = wrapper.get('[data-testid="activity-tables"]')
      expect(card.findAll('[role="tab"]').map((tab) => tab.text())).toEqual(['Climbs', 'Workout'])
      expect(card.get('[role="tabpanel"][data-state="active"]').text()).toContain('V5')
      wrapper.unmount()
    })

    it('gives a pool swim a card of its lengths', async () => {
      const length = {
        id: activityUuid(22),
        number: 1,
        lapNumber: 1,
        duration: 27.6,
        strokes: 14,
        swimStroke: 'freestyle',
      } as const

      const wrapper = await mountTables(
        { lengths: [length] },
        { activityType: 'lap_swimming', swimStroke: 'freestyle' },
      )

      const [chart] = wrapper.findAllComponents(ActivityStreamChart)
      expect(chart?.props('title')).toBe('Lengths')
      expect(chart?.getComponent(Card).classes()).toContain('lg:col-span-2')
      expect(chart?.get('dl').text()).toMatch(/Lengths\s*1.*Strokes\s*14.*Stroke\s*Freestyle/)
      wrapper.unmount()
    })

    it("hides the climbs from others with the owner's workout sets", async () => {
      const wrapper = await mountTables(
        { climbs: [climb] },
        { privacy: { ...NO_PRIVACY, hideWorkoutSetsSteps: true } },
      )

      expect(wrapper.find('[data-testid="activity-tables"]').exists()).toBe(false)
      wrapper.unmount()
    })
  })

  describe('best efforts', () => {
    const effort = mapActivityBestEffort(makeActivityBestEffortDto({ rank_when_set: 1 }))

    async function mountEfforts(bestEfforts: ActivityDetail['bestEfforts']) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts,
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: unlocked,
      })
      vi.mocked(apiFetch).mockResolvedValue([])
      route.params = { id }
      return mountView()
    }

    const requestedPaths = () => vi.mocked(apiFetch).mock.calls.map(([path]) => String(path))

    it('shows the ones the detail carries, without requesting them', async () => {
      const wrapper = await mountEfforts([effort])

      const card = wrapper.get('[data-testid="activity-best-efforts"]')
      expect(card.get('h2').text()).toBe('Best efforts')
      expect(card.get('tbody').text()).toContain('5 km')
      expect(requestedPaths().filter((path) => path.includes('best-efforts'))).toEqual([])
      wrapper.unmount()
    })

    it('opens at the card when reached through a link to it', async () => {
      const scrollIntoView = vi.fn<typeof Element.prototype.scrollIntoView>()
      vi.stubGlobal('matchMedia', () => ({ matches: true }))
      Element.prototype.scrollIntoView = scrollIntoView

      const plain = await mountEfforts([effort])
      expect(scrollIntoView).not.toHaveBeenCalled()
      plain.unmount()
      route.hash = '#best-efforts'
      const linked = await mountEfforts([effort])

      expect(scrollIntoView).toHaveBeenCalledOnce()
      expect(scrollIntoView.mock.instances[0]).toBe(
        linked.get('[data-testid="activity-best-efforts"]').element,
      )
      linked.unmount()
      route.hash = ''
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
      vi.unstubAllGlobals()
    })

    it('shows the goal the activity completed', async () => {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({
          id,
          completedGoals: [{ interval: 'weekly', activityType: 'run', metric: 'distance' }],
        }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: unlocked,
      })
      route.params = { id }

      const wrapper = await mountView()

      expect(wrapper.get('[data-testid="activity-goal-banner"]').text()).toContain('Goal complete')
      wrapper.unmount()
    })

    it('shows the place the activity took above the card', async () => {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({
          id,
          personalRecords: [mapActivityRecord(makeActivityRecordDto({ activity_id: id }))],
        }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [effort],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: unlocked,
      })
      route.params = { id }

      const wrapper = await mountView()

      expect(wrapper.get('[data-testid="activity-record-banner"]').text()).toContain(
        'Personal record',
      )
      wrapper.unmount()
    })

    it('has no card for an activity without any', async () => {
      const wrapper = await mountEfforts([])

      expect(wrapper.find('[data-testid="activity-best-efforts"]').exists()).toBe(false)
      wrapper.unmount()
    })

    // The public detail carries none, and nothing is asked for in its place.
    it('has no card and makes no request for a signed-out viewer', async () => {
      session.isAuthenticated = false
      const wrapper = await mountEfforts(null)

      expect(wrapper.find('[data-testid="activity-best-efforts"]').exists()).toBe(false)
      expect(requestedPaths().filter((path) => path.includes('best-efforts'))).toEqual([])
      wrapper.unmount()
      session.isAuthenticated = true
    })
  })

  describe('locked detail', () => {
    const owner = { id: userUuid(7), name: 'Rider', avatarUrl: null }
    const follower = { id: userUuid(8), name: 'Follower', avatarUrl: null }
    const thumbnail = '/media/thumbnail.webp'
    const forOwner = {
      locked: true,
      days: 45,
      laps: false,
      workout: false,
      lengths: false,
      climbs: false,
      bestEfforts: false,
    }
    const forOthers = { ...forOwner, days: null }
    const loadPath = '/training/load/activities/'

    async function mountLocked(
      detailLock: ActivityDetail['detailLock'],
      viewer: { id: string; name: string; avatarUrl: string | null } | null,
      activity: Parameters<typeof makeActivity>[0] = {},
    ) {
      const id = activityUuid(1)
      currentUser.value = viewer
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, sourceKinds: viewer === owner ? ['file'] : [], ...activity }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock,
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        if (path.startsWith(loadPath)) {
          return emptyTrainingLoad(id)
        }
        if (path.split('?')[0]?.endsWith('/streams')) return emptyStreams()
        return []
      }) as never)
      route.params = { id }
      return mountView()
    }

    /** Which areas show a placeholder, and the messages on the page. */
    function shown(wrapper: Awaited<ReturnType<typeof mountView>>) {
      const has = (selector: string) =>
        wrapper.find(`${selector} [data-slot="locked-placeholder"]`).exists()
      return {
        map: has('[data-testid="activity-gallery"]'),
        bestEfforts: has('[data-testid="activity-best-efforts"]'),
        load: has('[data-testid="activity-training-load"]'),
        charts: has('[data-testid="locked-charts"]'),
        tables: has('[data-testid="locked-tables"]'),
        messages: [
          ...new Set(wrapper.findAll('[data-testid="detail-locked"]').map((text) => text.text())),
        ],
      }
    }

    afterEach(() => {
      currentUser.value = null
    })

    it.each([
      [45, 'Detail is available for the last 45 days'],
      [1, 'Detail is available for the last 1 day'],
    ])('tells the owner that detail goes back %i days, and offers no file', async (days, text) => {
      const wrapper = await mountLocked({ ...forOwner, days }, owner, {
        mapThumbnailUrl: thumbnail,
      })

      expect(shown(wrapper)).toEqual({
        map: true,
        bestEfforts: false,
        load: true,
        charts: true,
        tables: false,
        messages: [text],
      })
      expect(wrapper.findComponent(ActivityActionsMenu).props('downloads')).toBeUndefined()
      wrapper.unmount()
    })

    it('shows the owner no map placeholder for an activity without a route', async () => {
      const wrapper = await mountLocked(forOwner, owner)

      expect(shown(wrapper)).toMatchObject({ map: false, load: true, charts: true })
      wrapper.unmount()
    })

    it('gives the owner the message alone in place of a map and charts an entry by hand never had', async () => {
      const wrapper = await mountLocked(forOwner, owner, { sourceKinds: ['manual'] })

      expect(shown(wrapper)).toEqual({
        map: false,
        bestEfforts: false,
        load: true,
        charts: false,
        tables: false,
        messages: ['Detail is available for the last 45 days'],
      })
      wrapper.unmount()
    })

    it('shows anyone else both placeholders for a route, and never the number of days', async () => {
      const wrapper = await mountLocked(forOthers, follower, { mapThumbnailUrl: thumbnail })

      expect(shown(wrapper)).toEqual({
        map: true,
        bestEfforts: false,
        load: false,
        charts: true,
        tables: false,
        messages: ['Detail is not available for this activity'],
      })
      wrapper.unmount()
    })

    // A hidden map, an activity without GPS and an entry by hand read the same to anyone but the owner.
    it.each([[follower], [null]])(
      'gives anyone else the message alone without a route to tell a recording by',
      async (viewer) => {
        const wrapper = await mountLocked(forOthers, viewer)

        expect(shown(wrapper)).toEqual({
          map: false,
          bestEfforts: false,
          load: false,
          charts: false,
          tables: false,
          messages: ['Detail is not available for this activity'],
        })
        wrapper.unmount()
      },
    )

    it.each([
      [{ laps: true }, 'Laps'],
      [{ workout: true }, 'Workout'],
      [{ climbs: true }, 'Climbs'],
      [{ laps: true, workout: true }, 'Laps · Workout'],
      [{ climbs: true, laps: true }, 'Climbs · Laps'],
    ])('keeps the card of the tables %o has, with a placeholder in it', async (tables, title) => {
      const wrapper = await mountLocked({ ...forOwner, ...tables }, owner)

      const card = wrapper.get('[data-testid="locked-tables"]')
      expect(card.get('h2').text()).toBe(title)
      expect(card.get('[data-testid="detail-locked"]').text()).toBe(
        'Detail is available for the last 45 days',
      )
      expect(wrapper.find('table').exists()).toBe(false)
      wrapper.unmount()
    })

    it.each([
      ['the owner', forOwner, owner, 'Detail is available for the last 45 days'],
      ['anyone else', forOthers, follower, 'Detail is not available for this activity'],
    ])(
      'keeps the best efforts card in its place above the map for %s',
      async (_, lock, viewer, text) => {
        const wrapper = await mountLocked({ ...lock, laps: true, bestEfforts: true }, viewer, {
          mapThumbnailUrl: thumbnail,
        })

        const card = wrapper.get('[data-testid="activity-best-efforts"]')
        expect(card.get('h2').text()).toBe('Best efforts')
        expect(card.get('[data-testid="detail-locked"]').text()).toBe(text)
        expect(card.find('table').exists()).toBe(false)
        const map = wrapper.get('[data-testid="activity-gallery"]').element
        expect(card.element.compareDocumentPosition(map)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
        expect(wrapper.get('[data-testid="locked-tables"] h2').text()).toBe('Laps')
        wrapper.unmount()
      },
    )

    it('says the message once when the best efforts are all the activity is known to have', async () => {
      const wrapper = await mountLocked({ ...forOthers, bestEfforts: true }, follower)

      expect(shown(wrapper)).toMatchObject({ bestEfforts: true, charts: false, tables: false })
      expect(wrapper.findAll('[data-testid="detail-locked"]')).toHaveLength(1)
      wrapper.unmount()
    })

    it('keeps the place of the charts for anyone else when it left pool lengths out', async () => {
      const wrapper = await mountLocked({ ...forOthers, lengths: true, laps: true }, follower)

      expect(shown(wrapper)).toMatchObject({ map: false, charts: true, tables: true })
      wrapper.unmount()
    })

    it('titles the card that stands in for the charts', async () => {
      const wrapper = await mountLocked(forOwner, owner)

      expect(wrapper.get('[data-testid="locked-charts"] h2').text()).toBe('Charts')
      wrapper.unmount()
    })

    it.each([[follower], [null]])(
      'gives anyone else the placeholder of a table alone, without the number of days',
      async (viewer) => {
        const wrapper = await mountLocked({ ...forOthers, laps: true }, viewer)

        expect(shown(wrapper)).toEqual({
          map: false,
          bestEfforts: false,
          load: false,
          charts: false,
          tables: true,
          messages: ['Detail is not available for this activity'],
        })
        expect(wrapper.findAll('[data-testid="detail-locked"]')).toHaveLength(1)
        wrapper.unmount()
      },
    )

    it('says nothing and offers the files while the detail is served', async () => {
      const wrapper = await mountLocked(
        {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
        owner,
        {
          mapThumbnailUrl: thumbnail,
        },
      )

      expect(shown(wrapper)).toEqual({
        map: false,
        bestEfforts: false,
        load: false,
        charts: false,
        tables: false,
        messages: [],
      })
      expect(wrapper.findComponent(ActivityActionsMenu).props('downloads')).toBeDefined()
      wrapper.unmount()
    })
  })

  describe('chart axis', () => {
    /** The streams answer: a heart rate over three samples, with the distance channel given. */
    function streams(distance: (number | null)[] | null, decoupling: number | null = null) {
      return {
        offsets_ms: [0, 1000, 2000],
        latitude: null,
        longitude: null,
        elevation: null,
        heart_rate: [120, 130, 140],
        power: null,
        cadence: null,
        speed: null,
        pace: null,
        temperature: null,
        distance,
        heart_rate_zones: null,
        power_zones: null,
        pace_zones: null,
        decoupling_percent: decoupling,
      }
    }

    async function mountWithStreams(
      distance: (number | null)[] | null,
      decoupling: number | null = null,
    ) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const url = path.split('?')[0] ?? ''
        if (url.endsWith('/streams')) return streams(distance, decoupling)
        if (url.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)
      route.params = { id }
      return mountView()
    }

    beforeEach(() => {
      localStorage.clear()
    })

    it('shows the decoupling of a long, steady effort with what it means', async () => {
      const hint = i18n.global.t('activities.metrics.decouplingHint')

      const wrapper = await mountWithStreams([0, 5, 10], 4.76)
      expect(wrapper.text()).toContain(i18n.global.t('activities.metrics.decoupling'))
      expect(wrapper.text()).toContain('4.8%')
      expect(wrapper.text()).toContain(hint)

      expect((await mountWithStreams([0, 5, 10])).text()).not.toContain(hint)
    })

    it('offers distance and time when the streams carry a distance', async () => {
      const wrapper = await mountWithStreams([0, 5, 10])

      const basis = wrapper.find('[data-testid="chart-basis"]')
      expect(basis.exists()).toBe(true)
      expect(basis.text()).toContain(i18n.global.t('activities.streams.basisDistance'))
      expect(basis.text()).toContain(i18n.global.t('activities.streams.basisTime'))
    })

    it('charts against time with no switch when the streams carry no distance', async () => {
      const wrapper = await mountWithStreams(null)

      expect(wrapper.text()).toContain(i18n.global.t('activities.streams.heartRate'))
      expect(wrapper.find('[data-testid="chart-basis"]').exists()).toBe(false)
    })
  })

  describe('zones cards', () => {
    const t = (key: string) => i18n.global.t(key)

    /** A two-zone breakdown; the bounds are in the channel's own unit. */
    function breakdown(method: string, edge: number) {
      return {
        method,
        zones: [
          { zone: 1, low: null, high: edge, percent: 40, time_seconds: 400 },
          { zone: 2, low: edge, high: null, percent: 60, time_seconds: 600 },
        ],
      }
    }

    /** Streams with every channel and every zone block, for a running or riding activity. */
    function fullStreams() {
      return {
        offsets_ms: [0, 1000, 2000],
        latitude: null,
        longitude: null,
        elevation: null,
        heart_rate: [120, 130, 140],
        power: [200, 210, 220],
        cadence: null,
        speed: [3, 3.5, 4],
        pace: [0.33, 0.29, 0.25],
        temperature: null,
        distance: null,
        heart_rate_zones: breakdown('percent_max_hr', 150),
        power_zones: breakdown('percent_ftp', 250),
        pace_zones: breakdown('percent_threshold_pace', 3.5),
        decoupling_percent: null,
      }
    }

    async function mountZones(
      activity: Parameters<typeof makeActivity>[0],
      streams: Record<string, unknown> = fullStreams(),
    ) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, ...activity }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const url = path.split('?')[0] ?? ''
        if (url.endsWith('/streams')) return streams
        if (url.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)
      route.params = { id }
      localStorage.clear()
      return mountView()
    }

    /** The card headings of the charts grid, in page order. */
    function headings(wrapper: Awaited<ReturnType<typeof mountView>>, extraKeys: string[] = []) {
      const known = [
        ...extraKeys,
        'activities.streams.pace',
        'activities.streams.speed',
        'activities.streams.heartRate',
        'activities.streams.power',
        'activities.zones.heartRate',
        'activities.zones.power',
        'activities.zones.pace',
      ].map(t)
      return wrapper
        .findAll('h3')
        .map((heading) => heading.text())
        .filter((text) => known.includes(text))
    }

    it('places each zones card right after the chart of its channel on a run', async () => {
      const wrapper = await mountZones({ activityType: 'run' })

      expect(headings(wrapper)).toEqual([
        t('activities.streams.pace'),
        t('activities.zones.pace'),
        t('activities.streams.heartRate'),
        t('activities.zones.heartRate'),
        t('activities.streams.power'),
        t('activities.zones.power'),
      ])
    })

    it('pairs each chart with its zones card before the charts without zones', async () => {
      const wrapper = await mountZones(
        { activityType: 'run' },
        { ...fullStreams(), cadence: [170, 172, 174], elevation: [100, 101, 102] },
      )

      expect(
        headings(wrapper, ['activities.streams.cadence', 'activities.streams.elevation']),
      ).toEqual([
        t('activities.streams.pace'),
        t('activities.zones.pace'),
        t('activities.streams.heartRate'),
        t('activities.zones.heartRate'),
        t('activities.streams.power'),
        t('activities.zones.power'),
        t('activities.streams.cadence'),
        t('activities.streams.elevation'),
      ])
    })

    it('places the pace zones after the speed chart on a ride', async () => {
      const wrapper = await mountZones({ activityType: 'ride' })

      expect(headings(wrapper).slice(0, 2)).toEqual([
        t('activities.streams.speed'),
        t('activities.zones.pace'),
      ])
    })

    it('puts zones without a chart of their channel at the end', async () => {
      const wrapper = await mountZones(
        { activityType: 'run' },
        { ...fullStreams(), heart_rate: null, power: null, speed: null, pace: null },
      )

      expect(headings(wrapper)).toEqual([
        t('activities.zones.heartRate'),
        t('activities.zones.power'),
        t('activities.zones.pace'),
      ])
    })

    it('draws a bar per zone of each card', async () => {
      const wrapper = await mountZones({ activityType: 'run' })

      expect(wrapper.findAll('[role="progressbar"]')).toHaveLength(6)
    })

    it('shows no zones card for a block the server left null', async () => {
      const wrapper = await mountZones(
        { activityType: 'run' },
        { ...fullStreams(), power_zones: null, pace_zones: null },
      )

      expect(headings(wrapper)).toContain(t('activities.zones.heartRate'))
      expect(headings(wrapper)).not.toContain(t('activities.zones.power'))
      expect(headings(wrapper)).not.toContain(t('activities.zones.pace'))
    })

    it.each([
      ['hideHr', 'activities.zones.heartRate'],
      ['hidePower', 'activities.zones.power'],
      ['hidePace', 'activities.zones.pace'],
      ['hideSpeed', 'activities.zones.pace'],
    ] as const)(
      'hides the zones card of a channel the viewer may not see (%s)',
      async (field, key) => {
        const wrapper = await mountZones({
          activityType: 'run',
          privacy: { ...NO_PRIVACY, [field]: true },
        })

        expect(headings(wrapper)).not.toContain(t(key))
      },
    )
  })

  describe('trim', () => {
    const id = activityUuid(1)
    const ownerId = userUuid(7)

    /** The map stub records the preview it is given, which is what a drag draws over the route. */
    const MapStub = {
      props: ['track', 'preview'],
      template:
        '<div data-testid="map" :data-preview="JSON.stringify(preview ?? track.preview ?? null)" />',
    }

    /** Mounts the detail page of an activity, answering its streams with three positioned samples. */
    async function mountWithStreams(
      overrides: Parameters<typeof makeActivity>[0] = {},
      streamOverrides: Record<string, unknown> = {},
    ) {
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, userId: ownerId, ...overrides }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const url = path.split('?')[0] ?? ''
        if (url.endsWith('/streams')) {
          return {
            offsets_ms: [0, 1000, 2000],
            latitude: [51.9, 51.91, 51.92],
            longitude: [4.2, 4.21, 4.22],
            elevation: null,
            heart_rate: [120, 130, 140],
            power: null,
            cadence: null,
            speed: null,
            pace: null,
            temperature: null,
            distance: [0, 5, 10],
            heart_rate_zones: null,
            power_zones: null,
            pace_zones: null,
            ...streamOverrides,
          }
        }
        if (url.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)
      route.params = { id }
      return mountView({ ActivityMap: MapStub, ActivityActionsMenu: MenuStub })
    }

    /** Whether the view let the actions menu offer the trim item. */
    function trimOffered(wrapper: Awaited<ReturnType<typeof mountWithStreams>>) {
      return wrapper.get('[data-testid="trim-toggle"]').attributes('data-trimmable') === 'true'
    }

    /** The preview the map was last handed, as positions. */
    function previewOf(wrapper: Awaited<ReturnType<typeof mountWithStreams>>) {
      return JSON.parse(wrapper.get('[data-testid="map"]').attributes('data-preview') ?? 'null')
    }

    it('waits behind the actions menu and then draws the stretch the activity keeps', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }

      const wrapper = await mountWithStreams({ trimStartMs: 1000, trimEndMs: 2000 })

      expect(trimOffered(wrapper)).toBe(true)
      expect(wrapper.findAll('[role="slider"]')).toHaveLength(0)
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()

      const handles = wrapper.findAll('[role="slider"]')
      expect(handles).toHaveLength(2)
      expect(handles[1]?.attributes('aria-valuenow')).toBe('1000')
      expect(wrapper.find('[data-testid="trim-clear"]').exists()).toBe(true)
    })

    it('previews the drafted stretch on the map and drops it when the strip closes', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }

      const wrapper = await mountWithStreams()
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()

      // Nothing is drafted yet, so the map shows the route as it is.
      expect(previewOf(wrapper)).toBeNull()

      // One step off the end of a 2 s recording is its 1 s mark, which keeps the first two samples.
      const end = wrapper.findAll('[role="slider"]')[1]
      await end?.trigger('keydown', { key: 'ArrowLeft' })
      await flushPromises()
      expect(previewOf(wrapper)).toEqual([
        { lat: 51.9, lng: 4.2 },
        { lat: 51.91, lng: 4.21 },
      ])

      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()
      expect(previewOf(wrapper)).toBeNull()
    })

    it('offers the strip to an activity with no track, which the menu opens anywhere', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }

      // HR only, no latitude: the map is gone but a recording is there to trim.
      const wrapper = await mountWithStreams({}, { latitude: null, longitude: null })
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()

      expect(wrapper.findAll('[role="slider"]')).toHaveLength(2)
    })

    it('closes the strip when the page turns to another activity, as a leg tab does', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }

      const wrapper = await mountWithStreams()
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()
      const end = wrapper.findAll('[role="slider"]')[1]
      await end?.trigger('keydown', { key: 'ArrowLeft' })
      await flushPromises()
      expect(previewOf(wrapper)).not.toBeNull()

      // The leg switcher renders a leg in this same view, and a leg cannot be trimmed.
      route.params = { id: activityUuid(2) }
      await flushPromises()

      expect(wrapper.findAll('[role="slider"]')).toHaveLength(0)
      expect(previewOf(wrapper)).toBeNull()
    })

    it('offers nothing to a viewer who does not own the activity', async () => {
      currentUser.value = { id: userUuid(9), name: 'Follower', avatarUrl: null }

      const wrapper = await mountWithStreams()

      expect(wrapper.find('[data-testid="trim-toggle"]').exists()).toBe(false)
      expect(wrapper.findAll('[role="slider"]')).toHaveLength(0)
    })

    it('offers nothing for a leg or a multisport activity, which the route refuses', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }
      const leg = await mountWithStreams({ parentActivityId: activityUuid(2) })
      const multisport = await mountWithStreams({ activityType: 'multisport' })

      expect(trimOffered(leg)).toBe(false)
      expect(trimOffered(multisport)).toBe(false)
      expect(leg.findAll('[role="slider"]')).toHaveLength(0)
      expect(multisport.findAll('[role="slider"]')).toHaveLength(0)
    })

    it('closes the strip from its own close button, not only from the menu', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }
      const wrapper = await mountWithStreams()
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()
      expect(wrapper.findAll('[role="slider"]')).toHaveLength(2)

      await wrapper.get('[data-testid="trim-close"]').trigger('click')
      await flushPromises()

      expect(wrapper.findAll('[role="slider"]')).toHaveLength(0)
    })

    it('keeps the strip pending until the new streams arrive before offering another trim', async () => {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }
      const wrapper = await mountWithStreams()
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()
      let finishStreamRefetch: (() => void) | undefined
      vi.mocked(apiFetch).mockImplementation((async (
        path: string,
        options?: { method?: string },
      ) => {
        if (options?.method === 'POST' && path.endsWith('/trim')) {
          return {
            id,
            user_id: ownerId,
            name: 'Run',
            activity_type: 'run',
            visibility: 'public',
            is_hidden: false,
            version: 2,
            trim_start_ms: 0,
            trim_end_ms: 1000,
          }
        }
        if (path.includes('/streams')) {
          return new Promise((resolve) => {
            finishStreamRefetch = () => resolve(emptyStreams())
          })
        }
        if (path.startsWith('/training/load/activities/')) return emptyTrainingLoad(id)
        return []
      }) as never)

      await wrapper.findAll('[role="slider"]')[1]?.trigger('keydown', { key: 'ArrowLeft' })
      await wrapper.get('[data-testid="trim-apply"]').trigger('click')
      await vi.waitFor(() => expect(finishStreamRefetch).toBeDefined())
      await wrapper.findAll('[role="slider"]')[1]?.trigger('keydown', { key: 'ArrowLeft' })

      expect(wrapper.get('[data-testid="trim-apply"]').attributes('disabled')).toBeDefined()
      finishStreamRefetch?.()
      await flushPromises()
      wrapper.unmount()
    })
  })

  describe('trim figures', () => {
    const id = activityUuid(1)
    const ownerId = userUuid(7)

    /** The debounce the view waits out, so a drag asks once rather than once per pixel. */
    const DEBOUNCE_MS = 150

    /** What the preview route answers: a stretch half the activity's distance. */
    const PREVIEW = { distance: 5000, total_timer_time: 1750, average_hr: 152, calories: 300 }

    /** Stands in for the tiles so a test reads the figures it was handed. */
    const GridStub = {
      props: ['activity', 'units', 'visibility', 'trimPreview'],
      template: '<div data-testid="metrics" :data-preview="JSON.stringify(trimPreview ?? null)" />',
    }

    let asked: string[] = []

    /** Mounts the page of an owned activity, whose detail says it ran 10 km in one hour. */
    async function mountTrimStrip() {
      currentUser.value = { id: ownerId, name: 'Rider', avatarUrl: null }
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, userId: ownerId, distance: 10_000, totalTimerTime: 3600 }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        const [route, query] = path.split('?')
        if ((route ?? '').startsWith('/training/load/activities/')) {
          return emptyTrainingLoad(id)
        }
        if ((route ?? '').endsWith('/streams')) {
          return {
            offsets_ms: [0, 1000, 2000],
            latitude: null,
            longitude: null,
            elevation: null,
            heart_rate: [120, 130, 140],
            power: null,
            cadence: null,
            speed: null,
            pace: null,
            temperature: null,
            distance: [0, 5, 10],
            heart_rate_zones: null,
          }
        }
        if ((route ?? '').endsWith('/trim-preview')) {
          asked.push(query ?? '')
          return PREVIEW
        }
        return []
      }) as never)
      route.params = { id }
      const wrapper = await mountView({
        ActivityActionsMenu: MenuStub,
        ActivityMetricsGrid: GridStub,
      })
      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()
      return wrapper
    }

    /** The figures the tiles were last handed, as the route answered them or `null`. */
    function figuresOf(wrapper: Awaited<ReturnType<typeof mountTrimStrip>>) {
      return JSON.parse(wrapper.get('[data-testid="metrics"]').attributes('data-preview') ?? 'null')
    }

    /** Moves the end handle one step, which on a 2 s recording cuts its last second. */
    async function dragOneStepOffTheEnd(wrapper: Awaited<ReturnType<typeof mountTrimStrip>>) {
      await wrapper.findAll('[role="slider"]')[1]?.trigger('keydown', { key: 'ArrowLeft' })
      await flushPromises()
    }

    beforeEach(() => {
      asked = []
      vi.useFakeTimers()
    })

    afterEach(() => {
      vi.useRealTimers()
    })

    it('asks once the handle settles, in the frame the trim writes in', async () => {
      const wrapper = await mountTrimStrip()

      await dragOneStepOffTheEnd(wrapper)
      expect(asked).toEqual([])

      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
      await flushPromises()

      // A draft of 0..1000 on the served series of an untrimmed recording is the same from the start.
      expect(asked).toEqual(['trim_start_ms=0&trim_end_ms=1000'])
      expect(figuresOf(wrapper)).toMatchObject({ distance: 5000 })
    })

    it('hands the tiles nothing again when the strip closes', async () => {
      const wrapper = await mountTrimStrip()
      await dragOneStepOffTheEnd(wrapper)
      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
      await flushPromises()
      expect(figuresOf(wrapper)).toMatchObject({ distance: 5000 })

      await wrapper.get('[data-testid="trim-toggle"]').trigger('click')
      await flushPromises()

      expect(figuresOf(wrapper)).toBeNull()
    })

    it('makes one request for a drag of several steps', async () => {
      const wrapper = await mountTrimStrip()

      await dragOneStepOffTheEnd(wrapper)
      await vi.advanceTimersByTimeAsync(40)
      await dragOneStepOffTheEnd(wrapper)
      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
      await flushPromises()

      expect(asked).toHaveLength(1)
    })

    it('asks nothing while the strip only shows what the activity already keeps', async () => {
      await mountTrimStrip()

      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS * 4)
      await flushPromises()

      expect(asked).toEqual([])
    })

    it('leaves the tiles on the activity when the figures cannot be had', async () => {
      const wrapper = await mountTrimStrip()
      await dragOneStepOffTheEnd(wrapper)
      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
      await flushPromises()
      expect(figuresOf(wrapper)).toMatchObject({ distance: 5000 })

      // A move whose question is refused: the answer on screen is of the stretch before it, which
      // nobody drafted, so the tiles go back to figures the activity really has.
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        if ((path.split('?')[0] ?? '').endsWith('/trim-preview')) {
          asked.push('refused')
          throw new HttpError(429, 'Too Many Requests')
        }
        return []
      }) as never)
      await wrapper.findAll('[role="slider"]')[0]?.trigger('keydown', { key: 'ArrowRight' })
      await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
      await flushPromises()

      expect(asked).toContain('refused')
      expect(figuresOf(wrapper)).toBeNull()
    })
  })

  describe('social', () => {
    const social = {
      likeCount: 1,
      commentCount: 2,
      viewerLikeId: null,
      isLikeListVisible: false,
      recentLikers: [],
    }

    async function mountWithSocial(value: typeof social | null) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, social: value }),
        laps: [],
        sets: [],
        lengths: [],
        climbs: [],
        bestEfforts: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
        detailLock: {
          locked: false,
          days: null,
          laps: false,
          workout: false,
          lengths: false,
          climbs: false,
          bestEfforts: false,
        },
      })
      vi.mocked(fetchComments).mockResolvedValue({ items: [], nextCursor: null, users: new Map() })
      route.params = { id }
      return mountView()
    }

    beforeEach(() => {
      route.hash = ''
    })

    afterEach(() => {
      document.body.innerHTML = ''
    })

    it('shows the social bar without inline comments when the viewer gets social data', async () => {
      const wrapper = await mountWithSocial(social)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(true)
      expect(wrapper.find('#comments').exists()).toBe(false)
      expect(fetchComments).not.toHaveBeenCalled()
    })

    it('opens the comments dialog when reached through a #comments link', async () => {
      route.hash = '#comments'

      await mountWithSocial(social)
      await flushPromises()

      expect(
        document.body
          .querySelector('[role="dialog"] [role="tab"][aria-selected="true"]')
          ?.textContent?.trim(),
      ).toBe(i18n.global.t('activities.social.dialog.commentsTab', { count: 2 }))
    })

    it('shows no social bar when the viewer gets no social data', async () => {
      const wrapper = await mountWithSocial(null)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
    })
  })
})
