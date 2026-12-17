import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { nextTick, ref } from 'vue'

import type { EffectiveZones, TrainingSport, ZoneKind, ZoneSet } from '@/features/training/types'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import { queryKeys } from '@/services/queryKeys'
import { useTheme } from '@/composables/useTheme'
import ZoneRangeList from '@/features/training/components/ZoneRangeList.vue'
import ZoneKindCard from '@/features/training/components/ZoneKindCard.vue'
import ZoneSetFormDialog from '@/features/training/components/ZoneSetFormDialog.vue'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

const t = (key: string, params?: Record<string, unknown>) =>
  params ? i18n.global.t(key, params) : i18n.global.t(key)

const SET_ID = '00000000-0000-4000-8000-000000000003'

const zoneSet: ZoneSet = {
  id: SET_ID,
  version: 3,
  kind: 'heart_rate',
  sport: null,
  method: 'percent_max_hr',
  edgesPercent: [60, 70, 80, 90],
}

const defaultHeartRate: EffectiveZones = {
  method: 'percent_max_hr',
  edgesPercent: [60, 70, 80, 90],
  isDefault: true,
  zoneSetId: null,
  edges: [108, 126, 144, 162],
}

const zoneSetDto = {
  id: SET_ID,
  user_id: '00000000-0000-4000-8000-000000000007',
  version: 4,
  kind: 'heart_rate',
  sport: null,
  method: 'percent_max_hr',
  edges_percent: [60, 70, 80, 90],
}

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
}

/** Serves the effective-zones route of the card, by sport. */
function serveEffective(bySport: Record<string, Record<string, unknown>>) {
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    const sport = new URL(path, 'http://x').searchParams.get('sport') ?? 'all'
    return Promise.resolve({ date: '2026-03-10', ...bySport[sport] })
  })
}

async function mountCard(kind: ZoneKind, zoneSets: ZoneSet[] = []) {
  const wrapper = mount(ZoneKindCard, {
    props: { kind, zoneSets, units: 'metric' },
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: newClient() }]] },
  })
  await flushPromises()
  return wrapper
}

function buttonByText(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').find((button) => button.text() === text)
}

describe('ZoneKindCard', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the effective zones with the unit once and a Default badge', async () => {
    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: true,
          zone_set_id: null,
          edges: [108, 126, 144, 162],
        },
      },
    })

    const wrapper = await mountCard('heart_rate')
    const text = wrapper.text()

    expect(text).toContain(t('training.zones.default'))
    expect(text).toContain('< 108')
    expect(text).toContain('108 - 125')
    expect(text).toContain('≥ 162')
    expect(text.split(t('units.bpm')).length - 1).toBe(1)
  })

  it('shows no Default badge for a saved set', async () => {
    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: false,
          zone_set_id: SET_ID,
          edges: [108, 126, 144, 162],
        },
      },
    })

    const wrapper = await mountCard('heart_rate', [zoneSet])

    expect(wrapper.text()).not.toContain(t('training.zones.default'))
  })

  it('names the missing threshold when the edges are unknown', async () => {
    serveEffective({
      bike: {
        power: {
          method: 'percent_ftp',
          edges_percent: [56, 76, 91, 106, 121, 151],
          is_default: true,
          zone_set_id: null,
          edges: null,
        },
      },
    })

    const wrapper = await mountCard('power')
    await wrapper.get('select').setValue('bike')
    await flushPromises()

    expect(wrapper.text()).toContain(t('training.zones.missing.percent_ftp'))
    expect(wrapper.text()).not.toContain(`${t('training.zones.zone', { zone: 1 })}`)
  })

  it('explains that all-sports power zones use each sport FTP instead of asking for one', async () => {
    serveEffective({
      all: {
        power: {
          method: 'percent_ftp',
          edges_percent: [56, 76, 91, 106, 121, 151],
          is_default: true,
          zone_set_id: null,
          edges: null,
        },
      },
    })

    const wrapper = await mountCard('power')

    expect(wrapper.text()).toContain(t('training.zones.allSportsFtp'))
    expect(wrapper.text()).not.toContain(t('training.zones.missing.percent_ftp'))
  })

  it('offers Reset to default only when a set of that kind and sport exists', async () => {
    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: true,
          zone_set_id: null,
          edges: [108, 126, 144, 162],
        },
      },
    })
    const withoutSet = await mountCard('heart_rate')
    expect(buttonByText(withoutSet, t('training.zones.card.reset'))).toBeUndefined()
    expect(buttonByText(withoutSet, t('training.zones.card.edit'))).toBeDefined()

    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: false,
          zone_set_id: SET_ID,
          edges: [108, 126, 144, 162],
        },
      },
    })
    const withSet = await mountCard('heart_rate', [zoneSet])
    expect(buttonByText(withSet, t('training.zones.card.reset'))).toBeDefined()
  })

  it('does not offer to reset the all-sports set while viewing a sport', async () => {
    serveEffective({
      run: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: false,
          zone_set_id: SET_ID,
          edges: [108, 126, 144, 162],
        },
      },
    })
    const wrapper = await mountCard('heart_rate', [zoneSet])

    await wrapper.get('select').setValue('run')
    await flushPromises()

    expect(apiFetch).toHaveBeenLastCalledWith('/training/zone-sets/effective?sport=run', {
      signal: expect.anything() as AbortSignal,
    })
    expect(buttonByText(wrapper, t('training.zones.card.reset'))).toBeUndefined()
  })

  it('emits the reset of the set in force', async () => {
    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: false,
          zone_set_id: SET_ID,
          edges: [108, 126, 144, 162],
        },
      },
    })
    const wrapper = await mountCard('heart_rate', [zoneSet])

    await buttonByText(wrapper, t('training.zones.card.reset'))!.trigger('click')

    expect(wrapper.emitted('reset')).toEqual([[zoneSet]])
  })

  it('emits the kind, sport, set and effective zones to edit', async () => {
    serveEffective({
      all: {
        heart_rate: {
          method: 'percent_max_hr',
          edges_percent: [60, 70, 80, 90],
          is_default: true,
          zone_set_id: null,
          edges: [108, 126, 144, 162],
        },
      },
    })
    const wrapper = await mountCard('heart_rate')

    await buttonByText(wrapper, t('training.zones.card.edit'))!.trigger('click')

    expect(wrapper.emitted('edit')).toEqual([
      [{ kind: 'heart_rate', sport: null, zoneSet: null, current: defaultHeartRate }],
    ])
  })

  it('offers only the sports pace zones allow, with no all-sports option', async () => {
    serveEffective({})
    const wrapper = await mountCard('pace')

    const options = wrapper
      .get('select')
      .findAll('option')
      .map((option) => option.element.value)

    expect(options).not.toContain('')
    expect(options).toContain('run')
    expect(options).toContain('swim')
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('run')
  })

  it('invites to set zones for a sport that has none, such as swimming', async () => {
    serveEffective({ run: {}, swim: {} })
    const wrapper = await mountCard('pace')

    await wrapper.get('select').setValue('swim')
    await flushPromises()

    expect(wrapper.text()).toContain(t('training.zones.card.empty'))
    expect(buttonByText(wrapper, t('training.zones.card.edit'))).toBeDefined()
    expect(buttonByText(wrapper, t('training.zones.card.reset'))).toBeUndefined()
  })

  it('formats pace zones in the sport pace unit', async () => {
    serveEffective({
      run: {
        pace: {
          method: 'percent_threshold_pace',
          edges_percent: [129, 100],
          is_default: true,
          zone_set_id: null,
          edges: [2.5, 4],
        },
      },
    })

    const text = (await mountCard('pace')).text()

    expect(text).toContain('> 6:40')
    expect(text).toContain('6:40 - 4:10')
    expect(text).toContain('< 4:10')
    expect(text.split(t('units.minPerKm')).length - 1).toBe(1)
  })
})

describe('missing-threshold hints', () => {
  it.each([
    'percent_max_hr',
    'percent_hrr',
    'percent_threshold_hr',
    'percent_ftp',
    'percent_threshold_pace',
    'percent_css',
  ])('send the athlete to the Thresholds page for %s, not to the thresholds above', (method) => {
    const hint = t(`training.zones.missing.${method}`)
    expect(hint).toContain('Thresholds page')
    expect(hint).not.toContain('thresholds above')
  })
})

describe('ZoneRangeList', () => {
  it('recolours the zone dots when the theme switches', async () => {
    const root = document.documentElement
    root.style.setProperty('--color-info', 'rgb(1, 2, 3)')
    const wrapper = mount(ZoneRangeList, {
      props: { kind: 'heart_rate', sport: null, edges: [120], units: 'metric' },
      global: { plugins: [i18n] },
    })
    const dot = () => wrapper.get('li span').attributes('style') ?? ''
    expect(dot()).toContain('rgb(1, 2, 3)')

    root.style.setProperty('--color-info', 'rgb(4, 5, 6)')
    useTheme().setTheme('dark')
    await nextTick()

    expect(dot()).toContain('rgb(4, 5, 6)')
    useTheme().setTheme('light')
    root.style.removeProperty('--color-info')
  })
})

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

interface DialogProps {
  kind?: ZoneKind
  sport?: TrainingSport | null
  zoneSet?: ZoneSet | null
  current?: EffectiveZones | null
}

async function mountDialog(props: DialogProps = {}, queryClient = newClient()) {
  const wrapper = mount(ZoneSetFormDialog, {
    props: {
      open: false,
      kind: 'heart_rate',
      sport: null,
      zoneSet: null,
      current: null,
      units: 'metric',
      ...props,
    },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
      },
    },
  })
  await wrapper.setProps({ open: true })
  await flushPromises()
  return wrapper
}

type DialogWrapper = Awaited<ReturnType<typeof mountDialog>>

function edgeValues(wrapper: DialogWrapper): string[] {
  return wrapper
    .findAll('input[type="number"]')
    .map((input) => (input.element as HTMLInputElement).value)
}

async function setEdges(wrapper: DialogWrapper, edges: number[]) {
  const inputs = wrapper.findAll('input[type="number"]')
  for (const [index, edge] of edges.entries()) {
    await inputs[index]!.setValue(String(edge))
  }
}

async function chooseMethod(wrapper: DialogWrapper, method: string) {
  await wrapper.get('select').setValue(method)
  await flushPromises()
}

/** Serves the thresholds the preview reads and echoes a zone set for the writes. */
function serveDialog(thresholds: Record<string, unknown> = {}) {
  vi.mocked(apiFetch).mockImplementation((path: string) =>
    Promise.resolve(
      path.startsWith('/training/thresholds/effective')
        ? { date: '2026-03-10', ...thresholds }
        : zoneSetDto,
    ),
  )
}

function writeCalls() {
  return vi.mocked(apiFetch).mock.calls.filter(([path]) => path.startsWith('/training/zone-sets'))
}

describe('ZoneSetFormDialog', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    serveDialog()
  })

  it('offers the methods of the kind that the sport allows', async () => {
    const heartRate = await mountDialog({ kind: 'heart_rate', sport: 'run' })
    expect(heartRate.get('select').findAll('option')).toHaveLength(3)

    const swim = await mountDialog({ kind: 'pace', sport: 'swim' })
    expect(
      swim
        .get('select')
        .findAll('option')
        .map((o) => o.element.value),
    ).toEqual(['percent_css'])

    const run = await mountDialog({ kind: 'pace', sport: 'run' })
    expect(
      run
        .get('select')
        .findAll('option')
        .map((o) => o.element.value),
    ).toEqual(['percent_threshold_pace'])
  })

  it('starts from the zones in force when there is no set', async () => {
    const wrapper = await mountDialog({ current: defaultHeartRate })

    expect(edgeValues(wrapper)).toEqual(['60', '70', '80', '90'])
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('percent_max_hr')
  })

  it('fills the Friel bike heart-rate zones for bike and the run ones for run', async () => {
    const bike = await mountDialog({ sport: 'bike', current: defaultHeartRate })
    await chooseMethod(bike, 'percent_threshold_hr')
    await buttonByText(bike, t('training.zones.form.usePreset'))!.trigger('click')
    expect(edgeValues(bike)).toEqual(['81', '90', '94', '100', '103', '107'])

    const run = await mountDialog({ sport: 'run', current: defaultHeartRate })
    await chooseMethod(run, 'percent_threshold_hr')
    await buttonByText(run, t('training.zones.form.usePreset'))!.trigger('click')
    expect(edgeValues(run)).toEqual(['85', '90', '95', '100', '103', '107'])
  })

  it('hints that a resting heart rate is needed for heart-rate reserve', async () => {
    const wrapper = await mountDialog({ current: defaultHeartRate })
    expect(wrapper.text()).not.toContain(t('training.zones.form.hrrHint'))

    await chooseMethod(wrapper, 'percent_hrr')

    expect(wrapper.text()).toContain(t('training.zones.form.hrrHint'))
  })

  it('hides the preset for critical swim speed', async () => {
    const wrapper = await mountDialog({ kind: 'pace', sport: 'swim' })

    expect(buttonByText(wrapper, t('training.zones.form.usePreset'))).toBeUndefined()
  })

  it('refuses edges that do not increase and edges that do not decrease for pace', async () => {
    const heartRate = await mountDialog({ current: defaultHeartRate })
    await setEdges(heartRate, [60, 60])
    expect(heartRate.text()).toContain(t('training.zones.form.edgesIncreasing'))

    const pace = await mountDialog({
      kind: 'pace',
      sport: 'run',
      current: {
        method: 'percent_threshold_pace',
        edgesPercent: [129, 113, 105],
        isDefault: true,
        zoneSetId: null,
        edges: null,
      },
    })
    await setEdges(pace, [100, 110])
    expect(pace.text()).toContain(t('training.zones.form.edgesDecreasing'))
    expect(pace.text()).not.toContain(t('training.zones.form.edgesIncreasing'))

    await setEdges(pace, [110, 100, 90])
    expect(pace.text()).not.toContain(t('training.zones.form.edgesDecreasing'))
  })

  it('refuses an edge outside the method bounds', async () => {
    const wrapper = await mountDialog({ current: defaultHeartRate })

    await setEdges(wrapper, [60, 101])

    expect(wrapper.text()).toContain(t('training.zones.form.edgesBounds', { min: 1, max: 100 }))
  })

  it('adds and removes edges between two and nine', async () => {
    const wrapper = await mountDialog({ current: defaultHeartRate })
    const addLabel = t('training.zones.form.addEdge')

    for (let count = 4; count < 9; count += 1) {
      await buttonByText(wrapper, addLabel)!.trigger('click')
    }
    expect(edgeValues(wrapper)).toHaveLength(9)
    expect(buttonByText(wrapper, addLabel)!.attributes('disabled')).toBeDefined()

    for (let count = 9; count > 2; count -= 1) {
      await wrapper
        .get(`button[aria-label="${t('training.zones.form.removeEdge', { n: 1 })}"]`)
        .trigger('click')
    }
    expect(edgeValues(wrapper)).toHaveLength(2)
    expect(
      wrapper
        .get(`button[aria-label="${t('training.zones.form.removeEdge', { n: 1 })}"]`)
        .attributes('disabled'),
    ).toBeDefined()
  })

  it('creates a set when none exists for the kind and sport', async () => {
    const wrapper = await mountDialog({ sport: 'run', current: defaultHeartRate })

    await chooseMethod(wrapper, 'percent_threshold_hr')
    await buttonByText(wrapper, t('training.zones.form.usePreset'))!.trigger('click')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(writeCalls()).toHaveLength(1)
    const [path, init] = writeCalls()[0]!
    expect(path).toBe('/training/zone-sets')
    expect(init).toMatchObject({ method: 'POST', idempotent: true })
    expect(JSON.parse(init!.body as string)).toEqual({
      kind: 'heart_rate',
      sport: 'run',
      method: 'percent_threshold_hr',
      edges_percent: [85, 90, 95, 100, 103, 107],
    })
    expect(wrapper.emitted('success')).toEqual([[t('training.zones.form.createSuccess')]])
  })

  it('replaces the set with If-Match from its version', async () => {
    const wrapper = await mountDialog({ zoneSet })

    await setEdges(wrapper, [55])
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const [path, init] = writeCalls()[0]!
    expect(path).toBe(`/training/zone-sets/${SET_ID}`)
    expect(init).toMatchObject({ method: 'PUT', headers: { 'If-Match': '"3"' } })
    expect(JSON.parse(init!.body as string)).toEqual({
      method: 'percent_max_hr',
      edges_percent: [55, 70, 80, 90],
    })
    expect(wrapper.emitted('success')).toEqual([[t('training.zones.form.updateSuccess')]])
  })

  it('refetches and reports a stale set on 412', async () => {
    const queryClient = newClient()
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
    const wrapper = await mountDialog({ zoneSet }, queryClient)
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(412, 'Precondition Failed', null, 'urn:endurain:error:precondition-failed'),
    )

    await setEdges(wrapper, [55])
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(invalidate).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: queryKeys.training.all() }),
    )
    expect(wrapper.emitted('error')).toEqual([[t('app.staleError')]])
    expect(wrapper.emitted('update:open')).toEqual([[false]])
  })

  it('refetches and reports a duplicate set on 409', async () => {
    const queryClient = newClient()
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
    const wrapper = await mountDialog({ current: defaultHeartRate }, queryClient)
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(409, 'Conflict', null, 'urn:endurain:error:conflict'),
    )

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(invalidate).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: queryKeys.training.all() }),
    )
    expect(wrapper.emitted('error')).toEqual([[t('training.zones.form.duplicate')]])
  })

  it('reports a set the server refuses with 400 and keeps the dialog open', async () => {
    const wrapper = await mountDialog({ zoneSet })
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(400, 'Bad Request', 'refused', 'urn:endurain:error:invalid-input'),
    )

    await setEdges(wrapper, [55])
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('error')).toEqual([[t('training.zones.form.saveError')]])
    expect(wrapper.emitted('update:open')).toBeUndefined()
  })

  it('previews the absolute zones from the thresholds in force for the sport', async () => {
    serveDialog({ threshold_hr: { value: 160, source: 'entered', as_of: '2026-01-01' } })
    const wrapper = await mountDialog({
      sport: 'run',
      zoneSet: { ...zoneSet, sport: 'run', method: 'percent_threshold_hr' },
    })

    expect(apiFetch).toHaveBeenCalledWith(
      '/training/thresholds/effective?sport=run',
      expect.anything(),
    )
    // 60, 70, 80, 90 % of a threshold heart rate of 160.
    expect(wrapper.text()).toContain('< 96')
    expect(wrapper.text()).toContain('96 - 111')
    expect(wrapper.text()).toContain('≥ 144')
  })

  it('names the missing threshold in place of a preview', async () => {
    const wrapper = await mountDialog({
      kind: 'power',
      sport: 'bike',
      current: {
        method: 'percent_ftp',
        edgesPercent: [56, 76, 91, 106, 121, 151],
        isDefault: true,
        zoneSetId: null,
        edges: null,
      },
    })

    expect(wrapper.text()).toContain(t('training.zones.missing.percent_ftp'))
  })

  it('explains all-sports power zones in place of a preview', async () => {
    const wrapper = await mountDialog({
      kind: 'power',
      sport: null,
      current: {
        method: 'percent_ftp',
        edgesPercent: [56, 76, 91, 106, 121, 151],
        isDefault: true,
        zoneSetId: null,
        edges: null,
      },
    })

    expect(wrapper.text()).toContain(t('training.zones.allSportsFtp'))
    expect(wrapper.text()).not.toContain(t('training.zones.missing.percent_ftp'))
  })
})
