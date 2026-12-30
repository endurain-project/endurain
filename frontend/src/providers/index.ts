/**
 * Render-provider registration. Wires the concrete MapLibre and Chart.js
 * implementations into their seams during bootstrap. The heavy mapping and
 * charting libraries are dynamically imported so they load as separate chunks —
 * pages that never render a map or chart (login, lists) don't pay for them.
 */
import { readonly, ref, type Ref } from 'vue'

import { setChartProvider } from '@/composables/useChartProvider'
import { setMapProvider } from '@/composables/useMapProvider'

import type { MapBackgroundConfig } from './mapLibreMap'

const renderProvidersReady = ref(false)

/**
 * Reactive readiness of the render providers. The provider seams are not
 * reactive, so a deep-linked map/chart view can mount before
 * {@link registerRenderProviders} resolves; consumers watch this flag and mount
 * their renderer once it flips `true`.
 *
 * @returns A readonly ref that becomes `true` once both providers are installed.
 */
export function useRenderProvidersReady(): Ref<boolean> {
  return readonly(renderProvidersReady) as Ref<boolean>
}

/**
 * Loads and registers the default map and chart providers. Safe to call once
 * during bootstrap; resolves after both providers are installed.
 *
 * @param mapConfig - Public configuration of the map background.
 * @returns A promise that resolves once both providers are installed.
 */
export async function registerRenderProviders(mapConfig: MapBackgroundConfig): Promise<void> {
  // MapLibre draws with WebGL 2 only; without it no map provider is registered and the views say so.
  const canDrawMaps = document.createElement('canvas').getContext('webgl2') !== null
  const [mapModule, { createChartJsChartProvider }] = await Promise.all([
    canDrawMaps ? import('./mapLibreMapProvider') : null,
    import('./chartJsChartProvider'),
  ])
  if (mapModule) {
    setMapProvider(mapModule.createMapLibreMapProvider(mapConfig))
  }
  setChartProvider(createChartJsChartProvider())
  renderProvidersReady.value = true
}
