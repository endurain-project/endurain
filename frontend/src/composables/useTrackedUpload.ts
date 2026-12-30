import { computed, reactive } from 'vue'

/** The whole percentage sent of each running upload, by the upload's name. */
const uploads = reactive(new Map<string, number>())

/**
 * Asks the browser to confirm closing or reloading the tab, which would cancel the uploads.
 *
 * @param event - The `beforeunload` event.
 */
function warnBeforeUnload(event: BeforeUnloadEvent): void {
  event.preventDefault()
}

/**
 * Tracks the progress of an upload that may take minutes. Module-level state keeps it across navigation, as the request
 * itself goes on, so a page the user comes back to still shows it. While any upload runs, the browser asks before it
 * closes the tab.
 *
 * @param name - What is uploaded; one upload runs under a name at a time.
 * @returns The percentage sent, `null` when no upload runs, and `track`, which runs an upload.
 */
export function useTrackedUpload(name: string) {
  const percent = computed(() => uploads.get(name) ?? null)

  /**
   * Runs an upload and tracks it until it settles.
   *
   * @param send - Sends the request, reporting the percentage sent to its argument.
   * @returns What `send` resolves with.
   * @throws {unknown} What `send` rejects with.
   */
  async function track<T>(send: (onProgress: (percent: number) => void) => Promise<T>): Promise<T> {
    uploads.set(name, 0)
    window.addEventListener('beforeunload', warnBeforeUnload)
    try {
      return await send((sent) => uploads.set(name, sent))
    } finally {
      uploads.delete(name)
      if (uploads.size === 0) {
        window.removeEventListener('beforeunload', warnBeforeUnload)
      }
    }
  }

  return { percent, track }
}
