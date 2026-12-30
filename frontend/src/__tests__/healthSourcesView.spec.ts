import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { Schemas } from '@/types'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import HealthSourcesView from '@/features/health/views/HealthSourcesView.vue'

const toasts = vi.hoisted(() => ({
  success: vi.fn<(message: string) => void>(),
  error: vi.fn<(message: string) => void>(),
}))

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/composables/useToasts', () => ({ useToasts: () => toasts }))

const passthrough = { template: '<div><slot /></div>' }
/** A dialog that renders its content inline, and only while it is open. */
const dialog = { props: ['open'], template: '<div v-if="open"><slot /></div>' }

const MANUAL = '00000000-0000-4000-8000-000000000001'
const GARMIN = '00000000-0000-4000-8000-000000000002'
const WATCH = '00000000-0000-4000-8000-000000000003'
const SCALE = '00000000-0000-4000-8000-000000000004'
const WATCH_KEY = '00000000-0000-4000-8000-0000000000a1'
const OTHER_KEY = '00000000-0000-4000-8000-0000000000a2'
const EXPIRED_KEY = '00000000-0000-4000-8000-0000000000a3'

function source(
  overrides: Partial<Schemas['HealthDataSourceRead']>,
): Schemas['HealthDataSourceRead'] {
  return {
    id: MANUAL,
    kind: 'manual',
    provider: null,
    name: null,
    api_key_id: null,
    app_id: null,
    app_name: null,
    origin_app: null,
    origin_name: null,
    version: 1,
    created_at: '2026-10-05T12:00:00Z',
    updated_at: '2026-10-05T12:00:00Z',
    ...overrides,
  }
}

function apiKey(id: string, name: string, prefix: string, isActive = true) {
  return {
    id,
    name,
    key_prefix: prefix,
    scopes: ['health:write'],
    expires_at: '2027-10-05T12:00:00Z',
    last_used_at: null,
    created_at: '2026-10-05T12:00:00Z',
    is_active: isActive,
  }
}

function page<Item>(items: Item[]) {
  return { items, next: null, num_records: 200, page: 1, total: items.length }
}

let sources: Schemas['HealthDataSourceRead'][]
let priority: Schemas['HealthSourcePriorityRead']
/** The orders of the metrics other than the one under test. */
let otherPriorities: Schemas['HealthSourcePriorityRead'][]
/** What a write answers with; throws to refuse it. */
let answerWrite: () => unknown

/** The requests that change something, as `[path, method, If-Match, body]`. */
function writes() {
  return vi
    .mocked(apiFetch)
    .mock.calls.filter(([, init]) => init?.method !== undefined)
    .map(([path, init]) => [
      path,
      init?.method,
      new Headers(init?.headers).get('If-Match'),
      JSON.parse(String(init?.body)),
    ])
}

async function mountView() {
  const wrapper = mount(HealthSourcesView, {
    attachTo: document.body,
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: {
        Dialog: dialog,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
      },
    },
  })
  await flushPromises()
  return wrapper
}

/** The form of the open dialog; the order of each metric is a form named after it. */
const DIALOG_FORM = 'form:not([aria-label])'

/** The visible names in the priority list, in order. */
function shownOrder(wrapper: VueWrapper) {
  return wrapper.findAll('ol > li').map((item) => item.get('[data-testid="source-name"]').text())
}

function button(wrapper: VueWrapper, name: string) {
  const found = wrapper
    .findAll('button')
    .find((item) => (item.attributes('aria-label') ?? item.text()) === name)
  if (!found) {
    throw new Error(`No button named ${name}`)
  }
  return found
}

/** The buttons of the source with a name, in the sources card. */
function sourceRow(wrapper: VueWrapper, name: string) {
  const row = wrapper.findAll('ul > li').find((item) => item.text().includes(name))
  if (!row) {
    throw new Error(`No source named ${name}`)
  }
  return row
}

describe('HealthSourcesView', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    vi.clearAllMocks()
    sources = [
      source({}),
      source({ id: GARMIN, kind: 'provider', provider: 'garmin' }),
      source({ id: WATCH, kind: 'client', name: 'My watch', api_key_id: WATCH_KEY, version: 4 }),
      source({ id: SCALE, kind: 'client', api_key_id: OTHER_KEY }),
    ]
    priority = { metric: 'steps', data_source_ids: [MANUAL, GARMIN, WATCH, SCALE], version: 7 }
    otherPriorities = []
    answerWrite = () => source({ id: WATCH, kind: 'client' })
    vi.mocked(apiFetch).mockImplementation((path: string, init) => {
      if (init?.method !== undefined) {
        return Promise.resolve().then(answerWrite) as never
      }
      if (path.startsWith('/health/data-sources/priorities')) {
        return Promise.resolve(page([priority, ...otherPriorities])) as never
      }
      if (path.startsWith('/health/data-sources')) {
        return Promise.resolve(page(sources)) as never
      }
      return Promise.resolve(
        page([
          apiKey(WATCH_KEY, 'Watch bridge', 'end_watch'),
          apiKey(OTHER_KEY, 'Scale bridge', 'end_scale'),
          apiKey(EXPIRED_KEY, 'Old bridge', 'end_old', false),
        ]),
      ) as never
    })
  })

  it('names every source and shows the key of the client ones', async () => {
    const wrapper = await mountView()

    const rows = wrapper.findAll('ul > li').map((item) => item.text())
    expect(rows).toHaveLength(4)
    expect(rows[0]).toContain('Entered in Endurain')
    expect(rows[0]).toContain('Oct 5, 2026')
    expect(rows[0]).not.toContain('Rename')
    expect(rows[1]).toContain('Garmin Connect')
    expect(rows[1]).not.toContain('Rename')
    expect(rows[2]).toContain('My watch')
    expect(rows[2]).toContain('API key end_watch')
    expect(rows[3]).toContain('API key end_scale')
  })

  it('says when a client source has no key', async () => {
    sources = [
      source({ id: WATCH, kind: 'client', name: 'My watch' }),
      source({ id: SCALE, kind: 'client' }),
    ]
    const wrapper = await mountView()

    expect(sourceRow(wrapper, 'My watch').text()).toContain('No key')
    expect(sourceRow(wrapper, 'Unnamed source').text()).toContain('No key')
  })

  it('names an app by the label, or by its own name and id, with no key to change', async () => {
    sources = [
      source({
        id: WATCH,
        kind: 'client',
        name: 'My band',
        app_id: 'org.example.band',
        app_name: 'Band',
      }),
      source({ id: SCALE, kind: 'client', app_id: 'com.example.scale' }),
      source({ id: 'ring', kind: 'client', app_id: 'com.example.ring', app_name: 'Ring' }),
      source({
        id: 'bridge',
        kind: 'client',
        app_id: 'nodomain.freeyourgadget.gadgetbridge',
        app_name: 'Garmin Connect',
      }),
      source({ id: 'key', kind: 'client', api_key_id: WATCH_KEY, app_name: 'Home script' }),
    ]
    const wrapper = await mountView()

    const [band, scale, ring, bridge, key] = wrapper.findAll('ul > li')
    expect(ring!.get('[data-testid="source-name"]').text()).toBe('Ring (com.example.ring)')
    // The id comes last, and a name of the app's choosing must not push it out of sight.
    expect(ring!.get('[data-testid="source-name"]').classes()).not.toContain('truncate')
    expect(bridge!.get('[data-testid="source-name"]').text()).toBe('Gadgetbridge')
    expect(key!.get('[data-testid="source-name"]').text()).toBe('Home script')
    expect(band!.get('[data-testid="source-name"]').text()).toBe('My band')
    expect(band!.text()).toContain('org.example.band')
    expect(band!.text()).not.toContain('No key')
    expect(band!.findAll('button').map((item) => item.text())).toEqual(['Rename'])
    expect(scale!.get('[data-testid="source-name"]').text()).toBe('com.example.scale')

    await band!.get('button').trigger('click')
    expect(wrapper.get(DIALOG_FORM).text()).toContain("Leave empty to show the app's name instead.")
  })

  it('names the app a source relays the data of', async () => {
    sources = [
      source({
        id: WATCH,
        kind: 'client',
        name: 'My watch',
        api_key_id: WATCH_KEY,
        origin_app: 'com.example.ring',
        origin_name: 'Ring',
      }),
      source({ id: SCALE, kind: 'client', api_key_id: OTHER_KEY, origin_app: 'com.example.scale' }),
    ]
    const wrapper = await mountView()

    const [ring, scale] = wrapper.findAll('ul > li')
    expect(ring!.get('[data-testid="source-name"]').text()).toBe(
      'Ring (com.example.ring) via My watch',
    )
    expect(scale!.get('[data-testid="source-name"]').text()).toBe(
      'com.example.scale via API key end_scale',
    )

    await ring!.findAll('button')[1]!.trigger('click')
    expect(wrapper.get(DIALOG_FORM).element.parentElement!.textContent).toContain(
      'Records from Ring (com.example.ring)',
    )
  })

  it('shows a provider it does not know by the name the server gives', async () => {
    sources = [source({ id: GARMIN, kind: 'provider', provider: 'acme' })]
    const wrapper = await mountView()

    const row = wrapper.get('ul > li')
    expect(row.get('[data-testid="source-name"]').text()).toBe('acme')
    expect(row.find('img').exists()).toBe(false)
    expect(row.text()).not.toContain('Rename')
  })

  it('sends no more sources in an order than the server takes', async () => {
    sources = Array.from({ length: 52 }, (_, index) =>
      source({ id: `source-${index}`, kind: 'client', name: `Source ${index}` }),
    )
    priority = { ...priority, data_source_ids: sources.map(({ id }) => id) }
    const wrapper = await mountView()

    await button(wrapper, 'Move Source 1 up').trigger('click')
    await button(wrapper, 'Save').trigger('click')
    await flushPromises()

    const sent = writes()[0]![3].data_source_ids
    expect(sent).toHaveLength(50)
    expect(sent.slice(0, 3)).toEqual(['source-1', 'source-0', 'source-2'])
  })

  it('renames a source at the version it was read at', async () => {
    const wrapper = await mountView()
    await sourceRow(wrapper, 'My watch').findAll('button')[0]!.trigger('click')

    const input = wrapper.get<HTMLInputElement>('input[type="text"]')
    expect(input.element.value).toBe('My watch')
    await input.setValue('  Old watch ')
    await wrapper.get(DIALOG_FORM).trigger('submit')
    await flushPromises()

    expect(writes()).toEqual([
      [`/health/data-sources/${WATCH}`, 'PATCH', '"4"', { name: 'Old watch' }],
    ])
    expect(toasts.success).toHaveBeenCalledWith('Data source renamed.')
    expect(wrapper.find(DIALOG_FORM).exists()).toBe(false)
  })

  it('removes the name when the field is left empty', async () => {
    const wrapper = await mountView()
    await sourceRow(wrapper, 'My watch').findAll('button')[0]!.trigger('click')
    await wrapper.get('input[type="text"]').setValue(' ')
    await wrapper.get(DIALOG_FORM).trigger('submit')
    await flushPromises()

    expect(writes()[0]![3]).toEqual({ name: null })
  })

  it('offers the active keys and saves the chosen one', async () => {
    const wrapper = await mountView()
    await sourceRow(wrapper, 'My watch').findAll('button')[1]!.trigger('click')

    const select = wrapper.get<HTMLSelectElement>('select')
    expect(select.findAll('option').map((option) => option.text())).toEqual([
      'No key',
      'Watch bridge (end_watch)',
      'Scale bridge (end_scale)',
    ])
    expect(select.element.selectedIndex).toBe(1)
    await select.findAll('option')[2]!.setValue()
    await wrapper.get(DIALOG_FORM).trigger('submit')
    await flushPromises()

    expect(writes()).toEqual([
      [`/health/data-sources/${WATCH}`, 'PATCH', '"4"', { api_key_id: OTHER_KEY }],
    ])
  })

  it('takes the key away with "No key"', async () => {
    const wrapper = await mountView()
    await sourceRow(wrapper, 'My watch').findAll('button')[1]!.trigger('click')
    await wrapper.findAll('option')[0]!.setValue()
    await wrapper.get(DIALOG_FORM).trigger('submit')
    await flushPromises()

    expect(writes()[0]![3]).toEqual({ api_key_id: null })
  })

  it('closes the dialog and reads the sources again after a stale edit', async () => {
    const wrapper = await mountView()
    await sourceRow(wrapper, 'My watch').findAll('button')[0]!.trigger('click')
    answerWrite = () => {
      sources = [source({ id: WATCH, kind: 'client', name: 'Renamed elsewhere', version: 5 })]
      throw new HttpError(412, 'Precondition Failed')
    }
    await wrapper.get('input[type="text"]').setValue('Mine')
    await wrapper.get(DIALOG_FORM).trigger('submit')
    await flushPromises()

    expect(toasts.error).toHaveBeenCalledWith(i18n.global.t('app.staleError'))
    expect(wrapper.find(DIALOG_FORM).exists()).toBe(false)
    expect(wrapper.findAll('ul > li').map((item) => item.text())[0]).toContain('Renamed elsewhere')
  })

  it('moves a source with the buttons and saves the order', async () => {
    const wrapper = await mountView()
    expect(shownOrder(wrapper)).toEqual([
      'Entered in Endurain',
      'Garmin Connect',
      'My watch',
      'API key end_scale',
    ])
    expect(button(wrapper, 'Save').attributes('disabled')).toBeDefined()
    expect(button(wrapper, 'Move Entered in Endurain up').attributes('disabled')).toBeDefined()

    await button(wrapper, 'Move Garmin Connect up').trigger('click')
    await flushPromises()
    expect(shownOrder(wrapper).slice(0, 2)).toEqual(['Garmin Connect', 'Entered in Endurain'])
    // It cannot go further up, so the focus goes to the other button of the same source.
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Move Garmin Connect down')

    await button(wrapper, 'Move Entered in Endurain down').trigger('click')
    await flushPromises()
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Move Entered in Endurain down')
    answerWrite = () =>
      (priority = { ...priority, data_source_ids: [GARMIN, WATCH, MANUAL, SCALE], version: 8 })
    await button(wrapper, 'Save').trigger('click')
    await flushPromises()

    expect(writes()).toEqual([
      [
        '/health/data-sources/priorities/steps',
        'PUT',
        '"7"',
        { data_source_ids: [GARMIN, WATCH, MANUAL, SCALE] },
      ],
    ])
    expect(toasts.success).toHaveBeenCalledWith('Source order saved.')
    expect(button(wrapper, 'Save').attributes('disabled')).toBeDefined()
  })

  it('shows the order of every metric and saves the one that changed', async () => {
    otherPriorities = (['weight', 'water', 'sleep'] as const).map((metric) => ({
      metric,
      data_source_ids: [GARMIN, MANUAL, WATCH, SCALE],
      version: 2,
    }))
    const wrapper = await mountView()

    const cards = wrapper.findAll('form[aria-label]')
    expect(cards.map((card) => card.attributes('aria-label'))).toEqual([
      'Steps',
      'Weight',
      'Water intake',
      'Sleep',
    ])
    expect(cards[1]!.get('ol > li').text()).toContain('Garmin Connect')

    await cards[1]!.get('[aria-label="Move Entered in Endurain up"]').trigger('click')
    const save = cards[1]!.findAll('button').find((item) => item.text() === 'Save')!
    await save.trigger('click')
    await flushPromises()

    expect(writes()).toEqual([
      [
        '/health/data-sources/priorities/weight',
        'PUT',
        '"2"',
        { data_source_ids: [MANUAL, GARMIN, WATCH, SCALE] },
      ],
    ])
  })

  it('shows the current order after a stale save', async () => {
    const wrapper = await mountView()
    await button(wrapper, 'Move Garmin Connect up').trigger('click')
    answerWrite = () => {
      priority = { ...priority, data_source_ids: [SCALE, WATCH, GARMIN, MANUAL], version: 8 }
      throw new HttpError(412, 'Precondition Failed')
    }
    await button(wrapper, 'Save').trigger('click')
    await flushPromises()

    expect(toasts.error).toHaveBeenCalledWith(i18n.global.t('app.staleError'))
    expect(shownOrder(wrapper)).toEqual([
      'API key end_scale',
      'My watch',
      'Garmin Connect',
      'Entered in Endurain',
    ])
  })

  it('shows a loading state, then an error with a retry', async () => {
    let fail: (error: Error) => void = () => {}
    const answer = vi.mocked(apiFetch).getMockImplementation()!
    vi.mocked(apiFetch).mockImplementation((path, init) =>
      path.startsWith('/health/data-sources?')
        ? (new Promise((_, reject) => (fail = reject)) as never)
        : answer(path, init),
    )
    const wrapper = await mountView()
    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(true)

    fail(new HttpError(500, 'Server error'))
    await flushPromises()
    expect(wrapper.text()).toContain("Couldn't load your data sources")

    vi.mocked(apiFetch).mockImplementation(answer)
    await button(wrapper, 'Try again').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('ul > li')).toHaveLength(4)
  })
})
