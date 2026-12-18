import { describe, expect, it } from 'vitest'

import {
  clampCenter,
  cropRect,
  cropSide,
  initialCenter,
  maxZoom,
  outputSide,
  panCenter,
  previewStyle,
} from '@/lib/photoCrop'

const landscape = { width: 800, height: 600 }

describe('photo crop maths', () => {
  it('sizes the square from the short side and the zoom', () => {
    expect(cropSide(landscape, 1)).toBe(600)
    expect(cropSide(landscape, 2)).toBe(300)
  })

  it('starts at the centre of the image', () => {
    expect(initialCenter(landscape)).toEqual({ x: 400, y: 300 })
  })

  it('keeps the square inside the image', () => {
    expect(clampCenter(landscape, 1, { x: 0, y: 0 })).toEqual({ x: 300, y: 300 })
    expect(clampCenter(landscape, 1, { x: 800, y: 600 })).toEqual({ x: 500, y: 300 })
    expect(clampCenter(landscape, 2, { x: 0, y: 0 })).toEqual({ x: 150, y: 150 })
  })

  it('moves the crop against the drag, scaled from screen to image pixels', () => {
    // 600 image pixels shown in a 300-pixel area: one screen pixel is two image pixels.
    expect(panCenter(landscape, 1, { x: 400, y: 300 }, 50, 0, 300)).toEqual({ x: 300, y: 300 })
    expect(panCenter(landscape, 1, { x: 400, y: 300 }, -25, 0, 300)).toEqual({ x: 450, y: 300 })
    expect(panCenter(landscape, 1, { x: 400, y: 300 }, 1000, 0, 300)).toEqual({ x: 300, y: 300 })
  })

  it('gives the source square to draw', () => {
    expect(cropRect(landscape, 1, initialCenter(landscape))).toEqual({ x: 100, y: 0, side: 600 })
    expect(cropRect(landscape, 2, { x: 0, y: 0 })).toEqual({ x: 0, y: 0, side: 300 })
  })

  it('caps the output at the given size without enlarging a small crop', () => {
    expect(outputSide({ x: 0, y: 0, side: 600 }, 512)).toBe(512)
    expect(outputSide({ x: 0, y: 0, side: 200 }, 512)).toBe(200)
    expect(outputSide({ x: 0, y: 0, side: 0.4 }, 512)).toBe(1)
    expect(outputSide({ x: 0, y: 0, side: 999.9999 }, 1000)).toBe(1000)
  })

  it('limits the zoom so the square keeps the minimum size', () => {
    expect(maxZoom({ width: 2000, height: 1500 }, 1000)).toBe(1.5)
    expect(maxZoom({ width: 1000, height: 1000 }, 1000)).toBe(1)
    expect(maxZoom({ width: 4000, height: 3000 }, 1000)).toBe(3)
    expect(maxZoom(landscape, 1)).toBe(3)
  })

  it('never limits the zoom below 1', () => {
    expect(maxZoom({ width: 800, height: 600 }, 1000)).toBe(1)
  })

  it('places the preview in percentages of the crop area', () => {
    const style = previewStyle(landscape, 1, initialCenter(landscape))

    expect(parseFloat(style.width)).toBeCloseTo(133.333, 2)
    expect(parseFloat(style.height)).toBeCloseTo(100, 5)
    expect(parseFloat(style.left)).toBeCloseTo(-16.667, 2)
    expect(parseFloat(style.top)).toBeCloseTo(0, 5)
    expect(style.width.endsWith('%')).toBe(true)
  })
})
