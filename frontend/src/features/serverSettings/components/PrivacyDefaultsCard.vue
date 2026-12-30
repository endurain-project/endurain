<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { ActivityVisibility, ServerSettingsFormValues } from '@/features/serverSettings/types'

import { Card } from '@/components/ui/card'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useServerSettingsFormContext } from '@/features/serverSettings/composables/useServerSettingsForm'

const { t } = useI18n()
const { values, isSubmitting } = useServerSettingsFormContext()

const VISIBILITY_OPTIONS: { value: ActivityVisibility; labelKey: string }[] = [
  { value: 'public', labelKey: 'settings.profile.privacy.visibilityPublic' },
  { value: 'followers', labelKey: 'settings.profile.privacy.visibilityFollowers' },
  { value: 'private', labelKey: 'settings.profile.privacy.visibilityPrivate' },
]

/** The per-field hide defaults, in the order of the user's own privacy card and with its labels. */
const HIDE_FIELDS: {
  key: Extract<keyof ServerSettingsFormValues, `defaultHide${string}`>
  setting: string
  labelKey: string
}[] = [
  {
    key: 'defaultHideActivityStartTime',
    setting: 'privacy-default-hide-start-time',
    labelKey: 'settings.profile.privacy.hideStartTime',
  },
  {
    key: 'defaultHideActivityLocation',
    setting: 'privacy-default-hide-location',
    labelKey: 'settings.profile.privacy.hideLocation',
  },
  {
    key: 'defaultHideActivityMap',
    setting: 'privacy-default-hide-map',
    labelKey: 'settings.profile.privacy.hideMap',
  },
  {
    key: 'defaultHideActivityHr',
    setting: 'privacy-default-hide-hr',
    labelKey: 'settings.profile.privacy.hideHr',
  },
  {
    key: 'defaultHideActivityPower',
    setting: 'privacy-default-hide-power',
    labelKey: 'settings.profile.privacy.hidePower',
  },
  {
    key: 'defaultHideActivityCadence',
    setting: 'privacy-default-hide-cadence',
    labelKey: 'settings.profile.privacy.hideCadence',
  },
  {
    key: 'defaultHideActivityElevation',
    setting: 'privacy-default-hide-elevation',
    labelKey: 'settings.profile.privacy.hideElevation',
  },
  {
    key: 'defaultHideActivitySpeed',
    setting: 'privacy-default-hide-speed',
    labelKey: 'settings.profile.privacy.hideSpeed',
  },
  {
    key: 'defaultHideActivityPace',
    setting: 'privacy-default-hide-pace',
    labelKey: 'settings.profile.privacy.hidePace',
  },
  {
    key: 'defaultHideActivityLaps',
    setting: 'privacy-default-hide-laps',
    labelKey: 'settings.profile.privacy.hideLaps',
  },
  {
    key: 'defaultHideActivityWorkoutSetsSteps',
    setting: 'privacy-default-hide-workout-sets-steps',
    labelKey: 'settings.profile.privacy.hideWorkoutSetsSteps',
  },
  {
    key: 'defaultHideActivityGear',
    setting: 'privacy-default-hide-gear',
    labelKey: 'settings.profile.privacy.hideGear',
  },
  {
    key: 'defaultHideActivityPhotos',
    setting: 'privacy-default-hide-photos',
    labelKey: 'settings.profile.privacy.hidePhotos',
  },
  {
    key: 'defaultHideActivityCalories',
    setting: 'privacy-default-hide-calories',
    labelKey: 'settings.profile.privacy.hideCalories',
  },
]
</script>

<template>
  <Card class="flex flex-col gap-3" data-setting="section-privacy-defaults">
    <div class="flex flex-col gap-1">
      <h2 class="text-card-heading">{{ t('settings.server.privacyDefaults.title') }}</h2>
      <p class="text-body">{{ t('settings.server.privacyDefaults.subtitle') }}</p>
    </div>

    <FormField
      class="sm:max-w-xs"
      data-setting="privacy-default-visibility"
      :label="t('settings.profile.privacy.defaultVisibility')"
    >
      <template #default="{ fieldId }">
        <Select :id="fieldId" v-model="values.defaultActivityVisibility" :disabled="isSubmitting">
          <option v-for="option in VISIBILITY_OPTIONS" :key="option.value" :value="option.value">
            {{ t(option.labelKey) }}
          </option>
        </Select>
      </template>
    </FormField>

    <fieldset>
      <legend class="mb-1 text-meta font-medium text-foreground">
        {{ t('settings.profile.privacy.hideTitle') }}
      </legend>
      <div class="grid grid-cols-1 gap-x-6 sm:grid-cols-2">
        <Switch
          v-for="field in HIDE_FIELDS"
          :key="field.key"
          v-model="values[field.key]"
          :data-setting="field.setting"
          :disabled="isSubmitting"
        >
          {{ t(field.labelKey) }}
        </Switch>
      </div>
    </fieldset>

    <Switch
      v-model="values.defaultDiscoverable"
      data-setting="privacy-default-discoverable"
      :disabled="isSubmitting"
    >
      {{ t('settings.profile.privacy.discoverable') }}
    </Switch>

    <Switch
      v-model="values.defaultGoalCompletionsShared"
      data-setting="privacy-default-goal-completions"
      :disabled="isSubmitting"
    >
      {{ t('settings.profile.privacy.goalCompletionsShared') }}
    </Switch>

    <Switch
      v-model="values.defaultStreakShared"
      data-setting="privacy-default-streak"
      :disabled="isSubmitting"
    >
      {{ t('settings.profile.privacy.streakShared') }}
    </Switch>
  </Card>
</template>
