<script setup lang="ts">
import { watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthDataSource } from '@/features/health/types'

import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { isStaleWrite } from '@/services/ifMatch'
import { useUpdateDataSourceMutation } from '@/features/health/composables/useHealth'

/** The longest name the API accepts. */
const NAME_MAX_LENGTH = 100

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The client data source to rename. */
  source: HealthDataSource
}>()

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const updateMutation = useUpdateDataSourceMutation()

const { values, isSubmitting, handleSubmit, reset } = useForm<{ name: string }>({
  initialValues: { name: '' },
  onSubmit: submitForm,
})

/**
 * Saves the name, emitting the outcome to the parent and closing on success. An empty field
 * removes the name.
 *
 * @param form - The form values.
 */
async function submitForm(form: { name: string }): Promise<void> {
  try {
    await updateMutation.mutateAsync({
      id: props.source.id,
      version: props.source.version,
      input: { name: form.name.trim() || null },
    })
    emit('success', t('health.sources.rename.success'))
    open.value = false
  } catch (error) {
    if (isStaleWrite(error)) {
      open.value = false
    }
    emit('error', isStaleWrite(error) ? t('app.staleError') : t('health.sources.saveError'))
  }
}

// Seed each time the dialog opens, also when it is created open; the parent sets `source` first.
watch(
  open,
  (isOpen) => {
    if (isOpen) {
      reset()
      values.name = props.source.name ?? ''
    }
  },
  { immediate: true },
)
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('health.sources.rename.title')"
    :description="t('health.sources.rename.description')"
    :submit-label="t('health.sources.save')"
    :cancel-label="t('health.sources.cancel')"
    :close-label="t('health.sources.close')"
    :submitting="isSubmitting"
    @submit="handleSubmit"
  >
    <FormField
      :label="t('health.sources.rename.name')"
      :hint="
        source.appId === null ? t('health.sources.rename.hint') : t('health.sources.rename.hintApp')
      "
    >
      <template #default="{ fieldId, describedBy }">
        <input
          :id="fieldId"
          v-model="values.name"
          :class="inputFieldClass"
          :aria-describedby="describedBy"
          type="text"
          :maxlength="NAME_MAX_LENGTH"
          :disabled="isSubmitting"
        />
      </template>
    </FormField>
  </FormDialog>
</template>
