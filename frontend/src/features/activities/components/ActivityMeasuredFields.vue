<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { MeasuredErrors, MeasuredFormValues } from '@/features/activities/utils/manualEntry'

import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { distanceUnitLabel } from '@/features/activities/utils/format'

const props = defineProps<{
  /** The sport, which decides the distance unit (metres or yards for a swim, else kilometres or miles). */
  activityType: ActivityType
  units: Units
  /** IANA timezone the start is a wall clock in, named under the start fields. */
  timeZone: string
  /** The message key of each failing field. */
  errors: MeasuredErrors
  disabled?: boolean
}>()

/** What an activity measured, as the inputs hold it. */
const values = defineModel<MeasuredFormValues>({ required: true })

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

const distanceUnit = computed(() => unitLabel(distanceUnitLabel(props.activityType, props.units)))
const elevationUnit = computed(() => unitLabel(props.units === 'imperial' ? 'ft' : 'm'))
const caloriesUnit = computed(() => unitLabel('kcal'))

/**
 * Writes an input's text into the form, so every value stays a string whatever the input type.
 *
 * @param field - The form value the input holds.
 * @param event - The input event.
 */
function write(field: keyof MeasuredFormValues, event: Event): void {
  values.value = { ...values.value, [field]: (event.target as HTMLInputElement).value }
}

/**
 * Translates a failing field's message key.
 *
 * @param key - The message key, or `undefined` when the field is valid.
 * @returns The message, or `undefined`.
 */
function message(key: string | undefined): string | undefined {
  return key === undefined ? undefined : t(key)
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <fieldset class="flex flex-col gap-1">
      <legend class="text-meta font-medium text-foreground">
        {{ t('activities.measured.start') }}
        <span class="text-destructive" aria-hidden="true">*</span>
      </legend>
      <FormField
        :error="message(errors.start)"
        :hint="t('activities.measured.timeZoneHint', { timeZone })"
      >
        <template #default="{ describedBy, invalid }">
          <div class="grid grid-cols-2 gap-2">
            <input
              type="date"
              :class="inputFieldClass"
              :value="values.date"
              :aria-label="t('activities.measured.startDate')"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              :disabled="disabled"
              required
              @input="write('date', $event)"
            />
            <input
              type="time"
              :class="inputFieldClass"
              :value="values.time"
              :aria-label="t('activities.measured.startTime')"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              :disabled="disabled"
              required
              @input="write('time', $event)"
            />
          </div>
        </template>
      </FormField>
    </fieldset>

    <fieldset class="flex flex-col gap-1">
      <legend class="text-meta font-medium text-foreground">
        {{ t('activities.measured.duration') }}
        <span class="text-destructive" aria-hidden="true">*</span>
      </legend>
      <FormField :error="message(errors.duration)">
        <template #default="{ describedBy, invalid }">
          <div class="grid grid-cols-3 gap-2">
            <div class="flex items-center gap-1.5">
              <input
                type="number"
                min="0"
                step="1"
                inputmode="numeric"
                :class="[inputFieldClass, 'w-full min-w-0']"
                :value="values.hours"
                :aria-label="t('activities.measured.hours')"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                :disabled="disabled"
                @input="write('hours', $event)"
              />
              <span class="text-hint" aria-hidden="true">{{
                t('activities.measured.hoursShort')
              }}</span>
            </div>
            <div class="flex items-center gap-1.5">
              <input
                type="number"
                min="0"
                step="1"
                inputmode="numeric"
                :class="[inputFieldClass, 'w-full min-w-0']"
                :value="values.minutes"
                :aria-label="t('activities.measured.minutes')"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                :disabled="disabled"
                @input="write('minutes', $event)"
              />
              <span class="text-hint" aria-hidden="true">{{
                t('activities.measured.minutesShort')
              }}</span>
            </div>
            <div class="flex items-center gap-1.5">
              <input
                type="number"
                min="0"
                step="1"
                inputmode="numeric"
                :class="[inputFieldClass, 'w-full min-w-0']"
                :value="values.seconds"
                :aria-label="t('activities.measured.seconds')"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                :disabled="disabled"
                @input="write('seconds', $event)"
              />
              <span class="text-hint" aria-hidden="true">{{
                t('activities.measured.secondsShort')
              }}</span>
            </div>
          </div>
        </template>
      </FormField>
    </fieldset>

    <FormField
      :label="t('activities.measured.distance', { unit: distanceUnit })"
      :error="message(errors.distance)"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <input
          :id="fieldId"
          type="number"
          min="0"
          step="any"
          inputmode="decimal"
          :class="inputFieldClass"
          :value="values.distance"
          :aria-describedby="describedBy"
          :aria-invalid="invalid"
          :disabled="disabled"
          @input="write('distance', $event)"
        />
      </template>
    </FormField>

    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <FormField
        :label="t('activities.measured.elevation', { unit: elevationUnit })"
        :error="message(errors.elevation)"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            type="number"
            min="0"
            step="any"
            inputmode="decimal"
            :class="inputFieldClass"
            :value="values.elevation"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="disabled"
            @input="write('elevation', $event)"
          />
        </template>
      </FormField>

      <FormField
        :label="t('activities.measured.calories', { unit: caloriesUnit })"
        :error="message(errors.calories)"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            type="number"
            min="0"
            step="1"
            inputmode="numeric"
            :class="inputFieldClass"
            :value="values.calories"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="disabled"
            @input="write('calories', $event)"
          />
        </template>
      </FormField>
    </div>
  </div>
</template>
