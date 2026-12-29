<script setup lang="ts">
import { shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthTargets } from '@/features/health/types'

import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { isStaleWrite } from '@/services/ifMatch'
import { toNumberOrNull } from '@/utils/number'
import { numberBetween } from '@/utils/validators'
import { useUpdatePoopTargetMutation } from '@/features/health/composables/useHealth'

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The current health targets, providing the record id, owner, and poop count. */
  targets: HealthTargets
}>()

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()

const updateTargetMutation = useUpdatePoopTargetMutation()

/**
 * The targets the form was filled from, whose version goes out as `If-Match`. A newer copy that arrives
 * while the dialog is open does not replace it, so a save that would overwrite that change is refused as stale.
 */
const source = shallowRef(props.targets)

/** Form shape: the numeric target is kept as a string and parsed at submit. */
interface TargetFormValues {
  count: string
}

/** Converts the target string to a rounded whole-number count (or `null` to clear). */
function targetToCount(raw: string): number | null {
  const value = toNumberOrNull(raw)
  if (value === null) {
    return null
  }
  return Math.round(value)
}

/**
 * Persists the target, emitting the outcome to the parent and closing on
 * success. An empty field clears the target (sends `null`).
 *
 * @param values - The form values.
 */
async function submitForm(values: TargetFormValues): Promise<void> {
  try {
    await updateTargetMutation.mutateAsync({
      version: source.value.version,
      poopCount: targetToCount(values.count),
    })
    emit('success', t('health.poop.target.saveSuccess'))
    open.value = false
  } catch (error) {
    if (isStaleWrite(error)) {
      open.value = false
    }
    emit('error', isStaleWrite(error) ? t('app.staleError') : t('health.poop.target.saveError'))
  }
}

const { values, errors, isSubmitting, handleSubmit, reset } = useForm<TargetFormValues>({
  initialValues: { count: '' },
  validators: { count: numberBetween(1, undefined, t('health.targetInvalid')) },
  onSubmit: submitForm,
})

/** Seeds the field from the current target each time the dialog opens. */
function populate(): void {
  reset()
  source.value = props.targets
  values.count = props.targets.poopCount !== null ? String(props.targets.poopCount) : ''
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
    :title="t('health.poop.target.title')"
    :description="t('health.poop.target.description')"
    :submit-label="t('health.poop.target.save')"
    :cancel-label="t('health.poop.target.cancel')"
    :close-label="t('health.poop.target.close')"
    :submitting="isSubmitting"
    @submit="handleSubmit"
  >
    <FormField
      :label="t('health.poop.target.count')"
      :placeholder="t('health.poop.target.count')"
      :error="errors.count"
      :hint="t('health.poop.target.hint')"
    >
      <template #default="{ fieldId, placeholder }">
        <input
          :id="fieldId"
          v-model="values.count"
          :class="inputFieldClass"
          :placeholder="placeholder"
          type="number"
          min="1"
          step="1"
          inputmode="numeric"
          :disabled="isSubmitting"
        />
      </template>
    </FormField>
  </FormDialog>
</template>
