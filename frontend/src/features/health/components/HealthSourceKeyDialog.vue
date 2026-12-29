<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthDataSource } from '@/features/health/types'
import type { ApiKey } from '@/features/security/types'

import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { useForm } from '@/composables/useForm'
import { isStaleWrite } from '@/services/ifMatch'
import { useUpdateDataSourceMutation } from '@/features/health/composables/useHealth'

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The client data source whose API key changes. */
  source: HealthDataSource
  /** Every API key of the user. */
  apiKeys: ApiKey[]
}>()

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const updateMutation = useUpdateDataSourceMutation()

/** The keys to choose from: the active ones, and the source's own even when it is not. */
const selectableKeys = computed(() =>
  props.apiKeys.filter((key) => key.isActive || key.id === props.source.apiKeyId),
)

const { values, isDirty, isSubmitting, handleSubmit, reset, markPristine } = useForm<{
  apiKeyId: string | null
}>({
  initialValues: { apiKeyId: null },
  onSubmit: submitForm,
})

/**
 * Saves the API key, emitting the outcome to the parent and closing on success.
 *
 * @param form - The form values.
 */
async function submitForm(form: { apiKeyId: string | null }): Promise<void> {
  // Nothing changed: skip the request and just close.
  if (!isDirty.value) {
    open.value = false
    return
  }
  try {
    await updateMutation.mutateAsync({
      id: props.source.id,
      version: props.source.version,
      input: { apiKeyId: form.apiKeyId },
    })
    emit('success', t('health.sources.changeKey.success'))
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
      values.apiKeyId = props.source.apiKeyId
      markPristine()
    }
  },
  { immediate: true },
)
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('health.sources.changeKey.title')"
    :description="
      source.origin === null
        ? t('health.sources.changeKey.description')
        : t('health.sources.changeKey.descriptionOrigin', { origin: source.origin })
    "
    :submit-label="t('health.sources.save')"
    :cancel-label="t('health.sources.cancel')"
    :close-label="t('health.sources.close')"
    :submitting="isSubmitting"
    @submit="handleSubmit"
  >
    <FormField :label="t('health.sources.changeKey.key')">
      <template #default="{ fieldId }">
        <Select :id="fieldId" v-model="values.apiKeyId" class="w-full" :disabled="isSubmitting">
          <option :value="null">{{ t('health.sources.noKey') }}</option>
          <option v-for="key in selectableKeys" :key="key.id" :value="key.id">
            {{ `${key.name} (${key.keyPrefix})` }}
          </option>
        </Select>
      </template>
    </FormField>
  </FormDialog>
</template>
