import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import PhotoCropDialog from '@/components/PhotoCropDialog.vue'
import LoginPhotoCard from '@/features/serverSettings/components/LoginPhotoCard.vue'

const mocks = vi.hoisted(() => ({
  upload:
    vi.fn<(file: File, options: { onSuccess: (photo: { version: number }) => void }) => void>(),
  toastError: vi.fn<(message: string) => void>(),
}))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: vi.fn<(message: string) => void>(),
    error: mocks.toastError,
  }),
}))
vi.mock('@/features/serverSettings/composables/useServerSettings', () => ({
  useUploadLoginPhotoMutation: () => ({ mutate: mocks.upload, isPending: ref(false) }),
  useDeleteLoginPhotoMutation: () => ({
    mutate: vi.fn<(...args: unknown[]) => void>(),
    isPending: ref(false),
  }),
}))

const mounted: Array<{ unmount: () => void }> = []

/** Mounts the card with the crop and confirm dialogs stubbed out. */
function mountCard() {
  const wrapper = mount(LoginPhotoCard, {
    props: { loginPhotoSet: true },
    global: { plugins: [i18n], stubs: { ConfirmDialog: true, PhotoCropDialog: true } },
  })
  mounted.push(wrapper)
  return wrapper
}

/** Picks a file in the card's hidden photo input. */
async function pickFile(wrapper: ReturnType<typeof mountCard>, file: File): Promise<void> {
  const input = wrapper.get('input[type="file"]')
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
}

describe('LoginPhotoCard', () => {
  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    vi.clearAllMocks()
  })

  it('accepts JPEG, PNG and WebP images', () => {
    const wrapper = mountCard()

    expect(wrapper.get('input[type="file"]').attributes('accept')).toBe(
      'image/jpeg,image/png,image/webp',
    )
  })

  it('crops a picked image to a square of 1000 pixels and uploads the cropped photo', async () => {
    const wrapper = mountCard()
    const picked = new File(['picked'], 'view.jpg', { type: 'image/jpeg' })
    const cropped = new File(['cropped'], 'photo.png', { type: 'image/png' })

    await pickFile(wrapper, picked)
    const dialog = wrapper.getComponent(PhotoCropDialog)
    expect(dialog.props()).toMatchObject({
      open: true,
      file: picked,
      size: 1000,
      minSize: 1000,
      shape: 'square',
    })
    expect(mocks.upload).not.toHaveBeenCalled()

    dialog.vm.$emit('confirm', cropped)
    expect(mocks.upload).toHaveBeenCalledWith(cropped, expect.anything())

    mocks.upload.mock.calls[0]![1].onSuccess({ version: 4 })
    await wrapper.vm.$nextTick()
    expect(dialog.props('open')).toBe(false)
    expect(wrapper.get('img').attributes('src')).toContain('?v=4')
  })

  it('refuses a file that is not an image without opening the crop dialog', async () => {
    const wrapper = mountCard()

    await pickFile(wrapper, new File(['notes'], 'notes.txt', { type: 'text/plain' }))

    expect(wrapper.getComponent(PhotoCropDialog).props('open')).toBe(false)
    expect(mocks.toastError).toHaveBeenCalledWith(
      i18n.global.t('settings.server.photo.invalidType'),
    )
  })
})
