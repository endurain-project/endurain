import { onlineManager } from '@tanstack/vue-query'
import { onScopeDispose, readonly, ref, type Ref } from 'vue'

/**
 * Whether the device is online, as TanStack Query sees it: the same signal that pauses a query or
 * a mutation until the network is back.
 *
 * @returns A read-only ref that follows the online state until the calling scope is disposed.
 */
export function useIsOnline(): Readonly<Ref<boolean>> {
  const online = ref(onlineManager.isOnline())
  onScopeDispose(
    onlineManager.subscribe((value) => {
      online.value = value
    }),
  )
  return readonly(online)
}
