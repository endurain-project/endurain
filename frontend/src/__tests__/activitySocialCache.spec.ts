import { QueryClient, type InfiniteData } from '@tanstack/vue-query'
import { describe, expect, it } from 'vitest'

import type {
  ActivityFeedSlice,
  ActivitySocial,
  WeekActivitiesPage,
} from '@/features/activities/types'

import {
  applyActivitySocialChange,
  restoreActivitySocial,
  updateActivitySocialInCache,
  withCommentCountChanged,
  withLikeAdded,
  withLikeRemoved,
} from '@/features/activitySocial/composables/useActivitySocial'
import { mapActivityRecord } from '@/features/activities/services/bestEfforts'
import { queryKeys } from '@/services/queryKeys'

import { activityUuid, makeActivity, makeActivitySummary } from './fixtures/activity'
import { makeActivityRecordDto } from './fixtures/bestEfforts'

const ID = activityUuid(1)
const OTHER = activityUuid(2)

const NOT_LIKED: ActivitySocial = {
  likeCount: 3,
  commentCount: 2,
  viewerLikeId: null,
  isLikeListVisible: true,
  recentLikers: [],
}
const LIKED: ActivitySocial = { ...NOT_LIKED, likeCount: 4, viewerLikeId: 'k-1' }

function feed(): InfiniteData<ActivityFeedSlice> {
  const slice = (items: ActivityFeedSlice['items']): ActivityFeedSlice => ({
    items,
    nextCursor: null,
    owners: new Map(),
  })
  return {
    pageParams: [null, 'c'],
    pages: [
      slice([makeActivitySummary({ id: OTHER, social: NOT_LIKED })]),
      slice([makeActivitySummary({ id: ID, social: NOT_LIKED })]),
    ],
  }
}

describe('updateActivitySocialInCache', () => {
  it('likes on a flat activity', () => {
    const data = makeActivity({ id: ID, social: NOT_LIKED })

    const result = updateActivitySocialInCache(data, ID, withLikeAdded('k-1'))

    expect(result).toEqual({ ...data, social: LIKED })
    expect(data.social).toEqual(NOT_LIKED)
  })

  it('removes likes and never goes below zero', () => {
    const data = makeActivity({ id: ID, social: { ...LIKED, likeCount: 0 } })

    expect(updateActivitySocialInCache(data, ID, withLikeRemoved)).toEqual({
      ...data,
      social: { ...LIKED, likeCount: 0, viewerLikeId: null },
    })
  })

  it('updates only the matching activity across infinite pages', () => {
    const result = updateActivitySocialInCache(
      feed(),
      ID,
      withLikeAdded('k-1'),
    ) as InfiniteData<ActivityFeedSlice>

    expect(result.pages[0]?.items[0]?.social).toEqual(NOT_LIKED)
    expect(result.pages[1]?.items[0]?.social).toEqual(LIKED)
    expect(result.pageParams).toEqual([null, 'c'])
  })

  it('updates a page of the week browser and a records page', () => {
    const list = [makeActivitySummary({ id: ID, social: NOT_LIKED })]

    expect(
      updateActivitySocialInCache(
        { pages: [{ items: list, nextPage: null }], pageParams: [1] },
        ID,
        withLikeAdded('k-1'),
      ),
    ).toEqual({
      pages: [{ items: [{ ...list[0], social: LIKED }], nextPage: null }],
      pageParams: [1],
    })
    expect(
      updateActivitySocialInCache({ records: list, total: 1 }, ID, withLikeAdded('k-1')),
    ).toEqual({ records: [{ ...list[0], social: LIKED }], total: 1 })
  })

  it('takes an activity with personal records for an activity, not for a page of them', () => {
    const record = mapActivityRecord(makeActivityRecordDto())
    const data = makeActivity({ id: ID, social: NOT_LIKED, personalRecords: [record] })

    expect(updateActivitySocialInCache(data, ID, withLikeAdded('k-1'))).toEqual({
      ...data,
      social: LIKED,
    })
  })

  it('leaves an activity without a social summary alone', () => {
    const data = makeActivity({ id: ID, social: null })

    expect(updateActivitySocialInCache(data, ID, withLikeAdded('k-1'))).toBe(data)
  })

  it('moves the comment count and keeps it at zero or more', () => {
    const data = makeActivity({ id: ID, social: NOT_LIKED })

    expect(updateActivitySocialInCache(data, ID, withCommentCountChanged(1))).toMatchObject({
      social: { commentCount: 3 },
    })
    expect(updateActivitySocialInCache(data, ID, withCommentCountChanged(-5))).toMatchObject({
      social: { commentCount: 0 },
    })
  })

  it('returns an unpopulated cache as it is', () => {
    expect(updateActivitySocialInCache(undefined, ID, withLikeAdded('k-1'))).toBeUndefined()
    expect(updateActivitySocialInCache(null, ID, withLikeAdded('k-1'))).toBeNull()
  })
})

describe('applyActivitySocialChange and restoreActivitySocial', () => {
  it('updates the detail and every list, and restores them from the snapshot', () => {
    const client = new QueryClient()
    const detailKey = queryKeys.activities.detail(ID)
    const feedKey = queryKeys.activities.userFeed('u', 25)
    const weekKey = queryKeys.activities.weekActivities('u', 0, 'monday')
    client.setQueryData(detailKey, makeActivity({ id: ID, social: NOT_LIKED }))
    client.setQueryData(feedKey, feed())
    client.setQueryData(weekKey, {
      pages: [{ items: [makeActivitySummary({ id: ID, social: NOT_LIKED })], nextPage: null }],
      pageParams: [1],
    })
    // A sub-resource under the detail prefix is not an activity and stays untouched.
    client.setQueryData(queryKeys.activities.laps(ID), [])

    const snapshot = applyActivitySocialChange(client, ID, withLikeAdded('k-1'))

    expect(client.getQueryData<{ social: ActivitySocial }>(detailKey)?.social).toEqual(LIKED)
    expect(
      client.getQueryData<InfiniteData<ActivityFeedSlice>>(feedKey)?.pages[1]?.items[0]?.social,
    ).toEqual(LIKED)
    expect(
      client.getQueryData<InfiniteData<WeekActivitiesPage>>(weekKey)?.pages[0]?.items[0]?.social,
    ).toEqual(LIKED)
    expect(client.getQueryData(queryKeys.activities.laps(ID))).toEqual([])

    restoreActivitySocial(client, ID, snapshot)

    expect(client.getQueryData<{ social: ActivitySocial }>(detailKey)?.social).toEqual(NOT_LIKED)
    expect(
      client.getQueryData<InfiniteData<ActivityFeedSlice>>(feedKey)?.pages[1]?.items[0]?.social,
    ).toEqual(NOT_LIKED)
    expect(
      client.getQueryData<InfiniteData<WeekActivitiesPage>>(weekKey)?.pages[0]?.items[0]?.social,
    ).toEqual(NOT_LIKED)
  })

  it('restores only its activity, so a later change to another in the same list stays', () => {
    const client = new QueryClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    client.setQueryData(feedKey, feed())

    const snapshot = applyActivitySocialChange(client, ID, withLikeAdded('k-1'))
    applyActivitySocialChange(client, OTHER, withLikeAdded('k-2'))
    restoreActivitySocial(client, ID, snapshot)

    const pages = client.getQueryData<InfiniteData<ActivityFeedSlice>>(feedKey)?.pages
    expect(pages?.[1]?.items[0]?.social).toEqual(NOT_LIKED)
    expect(pages?.[0]?.items[0]?.social).toEqual({
      ...NOT_LIKED,
      likeCount: 4,
      viewerLikeId: 'k-2',
    })
  })
})
