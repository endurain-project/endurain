import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { QueryClient, QueryObserver, VueQueryPlugin } from '@tanstack/vue-query'
import { defineComponent, h } from 'vue'

import { invalidateExcept, useInvalidatingMutation } from '@/composables/useInvalidatingMutation'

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
