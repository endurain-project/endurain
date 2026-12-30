import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import i18n from '@/i18n'
import PhotoCropDialog from '@/components/PhotoCropDialog.vue'
import { loadImage, renderCroppedPhoto } from '@/lib/photoCrop'

vi.mock('@/lib/photoCrop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/photoCrop')>()),
  loadImage: vi.fn<typeof loadImage>(),
  renderCroppedPhoto: vi.fn<typeof renderCroppedPhoto>(),
}))

const picked = new File(['picked'], 'me.jpg', { type: 'image/jpeg' })
const cropped = new File(['cropped'], 'photo.png', { type: 'image/png' })
const mounted: VueWrapper[] = []

/** Mounts the dialog open on the picked file. */
async function mountDialog(
  props: { pending?: boolean; size?: number; minSize?: number; shape?: 'circle' | 'square' } = {},
) {
  const wrapper = mount(PhotoCropDialog, {
    props: { open: true, file: picked, ...props },
    attachTo: document.body,
    global: { plugins: [i18n] },
  })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

/** Finds a dialog button by its visible text. */
function button(text: string): HTMLButtonElement {
  const found = [...document.body.querySelectorAll('button')].find(
    (node) => node.textContent?.trim() === text,
  )
  if (!found) {
    throw new Error(`No button "${text}"`)
  }
  return found
}

/** The crop area, sized as a 300-pixel square on screen. */
function cropArea(): HTMLElement {
  const area = document.body.querySelector<HTMLElement>('[role="group"]')!
  Object.defineProperty(area, 'clientWidth', { value: 300, configurable: true })
  area.setPointerCapture = vi.fn<(pointerId: number) => void>()
  return area
}

/** Dispatches a pointer event (jsdom lacks `PointerEvent`, so a mouse event carries the coordinates). */
function pointer(target: HTMLElement, type: string, clientX: number): void {
  target.dispatchEvent(new MouseEvent(type, { clientX, clientY: 0, bubbles: true }))
}

/** Saves the crop and returns the source square it was drawn from. */
async function save() {
  button('Save photo').click()
  await flushPromises()
  return vi.mocked(renderCroppedPhoto).mock.lastCall?.[1]
}

/** A promise with its resolver, so a test ends the work when it wants to. */
function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

describe('PhotoCropDialog', () => {
  beforeEach(() => {
    // jsdom has no layout; the slider measures itself with a ResizeObserver.
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe(): void {}
        unobserve(): void {}
        disconnect(): void {}
      },
    )
    vi.mocked(loadImage).mockResolvedValue({
      image: { naturalWidth: 800, naturalHeight: 600 } as HTMLImageElement,
      url: 'blob:test',
    })
    vi.mocked(renderCroppedPhoto).mockResolvedValue(cropped)
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  })

  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    vi.clearAllMocks()
    vi.unstubAllGlobals()
    document.body.replaceChildren()
  })

  it('loads the picked file and shows it in the crop area', async () => {
    await mountDialog()

    expect(loadImage).toHaveBeenCalledWith(picked)
    expect(document.body.querySelector('img')?.getAttribute('src')).toBe('blob:test')
    expect(button('Save photo').disabled).toBe(false)
  })

  it('emits the cropped photo drawn from the centred square', async () => {
    const wrapper = await mountDialog()

    expect(await save()).toEqual({ x: 100, y: 0, side: 600 })
    expect(wrapper.emitted('confirm')).toEqual([[cropped]])
  })

  it('moves the crop with a drag', async () => {
    await mountDialog()
    const area = cropArea()

    pointer(area, 'pointerdown', 0)
    pointer(area, 'pointermove', 50)
    pointer(area, 'pointerup', 50)
    await flushPromises()

    expect(await save()).toEqual({ x: 0, y: 0, side: 600 })
  })

  it('moves the crop with the arrow keys the same way as a drag', async () => {
    await mountDialog()
    const area = cropArea()

    area.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    await flushPromises()

    expect(await save()).toEqual({ x: 80, y: 0, side: 600 })
  })

  it('zooms in with the plus key', async () => {
    await mountDialog()
    const area = cropArea()

    area.dispatchEvent(new KeyboardEvent('keydown', { key: '+', bubbles: true }))
    await flushPromises()

    const rect = await save()
    expect(rect?.side).toBeCloseTo(600 / 1.1, 5)
  })

  it('stops zooming in where the square would fall under the minimum size', async () => {
    await mountDialog({ minSize: 400 })
    const area = cropArea()

    for (let press = 0; press < 20; press++) {
      area.dispatchEvent(new KeyboardEvent('keydown', { key: '+', bubbles: true }))
    }
    await flushPromises()

    const rect = await save()
    expect(rect?.side).toBeCloseTo(400, 5)
  })

  it('has no zoom slider when the photo is exactly the minimum size', async () => {
    await mountDialog({ minSize: 600 })

    expect(document.body.querySelector('[role="slider"]')).toBeNull()
    expect(button('Save photo').disabled).toBe(false)
  })

  it('draws the photo at the size it is given', async () => {
    await mountDialog({ size: 1000 })

    await save()

    expect(vi.mocked(renderCroppedPhoto).mock.lastCall?.[2]).toBe(1000)
  })

  it('draws an avatar photo at 512 pixels by default', async () => {
    await mountDialog()

    await save()

    expect(vi.mocked(renderCroppedPhoto).mock.lastCall?.[2]).toBe(512)
  })

  it('shows an error and cannot save when the photo is under the minimum size', async () => {
    await mountDialog({ minSize: 1000 })

    expect(document.body.textContent).toContain(
      'This photo is too small. Choose one at least 1000 × 1000 pixels.',
    )
    expect(button('Save photo').disabled).toBe(true)
  })

  it('shows the avatar circle by default', async () => {
    await mountDialog()

    expect(document.body.querySelector('[role="group"] svg')).not.toBeNull()
    expect(document.body.textContent).toContain('what shows in the circle')
  })

  it('shows the whole square without the avatar circle for a square photo', async () => {
    await mountDialog({ shape: 'square' })

    expect(document.body.querySelector('[role="group"] svg')).toBeNull()
    expect(document.body.textContent).not.toContain('circle')
    expect(document.body.textContent).toContain(
      'Drag the photo to choose what shows, and zoom with the slider.',
    )
  })

  it('names the zoom slider', async () => {
    await mountDialog()

    const slider = document.body.querySelector('[role="slider"]')
    expect(slider?.getAttribute('aria-label')).toBe('Zoom')
  })

  it('shows an error and cannot save when the image cannot be opened', async () => {
    vi.mocked(loadImage).mockRejectedValue(new Error('undecodable'))

    await mountDialog()

    expect(document.body.textContent).toContain(
      "This image couldn't be opened. Choose a JPEG, PNG or WebP image.",
    )
    expect(button('Save photo').disabled).toBe(true)
  })

  it('shows an error when the photo cannot be prepared', async () => {
    vi.mocked(renderCroppedPhoto).mockRejectedValue(new Error('no canvas'))
    const wrapper = await mountDialog()

    await save()

    expect(document.body.textContent).toContain("Couldn't prepare the photo. Please try again.")
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it('closes without a photo when cancelled', async () => {
    const wrapper = await mountDialog()

    button('Cancel').click()
    await flushPromises()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it('disables both buttons while the upload is pending', async () => {
    await mountDialog({ pending: true })

    expect(button('Cancel').disabled).toBe(true)
    expect(button('Save photo').disabled).toBe(true)
  })

  it('releases the loaded image when it closes', async () => {
    const wrapper = await mountDialog()

    wrapper.unmount()
    mounted.splice(0)

    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:test')
  })

  it('releases the loaded image when it is closed without being removed', async () => {
    const wrapper = await mountDialog()

    await wrapper.setProps({ open: false })

    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:test')
  })

  it.each(['closed', 'removed'])(
    'releases an image that finishes loading after the dialog is %s',
    async (ended) => {
      const load = deferred<Awaited<ReturnType<typeof loadImage>>>()
      vi.mocked(loadImage).mockReturnValue(load.promise)
      const wrapper = await mountDialog()

      if (ended === 'closed') {
        await wrapper.setProps({ open: false })
      } else {
        wrapper.unmount()
        mounted.splice(0)
      }
      load.resolve({ image: {} as HTMLImageElement, url: 'blob:late' })
      await flushPromises()

      expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:late')
    },
  )

  it('drops a photo still being drawn when the dialog closes, also when it opens on another one', async () => {
    const drawing = deferred<File>()
    vi.mocked(renderCroppedPhoto).mockReturnValueOnce(drawing.promise)
    const wrapper = await mountDialog()

    await save()
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true, file: new File(['other'], 'other.jpg') })
    await flushPromises()
    drawing.resolve(cropped)
    await flushPromises()

    expect(wrapper.emitted('confirm')).toBeUndefined()
    expect(button('Save photo').disabled).toBe(false)
  })

  it('draws the photo once while it is being drawn, however often it is saved', async () => {
    const drawing = deferred<File>()
    vi.mocked(renderCroppedPhoto).mockReturnValueOnce(drawing.promise)
    const wrapper = await mountDialog()

    await save()
    expect(button('Save photo').disabled).toBe(true)
    await save()
    drawing.resolve(cropped)
    await flushPromises()

    expect(wrapper.emitted('confirm')).toEqual([[cropped]])
    expect(button('Save photo').disabled).toBe(false)
  })
})
