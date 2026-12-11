import { describe, expect, it, vi } from 'vitest'

import { QueryClient, QueryObserver } from '@tanstack/vue-query'

import { invalidateExcept } from '@/composables/useInvalidatingMutation'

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
