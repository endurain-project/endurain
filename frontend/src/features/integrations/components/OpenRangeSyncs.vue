<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useOpenRangeSyncs } from '@/features/integrations/composables/useIntegrations'
import { rateLimitedUntil } from '@/services/jobStatus'
import { formatMediumDate, formatMediumDateTime } from '@/utils/datetime'

const props = defineProps<{
  /** The provider whose open date-range syncs are shown. */
  provider: 'garminconnect' | 'strava'
  /** The provider's name, as shown to the user. */
  providerName: string
  /** Whether the account is linked; nothing is read while it is not. */
  linked: boolean
  /** Whether the provider's health range syncs are shown too. */
  health: boolean
}>()

const { t, locale } = useI18n()

const { activities, health } = useOpenRangeSyncs(props.provider, {
  enabled: () => props.linked,
  health: props.health,
})

/** One line per open sync: its progress, or the wait for a rate limit and when it continues. */
const lines = computed(() => {
  const waiting = (retryAfter: string) =>
    t('settings.integrations.rangeSyncRateLimited', {
      provider: props.providerName,
      time: formatMediumDateTime(retryAfter, locale.value),
    })
  const activityLines = (activities.data.value ?? []).map((job) => {
    const until = rateLimitedUntil(job)
    return {
      id: job.id,
      text:
        until !== null
          ? waiting(until)
          : t('settings.integrations.rangeSyncActivities', {
              // The window is built in UTC, so a date-only read must not shift into the viewer's zone.
              start: formatMediumDate(job.window_start ?? '', locale.value, 'UTC'),
              end: formatMediumDate(job.window_end ?? '', locale.value, 'UTC'),
            }),
    }
  })
  const healthLines = (health.data.value ?? []).map((job) => {
    const until = rateLimitedUntil(job)
    return {
      id: job.id,
      text:
        until !== null
          ? waiting(until)
          : t('settings.integrations.rangeSyncHealth', {
              // A health range is plain ISO dates; read as UTC so they do not shift into the viewer's zone.
              start: formatMediumDate(job.start_date ?? '', locale.value, 'UTC'),
              end: formatMediumDate(job.end_date ?? '', locale.value, 'UTC'),
            }),
    }
  })
  return [...activityLines, ...healthLines]
})
</script>

<template>
  <ul v-if="lines.length" class="w-full space-y-1" data-testid="open-range-syncs">
    <li v-for="line in lines" :key="line.id" class="text-hint">
      {{ line.text }}
    </li>
  </ul>
</template>
