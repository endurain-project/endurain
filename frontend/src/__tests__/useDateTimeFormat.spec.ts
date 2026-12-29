import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'

import type { User } from '@/features/auth/types'

import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'
import i18n from '@/i18n'

type Formats = Pick<User, 'dateFormat' | 'timeFormat'>

const currentUser = ref<Formats | undefined>()

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: currentUser }),
}))

/** Mounts a component that writes one instant as a date, as a date and time, and as a time. */
function mountDates() {
  return mount(
    {
      setup: () => useDateTimeFormat(),
      template: `<i>{{ formatDate(at, 'UTC') }}</i><b>{{ formatDateTime(at, 'UTC') }}</b><u>{{ formatTime(at, 'UTC') }}</u>`,
      data: () => ({ at: '2026-12-28T14:30:00Z' }),
    },
    { global: { plugins: [i18n] } },
  )
}

const written = (wrapper: ReturnType<typeof mountDates>) =>
  ['i', 'b', 'u'].map((tag) => wrapper.get(tag).text().replace(/\s/g, ' '))

afterEach(() => {
  currentUser.value = undefined
})

describe('useDateTimeFormat', () => {
  it('follows the language for a viewer who is not signed in', () => {
    expect(written(mountDates())).toEqual(['Dec 28, 2026', 'Dec 28, 2026, 2:30 PM', '2:30 PM'])
  })

  it('follows the language for a user who chose no format', () => {
    currentUser.value = { dateFormat: null, timeFormat: null }

    expect(written(mountDates())).toEqual(['Dec 28, 2026', 'Dec 28, 2026, 2:30 PM', '2:30 PM'])
  })

  it('writes the formats of the signed-in user and rewrites them when they change', async () => {
    currentUser.value = { dateFormat: 'day_first', timeFormat: '24_hour' }
    const wrapper = mountDates()
    expect(written(wrapper)).toEqual(['28/12/2026', '28/12/2026, 14:30', '14:30'])

    currentUser.value = { dateFormat: 'iso', timeFormat: '12_hour' }
    await nextTick()

    expect(written(wrapper)).toEqual(['2026-12-28', '2026-12-28, 2:30 PM', '2:30 PM'])
  })
})
