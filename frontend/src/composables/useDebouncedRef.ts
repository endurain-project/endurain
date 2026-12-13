/**
 * A ref that follows another one after it has stopped changing for a while, so
 * a burst of changes (keystrokes, map moves) triggers one request, not one each.
 */

import { onBeforeUnmount, shallowRef, watch, type Ref, type WatchSource } from 'vue'

/**
 * Follows a source once it has not changed for `delayMs`.
 *
 * @param source - The value to follow.
 * @param initial - The value before the source first settles.
 * @param delayMs - How long the source must stay unchanged, in milliseconds.
 * @returns A ref holding the source's last settled value.
 */
export function useDebouncedRef<T>(source: WatchSource<T>, initial: T, delayMs: number): Ref<T> {
  const settled = shallowRef(initial)
  let timer: ReturnType<typeof setTimeout> | undefined

  watch(source, (value) => {
    clearTimeout(timer)
    timer = setTimeout(() => {
      settled.value = value
    }, delayMs)
  })
  onBeforeUnmount(() => clearTimeout(timer))

  return settled
}
