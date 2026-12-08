import { QueryClient, type InfiniteData } from '@tanstack/vue-query'
import { describe, expect, it } from 'vitest'

import type { ActivityFeedSlice, ActivitySocial } from '@/features/activities/types'

import {
  applyActivitySocialChange,
  restoreActivitySocial,
  updateActivitySocialInCache,
  withCommentCountChanged,
  withKudosGiven,
  withKudosRemoved,
} from '@/features/activitySocial/composables/useActivitySocial'
import { queryKeys } from '@/services/queryKeys'

import { activityUuid, makeActivity, makeActivitySummary } from './fixtures/activity'

const ID = activityUuid(1)
const OTHER = activityUuid(2)

const NOT_GIVEN: ActivitySocial = {
  kudosCount: 3,
  commentCount: 2,
  viewerKudosId: null,
  isKudosListVisible: true,
}
const GIVEN: ActivitySocial = { ...NOT_GIVEN, kudosCount: 4, viewerKudosId: 'k-1' }

function feed(): InfiniteData<ActivityFeedSlice> {
  const slice = (items: ActivityFeedSlice['items']): ActivityFeedSlice => ({
    items,
    nextCursor: null,
    owners: new Map(),
  })
  return {
    pageParams: [null, 'c'],
    pages: [
      slice([makeActivitySummary({ id: OTHER, social: NOT_GIVEN })]),
      slice([makeActivitySummary({ id: ID, social: NOT_GIVEN })]),
    ],
  }
}

describe('updateActivitySocialInCache', () => {
  it('gives kudos on a flat activity', () => {
    const data = makeActivity({ id: ID, social: NOT_GIVEN })

    const result = updateActivitySocialInCache(data, ID, withKudosGiven('k-1'))

    expect(result).toEqual({ ...data, social: GIVEN })
    expect(data.social).toEqual(NOT_GIVEN)
  })

  it('removes kudos and never goes below zero', () => {
    const data = makeActivity({ id: ID, social: { ...GIVEN, kudosCount: 0 } })

    expect(updateActivitySocialInCache(data, ID, withKudosRemoved)).toEqual({
      ...data,
      social: { ...GIVEN, kudosCount: 0, viewerKudosId: null },
    })
  })

  it('updates only the matching activity across infinite pages', () => {
    const result = updateActivitySocialInCache(
      feed(),
      ID,
      withKudosGiven('k-1'),
    ) as InfiniteData<ActivityFeedSlice>

    expect(result.pages[0]?.items[0]?.social).toEqual(NOT_GIVEN)
    expect(result.pages[1]?.items[0]?.social).toEqual(GIVEN)
    expect(result.pageParams).toEqual([null, 'c'])
  })

  it('updates a plain list and a records page', () => {
    const list = [makeActivitySummary({ id: ID, social: NOT_GIVEN })]

    expect(updateActivitySocialInCache(list, ID, withKudosGiven('k-1'))).toEqual([
      { ...list[0], social: GIVEN },
    ])
    expect(
      updateActivitySocialInCache({ records: list, total: 1 }, ID, withKudosGiven('k-1')),
    ).toEqual({ records: [{ ...list[0], social: GIVEN }], total: 1 })
  })

  it('leaves an activity without a social summary alone', () => {
    const data = makeActivity({ id: ID, social: null })

    expect(updateActivitySocialInCache(data, ID, withKudosGiven('k-1'))).toBe(data)
  })

  it('moves the comment count and keeps it at zero or more', () => {
    const data = makeActivity({ id: ID, social: NOT_GIVEN })

    expect(updateActivitySocialInCache(data, ID, withCommentCountChanged(1))).toMatchObject({
      social: { commentCount: 3 },
    })
    expect(updateActivitySocialInCache(data, ID, withCommentCountChanged(-5))).toMatchObject({
      social: { commentCount: 0 },
    })
  })

  it('returns an unpopulated cache as it is', () => {
    expect(updateActivitySocialInCache(undefined, ID, withKudosGiven('k-1'))).toBeUndefined()
    expect(updateActivitySocialInCache(null, ID, withKudosGiven('k-1'))).toBeNull()
  })
})

describe('applyActivitySocialChange and restoreActivitySocial', () => {
  it('updates the detail and every list, and restores them from the snapshot', () => {
    const client = new QueryClient()
    const detailKey = queryKeys.activities.detail(ID)
    const feedKey = queryKeys.activities.userFeed('u', 25)
    const weekKey = queryKeys.activities.weekActivities('u', 0, 'monday')
    client.setQueryData(detailKey, makeActivity({ id: ID, social: NOT_GIVEN }))
    client.setQueryData(feedKey, feed())
    client.setQueryData(weekKey, [makeActivitySummary({ id: ID, social: NOT_GIVEN })])
    // A sub-resource under the detail prefix is not an activity and stays untouched.
    client.setQueryData(queryKeys.activities.laps(ID), [])

    const snapshot = applyActivitySocialChange(client, ID, withKudosGiven('k-1'))

    expect(client.getQueryData<{ social: ActivitySocial }>(detailKey)?.social).toEqual(GIVEN)
    expect(
      client.getQueryData<InfiniteData<ActivityFeedSlice>>(feedKey)?.pages[1]?.items[0]?.social,
    ).toEqual(GIVEN)
    expect(client.getQueryData<{ social: ActivitySocial }[]>(weekKey)?.[0]?.social).toEqual(GIVEN)
    expect(client.getQueryData(queryKeys.activities.laps(ID))).toEqual([])

    restoreActivitySocial(client, snapshot)

    expect(client.getQueryData<{ social: ActivitySocial }>(detailKey)?.social).toEqual(NOT_GIVEN)
    expect(
      client.getQueryData<InfiniteData<ActivityFeedSlice>>(feedKey)?.pages[1]?.items[0]?.social,
    ).toEqual(NOT_GIVEN)
    expect(client.getQueryData<{ social: ActivitySocial }[]>(weekKey)?.[0]?.social).toEqual(
      NOT_GIVEN,
    )
  })
})
