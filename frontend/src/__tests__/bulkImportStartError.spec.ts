import { describe, expect, it } from 'vitest'

import { bulkImportStartErrorKey } from '@/features/import/services/startError'
import { HttpError } from '@/services/http'

function problem(status: number, code: string | null): HttpError {
  return new HttpError(status, 'Error', null, code === null ? null : `urn:endurain:error:${code}`)
}

describe('bulkImportStartErrorKey', () => {
  it.each([
    [problem(409, 'conflict'), 'settings.import.bulk.alreadyRunning'],
    [problem(413, 'payload-too-large'), 'settings.import.bulk.startError.tooLarge'],
    [problem(413, null), 'settings.import.bulk.startError.tooLarge'],
    [problem(400, 'export-in-folder'), 'settings.import.bulk.startError.exportInFolder'],
    [problem(400, 'missing-manifest'), 'settings.import.bulk.startError.missingManifest'],
    [problem(400, 'no-importable-files'), 'settings.import.bulk.startError.noImportableFiles'],
    [problem(400, 'invalid-input'), 'settings.import.bulk.startError.refusedArchive'],
  ])('maps %o to its own message', (error, key) => {
    expect(bulkImportStartErrorKey(error, 'strava')).toBe(key)
  })

  it('leaves any other failure to the caller', () => {
    expect(bulkImportStartErrorKey(problem(500, 'internal-error'), 'strava')).toBeNull()
    expect(bulkImportStartErrorKey(new Error('offline'), 'strava')).toBeNull()
  })

  it('names the file a Garmin export misses, and shares the other messages', () => {
    expect(bulkImportStartErrorKey(problem(400, 'missing-manifest'), 'garmin')).toBe(
      'settings.import.garmin.startError.missingManifest',
    )
    expect(bulkImportStartErrorKey(problem(409, 'conflict'), 'garmin')).toBe(
      'settings.import.bulk.alreadyRunning',
    )
  })
})
