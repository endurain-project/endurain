import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useToasts } from '@/composables/useToasts'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRefreshActivitiesMutation } from '@/features/home/composables/useHome'

/**
 * The refresh action of the viewer's linked integrations, with its outcome shown as a toast.
 *
 * @returns Whether an integration is linked, whether a refresh is running, and the action itself.
 */
export function useActivityRefresh() {
  const { t } = useI18n()
  const toasts = useToasts()
  const { data: currentUser } = useCurrentUser()
  const mutation = useRefreshActivitiesMutation()

  const canRefresh = computed(
    () => !!currentUser.value?.isStravaLinked || !!currentUser.value?.isGarminConnectLinked,
  )

  /** Pulls fresh activities from the viewer's linked integrations. */
  function refresh(): void {
    mutation.mutate(undefined, {
      onSuccess: () => toasts.success(t('home.refresh.success')),
      onError: () => toasts.error(t('home.refresh.error')),
    })
  }

  return { canRefresh, isRefreshing: mutation.isPending, refresh }
}
