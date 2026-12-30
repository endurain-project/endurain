<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import type { ActivityType } from '@/features/activities/types'
import type { StreakSettings, StreakTargetUnit } from '@/features/streaks/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useForm } from '@/composables/useForm'
import { useToasts } from '@/composables/useToasts'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isStaleWrite } from '@/services/ifMatch'
import { groupActivityTypes } from '@/features/activities/utils/activityCategories'
import {
  ACTIVITY_TYPE_LABEL_KEYS,
  isActivityType,
  presentActivityType,
  sortActivityTypesByLabel,
} from '@/features/activities/utils/activityType'
import { useUpdateStreakSettingsMutation } from '@/features/streaks/composables/useStreaks'
import { MAX_PER_WEEK } from '@/features/streaks/types'

/** Seeds its form once, so the parent keys it by the settings' version. */
const props = defineProps<{
  /** The stored settings. */
  settings: StreakSettings
}>()

const { t, locale } = useI18n()
const toasts = useToasts()
const updateMutation = useUpdateStreakSettingsMutation()

/** The settings as the form edits them: the types are chosen only when not every type counts. */
interface StreakFormValues {
  enabled: boolean
  targetUnit: StreakTargetUnit
  minPerWeek: number
  countAllTypes: boolean
  activityTypes: ActivityType[]
}

const sections = computed(() =>
  groupActivityTypes(
    sortActivityTypesByLabel(
      Object.keys(ACTIVITY_TYPE_LABEL_KEYS).filter(isActivityType),
      t,
      locale.value,
    ),
  ),
)

const { values, errors, isSubmitting, handleSubmit, setErrors } = useForm<StreakFormValues>({
  initialValues: {
    enabled: props.settings.enabled,
    targetUnit: props.settings.targetUnit,
    minPerWeek: props.settings.minPerWeek,
    countAllTypes: props.settings.activityTypes.length === 0,
    activityTypes: [...props.settings.activityTypes],
  },
  validators: {
    minPerWeek: (value): string | null =>
      !values.enabled || (Number.isInteger(value) && value >= 1 && value <= maxPerWeek.value)
        ? null
        : t('settings.goals.streak.targetInvalid', { max: maxPerWeek.value }),
  },
  onSubmit: submitForm,
})

/** The highest target of the chosen unit. */
const maxPerWeek = computed(() => MAX_PER_WEEK[values.targetUnit])

/** Says that a type is needed, until one is chosen. */
const typesError = computed(() =>
  values.activityTypes.length === 0 ? errors.value.activityTypes : undefined,
)

/**
 * Adds a type to the ones that count, or takes it out.
 *
 * @param type - The activity type that was switched.
 * @param isOn - Whether it counts.
 */
function toggleType(type: ActivityType, isOn: boolean): void {
  const others = values.activityTypes.filter((chosen) => chosen !== type)
  values.activityTypes = isOn ? [...others, type] : others
}

/**
 * Saves the settings, surfacing the outcome as a toast or beside the field it concerns.
 *
 * @param form - The form values.
 */
async function submitForm(form: StreakFormValues): Promise<void> {
  if (form.enabled && !form.countAllTypes && form.activityTypes.length === 0) {
    setErrors({ activityTypes: t('settings.goals.streak.typesRequired') })
    return
  }
  try {
    // Turning the streak off keeps the stored target and types, as their fields are not shown.
    await updateMutation.mutateAsync(
      form.enabled
        ? {
            enabled: true,
            targetUnit: form.targetUnit,
            minPerWeek: form.minPerWeek,
            activityTypes: form.countAllTypes ? [] : form.activityTypes,
            version: props.settings.version,
          }
        : { ...props.settings, enabled: false },
    )
    toasts.success(t('settings.goals.streak.saveSuccess'))
  } catch (error) {
    if (applyServerFieldErrors(error, setErrors, t, ['minPerWeek'])) {
      return
    }
    toasts.error(isStaleWrite(error) ? t('app.staleError') : t('settings.goals.streak.saveError'))
  }
}
</script>

<template>
  <Card
    class="flex flex-col gap-3"
    as="form"
    novalidate
    data-testid="streak-settings"
    @submit.prevent="handleSubmit"
  >
    <div class="flex flex-col gap-1">
      <h2 class="text-card-heading">{{ t('settings.goals.streak.title') }}</h2>
      <p class="text-body">{{ t('settings.goals.streak.subtitle') }}</p>
    </div>

    <Switch v-model="values.enabled" :disabled="isSubmitting">
      {{ t('settings.goals.streak.enabled') }}
    </Switch>

    <template v-if="values.enabled">
      <FormField class="sm:max-w-xs" :label="t('settings.goals.streak.targetUnit')" required>
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.targetUnit" :disabled="isSubmitting">
            <option value="days">{{ t('settings.goals.streak.days.label') }}</option>
            <option value="activities">{{ t('settings.goals.streak.activities.label') }}</option>
          </Select>
        </template>
      </FormField>

      <FormField
        class="sm:max-w-xs"
        :label="t(`settings.goals.streak.${values.targetUnit}.perWeek`)"
        :hint="t(`settings.goals.streak.${values.targetUnit}.hint`)"
        :error="errors.minPerWeek"
        required
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model.number="values.minPerWeek"
            :class="inputFieldClass"
            type="number"
            inputmode="numeric"
            min="1"
            :max="maxPerWeek"
            step="1"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="isSubmitting"
          />
        </template>
      </FormField>

      <Switch v-model="values.countAllTypes" :disabled="isSubmitting">
        {{ t('settings.goals.streak.allTypes') }}
      </Switch>

      <fieldset
        v-if="!values.countAllTypes"
        class="flex flex-col gap-2 rounded-input border border-border p-3"
      >
        <legend class="px-1 text-meta font-medium text-foreground">
          {{ t('settings.goals.streak.typesLegend', { count: values.activityTypes.length }) }}
        </legend>
        <div class="flex max-h-80 flex-col gap-3 overflow-y-auto">
          <div
            v-for="section in sections"
            :key="section.labelKey"
            role="group"
            :aria-label="t(section.labelKey)"
          >
            <p class="text-caption" aria-hidden="true">{{ t(section.labelKey) }}</p>
            <div class="grid grid-cols-1 gap-x-6 sm:grid-cols-2 lg:grid-cols-3">
              <Switch
                v-for="type in section.types"
                :key="type"
                :model-value="values.activityTypes.includes(type)"
                :disabled="isSubmitting"
                @update:model-value="(isOn) => toggleType(type, isOn)"
              >
                {{ t(presentActivityType(type).labelKey) }}
              </Switch>
            </div>
          </div>
        </div>
        <p v-if="typesError" class="text-field-error" role="alert">{{ typesError }}</p>
      </fieldset>
    </template>

    <div>
      <Button type="submit" class="w-full sm:w-auto" :disabled="isSubmitting">
        <LoaderCircle v-if="isSubmitting" class="size-4 animate-spin" aria-hidden="true" />
        {{ isSubmitting ? t('settings.goals.streak.saving') : t('settings.goals.streak.save') }}
      </Button>
    </div>
  </Card>
</template>
