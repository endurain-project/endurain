/**
 * The MapLibre map every map of the app starts from: the configured background, raster tiles or a MapLibre style, with
 * the caller's own sources and layers over it.
 */
import {
  addProtocol,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
  type AddProtocolAction,
  type GeoJSONSource,
  type GeoJSONSourceSpecification,
  type LayerSpecification,
  type StyleSpecification,
} from 'maplibre-gl'
// A same-origin worker file: the page's CSP allows no `blob:` worker.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import 'maplibre-gl/dist/maplibre-gl.css'
import { Protocol } from 'pmtiles'

import { isMapStyleUrl } from '@/lib/mapStyle'

/**
 * The map background an administrator configures.
 *
 * @property tileUrl - A raster tile template (`{z}`, `{x}`, `{y}`, optional `{s}` and `{r}`) or a MapLibre style URL.
 * @property attribution - Attribution HTML shown in the map corner.
 */
export interface MapBackgroundConfig {
  tileUrl: string
  attribution: string
}

/**
 * What a map draws over its background. The ids start with `endurain-`, so they are never those of a configured style.
 *
 * @property sources - The GeoJSON sources, by id.
 * @property layers - The layers, from bottom to top.
 */
export interface MapOverlay {
  sources: Record<string, GeoJSONSourceSpecification>
  layers: LayerSpecification[]
}

/** GeoJSON a map source holds. */
export type MapData = Exclude<GeoJSONSourceSpecification['data'], string>

/**
 * What MapLibre's zoom levels, which count 512-pixel tiles, are below those of 256-pixel tiles, which the tile servers
 * and the map seam count.
 */
export const ZOOM_OFFSET = 1
/** The deepest zoom of the raster tile servers, in 256-pixel tiles. */
const MAX_TILE_ZOOM = 19
/** Id of the raster background's source and layer. */
const TILES = 'tiles'

const pmtiles = new Protocol()
const readPmtiles: AddProtocolAction = pmtiles.tile

/**
 * Answers MapLibre's requests for a PMTiles file and its tiles. A file a request failed for is forgotten, because
 * pmtiles keeps the failure and would answer every later request with it.
 *
 * @param request - What MapLibre asks for.
 * @param abortController - Cancels the request.
 * @returns The answer.
 * @throws When the file cannot be read, or the request is cancelled.
 */
export const requestPmtiles: AddProtocolAction = async (request, abortController) => {
  try {
    return await readPmtiles(request, abortController)
  } catch (error) {
    if (!(error instanceof DOMException && error.name === 'AbortError')) {
      const [, file = ''] = /^pmtiles:\/\/(.+?)(?:\/\d+\/\d+\/\d+)?$/.exec(request.url) ?? []
      pmtiles.tiles.delete(file)
    }
    throw error
  }
}

setWorkerUrl(workerUrl)
addProtocol('pmtiles', requestPmtiles)

/**
 * The tile URLs MapLibre asks for a raster template, one per `{s}` subdomain.
 *
 * @param template - The configured template.
 * @returns The templates in MapLibre's placeholders.
 */
export function rasterTileUrls(template: string): string[] {
  const url = template.replace(/\{r\}/g, '{ratio}')
  return url.includes('{s}') ? ['a', 'b', 'c'].map((name) => url.replace(/\{s\}/g, name)) : [url]
}

/**
 * Creates a north-up map with the configured background under an overlay.
 *
 * @param target - Element the map is mounted into.
 * @param config - The background.
 * @param overlay - The sources and layers drawn over it.
 * @param interactive - Whether the map responds to pan and zoom.
 * @returns The map.
 */
export function createBaseMap(
  target: HTMLElement,
  { tileUrl, attribution }: MapBackgroundConfig,
  overlay: MapOverlay,
  interactive = true,
): MapLibreMap {
  const style: StyleSpecification = { version: 8, ...overlay }
  const isStyle = isMapStyleUrl(tileUrl)
  if (!isStyle) {
    style.sources = {
      [TILES]: {
        type: 'raster',
        tiles: rasterTileUrls(tileUrl),
        tileSize: 256,
        maxzoom: MAX_TILE_ZOOM,
      },
      ...overlay.sources,
    }
    style.layers = [{ id: TILES, type: 'raster', source: TILES }, ...overlay.layers]
  }

  const map = new MapLibreMap({
    container: target,
    style,
    interactive,
    maxZoom: MAX_TILE_ZOOM - ZOOM_OFFSET,
    attributionControl: { compact: false, customAttribution: attribution },
    dragRotate: false,
    touchPitch: false,
    // The page sends no Referer; tile servers such as OpenStreetMap require one, so the map's requests set their own.
    transformRequest: (url) => ({ url, referrerPolicy: 'strict-origin-when-cross-origin' }),
  })
  if (interactive) {
    map.touchZoomRotate.disableRotation()
    map.keyboard.disableRotation()
    map.addControl(new NavigationControl({ showCompass: false }), 'top-left')
  }
  if (isStyle) {
    // The overlay is on the map before the style is, so a style that does not load leaves it on a plain background.
    map.setStyle(tileUrl, {
      transformStyle: (previous, next) => ({
        ...next,
        sources: { ...next.sources, ...previous?.sources },
        layers: [...next.layers, ...(previous?.layers ?? [])],
      }),
    })
  }
  return map
}

/**
 * Runs an action on a map's overlay as soon as the overlay is there.
 *
 * @param map - The map.
 * @param sourceId - A source of its overlay.
 * @param action - What to do.
 */
export function withOverlay(map: MapLibreMap, sourceId: string, action: () => void): void {
  if (map.getSource(sourceId)) {
    action()
  } else {
    map.once('style.load', action)
  }
}

/**
 * Replaces the data of an overlay source.
 *
 * @param map - The map.
 * @param sourceId - The source.
 * @param data - Its new data.
 */
export function setSourceData(map: MapLibreMap, sourceId: string, data: MapData): void {
  withOverlay(map, sourceId, () => map.getSource<GeoJSONSource>(sourceId)?.setData(data))
}
