/**
 * Square crop of a photo. The crop is a square inside the image, held in image
 * pixels (its centre and a zoom level), so it does not depend on how large the
 * crop area is on screen. The pure helpers do the maths; `loadImage` and
 * `renderCroppedPhoto` are the only browser-bound parts.
 */

/** Side, in pixels, of a profile photo the crop dialog produces (the backend stores photos of at most this size). */
export const PHOTO_CROP_SIZE = 512

/** Largest zoom the crop dialog allows. */
export const MAX_ZOOM = 3

/**
 * Natural size of an image.
 *
 * @property width - Width in image pixels.
 * @property height - Height in image pixels.
 */
export interface ImageSize {
  width: number
  height: number
}

/**
 * A point in image pixels.
 *
 * @property x - Distance from the left edge.
 * @property y - Distance from the top edge.
 */
export interface Point {
  x: number
  y: number
}

/**
 * A square region of the image, in image pixels.
 *
 * @property x - Left edge.
 * @property y - Top edge.
 * @property side - Width and height.
 */
export interface CropRect {
  x: number
  y: number
  side: number
}

/**
 * Side of the square crop at a zoom level: the largest square that fits at zoom 1.
 *
 * @param image - The image size.
 * @param zoom - The zoom level, from 1 to {@link MAX_ZOOM}.
 * @returns The side in image pixels.
 */
export function cropSide(image: ImageSize, zoom: number): number {
  return Math.min(image.width, image.height) / zoom
}

/**
 * Largest zoom that keeps the square at least `minSize` pixels a side, capped at
 * {@link MAX_ZOOM} and never under 1.
 *
 * @param image - The image size.
 * @param minSize - The shortest side, in image pixels, the square may have.
 * @returns The largest zoom level allowed.
 */
export function maxZoom(image: ImageSize, minSize: number): number {
  return Math.max(1, Math.min(MAX_ZOOM, Math.min(image.width, image.height) / minSize))
}

/**
 * The image's centre, where a crop starts.
 *
 * @param image - The image size.
 * @returns The centre point.
 */
export function initialCenter(image: ImageSize): Point {
  return { x: image.width / 2, y: image.height / 2 }
}

/**
 * Clamps a crop centre so the square stays inside the image.
 *
 * @param image - The image size.
 * @param zoom - The zoom level.
 * @param center - The wanted centre.
 * @returns The nearest centre that keeps the square inside the image.
 */
export function clampCenter(image: ImageSize, zoom: number, center: Point): Point {
  const half = cropSide(image, zoom) / 2
  return {
    x: Math.min(Math.max(center.x, half), image.width - half),
    y: Math.min(Math.max(center.y, half), image.height - half),
  }
}

/**
 * Moves the crop by a drag of `dx`, `dy` screen pixels over a crop area
 * `viewportSide` pixels wide. Dragging right shows more of the image's left
 * side, so the centre moves left.
 *
 * @param image - The image size.
 * @param zoom - The zoom level.
 * @param center - The current centre.
 * @param dx - Horizontal drag in screen pixels.
 * @param dy - Vertical drag in screen pixels.
 * @param viewportSide - Width of the crop area in screen pixels.
 * @returns The new, clamped centre.
 */
export function panCenter(
  image: ImageSize,
  zoom: number,
  center: Point,
  dx: number,
  dy: number,
  viewportSide: number,
): Point {
  const scale = cropSide(image, zoom) / viewportSide
  return clampCenter(image, zoom, { x: center.x - dx * scale, y: center.y - dy * scale })
}

/**
 * The source square to draw.
 *
 * @param image - The image size.
 * @param zoom - The zoom level.
 * @param center - The crop centre.
 * @returns The square in image pixels, inside the image.
 */
export function cropRect(image: ImageSize, zoom: number, center: Point): CropRect {
  const clamped = clampCenter(image, zoom, center)
  const side = cropSide(image, zoom)
  return { x: clamped.x - side / 2, y: clamped.y - side / 2, side }
}

/**
 * Side of the output photo: the crop side, capped at `size` and never enlarged.
 *
 * @param rect - The source square.
 * @param size - The largest side, in pixels, of the output photo.
 * @returns The output side in pixels, at least 1.
 */
export function outputSide(rect: CropRect, size: number): number {
  return Math.max(1, Math.min(size, Math.round(rect.side)))
}

/**
 * Position and size of the preview image inside the crop area, as percentages
 * of the area, so the preview needs no measurement.
 *
 * @param image - The image size.
 * @param zoom - The zoom level.
 * @param center - The crop centre.
 * @returns CSS `left`, `top`, `width` and `height` values.
 */
export function previewStyle(
  image: ImageSize,
  zoom: number,
  center: Point,
): { left: string; top: string; width: string; height: string } {
  const side = cropSide(image, zoom)
  const clamped = clampCenter(image, zoom, center)
  return {
    left: `${(0.5 - clamped.x / side) * 100}%`,
    top: `${(0.5 - clamped.y / side) * 100}%`,
    width: `${(image.width / side) * 100}%`,
    height: `${(image.height / side) * 100}%`,
  }
}

/**
 * Decodes a picked image file. The caller revokes `url` when done with it.
 *
 * @param file - The picked image.
 * @returns The decoded image and the object URL it was loaded from.
 * @throws {Error} When the browser cannot decode the file as an image.
 */
export async function loadImage(file: File): Promise<{ image: HTMLImageElement; url: string }> {
  const url = URL.createObjectURL(file)
  const image = new Image()
  image.src = url
  try {
    await image.decode()
  } catch (error) {
    URL.revokeObjectURL(url)
    throw error
  }
  return { image, url }
}

/**
 * Draws the crop to a square canvas and returns it as a PNG file. The browser
 * applies the photo's EXIF orientation when drawing, as it does when showing it.
 *
 * @param image - The decoded image.
 * @param rect - The source square, in image pixels.
 * @param size - The largest side, in pixels, of the output photo.
 * @returns A square PNG of at most `size` pixels a side.
 * @throws {Error} When the canvas cannot draw or encode the photo.
 */
export async function renderCroppedPhoto(
  image: HTMLImageElement,
  rect: CropRect,
  size: number,
): Promise<File> {
  const side = outputSide(rect, size)
  const canvas = document.createElement('canvas')
  canvas.width = side
  canvas.height = side
  const context = canvas.getContext('2d')
  if (!context) {
    throw new Error('Canvas 2D is unavailable')
  }
  context.imageSmoothingQuality = 'high'
  context.drawImage(image, rect.x, rect.y, rect.side, rect.side, 0, 0, side, side)
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
  if (!blob) {
    throw new Error('The photo could not be encoded')
  }
  return new File([blob], 'photo.png', { type: 'image/png' })
}
