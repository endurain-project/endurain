import { HttpError } from '@/services/http'
import { isProblem } from '@/services/problems'

/**
 * The i18n key of the message that explains why a bulk import could not be started.
 *
 * Branches on the problem type the API sends, never on the status alone, because one status carries several
 * problems (a refused archive and an export zipped inside a folder are both a 400).
 *
 * @param error - The error the start request rejected with.
 * @returns The message key, or `null` when the error has no message of its own and the caller keeps its generic one.
 */
export function bulkImportStartErrorKey(error: unknown): string | null {
  if (isProblem(error, 'conflict')) {
    return 'settings.import.bulk.alreadyRunning'
  }
  if (
    isProblem(error, 'payload-too-large') ||
    (error instanceof HttpError && error.status === 413)
  ) {
    return 'settings.import.bulk.startError.tooLarge'
  }
  if (isProblem(error, 'export-in-folder')) {
    return 'settings.import.bulk.startError.exportInFolder'
  }
  if (isProblem(error, 'missing-manifest')) {
    return 'settings.import.bulk.startError.missingManifest'
  }
  if (isProblem(error, 'no-importable-files')) {
    return 'settings.import.bulk.startError.noImportableFiles'
  }
  if (isProblem(error, 'invalid-input')) {
    return 'settings.import.bulk.startError.refusedArchive'
  }
  return null
}
