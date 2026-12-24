import { storeToRefs } from 'pinia'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'

import type {
  ActivityVisibility,
  PrivacySettings,
  ProfileDetails,
  ProfileEditInput,
} from '@/features/profile/types'
import type { User } from '@/features/auth/types'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { queryKeys } from '@/services/queryKeys'
import { getLocaleForBackendLanguage, loadLocaleMessages, setI18nLocale } from '@/i18n'
import { bumpAvatarCacheToken } from '@/lib/avatarCache'
import { useAuthStore } from '@/features/auth/stores/auth'
import { updateUserActivitiesVisibility } from '@/features/activities/services/activities'
import {
  deleteProfilePhoto,
  fetchAccountLimits,
  fetchProfile,
  updatePrivacySettings,
  updateProfile,
  uploadProfilePhoto,
} from '@/features/profile/services/profile'

/**
 * The authenticated user's full settings profile. Gated on authentication.
 *
 * @returns The TanStack Query result for the profile.
 */
export function useProfileQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.profile.detail(),
    queryFn: ({ signal }) => fetchProfile(signal),
    enabled: isAuthenticated,
  })
}

/**
 * The limits that apply to the authenticated user's account. Gated on authentication.
 *
 * @returns The TanStack Query result for the limits.
 */
export function useAccountLimitsQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.profile.limits(),
    queryFn: ({ signal }) => fetchAccountLimits(signal),
    enabled: isAuthenticated,
  })
}

/**
 * Invalidates the profile detail, the shell's current-user and the admin users
 * caches. Identity and photo edits change the navbar name/avatar (read from
 * `currentUser`) and bump the user row an admin may have cached, so a write
 * must refresh all of them.
 *
 * @param client - The active query client.
 */
function invalidateProfileAndShell(client: ReturnType<typeof useQueryClient>): void {
  void client.invalidateQueries({ queryKey: queryKeys.profile.all() })
  void client.invalidateQueries({ queryKey: queryKeys.currentUser() })
  void client.invalidateQueries({ queryKey: queryKeys.users.all() })
}

/**
 * Invalidates data whose date range depends on the first weekday.
 *
 * @param client - The active query client.
 * @param previous - The current user as cached before the save.
 * @param firstDayOfWeek - Successfully persisted first weekday.
 */
function invalidateWeekDependentQueries(
  client: ReturnType<typeof useQueryClient>,
  previous: User | undefined,
  firstDayOfWeek: ProfileEditInput['firstDayOfWeek'] | undefined,
): void {
  if (firstDayOfWeek === undefined) {
    return
  }
  if (previous?.firstDayOfWeek === firstDayOfWeek) {
    return
  }
  void client.invalidateQueries({ queryKey: queryKeys.activities.all() })
  void client.invalidateQueries({ queryKey: queryKeys.goals.all() })
}

/**
 * Invalidates health data when the height changed, since BMI derives from it.
 *
 * @param client - The active query client.
 * @param previous - The profile as cached before the save, which a read during it may replace.
 * @param height - Successfully persisted height in centimetres, or `null`.
 */
export function invalidateHeightDependentQueries(
  client: ReturnType<typeof useQueryClient>,
  previous: ProfileDetails | undefined,
  height: ProfileEditInput['height'] | undefined,
): void {
  if (height === undefined) {
    return
  }
  if (previous?.height === height) {
    return
  }
  void client.invalidateQueries({ queryKey: queryKeys.health.all() })
}

/**
 * Invalidates the training thresholds and the activities when the birthdate
 * changed, since the estimated max heart rate derives from the age and the
 * activity heart-rate zones derive from that.
 *
 * @param client - The active query client.
 * @param previous - The profile as cached before the save, which a read during it may replace.
 * @param birthdate - Successfully persisted birthdate, or `null`.
 */
function invalidateBirthdateDependentQueries(
  client: ReturnType<typeof useQueryClient>,
  previous: ProfileDetails | undefined,
  birthdate: ProfileEditInput['birthdate'] | undefined,
): void {
  if (birthdate === undefined) {
    return
  }
  if (previous?.birthdate === birthdate) {
    return
  }
  void client.invalidateQueries({ queryKey: queryKeys.training.all() })
  void client.invalidateQueries({ queryKey: queryKeys.activities.all() })
}

/**
 * Switches the interface to a newly saved preferred language, so a profile
 * edit takes effect without a reload.
 *
 * @param previous - The profile as cached before the save.
 * @param language - Successfully persisted language, if the edit sent one.
 */
async function applyChangedLanguage(
  previous: ProfileDetails | undefined,
  language: ProfileEditInput['preferredLanguage'] | undefined,
): Promise<void> {
  const locale = getLocaleForBackendLanguage(language)
  if (!locale || previous?.preferredLanguage === language) {
    return
  }
  await loadLocaleMessages(locale)
  setI18nLocale(locale)
}

/**
 * Profile identity edit mutation. Sends only the fields given, applies a changed
 * language immediately, and invalidates the profile and shell caches.
 *
 * @returns The TanStack Query mutation for updating the profile.
 */
export function useUpdateProfileMutation() {
  const client = useQueryClient()

  return useMutation<
    void,
    Error,
    { input: Partial<ProfileEditInput>; version: number },
    { profile: ProfileDetails | undefined; currentUser: User | undefined }
  >({
    mutationKey: queryKeys.profile.all(),
    mutationFn: ({ input, version }) => updateProfile(input, version),
    // What the save changes is told from the caches as they were before it: a read during it may store its result.
    onMutate: () => ({
      profile: client.getQueryData<ProfileDetails>(queryKeys.profile.detail()),
      currentUser: client.getQueryData<User>(queryKeys.currentUser()),
    }),
    onSuccess: async (_data, { input }, { profile, currentUser }) => {
      invalidateWeekDependentQueries(client, currentUser, input.firstDayOfWeek)
      invalidateHeightDependentQueries(client, profile, input.height)
      invalidateBirthdateDependentQueries(client, profile, input.birthdate)
      await applyChangedLanguage(profile, input.preferredLanguage)
    },
    onSettled: () => invalidateProfileAndShell(client),
  })
}

/**
 * Saves the preferred language to the profile, reading the profile fresh so the
 * write carries its current version. Skips the write when it already matches.
 *
 * @returns An async function taking the language to save.
 */
export function useSavePreferredLanguage() {
  const client = useQueryClient()
  const mutation = useUpdateProfileMutation()

  return async (language: ProfileEditInput['preferredLanguage']): Promise<void> => {
    const profile = await client.fetchQuery({
      queryKey: queryKeys.profile.detail(),
      queryFn: ({ signal }) => fetchProfile(signal),
      staleTime: 0,
    })
    if (profile.preferredLanguage === language) {
      return
    }
    await mutation.mutateAsync({ input: { preferredLanguage: language }, version: profile.version })
  }
}

/**
 * Privacy-settings update mutation. Only the profile cache is affected.
 *
 * @returns The TanStack Query mutation for updating privacy settings.
 */
export function useUpdatePrivacyMutation() {
  return useInvalidatingMutation<void, PrivacySettings>({
    mutationKey: queryKeys.profile.all(),
    mutationFn: (privacy) => updatePrivacySettings(privacy),
  })
}

/**
 * Existing-activities visibility mutation. Invalidates the activities domain so
 * lists, feeds, summaries, and detail views refetch the updated visibility.
 *
 * @returns The TanStack Query mutation for bulk-updating activity visibility.
 */
export function useUpdateExistingActivitiesVisibilityMutation() {
  return useInvalidatingMutation<void, ActivityVisibility>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: (visibility) => updateUserActivitiesVisibility(visibility),
  })
}

/**
 * Profile-photo upload mutation. Invalidates the profile and shell caches so
 * the avatar refreshes everywhere.
 *
 * @returns The TanStack Query mutation for uploading the profile photo.
 */
export function useUploadProfilePhotoMutation() {
  const client = useQueryClient()

  return useMutation<void, Error, File>({
    mutationKey: queryKeys.profile.all(),
    mutationFn: (file) => uploadProfilePhoto(file),
    // Bust the avatar cache before the refetch so the new photo (served from
    // the same stable path) actually re-fetches instead of using the cache.
    onSuccess: () => bumpAvatarCacheToken(),
    onSettled: () => invalidateProfileAndShell(client),
  })
}

/**
 * Profile-photo deletion mutation. Invalidates the same caches as the upload.
 *
 * @returns The TanStack Query mutation for removing the profile photo.
 */
export function useDeleteProfilePhotoMutation() {
  const client = useQueryClient()

  return useMutation<void, Error, void>({
    mutationKey: queryKeys.profile.all(),
    mutationFn: () => deleteProfilePhoto(),
    onSettled: () => invalidateProfileAndShell(client),
  })
}
