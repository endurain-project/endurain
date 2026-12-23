/**
 * The i18n key of the message that explains why a bulk import failed as a whole.
 *
 * @param source - The layout the import read; a provider's own message names that provider's files.
 * @param errorCode - The reason the API gave, if any.
 * @param hasMessage - Tells whether a message key exists (vue-i18n's `te`).
 * @returns The provider's message for the code, else the shared one, else a message without a reason.
 */
export function bulkImportFailureKey(
  source: string | null | undefined,
  errorCode: string | null | undefined,
  hasMessage: (key: string) => boolean,
): string {
  return (
    [
      `settings.import.${source}.failure.${errorCode}`,
      `settings.import.job.failure.${errorCode}`,
    ].find(hasMessage) ?? 'settings.import.job.failed'
  )
}
