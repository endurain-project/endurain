<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Schemas } from '@/types'
import type { HealthTargets } from '@/features/health/types'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { isStaleWrite } from '@/services/ifMatch'
import { toNumberOrNull } from '@/utils/number'
import { numberBetween } from '@/utils/validators'
import { kgToLbs, lbsToKg } from '@/utils/units'
import { useUpdateWeightTargetMutation } from '@/features/health/composables/useHealth'

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The current health targets, providing the record id, owner, and weight. */
  targets: HealthTargets
  /** The measurement system used to present the target body mass (kg or lb). */
  weightUnits: Schemas['Units']
}>()

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

const updateTargetMutation = useUpdateWeightTargetMutation()

/**
 * The targets the form was filled from, whose version goes out as `If-Match`. A newer copy that arrives
 * while the dialog is open does not replace it, so a save that would overwrite that change is refused as stale.
 */
const source = shallowRef(props.targets)

/** Smallest accepted target, one step of the field (0.1 in the viewer's unit). */
const MIN_WEIGHT = 0.1

/** Form shape: the numeric target is kept as a string and parsed at submit. */
interface TargetFormValues {
  weight: string
}

/** Renders the stored kg target in the viewer's units for the form input. */
function displayMassFromKg(kg: number | null): string {
  if (kg === null) {
    return ''
  }
  const value = props.weightUnits === 'imperial' ? kgToLbs(kg) : kg
  return String(Math.round(value * 100) / 100)
}

/** Converts the display-unit target string back to kilograms (or `null` to clear). */
function targetToKg(raw: string): number | null {
  const value = toNumberOrNull(raw)
  if (value === null) {
    return null
  }
  const kg = props.weightUnits === 'imperial' ? lbsToKg(value) : value
  return Math.round(kg * 1000) / 1000
}

/**
 * Persists the target, emitting the outcome to the parent and closing on
 * success. An empty field clears the target (sends `null`).
 *
 * @param values - The form values.
 */
async function submitForm(values: TargetFormValues): Promise<void> {
  // Nothing changed: skip the request, which would otherwise store the unit round-trip of the target.
  if (!isDirty.value) {
    open.value = false
    return
  }
  try {
    await updateTargetMutation.mutateAsync({
      version: source.value.version,
      weightKg: targetToKg(values.weight),
    })
    emit('success', t('health.weight.target.saveSuccess'))
    open.value = false
  } catch (error) {
    if (isStaleWrite(error)) {
      open.value = false
    }
    emit('error', isStaleWrite(error) ? t('app.staleError') : t('health.weight.target.saveError'))
  }
}

const { values, errors, isSubmitting, handleSubmit, reset, isDirty, markPristine } =
  useForm<TargetFormValues>({
    initialValues: { weight: '' },
    validators: { weight: numberBetween(MIN_WEIGHT, undefined, t('health.targetInvalid')) },
    onSubmit: submitForm,
  })

const massUnitLabel = computed(() => unitLabel(props.weightUnits === 'imperial' ? 'lb' : 'kg'))
const weightLabel = computed(() => `${t('health.weight.target.weight')} (${massUnitLabel.value})`)

/** Seeds the field from the current target each time the dialog opens. */
function populate(): void {
  reset()
  source.value = props.targets
  values.weight = displayMassFromKg(props.targets.weightKg)
  markPristine()
}

watch(open, (isOpen) => {
  if (isOpen) {
    populate()
  }
})
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('health.weight.target.title')"
    :description="t('health.weight.target.description')"
    :submit-label="t('health.weight.target.save')"
    :cancel-label="t('health.weight.target.cancel')"
    :close-label="t('health.weight.target.close')"
    :submitting="isSubmitting"
    @submit="handleSubmit"
  >
    <FormField
      :label="weightLabel"
      :placeholder="weightLabel"
      :error="errors.weight"
      :hint="t('health.weight.target.hint')"
    >
      <template #default="{ fieldId, placeholder }">
        <input
          :id="fieldId"
          v-model="values.weight"
          :class="inputFieldClass"
          :placeholder="placeholder"
          type="number"
          :min="MIN_WEIGHT"
          step="0.1"
          inputmode="decimal"
          :disabled="isSubmitting"
        />
      </template>
    </FormField>
  </FormDialog>
</template>
