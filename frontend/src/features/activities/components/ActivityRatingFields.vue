<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input'
import {
  FEELING_RANGE,
  parseFeeling,
  parseRpe,
  RPE_RANGE,
} from '@/features/activities/utils/manualEntry'

const props = defineProps<{
  /** Whether a save was tried, which is when an input that fails shows it. */
  attempted: boolean
  disabled?: boolean
}>()

/** The perceived effort, as the input holds it; empty for none. */
const rpe = defineModel<string>('rpe', { required: true })
/** The feeling, as the input holds it; empty for none. */
const feeling = defineModel<string>('feeling', { required: true })

const { t } = useI18n()

const rpeError = computed(() =>
  props.attempted && parseRpe(rpe.value) === null
    ? t('activities.ratings.rpeInvalid', RPE_RANGE)
    : undefined,
)
const feelingError = computed(() =>
  props.attempted && parseFeeling(feeling.value) === null
    ? t('activities.ratings.feelingInvalid', FEELING_RANGE)
    : undefined,
)

/**
 * Reads the text of an input, which stays a string whatever the input type (`v-model` turns a number input's into a number).
 *
 * @param event - The input event.
 * @returns The input's text.
 */
function inputText(event: Event): string {
  return (event.target as HTMLInputElement).value
}
</script>

<template>
  <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
    <FormField
      :label="t('activities.ratings.rpe')"
      :hint="t('activities.ratings.rpeHint', RPE_RANGE)"
      :error="rpeError"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <input
          :id="fieldId"
          :value="rpe"
          @input="rpe = inputText($event)"
          type="number"
          :min="RPE_RANGE.min"
          :max="RPE_RANGE.max"
          step="1"
          inputmode="numeric"
          :class="inputFieldClass"
          :aria-describedby="describedBy"
          :aria-invalid="invalid"
          :disabled="disabled"
        />
      </template>
    </FormField>

    <FormField
      :label="t('activities.ratings.feeling')"
      :hint="t('activities.ratings.feelingHint', FEELING_RANGE)"
      :error="feelingError"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <input
          :id="fieldId"
          :value="feeling"
          @input="feeling = inputText($event)"
          type="number"
          :min="FEELING_RANGE.min"
          :max="FEELING_RANGE.max"
          step="1"
          inputmode="numeric"
          :class="inputFieldClass"
          :aria-describedby="describedBy"
          :aria-invalid="invalid"
          :disabled="disabled"
        />
      </template>
    </FormField>
  </div>
</template>
