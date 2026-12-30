import { beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch } from '@/services/http'
import {
  bulkImportFromArchive,
  bulkImportFromFolder,
  importStravaComponents,
  importStravaGear,
} from '@/features/import/services/import'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

function csv(name = 'bikes.csv'): File {
  return new File(['Bike Name\n'], name, { type: 'text/csv' })
}

describe('import service', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockResolvedValue(undefined)
  })

  it('bulkImportFromFolder POSTs the folder path for the chosen source and returns the one job', async () => {
    const job = { id: '00000000-0000-4000-8000-0000000000a1' }
    vi.mocked(apiFetch).mockResolvedValueOnce(job)

    await expect(bulkImportFromFolder('strava')).resolves.toBe(job)
    expect(apiFetch).toHaveBeenCalledWith('/activities/bulk-import/folder?source=strava', {
      method: 'POST',
    })
  })

  it('bulkImportFromArchive uploads the archive as multipart with no request timeout', async () => {
    const job = { id: '00000000-0000-4000-8000-0000000000a2' }
    vi.mocked(apiFetch).mockResolvedValueOnce(job)
    const archive = new File(['zip'], 'export.zip', { type: 'application/zip' })

    const onProgress = vi.fn<(percent: number) => void>()
    await expect(bulkImportFromArchive(archive, 'generic', onProgress)).resolves.toBe(job)

    const [path, options] = vi.mocked(apiFetch).mock.calls[0]!
    expect(path).toBe('/activities/bulk-import?source=generic')
    expect(options).toMatchObject({
      method: 'POST',
      timeoutMs: 0,
      onUploadProgress: onProgress,
    })
    const body = (options as { body: FormData }).body
    expect(body).toBeInstanceOf(FormData)
    expect((body.get('file') as File).name).toBe('export.zip')
  })

  it('bulkImportFromArchive is an idempotent call, and the folder import is not', async () => {
    const archive = new File(['zip'], 'export.zip', { type: 'application/zip' })

    await bulkImportFromArchive(archive, 'generic', () => {})
    await bulkImportFromFolder('generic')

    const [, archiveOptions] = vi.mocked(apiFetch).mock.calls[0]!
    const [, folderOptions] = vi.mocked(apiFetch).mock.calls[1]!
    expect(archiveOptions).toMatchObject({ idempotent: true })
    expect((folderOptions as { idempotent?: boolean }).idempotent).toBeUndefined()
  })

  it.each([
    ['bike', 'bikes.csv'],
    ['shoes', 'shoes.csv'],
  ] as const)(
    'importStravaGear uploads the %s CSV to the gear import path and returns the counts',
    async (gearType, name) => {
      vi.mocked(apiFetch).mockResolvedValueOnce({ imported: 3, skipped: 1 })

      await expect(importStravaGear(csv(name), gearType)).resolves.toEqual({
        imported: 3,
        skipped: 1,
      })

      const [path, options] = vi.mocked(apiFetch).mock.calls[0]!
      expect(path).toBe(`/strava/import/gear?gear_type=${gearType}`)
      expect(options).toMatchObject({ method: 'POST' })
      expect(((options as { body: FormData }).body.get('file') as File).name).toBe(name)
    },
  )

  it('importStravaComponents uploads components.csv to the components import path and returns the counts', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ imported: 5, skipped: 2 })

    await expect(importStravaComponents(csv('components.csv'))).resolves.toEqual({
      imported: 5,
      skipped: 2,
    })

    const [path, options] = vi.mocked(apiFetch).mock.calls[0]!
    expect(path).toBe('/strava/import/components')
    expect(options).toMatchObject({ method: 'POST' })
    expect(((options as { body: FormData }).body.get('file') as File).name).toBe('components.csv')
  })
})
