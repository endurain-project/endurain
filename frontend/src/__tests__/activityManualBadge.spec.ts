import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { mount } from '@vue/test-utils'

import type { Activity } from '@/features/activities/types'

import i18n from '@/i18n'
import ActivityDetailHeader from '@/features/activities/components/ActivityDetailHeader.vue'

import { makeActivity, userUuid } from './fixtures/activity'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

function mountHeader(activity: Activity) {
  return mount(ActivityDetailHeader, {
    props: { activity, units: 'metric', currentUserId: userUuid(7) },
    global: {
      plugins: [i18n],
      stubs: { ActivityActionsMenu: true, SafeHtml: true, UserAvatar: true },
    },
  })
}

const BADGE = i18n.global.t('activities.manualEntry')

describe('ActivityDetailHeader manual entry badge', () => {
  it('shows the badge when every source is a manual entry', () => {
    expect(mountHeader(makeActivity({ sourceKinds: ['manual'] })).text()).toContain(BADGE)
  })

  it.each([
    ['a recording replaced the numbers', ['manual', 'file']],
    ['it was imported', ['file']],
    ['the sources are not known', []],
  ] as const)('shows no badge when %s', (_name, sourceKinds) => {
    expect(mountHeader(makeActivity({ sourceKinds: [...sourceKinds] })).text()).not.toContain(BADGE)
  })
})
