import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import ActivityListItem from '@/features/activities/components/ActivityListItem.vue'
import { ACTIVITY_METRIC_COLUMNS } from '@/features/activities/utils/activityListColumns'
import i18n from '@/i18n'

import { makeActivitySummary, userUuid } from './fixtures/activity'

const t = i18n.global.t
const OWNER_ID = userUuid(7)

function mountItem(social: ReturnType<typeof makeActivitySummary>['social']) {
  return mount(ActivityListItem, {
    props: {
      activity: makeActivitySummary({ userId: OWNER_ID, social }),
      currentUserId: OWNER_ID,
      units: 'metric',
      columns: ACTIVITY_METRIC_COLUMNS,
    },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: { RouterLink: { props: ['to'], template: '<a><slot /></a>' } },
    },
  })
}

describe('ActivityListItem social summary', () => {
  it('shows the like and comment counts of the activity', () => {
    const wrapper = mountItem({
      likeCount: 4,
      commentCount: 2,
      viewerLikeId: null,
      isLikeListVisible: false,
      recentLikers: [],
    })

    expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(true)
    expect(wrapper.text()).toContain(t('activities.social.likeCount', { count: 4 }))
    expect(wrapper.text()).toContain(t('activities.social.commentCount', { count: 2 }))
  })

  it('shows no social summary when the activity carries none', () => {
    const wrapper = mountItem(null)

    expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
  })
})
