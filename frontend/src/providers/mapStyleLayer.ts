/**
 * A MapLibre style as the background layer of a Leaflet map. The style names its own tiles, fonts and icons; tiles in
 * a PMTiles archive work through `pmtiles://` URLs. Tracks and heat stay Leaflet layers on top of it.
 */
import type { Map as LeafletMap } from 'leaflet'

import { maplibreGL } from '@maplibre/maplibre-gl-leaflet'
import { addProtocol, setWorkerUrl, type Map as MapLibreMap } from 'maplibre-gl'
// A same-origin worker file: the page's CSP allows no `blob:` worker.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import 'maplibre-gl/dist/maplibre-gl.css'
import { Protocol } from 'pmtiles'

/** How long a visible map may take to draw before it counts as failed, in milliseconds. */
const LOAD_TIMEOUT_MS = 15_000

setWorkerUrl(workerUrl)
addProtocol('pmtiles', new Protocol().tile)

/**
 * Whether a style of vector tiles drew nothing: MapLibre skips a tile layer it cannot decode without an error.
 *
 * @param map - The loaded map.
 * @returns `true` when no feature is on screen.
 */
function isBlank(map: MapLibreMap): boolean {
  // One point almost always settles it; collecting every feature on screen takes a dense city map tens of milliseconds.
  const { clientWidth, clientHeight } = map.getContainer()
  if (map.queryRenderedFeatures([clientWidth / 2, clientHeight / 2]).length > 0) {
    return false
  }
  const sources = Object.values(map.getStyle().sources)
  return (
    sources.length > 0 &&
    sources.every((source) => source.type === 'vector') &&
    map.queryRenderedFeatures().length === 0
  )
}

/**
 * Adds a MapLibre style under the other layers of a map. When its style or one of its sources fails before the first
 * full draw, or nothing is drawn in time, the layer is removed and `onFailure` called, once. A missing font or icon
 * is not a failure.
 *
 * @param leafletMap - The map to add the style to.
 * @param styleUrl - URL of the MapLibre style.
 * @param attribution - Attribution HTML shown in the map corner.
 * @param onFailure - Adds the layer that takes over.
 */
export function addStyleLayer(
  leafletMap: LeafletMap,
  styleUrl: string,
  attribution: string,
  onFailure: () => void,
): void {
  const layer = maplibreGL({
    style: styleUrl,
    attributionControl: { customAttribution: attribution },
  })
  let settled = false
  let timer: ReturnType<typeof setTimeout>
  const settle = (): void => {
    settled = true
    clearTimeout(timer)
  }
  const fail = (): void => {
    if (settled) {
      return
    }
    settle()
    // Not from within MapLibre's own event, which still uses the map this removes.
    setTimeout(() => {
      if (leafletMap.hasLayer(layer)) {
        layer.remove()
        onFailure()
      }
    })
  }
  const watch = (): void => {
    // A hidden tab draws nothing, so its time does not count.
    timer = setTimeout(() => (document.hidden ? watch() : fail()), LOAD_TIMEOUT_MS)
  }

  // Leaflet adds the layer, and the plugin creates its map, only once the view is set.
  layer.on('add', () => {
    const map = layer.getMaplibreMap()
    map.on('error', (event) => {
      if (!map.style?._loaded || 'sourceId' in event) {
        fail()
      }
    })
    map.once('load', () => (isBlank(map) ? fail() : settle()))
    watch()
  })
  layer.on('remove', settle)
  layer.addTo(leafletMap)
}
