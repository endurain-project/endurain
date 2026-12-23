<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Schemas } from '@/types'
import type { WeightEntry, WeightEntryInput } from '@/features/health/types'
import type { Validator } from '@/utils/validators'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isStaleWrite } from '@/services/ifMatch'
import { isProblem } from '@/services/problems'
import { todayIsoDate } from '@/utils/datetime'
import { toNumberOrNull } from '@/utils/number'
import { baseValueUnlessEdited, kgToLbs, lbsToKg } from '@/utils/units'
import { compose, required } from '@/utils/validators'
import {
  useCreateWeightEntryMutation,
  useUpdateWeightEntryMutation,
} from '@/features/health/composables/useHealth'

const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** The weight entry being edited, or `null`/absent when logging a new one. */
    entry?: WeightEntry | null
    /** The measurement system used to present body mass (kg or lb). */
    weightUnits: Schemas['Units']
  }>(),
  { entry: null },
)

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

const createMutation = useCreateWeightEntryMutation()
const updateMutation = useUpdateWeightEntryMutation()

/** Form shape: numeric fields are kept as strings and parsed at submit. */
interface WeightFormValues {
  date: string
  weight: string
  bodyFat: string
  bodyWater: string
  boneMass: string
  muscleMass: string
}

/** Rejects non-numeric or non-positive input (runs after `required`). */
function positiveNumber(message: string): Validator<string> {
  return (value) => {
    const parsed = toNumberOrNull(value)
    return parsed === null || parsed <= 0 ? message : null
  }
}

/** The pristine values used for "add" and as the reset baseline. */
function defaultValues(): WeightFormValues {
  return {
    date: todayIsoDate(),
    weight: '',
    bodyFat: '',
    bodyWater: '',
    boneMass: '',
    muscleMass: '',
  }
}

/** Renders a stored kg mass in the viewer's units for the form input. */
function displayMassFromKg(kg: number | null): string {
  if (kg === null) {
    return ''
  }
  const value = props.weightUnits === 'imperial' ? kgToLbs(kg) : kg
  return String(Math.round(value * 100) / 100)
}

/** Converts a validated display-unit mass back to kilograms for the wire. A typed `type=number` value is a number. */
function massToKg(raw: string | number): number {
  const value = toNumberOrNull(raw) ?? 0
  const kg = props.weightUnits === 'imperial' ? lbsToKg(value) : value
  return Math.round(kg * 1000) / 1000
}

/** Converts a mass field to kilograms, keeping the stored value when the field was not edited. */
function massToKgUnlessEdited(raw: string | number, stored: number | null | undefined): number {
  return baseValueUnlessEdited(raw, displayMassFromKg(stored ?? null), stored, massToKg)
}

/** Like {@link massToKgUnlessEdited}, but a blank optional field stays `null` instead of becoming 0 kg. */
function optionalMassToKg(raw: string | number, stored: number | null | undefined): number | null {
  return toNumberOrNull(raw) === null ? null : massToKgUnlessEdited(raw, stored)
}

/** Converts the string-based form values into the clean {@link WeightEntryInput}. */
function buildInput(values: WeightFormValues): WeightEntryInput {
  return {
    date: values.date || null,
    weightKg: massToKgUnlessEdited(values.weight, props.entry?.weightKg),
    bodyFatPct: toNumberOrNull(values.bodyFat),
    bodyWaterPct: toNumberOrNull(values.bodyWater),
    boneMassKg: optionalMassToKg(values.boneMass, props.entry?.boneMassKg),
    muscleMassKg: optionalMassToKg(values.muscleMass, props.entry?.muscleMassKg),
  }
}

/**
 * Persists the entry, emitting the outcome to the parent and closing on success.
 * Backend failures are mapped to a toast message rather than thrown, so the
 * dialog stays open for correction.
 *
 * @param values - The validated form values.
 */
async function submitForm(values: WeightFormValues): Promise<void> {
  // Nothing changed: skip the request and just close.
  if (props.entry && !isDirty.value) {
    open.value = false
    return
  }
  const input = buildInput(values)
  try {
    if (props.entry) {
      await updateMutation.mutateAsync({
        id: props.entry.id,
        version: props.entry.version,
        input,
      })
      emit('success', t('health.weight.form.updateSuccess'))
    } else {
      await createMutation.mutateAsync(input)
      emit('success', t('health.weight.form.createSuccess'))
    }
    open.value = false
  } catch (error) {
    if (applyServerFieldErrors(error, setErrors, t, FORM_KEYS)) {
      return
    }
    if (isStaleWrite(error)) {
      open.value = false
      emit('error', t('app.staleError'))
    } else if (isProblem(error, 'conflict')) {
      emit('error', t('health.sources.dateTaken'))
    } else {
      emit('error', t('health.weight.form.saveError'))
    }
  }
}

const FORM_KEYS = ['date', 'weight', 'bodyFat', 'bodyWater', 'boneMass', 'muscleMass'] as const

const {
  values,
  errors,
  isValid,
  isSubmitting,
  handleSubmit,
  handleBlur,
  reset,
  isDirty,
  markPristine,
  setErrors,
} = useForm<WeightFormValues>({
  initialValues: defaultValues(),
  validators: {
    date: required<string>(t('health.weight.form.dateRequired')),
    weight: compose(
      required<string>(t('health.weight.form.weightRequired')),
      positiveNumber(t('health.weight.form.weightInvalid')),
    ),
  },
  onSubmit: submitForm,
})

const isEditing = computed(() => props.entry !== null)
const dialogTitle = computed(() =>
  isEditing.value ? t('health.weight.form.editTitle') : t('health.weight.form.addTitle'),
)
const massUnitLabel = computed(() => unitLabel(props.weightUnits === 'imperial' ? 'lb' : 'kg'))
const weightLabel = computed(() => `${t('health.weight.form.weight')} (${massUnitLabel.value})`)
const boneMassLabel = computed(() => `${t('health.weight.form.boneMass')} (${massUnitLabel.value})`)
const muscleMassLabel = computed(
  () => `${t('health.weight.form.muscleMass')} (${massUnitLabel.value})`,
)

const compositionFields = ['bodyFat', 'bodyWater', 'boneMass', 'muscleMass'] as const

const compositionOpen = ref(false)

/** Mirrors a native `<details>` toggle into `compositionOpen` so the user's choice sticks. */
function onCompositionToggle(event: Event): void {
  compositionOpen.value = (event.target as HTMLDetailsElement).open
}

// An error on a hidden body-composition field opens its section.
watch(
  () => compositionFields.some((field) => errors.value[field]),
  (hasError) => {
    if (hasError) {
      compositionOpen.value = true
    }
  },
)

/** Seeds the form from the entry being edited, or pristine defaults for "add". */
function populate(): void {
  reset()
  compositionOpen.value = false
  const entry = props.entry
  if (!entry) {
    values.date = todayIsoDate()
    return
  }
  values.date = entry.date
  values.weight = displayMassFromKg(entry.weightKg)
  values.bodyFat = entry.bodyFatPct !== null ? String(entry.bodyFatPct) : ''
  values.bodyWater = entry.bodyWaterPct !== null ? String(entry.bodyWaterPct) : ''
  values.boneMass = displayMassFromKg(entry.boneMassKg)
  values.muscleMass = displayMassFromKg(entry.muscleMassKg)
  markPristine()
}

// Re-seed each time the dialog opens; the parent sets `entry` before opening.
watch(open, (isOpen) => {
  if (isOpen) {
    populate()
  }
})
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="dialogTitle"
    :description="t('health.weight.form.description')"
    :submit-label="isEditing ? t('health.weight.form.save') : t('health.weight.form.create')"
    :cancel-label="t('health.weight.form.cancel')"
    :close-label="t('health.weight.form.close')"
    :submitting="isSubmitting"
    :can-submit="isValid"
    @submit="handleSubmit"
  >
    <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
      <FormField :label="t('health.weight.form.date')" :error="errors.date" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.date"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="date"
            :max="todayIsoDate()"
            :disabled="isSubmitting"
            @blur="handleBlur('date')"
          />
        </template>
      </FormField>

      <FormField :label="weightLabel" :error="errors.weight" :placeholder="weightLabel" required>
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <input
            :id="fieldId"
            v-model="values.weight"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :placeholder="placeholder"
            type="number"
            min="0"
            step="0.1"
            inputmode="decimal"
            :disabled="isSubmitting"
            @blur="handleBlur('weight')"
          />
        </template>
      </FormField>
    </div>

    <details
      class="mt-2 rounded-input border border-border px-3 py-2"
      :open="compositionOpen"
      @toggle="onCompositionToggle"
    >
      <summary class="cursor-pointer text-caption select-none">
        {{ t('health.weight.form.bodyComposition') }}
      </summary>
      <div class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <FormField
          :label="t('health.weight.form.bodyFat')"
          :error="errors.bodyFat"
          :placeholder="t('health.weight.form.bodyFat')"
        >
          <template #default="{ fieldId, placeholder }">
            <input
              :id="fieldId"
              v-model="values.bodyFat"
              :class="inputFieldClass"
              :placeholder="placeholder"
              type="number"
              min="0"
              max="100"
              step="0.1"
              inputmode="decimal"
              :disabled="isSubmitting"
            />
          </template>
        </FormField>

        <FormField
          :label="t('health.weight.form.bodyWater')"
          :error="errors.bodyWater"
          :placeholder="t('health.weight.form.bodyWater')"
        >
          <template #default="{ fieldId, placeholder }">
            <input
              :id="fieldId"
              v-model="values.bodyWater"
              :class="inputFieldClass"
              :placeholder="placeholder"
              type="number"
              min="0"
              max="100"
              step="0.1"
              inputmode="decimal"
              :disabled="isSubmitting"
            />
          </template>
        </FormField>

        <FormField :label="boneMassLabel" :error="errors.boneMass" :placeholder="boneMassLabel">
          <template #default="{ fieldId, placeholder }">
            <input
              :id="fieldId"
              v-model="values.boneMass"
              :class="inputFieldClass"
              :placeholder="placeholder"
              type="number"
              min="0"
              step="0.1"
              inputmode="decimal"
              :disabled="isSubmitting"
            />
          </template>
        </FormField>

        <FormField
          :label="muscleMassLabel"
          :error="errors.muscleMass"
          :placeholder="muscleMassLabel"
        >
          <template #default="{ fieldId, placeholder }">
            <input
              :id="fieldId"
              v-model="values.muscleMass"
              :class="inputFieldClass"
              :placeholder="placeholder"
              type="number"
              min="0"
              step="0.1"
              inputmode="decimal"
              :disabled="isSubmitting"
            />
          </template>
        </FormField>
      </div>
    </details>
  </FormDialog>
</template>
