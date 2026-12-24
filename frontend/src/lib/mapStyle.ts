/** Whether a map URL names a MapLibre style (`….json`) rather than a raster tile template. */
export function isMapStyleUrl(url: string): boolean {
  return !url.includes('{') && /^https?:\/\/[^?#]+\.json(?:[?#]|$)/i.test(url)
}
