import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { Badge } from '@/components/ui/badge'
import BulkImportHistory from '@/features/import/components/BulkImportHistory.vue'
import {
  type BulkImport,
  type BulkImportItem,
  type BulkImportUndo,
  fetchBulkImport,
  fetchBulkImportItems,
  undoBulkImport,
} from '@/features/import/services/import'
import type { ActivityIngestionJob } from '@/features/upload/types'
import i18n from '@/i18n'
import { HttpError } from '@/services/http'
import { fetchJob, listJobs, listOpenJobs } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('@/features/import/services/import', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/import/services/import')>()),
  fetchBulkImport: vi.fn<typeof fetchBulkImport>(),
  fetchBulkImportItems: vi.fn<typeof fetchBulkImportItems>(),
  undoBulkImport: vi.fn<typeof undoBulkImport>(),
}))
vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  fetchJob: vi.fn<typeof fetchJob>(),
  listJobs: vi.fn<typeof listJobs>(),
  listOpenJobs: vi.fn<typeof listOpenJobs>(),
}))

const IMPORT_ID = '00000000-0000-4000-8000-0000000000b1'
const UNDO_ID = '00000000-0000-4000-8000-0000000000c1'
const NOTHING = { activities: 0, gear: 0, components: 0, health_records: 0 }

const imported: ActivityIngestionJob = {
  id: IMPORT_ID,
  kind: 'activity_bulk_import',
  status: 'succeeded',
  import_source: 'strava',
  files_total: 3,
  files_done: 3,
  files_failed: 0,
  activity_ids: [],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:10:00Z',
}
const summary: BulkImport = {
  id: IMPORT_ID,
  total: { activities: 3, gear: 1, components: 0, health_records: 1 },
  undo_deletes: { activities: 2, gear: 1, components: 0, health_records: 1 },
  undo_keeps: { activities: 1, gear: 0, components: 0, health_records: 0 },
  undo_deletes_changed: 1,
  undo_until: '2026-04-01T00:00:00Z',
}
const items: BulkImportItem[] = [
  {
    kind: 'activity',
    id: 'a1',
    name: 'Morning ride',
    start_time: '2025-12-01T08:00:00Z',
    outcome: 'created',
    changed: true,
    kept_reason: null,
  },
  {
    kind: 'activity',
    id: 'a2',
    name: 'Run',
    outcome: 'attached',
    changed: false,
    kept_reason: 'not_created',
  },
  {
    kind: 'gear',
    id: 'g1',
    name: 'Road bike',
    outcome: 'created',
    changed: false,
    kept_reason: null,
  },
  {
    kind: 'sleep',
    id: 's1',
    name: null,
    date: '2025-12-02',
    outcome: 'created',
    changed: false,
    kept_reason: null,
  },
]
const undo: BulkImportUndo = {
  id: UNDO_ID,
  kind: 'activity_bulk_import_undo',
  status: 'queued',
  bulk_import_id: IMPORT_ID,
  deleted: NOTHING,
  created_at: '2026-01-02T00:00:00Z',
}

let wrapper: ReturnType<typeof mount> | undefined

beforeEach(() => {
  vi.mocked(listJobs).mockResolvedValue({ items: [imported], num_records: 1 })
  vi.mocked(listOpenJobs).mockResolvedValue([])
  vi.mocked(fetchBulkImport).mockResolvedValue(summary)
  vi.mocked(fetchBulkImportItems).mockResolvedValue({
    items,
    total: items.length,
    page: 1,
    num_records: 25,
    next: null,
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

async function mountHistory(open = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const mounted = mount(BulkImportHistory, {
    attachTo: document.body,
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: client }]],
      stubs: { RouterLink: RouterLinkStub },
    },
  })
  wrapper = mounted
  await flushPromises()
  if (open) {
    await mounted.get('button[aria-expanded]').trigger('click')
    await flushPromises()
  }
  return { mounted, client }
}

/** The button of the page or of the dialog (which renders outside the component) with a label. */
function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll('button')].find(
    (candidate) => candidate.textContent?.trim() === label,
  )
  if (!found) {
    throw new Error(`No button "${label}"`)
  }
  return found
}

async function confirmUndo() {
  button('Undo import').click()
  await flushPromises()
  button('Delete').click()
  await flushPromises()
}

describe('BulkImportHistory', () => {
  it('says so when there are no imports', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    const { mounted } = await mountHistory(false)

    expect(mounted.text()).toContain('No imports yet')
  })

  it('offers a retry when the imports cannot be read', async () => {
    vi.mocked(listJobs).mockRejectedValue(new Error('down'))
    const { mounted } = await mountHistory(false)

    expect(mounted.text()).toContain("Couldn't load your imports.")
    expect(button('Try again')).toBeTruthy()
  })

  it('reads older imports with the cursor of the last slice', async () => {
    vi.mocked(listJobs).mockResolvedValueOnce({
      items: [imported],
      num_records: 1,
      next_cursor: 'older',
    })
    await mountHistory(false)
    button('Load more').click()
    await flushPromises()

    expect(listJobs).toHaveBeenLastCalledWith(
      expect.objectContaining({ kind: 'activity_bulk_import', cursor: 'older' }),
      expect.anything(),
    )
  })

  it.each([
    [{ files_failed: 3 }, '3 failed'],
    [{ files_failed: 0 }, null],
    [{ files_failed: 3, status: 'running' }, 'Running'],
    [{ files_failed: 3, status: 'failed' }, 'Failed'],
  ] as const)('says on the closed row of %o how it went: %s', async (job, expected) => {
    vi.mocked(listJobs).mockResolvedValue({ items: [{ ...imported, ...job }], num_records: 1 })
    const { mounted } = await mountHistory(false)

    const badges = mounted.findAllComponents(Badge).map((badge) => badge.text())
    expect(badges).toEqual(expected === null ? [] : [expected])
  })

  it('reads the details of an import only once it is opened', async () => {
    const { mounted } = await mountHistory(false)

    expect(mounted.text()).toContain('Strava export')
    expect(fetchBulkImport).not.toHaveBeenCalled()
  })

  it('lists what an import added, with links and what an undo keeps', async () => {
    const { mounted } = await mountHistory()

    const links = mounted.findAllComponents(RouterLinkStub).map((link) => link.props('to'))
    expect(links).toEqual([
      { name: 'activity', params: { id: 'a1' } },
      { name: 'activity', params: { id: 'a2' } },
      { name: 'gear', params: { id: 'g1' } },
    ])
    expect(mounted.text()).toContain('Kept: it was there before this import')
    expect(mounted.text()).toContain('Changed since the import')
    expect(mounted.text()).toContain('Can be undone until')
    expect(mounted.text()).toMatch(/Sleep\s*Dec 2, 2025/)
  })

  it('has nothing to undo when nothing is left', async () => {
    vi.mocked(fetchBulkImport).mockResolvedValue({
      ...summary,
      total: NOTHING,
      undo_deletes: NOTHING,
      undo_keeps: NOTHING,
    })
    vi.mocked(fetchBulkImportItems).mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      num_records: 25,
    })
    const { mounted } = await mountHistory()

    expect(mounted.text()).toContain('Nothing from this import is left.')
    expect(mounted.text()).not.toContain('Undo import')
  })

  it('disables the undo when everything left is kept', async () => {
    vi.mocked(fetchBulkImport).mockResolvedValue({ ...summary, undo_deletes: NOTHING })
    await mountHistory()

    expect(button('Undo import').disabled).toBe(true)
  })

  it('undoes an import of which only health records are left', async () => {
    vi.mocked(fetchBulkImport).mockResolvedValue({
      ...summary,
      undo_deletes: { ...NOTHING, health_records: 4 },
    })
    await mountHistory()

    expect(button('Undo import').disabled).toBe(false)
  })

  it('does not offer to undo an import that still runs', async () => {
    vi.mocked(listJobs).mockResolvedValue({
      items: [{ ...imported, status: 'running' }],
      num_records: 1,
    })
    const { mounted } = await mountHistory()

    expect(mounted.text()).not.toContain('Undo import')
  })
})

describe('undoing an import', () => {
  it('asks first, naming what is deleted, changed and kept', async () => {
    await mountHistory()
    button('Undo import').click()
    await flushPromises()

    const dialog = document.querySelector('[role="dialog"]')?.textContent
    expect(dialog).toContain(
      'Will be deleted – activities: 2, gear: 1, components: 0, health records: 1.',
    )
    expect(dialog).toContain('changed since the import: 1.')
    expect(dialog).toContain('Will be kept – activities: 1')
    expect(undoBulkImport).not.toHaveBeenCalled()
  })

  it('follows the undo to its end and refreshes what it deleted', async () => {
    vi.mocked(undoBulkImport).mockResolvedValue(undo)
    vi.mocked(fetchJob).mockResolvedValue({
      ...undo,
      status: 'succeeded',
      deleted: { activities: 2, gear: 1, components: 0, health_records: 1 },
    } as never)
    const { mounted, client } = await mountHistory()
    const invalidate = vi.spyOn(client, 'invalidateQueries')

    await confirmUndo()

    expect(undoBulkImport).toHaveBeenCalledWith(IMPORT_ID)
    expect(mounted.text()).toContain('Import undone. Deleted – activities: 2, gear: 1')
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.gears.all() })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.health.all() })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.bulkImports.all() })
    expect(invalidate).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: queryKeys.activities.all() }),
    )
  })

  it('shows an undo that was already running, and blocks a second one', async () => {
    const running = { ...undo, status: 'running', deleted: { ...NOTHING, activities: 7 } } as const
    vi.mocked(listOpenJobs).mockResolvedValue([running] as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    const { mounted } = await mountHistory()

    expect(mounted.text()).toContain('Activities deleted: 7.')
    expect(button('Undo import').disabled).toBe(true)
  })

  it('follows the undo a refusal names', async () => {
    vi.mocked(undoBulkImport).mockRejectedValue(
      new HttpError(409, 'Conflict', null, null, null, [], null, UNDO_ID),
    )
    vi.mocked(fetchJob).mockResolvedValue({ ...undo, status: 'failed' } as never)
    const { mounted } = await mountHistory()

    await confirmUndo()

    expect(fetchJob).toHaveBeenCalledWith(UNDO_ID, expect.anything())
    expect(mounted.text()).toContain('The undo stopped before it finished.')
  })
})
