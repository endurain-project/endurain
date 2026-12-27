import type { FeatureCollection } from 'geojson'

import { LngLat, LngLatBounds, type LngLatBoundsLike, type LngLatLike } from 'maplibre-gl'

const WIDTH = 800
const HEIGHT = 600

interface Point {
  x: number
  y: number
}
type Handler = (event: { point: Point }) => void

/** The options a map is created with that the tests read. */
interface FakeMapOptions {
  container: HTMLElement
  style: {
    sources: Record<string, { data?: FeatureCollection; type: string; tiles?: string[] }>
    layers: { id: string }[]
  }
  attributionControl: { customAttribution: string }
  transformRequest: (url: string) => object
}

/** Every map created since the list was last emptied. */
export const maps: FakeMap[] = []

/** Stands in for a MapLibre map, which jsdom cannot draw: an 800 by 600 view that records what it is told to draw. */
export class FakeMap {
  center = new LngLat(0, 0)
  zoom = 0
  loaded = false
  removed = false
  data: Record<string, FeatureCollection> = {}
  paint: Record<string, unknown> = {}
  /** Ids of the features `queryRenderedFeatures` finds, by layer. */
  under: Record<string, string[]> = {}
  setStyle = (...args: unknown[]): void => void this.styles.push(args)
  styles: unknown[][] = []
  touchZoomRotate = { disableRotation(): void {} }
  keyboard = { disableRotation(): void {} }
  private readonly canvas = document.createElement('canvas')
  private readonly handlers: Record<string, Handler[]> = {}

  constructor(readonly options: FakeMapOptions) {
    options.container.append(this.canvas)
    maps.push(this)
  }

  /** Lets the style load, which MapLibre does a frame after the map is created. */
  load(): void {
    for (const [id, source] of Object.entries(this.options.style.sources)) {
      if (source.data) {
        this.data[id] = source.data
      }
    }
    this.loaded = true
    this.fire('style.load')
  }
  fire(name: string, point: Point = { x: WIDTH / 2, y: HEIGHT / 2 }): void {
    for (const handler of this.handlers[name] ?? []) {
      handler({ point })
    }
  }
  on(name: string, handler: Handler): void {
    ;(this.handlers[name] ??= []).push(handler)
  }
  once(name: string, handler: Handler): void {
    this.on(name, handler)
  }
  addControl(): void {}
  getCanvas(): HTMLCanvasElement {
    return this.canvas
  }
  getSource(id: string) {
    return this.loaded
      ? { setData: (data: FeatureCollection) => void (this.data[id] = data) }
      : undefined
  }
  setPaintProperty(id: string, name: string, value: unknown): void {
    this.paint[`${id}.${name}`] = value
  }
  queryRenderedFeatures(_: unknown, { layers }: { layers: string[] }) {
    return layers.flatMap((id) =>
      (this.under[id] ?? []).map((track) => ({ properties: { id: track } })),
    )
  }

  private world(at: LngLatLike): Point {
    const { lng, lat } = LngLat.convert(at)
    const size = 512 * 2 ** this.zoom
    const y = (1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2
    return { x: ((lng + 180) / 360) * size, y: y * size }
  }
  project(at: LngLatLike): Point {
    const point = this.world(at)
    const centre = this.world(this.center)
    return { x: point.x - centre.x + WIDTH / 2, y: point.y - centre.y + HEIGHT / 2 }
  }
  unproject([x, y]: [number, number]): LngLat {
    const centre = this.world(this.center)
    const size = 512 * 2 ** this.zoom
    const worldY = (centre.y + y - HEIGHT / 2) / size
    return new LngLat(
      ((centre.x + x - WIDTH / 2) / size) * 360 - 180,
      (Math.atan(Math.sinh(Math.PI * (1 - 2 * worldY))) * 180) / Math.PI,
    )
  }
  getZoom(): number {
    return this.zoom
  }
  getCenter(): LngLat {
    return this.center
  }
  getBounds(): LngLatBounds {
    return new LngLatBounds(this.unproject([0, HEIGHT]), this.unproject([WIDTH, 0]))
  }
  jumpTo({ center, zoom }: { center: LngLatLike; zoom: number }): void {
    this.center = LngLat.convert(center)
    this.zoom = zoom
    this.fire('zoomend')
    this.fire('moveend')
  }
  cameraForBounds(
    box: LngLatBoundsLike,
    { padding, maxZoom = 18 }: { padding: number; maxZoom?: number },
  ) {
    const bounds = LngLatBounds.convert(box)
    const southWest = this.project(bounds.getSouthWest())
    const northEast = this.project(bounds.getNorthEast())
    const scale = Math.min(
      (WIDTH - 2 * padding) / (northEast.x - southWest.x),
      (HEIGHT - 2 * padding) / (southWest.y - northEast.y),
    )
    return { center: bounds.getCenter(), zoom: Math.min(this.zoom + Math.log2(scale), maxZoom, 18) }
  }
  fitBounds(box: LngLatBoundsLike, options: { padding: number; maxZoom?: number }): void {
    this.jumpTo(this.cameraForBounds(box, options))
  }
  remove(): void {
    this.removed = true
  }
}

/** Stands in for a MapLibre marker: its element, in the map's container. */
export class FakeMarker {
  private at = new LngLat(0, 0)
  constructor(private readonly options: { element: HTMLElement }) {}
  setLngLat(at: LngLatLike): this {
    this.at = LngLat.convert(at)
    return this
  }
  getLngLat(): LngLat {
    return this.at
  }
  getElement(): HTMLElement {
    return this.options.element
  }
  addTo(map: FakeMap): this {
    map.getCanvas().parentElement?.append(this.options.element)
    return this
  }
  remove(): void {
    this.options.element.remove()
  }
}
