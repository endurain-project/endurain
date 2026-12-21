import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { UpgradeStatus } from '@/features/upgrade/types'

import i18n from '@/i18n'
import UpgradeInProgressOverlay from '@/features/upgrade/components/UpgradeInProgressOverlay.vue'
import {
  markUpgradeInProgress,
  UPGRADE_POLL_MS,
  useUpgradeInProgress,
} from '@/features/upgrade/composables/useUpgradeInProgress'
import { fetchUpgradeStatus } from '@/features/upgrade/services/upgrade'

vi.mock('@/features/upgrade/services/upgrade', () => ({
  fetchUpgradeStatus: vi.fn<() => Promise<UpgradeStatus>>(),
}))

const reload = vi.fn<() => void>()

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('location', { reload })
  reload.mockReset()
  vi.mocked(fetchUpgradeStatus).mockReset()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/** Mounts the overlay with a fresh query client, its locale and theme controls stubbed. */
async function mountOverlay() {
  const wrapper = mount(UpgradeInProgressOverlay, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: { LocaleSwitcher: true, ThemeToggle: true },
    },
  })
  await flushPromises()
  return wrapper
}

describe('UpgradeInProgressOverlay', () => {
  it('shows the step and what it has left', async () => {
    vi.mocked(fetchUpgradeStatus).mockResolvedValue({
      in_progress: true,
      step: 'activity_reprocess',
      remaining: 271,
    })

    const wrapper = await mountOverlay()

    expect(wrapper.text()).toContain(i18n.global.t('app.upgrade.title'))
    expect(wrapper.get('[data-testid="upgrade-progress"]').text()).toBe(
      i18n.global.t('app.upgrade.steps.activityReprocess', { remaining: 271 }),
    )
  })

  it('asks again until the upgrade is done, then reloads the page', async () => {
    vi.mocked(fetchUpgradeStatus)
      .mockResolvedValueOnce({ in_progress: true, step: 'activity_reprocess', remaining: 3 })
      .mockResolvedValue({ in_progress: false, step: null, remaining: null })

    const wrapper = await mountOverlay()

    expect(wrapper.get('[data-testid="upgrade-progress"]').text()).toBe(
      i18n.global.t('app.upgrade.steps.activityReprocess', { remaining: 3 }),
    )
    expect(reload).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(UPGRADE_POLL_MS)
    await flushPromises()

    expect(fetchUpgradeStatus).toHaveBeenCalledTimes(2)
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('shows the generic message for a step it does not know', async () => {
    vi.mocked(fetchUpgradeStatus).mockResolvedValue({
      in_progress: true,
      step: 'some_later_walk',
      remaining: 5,
    })

    const wrapper = await mountOverlay()

    expect(wrapper.get('[data-testid="upgrade-progress"]').text()).toBe(
      i18n.global.t('app.upgrade.stepOther', { remaining: 5 }),
    )
  })

  it('shows no progress until the server has reported it', async () => {
    vi.mocked(fetchUpgradeStatus).mockReturnValue(new Promise(() => {}))

    const wrapper = await mountOverlay()

    expect(wrapper.text()).toContain(i18n.global.t('app.upgrade.message'))
    expect(wrapper.find('[data-testid="upgrade-progress"]').exists()).toBe(false)
  })
})

describe('useUpgradeInProgress', () => {
  it('is set once the server refused a request because it is upgrading', () => {
    const { upgradeInProgress } = useUpgradeInProgress()

    markUpgradeInProgress()

    expect(upgradeInProgress.value).toBe(true)
  })
})
