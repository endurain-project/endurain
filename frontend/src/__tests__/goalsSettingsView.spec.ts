import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { GoalDto } from '@/features/goals/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import GoalFormDialog from '@/features/goals/components/GoalFormDialog.vue'
import GoalsSettingsView from '@/features/goals/views/GoalsSettingsView.vue'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const STREAK_PATH = '/profile/streak-settings'

const GOAL: GoalDto = {
  id: 'goal-1',
  user_id: 'user-1',
  version: 1,
  interval: 'weekly',
  activity_type: 'run',
  goal_type: 'distance',
  goal_distance: 5000,
}

const STREAK = {
  enabled: true,
  target_unit: 'days',
  min_per_week: 3,
  activity_types: [],
  version: 1,
}

/** Answers each read of the page; a test replaces the ones it is about. */
function serve({
  goals = () => Promise.resolve({ items: [GOAL], total: 1 }),
  streak = () => Promise.resolve(STREAK),
}: { goals?: () => Promise<unknown>; streak?: () => Promise<unknown> } = {}) {
  vi.mocked(apiFetch).mockImplementation((path: string) =>
    path === STREAK_PATH
      ? streak()
      : path.includes('/goals')
        ? goals()
        : Promise.resolve({ items: [], total: 0 }),
  )
}

async function mountView() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(GoalsSettingsView, {
    global: {
      plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient }]],
      stubs: { GoalFormDialog: true, ConfirmDialog: true, Popover: true },
    },
  })
  await flushPromises()
  /** The card with the given title. */
  const section = (title: string) => {
    const found = wrapper
      .findAll('[data-slot="card"]')
      .find((card) => card.find('h2').exists() && card.get('h2').text() === title)
    if (!found) {
      throw new Error(`No section "${title}"`)
    }
    return found
  }
  return { wrapper, section }
}

describe('goals settings', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the goals and the streak as two titled cards', async () => {
    serve()
    const { wrapper, section } = await mountView()

    expect(wrapper.get('h1').text()).toBe('Goals and streak')
    expect(wrapper.findAll('h2').map((heading) => heading.text())).toEqual([
      'Goals',
      'Weekly streak',
    ])
    expect(section('Goals').findAll('li')).toHaveLength(1)
    expect(section('Weekly streak').find('form').exists()).toBe(true)
  })

  it('adds a goal from the goals card', async () => {
    serve()
    const { wrapper, section } = await mountView()

    const adds = wrapper.findAll('button').filter((button) => button.text() === 'Add goal')
    expect(adds).toHaveLength(1)
    await section('Goals')
      .findAll('button')
      .find((button) => button.text() === 'Add goal')!
      .trigger('click')

    expect(wrapper.getComponent(GoalFormDialog).props()).toMatchObject({ open: true, goal: null })
  })

  it('keeps both titles while loading', async () => {
    const never = () => new Promise(() => {})
    serve({ goals: never, streak: never })
    const { section } = await mountView()

    expect(section('Goals').find('[aria-busy="true"]').exists()).toBe(true)
    expect(section('Weekly streak').find('[aria-busy="true"]').exists()).toBe(true)
  })

  it('says in the goals card that there are none', async () => {
    serve({ goals: () => Promise.resolve({ items: [], total: 0 }) })
    const { section } = await mountView()

    expect(section('Goals').text()).toContain('No goals yet')
  })

  it('offers a retry in the card whose data cannot be read', async () => {
    const goals = vi.fn<() => Promise<unknown>>().mockRejectedValue(new Error('boom'))
    serve({ goals })
    const { section } = await mountView()

    const alert = section('Goals').get('[role="alert"]')
    expect(alert.text()).toContain("Couldn't load goals")
    expect(section('Weekly streak').find('[role="alert"]').exists()).toBe(false)

    goals.mockResolvedValue({ items: [GOAL], total: 1 })
    await alert.get('button').trigger('click')
    await flushPromises()

    expect(section('Goals').findAll('li')).toHaveLength(1)
  })
})
