<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { TrainingSport } from '@/features/training/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { HEART_RATE_FIRST_SPORTS } from '@/features/training/constants'
import {
  useTrainingLoadSettingsQuery,
  useUpdateTrainingLoadSettingsMutation,
} from '@/features/training/composables/useTrainingLoad'

const { t } = useI18n()
const toasts = useToasts()
const settingsQuery = useTrainingLoadSettingsQuery()
const updateMutation = useUpdateTrainingLoadSettingsMutation()

const settings = computed(() => settingsQuery.data.value)

// A save in progress shows what it sends; a refused one falls back to the stored sports, which puts the switch back.
const heartRateFirstSports = computed(() => {
  const shown = updateMutation.isPending.value ? updateMutation.variables.value : settings.value
  return shown?.heartRateFirstSports ?? []
})

/**
 * Saves the sports measured by heart rate first, with one sport added or removed.
 *
 * @param sport - The sport that was switched.
 * @param isOn - Whether heart rate comes first for it.
 */
function toggleSport(sport: TrainingSport, isOn: boolean): void {
  if (!settings.value) {
    return
  }
  const others = settings.value.heartRateFirstSports.filter((stored) => stored !== sport)
  updateMutation.mutate(
    {
      heartRateFirstSports: isOn ? [...others, sport] : others,
      version: settings.value.version,
    },
    {
      onError: (error) => {
        toasts.error(
          isStaleWrite(error) ? t('app.staleError') : t('training.load.settings.saveError'),
        )
      },
    },
  )
}
</script>

<template>
  <Card class="flex flex-col gap-3" data-testid="training-load-settings">
    <div class="flex flex-col gap-1">
      <h3 class="text-card-heading">{{ t('training.load.settings.title') }}</h3>
      <p class="text-body">{{ t('training.load.settings.description') }}</p>
    </div>

    <div
      v-if="settings"
      class="grid grid-cols-1 gap-x-6 sm:grid-cols-2 lg:grid-cols-3"
      role="group"
      :aria-label="t('training.load.settings.title')"
    >
      <Switch
        v-for="sport in HEART_RATE_FIRST_SPORTS"
        :key="sport"
        :model-value="heartRateFirstSports.includes(sport)"
        :disabled="updateMutation.isPending.value"
        @update:model-value="(isOn) => toggleSport(sport, isOn)"
      >
        {{ t(`training.sports.${sport}`) }}
      </Switch>
    </div>
    <ErrorState
      v-else-if="settingsQuery.isError.value"
      :title="t('training.load.settings.loadError')"
    >
      <template #action>
        <Button variant="outline" @click="settingsQuery.refetch()">
          {{ t('training.error.retry') }}
        </Button>
      </template>
    </ErrorState>
    <Skeleton v-else class="h-12 rounded-input" aria-busy="true" />
  </Card>
</template>
