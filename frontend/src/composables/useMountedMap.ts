import { onBeforeUnmount, onMounted, readonly, ref, watch, type Ref } from 'vue'

import { useMapProvider, type MapProvider } from '@/composables/useMapProvider'
import { useRenderProvidersReady } from '@/providers'

/**
 * Mounts a map into a container once the render providers are ready and the container exists, and destroys it with
 * the component. A map that cannot be drawn, because no provider is registered or creating it throws, is reported so the
 * component can show a message in its place.
 *
 * @param container - The element to render into.
 * @param mount - Mounts the map with the active provider, or returns `null` while there is nothing to draw.
 * @returns A getter of the mounted map (`null` until it is mounted), `mountMap` to try again once there is something to
 *   draw, and `unavailable`, which becomes `true` when the map cannot be drawn.
 */
export function useMountedMap<T extends { destroy(): void }>(
  container: Readonly<Ref<HTMLElement | null>>,
  mount: (target: HTMLElement, provider: MapProvider) => T | null,
): { instance: () => T | null; mountMap: () => void; unavailable: Readonly<Ref<boolean>> } {
  const ready = useRenderProvidersReady()
  const unavailable = ref(false)
  let instance: T | null = null

  /** Mounts the map, unless it is mounted already or there is nowhere to mount it yet. */
  function mountMap(): void {
    if (instance || !container.value || !ready.value) {
      return
    }
    const { provider, isAvailable } = useMapProvider()
    if (!isAvailable) {
      unavailable.value = true
      return
    }
    try {
      instance = mount(container.value, provider)
    } catch (error) {
      console.error('[map] could not be created', error)
      unavailable.value = true
    }
  }

  onMounted(mountMap)
  watch(ready, mountMap)
  onBeforeUnmount(() => {
    instance?.destroy()
    instance = null
  })

  return { instance: () => instance, mountMap, unavailable: readonly(unavailable) }
}
