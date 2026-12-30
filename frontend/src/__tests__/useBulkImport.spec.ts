import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ActivityIngestionJob } from '@/features/upload/types'

import i18n from '@/i18n'
import { useToasts } from '@/composables/useToasts'
import BulkImportCard from '@/features/import/components/BulkImportCard.vue'
import BulkImportProgress from '@/features/import/components/BulkImportProgress.vue'
import {
  useBulkImportFromArchiveMutation,
  useBulkImportFromFolderMutation,
  useBulkImportJob,
} from '@/features/import/composables/useImport'
import {
  bulkImportFromArchive,
  bulkImportFromFolder,
  type BulkImportSource,
} from '@/features/import/services/import'
import { HttpError } from '@/services/http'
import { fetchJob, listJobs } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'

vi.mock('@/features/import/services/import', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/import/services/import')>()),
  bulkImportFromArchive: vi.fn<typeof bulkImportFromArchive>(),
  bulkImportFromFolder: vi.fn<typeof bulkImportFromFolder>(),
}))
vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  fetchJob: vi.fn<typeof fetchJob>(),
  listJobs: vi.fn<typeof listJobs>(),
}))

const running = {
  id: '00000000-0000-4000-8000-0000000000b1',
  kind: 'activity_bulk_import',
  status: 'running',
  files_total: 10,
  files_done: 3,
  files_failed: 0,
  activity_ids: [],
  import_source: 'generic',
  created_at: '2026-01-01T00:00:00Z',
} as unknown as ActivityIngestionJob

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

function mountComposables(queryClient: QueryClient, source: BulkImportSource = 'generic') {
  let job!: ReturnType<typeof useBulkImportJob>
  let archive!: ReturnType<typeof useBulkImportFromArchiveMutation>
  let folder!: ReturnType<typeof useBulkImportFromFolderMutation>
  wrapper = mount(
    defineComponent({
      setup() {
        job = useBulkImportJob(source)
        archive = useBulkImportFromArchiveMutation(source, {
          onAccepted: () => {},
          onError: () => {},
        })
        folder = useBulkImportFromFolderMutation()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
  return { job, archive, folder }
}

describe('useBulkImportJob', () => {
  it('shows an import that was running before the page loaded', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    const { job } = mountComposables(new QueryClient())
    await flushPromises()

    expect(listJobs).toHaveBeenCalledWith(
      { kind: 'activity_bulk_import', numRecords: 1 },
      expect.anything(),
    )
    expect(job.value?.id).toBe('00000000-0000-4000-8000-0000000000b1')
  })

  it('shows no import when the user has none', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    const { job } = mountComposables(new QueryClient())
    await flushPromises()

    expect(job.value).toBeNull()
  })

  it('follows the running import a 409 names, from either start route', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    const conflict = new HttpError(
      409,
      'Conflict',
      null,
      null,
      null,
      [],
      null,
      '00000000-0000-4000-8000-0000000000b1',
    )
    vi.mocked(bulkImportFromFolder).mockRejectedValue(conflict)
    vi.mocked(bulkImportFromArchive).mockRejectedValue(conflict)
    const { job, folder, archive } = mountComposables(new QueryClient())
    await flushPromises()
    expect(job.value).toBeNull()

    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    await expect(folder.mutateAsync('generic')).rejects.toBe(conflict)
    await flushPromises()
    expect(job.value?.id).toBe('00000000-0000-4000-8000-0000000000b1')

    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    await expect(archive.mutateAsync(new File(['x'], 'a.zip'))).rejects.toBe(conflict)
  })
})

describe('useBulkImportJob scoping', () => {
  const finished = { ...running, status: 'succeeded' } as unknown as ActivityIngestionJob

  it('ignores the job of the other source', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    const { job } = mountComposables(new QueryClient(), 'strava')
    await flushPromises()

    expect(job.value).toBeNull()
  })

  it('does not show a job that was already finished when first read', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [finished], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(finished as never)
    const { job } = mountComposables(new QueryClient())
    await flushPromises()

    expect(job.value).toBeNull()
  })

  it('keeps showing a job it saw running once it finishes', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    const queryClient = new QueryClient()
    const { job } = mountComposables(queryClient)
    await flushPromises()
    expect(job.value?.status).toBe('running')
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')

    queryClient.setQueryData(
      queryKeys.jobs.detail('00000000-0000-4000-8000-0000000000b1'),
      finished,
    )
    await flushPromises()
    expect(job.value?.status).toBe('succeeded')
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.health.all() })
  })
})

describe('BulkImportProgress', () => {
  function textFor(job: Partial<ActivityIngestionJob>): string {
    const view = mount(BulkImportProgress, {
      props: { job: { ...running, ...job } as ActivityIngestionJob },
      global: { plugins: [i18n] },
    })
    const text = view.text()
    view.unmount()
    return text
  }

  it('explains a failed import by its error code', () => {
    const texts = (
      [
        'unsupported_format',
        'invalid_file',
        'unknown_export_layout',
        'invalid_gear_file',
        'no_activities_found',
        'processing_failed',
        'provider_unavailable',
      ] as const
    ).map((error_code) => textFor({ status: 'failed', error_code }))

    expect(new Set(texts).size).toBe(texts.length)
  })

  it('says how many files were imported, already present and failed once the import finished', () => {
    const text = textFor({
      status: 'succeeded',
      files_total: 10,
      files_done: 9,
      files_skipped: 4,
      files_failed: 1,
      failed_files: [{ name: 'bad.gpx', reason: 'invalid_file' }],
    })

    expect(text).toContain('5 of 10 files imported, 1 failed')
    expect(text).toContain('Already present: 4.')
  })

  it('says that an import of health history alone had no activities, next to what it added', () => {
    const text = textFor({
      status: 'succeeded',
      files_total: 0,
      files_done: 0,
      files_skipped: 0,
      files_failed: 0,
      health_records: [
        { kind: 'steps', created: 12, updated: 0, unchanged: 0, skipped: 0, files_failed: 0 },
      ],
    })

    expect(text).toContain('Import finished. It had no activities.')
    expect(text).toContain('Steps – days added: 12')
    expect(text).not.toContain('0 of 0')
  })

  it('does not mention already present files when none were', () => {
    const text = textFor({ status: 'succeeded', files_done: 10, files_skipped: 0, files_failed: 0 })

    expect(text).toContain('10 of 10 files imported, 0 failed')
    expect(text).not.toContain('Already present')
  })

  it('names the failed files of a finished import as plain text', () => {
    const view = mount(BulkImportProgress, {
      props: {
        job: {
          ...running,
          status: 'succeeded',
          files_done: 8,
          files_skipped: 0,
          files_failed: 2,
          failed_files: [
            { name: 'bad.gpx', reason: null },
            { name: '<b>x</b>.fit', reason: null },
          ],
        } as unknown as ActivityIngestionJob,
      },
      global: { plugins: [i18n] },
    })

    expect(view.findAll('li').map((item) => item.text())).toEqual(['bad.gpx', '<b>x</b>.fit'])
    expect(view.find('b').exists()).toBe(false)
    expect(view.text()).not.toContain('more')
    view.unmount()
  })

  it('says why each file failed, each reason in its own words', () => {
    const reasons = [
      'unsupported_format',
      'invalid_file',
      'no_activities_found',
      'processing_failed',
    ] as const
    const texts = reasons.map((reason) =>
      textFor({ status: 'succeeded', files_failed: 1, failed_files: [{ name: 'a.fit', reason }] }),
    )

    expect(texts[2]).toContain('No recorded activity in this file')
    expect(new Set(texts).size).toBe(reasons.length)
    expect(texts.join()).not.toContain('settings.import')
  })

  it.each([null, 'from_a_newer_server'])(
    'names a failed file alone when its reason is %s',
    (reason) => {
      const text = textFor({
        status: 'succeeded',
        files_failed: 1,
        failed_files: [{ name: 'bad.gpx', reason }] as ActivityIngestionJob['failed_files'],
      })

      expect(text.endsWith('bad.gpx')).toBe(true)
    },
  )

  it('says how many failed files it does not name', () => {
    const text = textFor({
      status: 'succeeded',
      files_total: 150,
      files_done: 0,
      files_skipped: 0,
      files_failed: 150,
      failed_files: Array.from({ length: 100 }, (_, index) => ({
        name: `bad${index}.gpx`,
        reason: 'invalid_file' as const,
      })),
    })

    expect(text).toContain('bad99.gpx')
    expect(text).toContain('…and 50 more')
  })

  it('counts already present files apart from imported ones while the import runs', () => {
    const text = textFor({ files_total: 10, files_done: 6, files_skipped: 4, files_failed: 0 })

    expect(text).toContain('Imported 2 of 10 files')
    expect(text).toContain('Already present: 4.')
  })

  it('says how many manifest rows it could not place on a multisport leg once the import finished', () => {
    const finished = {
      status: 'succeeded',
      files_total: 3,
      files_done: 3,
      files_failed: 0,
    } as const

    expect(textFor({ ...finished, rows_unmatched: 2 })).toContain(
      'Rows not matched to a leg of a multisport activity: 2.',
    )
    expect(textFor({ ...finished, rows_unmatched: 0 })).not.toContain('Rows not matched')
    expect(textFor({ files_total: 3, files_done: 1, rows_unmatched: 2 })).not.toContain(
      'Rows not matched',
    )
  })

  it('says an unreadable gear file of the export left nothing imported', () => {
    expect(textFor({ status: 'failed', error_code: 'invalid_gear_file' })).toBe(
      "The import failed: the export's bikes.csv, shoes.csv or components.csv could not be read, so nothing was imported.",
    )
  })

  it.each(['missing_manifest', 'invalid_gear_file'] as const)(
    'names the files of the export a Garmin import failed on for %s',
    (error_code) => {
      const failed = { status: 'failed', error_code } as const

      expect(textFor({ ...failed, import_source: 'garmin' })).toContain('.json')
      expect(textFor({ ...failed, import_source: 'strava' })).toContain('.csv')
    },
  )

  it('shares the failure texts that name no file between the sources', () => {
    const failed = { status: 'failed', error_code: 'processing_failed' } as const

    expect(textFor({ ...failed, import_source: 'garmin' })).toBe(
      textFor({ ...failed, import_source: 'strava' }),
    )
  })

  it('says how many files without an activity it left out', () => {
    for (const status of ['running', 'succeeded'] as const) {
      expect(textFor({ status, files_left_out: 31 })).toContain('left out: 31.')
    }
    expect(textFor({ files_left_out: 0 })).not.toContain('left out')
    expect(textFor({ files_left_out: null })).not.toContain('left out')
  })

  it('says how much gear and how many components the import created and skipped', () => {
    const counts = {
      gear_created: 2,
      gear_skipped: 1,
      components_created: 5,
      components_skipped: 0,
    }

    for (const status of ['running', 'succeeded', 'failed'] as const) {
      const text = textFor({ ...counts, status })
      expect(text).toContain('Gear: 2 created, 1 skipped.')
      expect(text).toContain('Components: 5 created, 0 skipped.')
    }
  })

  it('counts gear the import only skipped', () => {
    const text = textFor({ gear_created: 0, gear_skipped: 3 })

    expect(text).toContain('Gear: 0 created, 3 skipped.')
    expect(text).not.toContain('Components:')
  })

  it.each([null, 0])('says nothing about gear when its counts are %s', (count) => {
    const text = textFor({
      status: 'succeeded',
      gear_created: count,
      gear_skipped: count,
      components_created: count,
      components_skipped: count,
    })

    expect(text).not.toContain('Gear:')
    expect(text).not.toContain('Components:')
  })

  it('says what the import did with each kind of health record', () => {
    const text = textFor({
      status: 'succeeded',
      health_records: [
        { kind: 'steps', created: 12, updated: 2, unchanged: 3, skipped: 1, files_failed: 0 },
        { kind: 'weight', created: 0, updated: 0, unchanged: 0, skipped: 0, files_failed: 2 },
        { kind: 'sleep', created: 0, updated: 0, unchanged: 5, skipped: 0, files_failed: 1 },
      ],
    })

    expect(text).toContain('Steps – days added: 12, completed: 2, already present: 3, skipped: 1.')
    expect(text).toContain('Sleep – days added: 0, completed: 0, already present: 5, skipped: 0.')
    expect(text).not.toContain('Weight')
    expect(text).toContain('Health files that could not be read: 3.')
  })

  it.each([null, []])('says nothing about health records when they are %j', (health_records) => {
    const text = textFor({ status: 'succeeded', health_records })

    expect(text).not.toContain('days added')
    expect(text).not.toContain('Health files')
  })

  it('names no failed files while the import runs', () => {
    const text = textFor({
      files_failed: 1,
      failed_files: [{ name: 'bad.gpx', reason: 'invalid_file' }],
    })

    expect(text).not.toContain('bad.gpx')
  })

  it('falls back to the generic text for a failure without a known code', () => {
    const generic = textFor({ status: 'failed', error_code: null })
    expect(generic).toBe('The import could not be completed.')
    expect(textFor({ status: 'failed', error_code: 'unheard_of' as never })).toBe(generic)
  })
})

describe('BulkImportCard', () => {
  /** A menu whose items are always rendered, each a button that emits `select`, as the menu does. */
  const menuStubs = {
    DropdownMenu: { template: '<div><slot /></div>' },
    DropdownMenuTrigger: { template: '<div><slot /></div>' },
    DropdownMenuContent: { template: '<div><slot /></div>' },
    DropdownMenuItem: {
      emits: ['select'],
      template: '<button type="button" @click="$emit(\'select\')"><slot /></button>',
    },
  }

  function mountCard(source: Exclude<BulkImportSource, 'strava'>) {
    wrapper = mount(BulkImportCard, {
      props: { source },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
        stubs: menuStubs,
      },
    })
    return wrapper
  }

  it('names a Garmin export import and starts it with the Garmin layout', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    vi.mocked(bulkImportFromFolder).mockResolvedValue(running)
    const card = mountCard('garmin')
    await flushPromises()

    expect(card.text()).toContain('Garmin import')
    const folderItem = card
      .findAll('button')
      .find(
        (button) => button.text() === 'Import activities, gear and health history (server folder)',
      )
    await folderItem!.trigger('click')
    await flushPromises()

    expect(bulkImportFromFolder).toHaveBeenCalledWith('garmin')
  })

  it.each([
    ['garmin', 'Import activities, gear and health history'],
    ['generic', 'Import activities'],
  ] as const)('says what a %s import brings in', async (source, what) => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    const card = mountCard(source)
    await flushPromises()

    const items = card.findAll('button').map((button) => button.text())
    expect(items).toContain(`${what} (upload ZIP)`)
    expect(items).toContain(`${what} (server folder)`)
    expect(card.get('input[type="file"]').attributes('aria-label')).toBe(`${what} (upload ZIP)`)
  })

  /** Chooses an archive on the card, as the file picker does. */
  async function chooseArchive(card: ReturnType<typeof mountCard>) {
    const input = card.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [new File(['x'], 'export.zip')] })
    await input.trigger('change')
    await flushPromises()
  }

  it('shows the upload, also after the user left the page and came back', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    let accept!: (job: ActivityIngestionJob) => void
    vi.mocked(bulkImportFromArchive).mockReturnValue(
      new Promise((resolve) => {
        accept = resolve
      }),
    )
    const card = mountCard('garmin')
    expect(card.find('[role="progressbar"]').exists()).toBe(false)
    await chooseArchive(card)
    expect(card.text()).toContain('Uploading…')
    const menuButton = () => wrapper!.findAll('button').find((item) => item.text() === 'Import')!
    expect(menuButton().attributes('disabled')).toBeDefined()

    card.unmount()
    vi.mocked(bulkImportFromArchive).mock.calls[0]![2](42)
    const again = mountCard('garmin')
    await flushPromises()
    expect(again.text()).toContain('42%')
    expect(menuButton().attributes('disabled')).toBeDefined()

    accept(running)
    await flushPromises()
    expect(again.text()).not.toContain('Uploading…')
  })

  it('tells the user of an upload that failed after they left the page', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    let fail!: (error: Error) => void
    vi.mocked(bulkImportFromArchive).mockReturnValue(
      new Promise((_resolve, reject) => {
        fail = reject
      }),
    )
    const card = mountCard('generic')
    await chooseArchive(card)
    card.unmount()

    fail(new TypeError('Failed to fetch'))
    await flushPromises()

    const { toasts, dismiss } = useToasts()
    expect(toasts.value.map(({ kind, message }) => [kind, message])).toContainEqual([
      'error',
      "Couldn't start the import. Please try again.",
    ])
    toasts.value.forEach(({ id }) => dismiss(id))
  })

  it('uploads an archive with the layout of its source', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [], num_records: 0 })
    vi.mocked(bulkImportFromArchive).mockResolvedValue(running)
    const card = mountCard('garmin')
    const file = new File(['x'], 'export.zip')
    const input = card.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()

    expect(vi.mocked(bulkImportFromArchive).mock.calls[0]?.[0]).toBe(file)
    expect(vi.mocked(bulkImportFromArchive).mock.calls[0]?.[1]).toBe('garmin')
  })

  it('shows the running import of its own source only', async () => {
    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)

    const generic = mountCard('generic')
    await flushPromises()
    expect(generic.findComponent(BulkImportProgress).exists()).toBe(true)
    generic.unmount()

    const garmin = mountCard('garmin')
    await flushPromises()
    expect(garmin.findComponent(BulkImportProgress).exists()).toBe(false)
  })
})
