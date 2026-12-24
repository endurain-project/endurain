<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Threshold, ThresholdMetric, TrainingSport } from '@/features/training/types'
import type { Schemas } from '@/types'

import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isStaleWrite } from '@/services/ifMatch'
import { isProblem } from '@/services/problems'
import { todayIsoDate } from '@/utils/datetime'
import { toNumberOrNull } from '@/utils/number'
import { baseValueUnlessEdited } from '@/utils/units'
import { formatPaceClock } from '@/features/activities/utils/format'
import { ALLOWED_SPORTS, THRESHOLD_METRICS, VALUE_BOUNDS } from '@/features/training/constants'
import {
  displaySecondsToStoredPace,
  isPaceMetric,
  paceUnitFor,
  parsePaceClock,
  storedPaceToDisplaySeconds,
} from '@/features/training/utils/thresholdFormat'
import {
  useCreateThresholdMutation,
  useUpdateThresholdMutation,
} from '@/features/training/composables/useThresholds'

const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** The value being edited, or `null`/absent when adding a new one. */
    threshold?: Threshold | null
    /** The metric preset when adding from a card, or `null`/absent for the first metric. */
    metric?: ThresholdMetric | null
    /** The viewer's measurement system, used for the pace fields. */
    units: Schemas['Units']
  }>(),
  { threshold: null, metric: null },
)

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

const createMutation = useCreateThresholdMutation()
const updateMutation = useUpdateThresholdMutation()

/** Form shape: the sport is `''` for all sports and the value is parsed at submit. */
interface ThresholdFormValues {
  metric: ThresholdMetric
  sport: TrainingSport | ''
  value: string
  effectiveFrom: string
}

/** The pristine values used for "add" and as the reset baseline. */
function defaultValues(): ThresholdFormValues {
  return { metric: 'max_hr', sport: '', value: '', effectiveFrom: todayIsoDate() }
}

const FORM_KEYS = ['metric', 'sport', 'value', 'effectiveFrom'] as const

const isEditing = computed(() => props.threshold !== null)
const dialogTitle = computed(() =>
  isEditing.value ? t('training.form.editTitle') : t('training.form.addTitle'),
)

/** The sports the selected metric may have; `null` is "all sports". */
const sportOptions = computed(() => ALLOWED_SPORTS[values.metric])

/** Resting heart rate does not depend on the sport, so it has nothing to choose. */
const showSport = computed(() => values.metric !== 'resting_hr')

/** How a pace is shown and typed, for the selected metric; `null` for a non-pace metric. */
const paceUnit = computed(() =>
  isPaceMetric(values.metric) ? paceUnitFor(values.metric, props.units) : null,
)

/** The pace text the value field is seeded with from the edited row. */
function seededPace(): string {
  const row = props.threshold
  if (!row || !isPaceMetric(row.metric)) {
    return ''
  }
  const unit = paceUnitFor(row.metric, props.units)
  return formatPaceClock(storedPaceToDisplaySeconds(row.metric, row.value, unit))
}

/**
 * Resolves the typed value into the metric's stored unit.
 *
 * @param current - The current form values.
 * @returns The stored value, or `null` when the field is blank or malformed.
 */
function storedValue(current: ThresholdFormValues): number | null {
  if (isPaceMetric(current.metric) && paceUnit.value) {
    const metric = current.metric
    const unit = paceUnit.value
    const seconds = parsePaceClock(current.value)
    if (seconds === null) {
      return null
    }
    return baseValueUnlessEdited(current.value, seededPace(), props.threshold?.value, () =>
      displaySecondsToStoredPace(metric, seconds, unit),
    )
  }
  const parsed = toNumberOrNull(current.value)
  return parsed !== null && Number.isInteger(parsed) ? parsed : null
}

/** What helps with the value: the pace format, or the critical power a running FTP stands for. */
const valueHint = computed(() => {
  if (paceUnit.value) {
    return t('training.form.paceFormat')
  }
  return values.metric === 'ftp' && values.sport === 'run'
    ? t('training.form.criticalPowerHint')
    : undefined
})

/** The bounds of the selected metric as the field shows them, for the error text. */
const boundsText = computed(() => {
  const [min, max] = VALUE_BOUNDS[values.metric]
  if (isPaceMetric(values.metric) && paceUnit.value) {
    const metric = values.metric
    const unit = paceUnit.value
    return {
      min: formatPaceClock(storedPaceToDisplaySeconds(metric, min, unit)),
      max: formatPaceClock(storedPaceToDisplaySeconds(metric, max, unit)),
    }
  }
  return { min: String(min), max: String(max) }
})

/** Whether a stored value is inside the selected metric's bounds. */
function inBounds(stored: number): boolean {
  const [min, max] = VALUE_BOUNDS[values.metric]
  return stored >= min && stored <= max
}

/** Explains why a typed value is refused, or why the server refused it; blank shows nothing. */
const valueError = computed(() => {
  if (values.value.trim() === '') {
    return errors.value.value
  }
  const stored = storedValue(values)
  if (stored !== null && inBounds(stored)) {
    return errors.value.value
  }
  return t(
    isPaceMetric(values.metric) ? 'training.form.paceInvalid' : 'training.form.valueInvalid',
    {
      min: boundsText.value.min,
      max: boundsText.value.max,
    },
  )
})

/** The date is required and cannot be in the future. */
const dateError = computed(() => {
  if (values.effectiveFrom !== '' && values.effectiveFrom > todayIsoDate()) {
    return t('training.form.dateInvalid')
  }
  return errors.value.effectiveFrom
})

const canSubmit = computed(() => {
  const stored = storedValue(values)
  return (
    stored !== null &&
    inBounds(stored) &&
    values.effectiveFrom !== '' &&
    values.effectiveFrom <= todayIsoDate()
  )
})

const valueLabel = computed(() =>
  paceUnit.value
    ? `${t('training.form.value')} (${unitLabel(paceUnit.value.unitKey)})`
    : `${t('training.form.value')} (${unitLabel(values.metric === 'ftp' ? 'w' : 'bpm')})`,
)

/**
 * Persists the value, emitting the outcome to the parent and closing on success.
 *
 * @param current - The validated form values.
 */
async function submitForm(current: ThresholdFormValues): Promise<void> {
  // Nothing changed: skip the request and just close.
  if (props.threshold && !isDirty.value) {
    open.value = false
    return
  }
  const value = storedValue(current)
  if (value === null) {
    return
  }
  try {
    if (props.threshold) {
      await updateMutation.mutateAsync({
        id: props.threshold.id,
        edit: { value, effectiveFrom: current.effectiveFrom },
        version: props.threshold.version,
      })
      emit('success', t('training.form.updateSuccess'))
    } else {
      await createMutation.mutateAsync({
        metric: current.metric,
        sport: current.sport || null,
        value,
        effectiveFrom: current.effectiveFrom,
      })
      emit('success', t('training.form.createSuccess'))
    }
    open.value = false
  } catch (error) {
    if (applyServerFieldErrors(error, setErrors, t, FORM_KEYS)) {
      return
    }
    if (isStaleWrite(error)) {
      open.value = false
    }
    emit(
      'error',
      isStaleWrite(error)
        ? t('app.staleError')
        : isProblem(error, 'conflict')
          ? t('training.form.duplicate')
          : t('training.form.saveError'),
    )
  }
}

const { values, errors, isSubmitting, handleSubmit, reset, isDirty, markPristine, setErrors } =
  useForm<ThresholdFormValues>({
    initialValues: defaultValues(),
    onSubmit: submitForm,
  })

/** The sport a metric starts with: all sports where allowed, else its first sport. */
function defaultSport(metric: ThresholdMetric): TrainingSport | '' {
  return ALLOWED_SPORTS[metric][0] ?? ''
}

// A sport the new metric does not allow gives way to the metric's first option.
watch(
  () => values.metric,
  (metric) => {
    if (!ALLOWED_SPORTS[metric].includes(values.sport || null)) {
      values.sport = defaultSport(metric)
    }
  },
)

/** Seeds the form from the value being edited, or today's defaults with the preset metric. */
function populate(): void {
  reset()
  const row = props.threshold
  if (row) {
    values.metric = row.metric
    values.sport = row.sport ?? ''
    values.value = isPaceMetric(row.metric) ? seededPace() : String(row.value)
    values.effectiveFrom = row.effectiveFrom
  } else {
    values.effectiveFrom = todayIsoDate()
    if (props.metric) {
      values.metric = props.metric
      values.sport = defaultSport(props.metric)
    }
  }
  markPristine()
}

// Re-seed each time the dialog opens; the parent sets `threshold` and `metric` before opening.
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
    :description="t('training.form.description')"
    :submit-label="isEditing ? t('training.form.save') : t('training.form.create')"
    :cancel-label="t('training.form.cancel')"
    :close-label="t('training.form.close')"
    :submitting="isSubmitting"
    :can-submit="canSubmit"
    @submit="handleSubmit"
  >
    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <FormField
        :class="showSport ? '' : 'sm:col-span-2'"
        :label="t('training.form.metric')"
        required
      >
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.metric" :disabled="isSubmitting || isEditing">
            <option v-for="metric in THRESHOLD_METRICS" :key="metric" :value="metric">
              {{ t(`training.metric.${metric}.name`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField v-if="showSport" :label="t('training.form.sport')" required>
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.sport" :disabled="isSubmitting || isEditing">
            <option v-for="sport in sportOptions" :key="sport ?? 'all'" :value="sport ?? ''">
              {{ sport ? t(`training.sports.${sport}`) : t('training.allSports') }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="valueLabel" :error="valueError" :hint="valueHint" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            v-if="paceUnit"
            :id="fieldId"
            v-model="values.value"
            :class="inputFieldClass"
            type="text"
            placeholder="4:05"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="isSubmitting"
          />
          <input
            v-else
            :id="fieldId"
            :value="values.value"
            :class="inputFieldClass"
            type="number"
            :min="VALUE_BOUNDS[values.metric][0]"
            :max="VALUE_BOUNDS[values.metric][1]"
            step="1"
            inputmode="numeric"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="isSubmitting"
            @input="values.value = ($event.target as HTMLInputElement).value"
          />
        </template>
      </FormField>

      <FormField :label="t('training.form.effectiveFrom')" :error="dateError" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.effectiveFrom"
            :class="inputFieldClass"
            type="date"
            :max="todayIsoDate()"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            :disabled="isSubmitting"
          />
        </template>
      </FormField>
    </div>
  </FormDialog>
</template>
