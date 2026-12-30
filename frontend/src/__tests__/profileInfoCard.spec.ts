import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { mount } from '@vue/test-utils'

import type { ProfileDetails } from '@/features/auth/types'

import i18n from '@/i18n'
import PhotoCropDialog from '@/components/PhotoCropDialog.vue'
import ProfileInfoCard from '@/features/profile/components/ProfileInfoCard.vue'
import { userUuid } from './fixtures/activity'

const mocks = vi.hoisted(() => ({
  upload: vi.fn<(file: File, options: { onSuccess: () => void }) => void>(),
  toastError: vi.fn<(message: string) => void>(),
}))

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: vi.fn<(message: string) => void>(),
    error: mocks.toastError,
  }),
}))
vi.mock('@/features/profile/composables/useProfile', () => ({
  useUpdateProfileMutation: () => ({
    mutate: vi.fn<(...args: unknown[]) => void>(),
    isPending: ref(false),
  }),
  useUploadProfilePhotoMutation: () => ({
    mutate: mocks.upload,
    isPending: ref(false),
  }),
  useDeleteProfilePhotoMutation: () => ({
    mutate: vi.fn<(...args: unknown[]) => void>(),
    isPending: ref(false),
  }),
}))

const mounted: Array<{ unmount: () => void }> = []

/** Builds a full profile for the card, overridable per case. */
function makeProfile(overrides: Partial<ProfileDetails> = {}): ProfileDetails {
  return {
    id: userUuid(1),
    version: 1,
    name: 'Ada Lovelace',
    username: 'ada',
    email: 'ada@example.com',
    pendingEmail: null,
    pendingEmailExpiresAt: null,
    city: 'London',
    birthdate: '1990-01-01',
    gender: 'female',
    units: 'metric',
    weightUnits: null,
    currency: 'euro',
    height: 170,
    preferredLanguage: 'en',
    firstDayOfWeek: 'monday',
    dateFormat: null,
    timeFormat: null,
    timezone: null,
    accessType: 'regular',
    hasLocalPassword: true,
    mfaEnabled: false,
    stravaLinked: false,
    stravaRevokedAt: null,
    stravaDataDeletionAt: null,
    garminLinked: false,
    garminLinkMethod: null,
    photoPath: null,
    avatarUrl: null,
    privacy: {
      version: 1,
      defaultActivityVisibility: 'followers',
      hideStartTime: false,
      hideLocation: false,
      hideMap: false,
      hideHr: false,
      hidePower: false,
      hideCadence: false,
      hideElevation: false,
      hideSpeed: false,
      hidePace: false,
      hideLaps: false,
      hideWorkoutSetsSteps: false,
      hideGear: false,
      hidePhotos: false,
      hideCalories: false,
      discoverable: true,
      goalCompletionsShared: false,
      streakShared: false,
    },
    ...overrides,
  }
}

/** Mounts the card with the edit and photo-confirm dialogs stubbed out. */
function mountCard(profile: ProfileDetails) {
  const wrapper = mount(ProfileInfoCard, {
    props: { profile },
    global: {
      plugins: [i18n],
      stubs: { ProfileFormDialog: true, ConfirmDialog: true, PhotoCropDialog: true },
    },
  })
  mounted.push(wrapper)
  return wrapper
}

/** Reads the value rendered for a field label, or `''` when the row is absent. */
function valueFor(wrapper: ReturnType<typeof mountCard>, label: string): string {
  const row = wrapper.findAll('dl > div').find((node) => node.find('dt').text() === label)
  return row ? row.find('dd').text() : ''
}

/** Picks a file in the card's hidden photo input. */
async function pickFile(wrapper: ReturnType<typeof mountCard>, file: File): Promise<void> {
  const input = wrapper.get('input[type="file"]')
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
}

describe('ProfileInfoCard', () => {
  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    vi.clearAllMocks()
  })

  it('opens the crop dialog on a picked image and uploads the cropped photo', async () => {
    const wrapper = mountCard(makeProfile())
    const picked = new File(['picked'], 'me.jpg', { type: 'image/jpeg' })
    const cropped = new File(['cropped'], 'photo.png', { type: 'image/png' })

    await pickFile(wrapper, picked)
    const dialog = wrapper.getComponent(PhotoCropDialog)
    expect(dialog.props()).toMatchObject({ open: true, file: picked })
    expect(mocks.upload).not.toHaveBeenCalled()

    dialog.vm.$emit('confirm', cropped)
    expect(mocks.upload).toHaveBeenCalledWith(cropped, expect.anything())

    mocks.upload.mock.calls[0]![1].onSuccess()
    await wrapper.vm.$nextTick()
    expect(dialog.props('open')).toBe(false)
  })

  it('refuses a file that is not an image without opening the crop dialog', async () => {
    const wrapper = mountCard(makeProfile())

    await pickFile(wrapper, new File(['notes'], 'notes.txt', { type: 'text/plain' }))

    expect(wrapper.getComponent(PhotoCropDialog).props('open')).toBe(false)
    expect(mocks.toastError).toHaveBeenCalledWith(
      i18n.global.t('settings.profile.photo.invalidType'),
    )
  })

  it('shows the weight units override next to the measurement system', () => {
    const wrapper = mountCard(makeProfile({ units: 'metric', weightUnits: 'imperial' }))
    expect(valueFor(wrapper, 'Units')).toBe('Metric')
    expect(valueFor(wrapper, 'Weight units')).toBe('Pounds (lb)')
  })

  it('shows the height in localized units for each measurement system', () => {
    const metric = mountCard(makeProfile({ units: 'metric', height: 178 }))
    expect(valueFor(metric, 'Height')).toBe('178 cm')

    const imperial = mountCard(makeProfile({ units: 'imperial', height: 178 }))
    expect(valueFor(imperial, 'Height')).toBe('5 ft 10 in')
  })

  it('shows the weight units the units setting implies when no override is set', () => {
    const metric = mountCard(makeProfile({ units: 'metric', weightUnits: null }))
    expect(valueFor(metric, 'Weight units')).toBe('Kilograms (kg)')

    const imperial = mountCard(makeProfile({ units: 'imperial', weightUnits: null }))
    expect(valueFor(imperial, 'Weight units')).toBe('Pounds (lb)')
  })

  it('shows the chosen date and time formats, automatic when unset', () => {
    const unset = mountCard(makeProfile())
    expect(valueFor(unset, 'Date format')).toBe('Follow language')
    expect(valueFor(unset, 'Time format')).toBe('Follow language')

    const chosen = mountCard(makeProfile({ dateFormat: 'iso', timeFormat: '24_hour' }))
    expect(valueFor(chosen, 'Date format')).toBe('2026-12-28')
    expect(valueFor(chosen, 'Time format')).toBe('14:30')
  })
})
