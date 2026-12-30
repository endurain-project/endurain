<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import StreakSettingsForm from '@/features/goals/components/StreakSettingsForm.vue'
import { ErrorState } from '@/components/ui/error-state'
import { SectionCard } from '@/components/ui/section-card'
import { Skeleton } from '@/components/ui/skeleton'
import { useStreakSettingsQuery } from '@/features/streaks/composables/useStreaks'

const { t } = useI18n()

const settingsQuery = useStreakSettingsQuery()
</script>

<template>
  <SectionCard
    :title="t('settings.goals.streak.title')"
    :description="t('settings.goals.streak.subtitle')"
  >
    <!-- Keyed on the version: a refetch that changes it rebuilds the form, so its If-Match is the one it shows. -->
    <StreakSettingsForm
      v-if="settingsQuery.data.value"
      :key="settingsQuery.data.value.version"
      :settings="settingsQuery.data.value"
    />
    <ErrorState
      v-else-if="settingsQuery.isError.value"
      :title="t('settings.goals.streak.loadError')"
      :retry-label="t('settings.goals.error.retry')"
      @retry="settingsQuery.refetch()"
    />
    <Skeleton v-else class="h-32 rounded-input" aria-busy="true" />
  </SectionCard>
</template>
