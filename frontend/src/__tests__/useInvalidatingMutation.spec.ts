import { afterEach, describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { onlineManager, QueryClient, QueryObserver, VueQueryPlugin } from '@tanstack/vue-query'
import { defineComponent, h } from 'vue'

import {
  invalidateActivityData,
  invalidateExcept,
  useInvalidatingMutation,
} from '@/composables/useInvalidatingMutation'
import { queryKeys } from '@/services/queryKeys'

/** A client with two cached queries under `['domain']`, each watched as if on screen. */
function watchedClient() {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  const reads = {
    kept: vi.fn<() => string>(() => 'kept'),
    shown: vi.fn<() => string>(() => 'shown'),
  }
  for (const [name, read] of Object.entries(reads)) {
    client.setQueryData(['domain', name], name)
    new QueryObserver(client, { queryKey: ['domain', name], queryFn: read }).subscribe(() => {})
  }
  return { client, reads }
}

describe('useInvalidatingMutation', () => {
  it('reports success only once the queries on screen hold what the write changed', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
    const versions = { own: 1, other: 1 }
    for (const key of ['own', 'other'] as const) {
      client.setQueryData([key, 'list'], versions[key])
      new QueryObserver(client, {
        queryKey: [key, 'list'],
        queryFn: () =>
          new Promise<number>((resolve) => setTimeout(() => resolve((versions[key] += 1)), 10)),
      }).subscribe(() => {})
    }
    let mutation: ReturnType<typeof useInvalidatingMutation<string, void>> | undefined
    mount(
      defineComponent({
        setup() {
          mutation = useInvalidatingMutation<string, void>({
            mutationKey: ['own'],
            alsoInvalidate: [['other']],
            mutationFn: () => Promise.resolve('saved'),
          })
          return () => h('div')
        },
      }),
      { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } },
    )

    const seen = await new Promise<unknown[]>((resolve) => {
      mutation?.mutate(undefined, {
        onSuccess: () =>
          resolve([client.getQueryData(['own', 'list']), client.getQueryData(['other', 'list'])]),
      })
    })

    expect(seen).toEqual([2, 2])
  })

  it('reports success without waiting for a refetch the network dropped', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { staleTime: Infinity, retry: 1, retryDelay: 0 } },
    })
    client.setQueryData(['own', 'list'], 1)
    new QueryObserver(client, {
      queryKey: ['own', 'list'],
      queryFn: vi
        .fn<() => Promise<number>>()
        .mockImplementationOnce(() => {
          onlineManager.setOnline(false)
          return Promise.reject(new TypeError('Failed to fetch'))
        })
        .mockResolvedValue(2),
    }).subscribe(() => {})
    let mutation: ReturnType<typeof useInvalidatingMutation<string, void>> | undefined
    mount(
      defineComponent({
        setup() {
          mutation = useInvalidatingMutation<string, void>({
            mutationKey: ['own'],
            mutationFn: () => Promise.resolve('saved'),
          })
          return () => h('div')
        },
      }),
      { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } },
    )
    const onSuccess = vi.fn<() => void>()

    mutation?.mutate(undefined, { onSuccess })

    await vi.waitFor(() =>
      expect(client.getQueryState(['own', 'list'])?.fetchStatus).toBe('paused'),
    )
    await vi.waitFor(() => expect(onSuccess).toHaveBeenCalledOnce())
  })
})

afterEach(() => {
  onlineManager.setOnline(true)
})

describe('invalidateExcept', () => {
  it('refetches the queries on screen, except the excluded ones', async () => {
    const { client, reads } = watchedClient()

    await invalidateExcept(client, ['domain'], [['domain', 'kept']])

    expect(reads.shown).toHaveBeenCalledOnce()
    expect(reads.kept).not.toHaveBeenCalled()
    expect(client.getQueryState(['domain', 'kept'])?.isInvalidated).toBe(false)
  })

  it('only marks them stale when asked not to refetch', async () => {
    const { client, reads } = watchedClient()

    await invalidateExcept(client, ['domain'], [['domain', 'kept']], 'none')

    expect(client.getQueryState(['domain', 'shown'])?.isInvalidated).toBe(true)
    expect(reads.shown).not.toHaveBeenCalled()
    expect(client.getQueryState(['domain', 'kept'])?.isInvalidated).toBe(false)
  })
})

describe('invalidateActivityData', () => {
  it('marks the goal results, the activities and the training load stale', async () => {
    const client = new QueryClient()
    const series = queryKeys.training.loadSeries('2026-01-01')
    const thresholds = queryKeys.training.thresholds()
    client.setQueryData(series, {})
    client.setQueryData(queryKeys.training.activityLoad('a'), {})
    client.setQueryData(thresholds, [])

    await invalidateActivityData(client)

    expect(client.getQueryState(series)?.isInvalidated).toBe(true)
    expect(client.getQueryState(queryKeys.training.activityLoad('a'))?.isInvalidated).toBe(true)
    expect(client.getQueryState(thresholds)?.isInvalidated).toBe(false)
  })
})
