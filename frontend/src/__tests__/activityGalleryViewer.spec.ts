import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityMedia } from '@/features/activities/types'

import ActivityGallery from '@/features/activities/components/ActivityGallery.vue'
import i18n from '@/i18n'
import { queryKeys } from '@/services/queryKeys'
import { activityUuid } from './fixtures/activity'

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: { value: true } }),
}))

const ACTIVITY_ID = activityUuid(1)

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

/** Mounts the gallery with two photos and opens the viewer on the first, from its focused button. */
async function openViewer(): Promise<HTMLElement> {
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  queryClient.setQueryData(queryKeys.activities.media(ACTIVITY_ID), [
    { id: 'first', url: '/first.webp' },
    { id: 'second', url: '/second.webp' },
  ] as ActivityMedia[])
  wrapper = mount(ActivityGallery, {
    attachTo: document.body,
    props: { activityId: ACTIVITY_ID },
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient }]] },
  })
  await flushPromises()
  const opener = wrapper.get<HTMLButtonElement>('button[aria-label="View full size"]').element
  opener.focus()
  opener.click()
  await flushPromises()
  return opener
}

const viewer = () => document.querySelector<HTMLElement>('[role="dialog"]')

/** Presses a key where the focus is. */
async function press(key: string): Promise<void> {
  document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
  await flushPromises()
}

describe('the photo viewer', () => {
  it('takes the keyboard focus and is named', async () => {
    await openViewer()

    expect(viewer()?.contains(document.activeElement)).toBe(true)
    const title = document.getElementById(viewer()?.getAttribute('aria-labelledby') ?? '')
    expect(title?.textContent).toBe('Photo viewer')
  })

  it('closes with Escape and gives the focus back to the photo', async () => {
    const opener = await openViewer()

    await press('Escape')

    await vi.waitFor(() => expect(viewer()).toBeNull())
    expect(document.activeElement).toBe(opener)
  })

  it('moves between the photos with the arrow keys', async () => {
    await openViewer()
    expect(viewer()?.querySelector('img')?.getAttribute('src')).toContain('first.webp')

    await press('ArrowRight')
    expect(viewer()?.querySelector('img')?.getAttribute('src')).toContain('second.webp')

    await press('ArrowLeft')
    expect(viewer()?.querySelector('img')?.getAttribute('src')).toContain('first.webp')
  })

  it('closes with a click beside the photo', async () => {
    await openViewer()

    viewer()?.querySelector<HTMLElement>('[data-testid="photo-viewer-backdrop"]')?.click()

    await vi.waitFor(() => expect(viewer()).toBeNull())
  })
})
