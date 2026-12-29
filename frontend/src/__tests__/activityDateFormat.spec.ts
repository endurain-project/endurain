import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'

import type { Activity } from '@/features/activities/types'

import ActivityDetailHeader from '@/features/activities/components/ActivityDetailHeader.vue'
import i18n from '@/i18n'

import { makeActivity, NO_PRIVACY, userUuid } from './fixtures/activity'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ dateFormat: 'day_first', timeFormat: '24_hour' }) }),
}))

const recorded = { startTime: '2026-12-28T20:15:00Z', timezone: 'Asia/Tokyo' }

function headerText(activity: Activity, currentUserId: string | null) {
  return mount(ActivityDetailHeader, {
    props: { activity, units: 'metric', currentUserId },
    global: {
      plugins: [i18n],
      stubs: { ActivityActionsMenu: true, SafeHtml: true, UserAvatar: true },
    },
  }).text()
}

describe('the start of an activity in chosen formats', () => {
  it('is read in the zone the activity was recorded in', () => {
    expect(headerText(makeActivity(recorded), null)).toContain('29/12/2026, 05:15')
  })

  it('leaves the time out for a viewer the owner hides it from', () => {
    const text = headerText(
      makeActivity({
        ...recorded,
        userId: userUuid(1),
        privacy: { ...NO_PRIVACY, hideStartTime: true },
      }),
      userUuid(7),
    )

    expect(text).toContain('29/12/2026')
    expect(text).not.toContain('05:15')
  })
})
