<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle, Mail } from '@lucide/vue'

import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { ErrorState } from '@/components/ui/error-state'
import { SectionCard } from '@/components/ui/section-card'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import MailSettingsForm from '@/features/serverSettings/components/MailSettingsForm.vue'
import {
  useMailSettingsQuery,
  useSendTestEmailMutation,
} from '@/features/serverSettings/composables/useServerSettings'
import { HttpError } from '@/services/http'

const emit = defineEmits<{
  /** Whether the mail form holds unsaved edits; fires whenever that changes. */
  dirtyChange: [dirty: boolean]
}>()

const { t } = useI18n()
const toasts = useToasts()
const settingsQuery = useMailSettingsQuery()
const testMutation = useSendTestEmailMutation()

const emailStatus = computed(() => settingsQuery.data.value?.emailStatus ?? null)

/**
 * The failure detail from the backend (the mail server's failure category and
 * SMTP status code), or null when there is no readable detail.
 */
const failureDetail = computed<string | null>(() => {
  const error = testMutation.error.value
  return error instanceof HttpError && typeof error.detail === 'string' ? error.detail : null
})

/** Sends the test email to the admin's own address and reports the outcome. */
function sendTest(): void {
  testMutation.mutate(undefined, {
    onSuccess: () => toasts.success(t('settings.server.email.sent')),
  })
}
</script>

<template>
  <SectionCard
    data-setting="section-email"
    :title="t('settings.server.email.title')"
    :description="t('settings.server.email.description')"
  >
    <Skeleton v-if="settingsQuery.isPending.value" class="h-9 w-full" />
    <ErrorState
      v-else-if="settingsQuery.isError.value"
      :title="t('settings.server.email.settingsLoadError')"
      :retry-label="t('settings.server.loadError.retry')"
      @retry="settingsQuery.refetch()"
    />
    <!-- Keyed on the version: a refetch that changes it rebuilds the form, so its If-Match is the one it shows. -->
    <MailSettingsForm
      v-else-if="settingsQuery.data.value"
      :key="settingsQuery.data.value.version"
      :settings="settingsQuery.data.value"
      @dirty-change="emit('dirtyChange', $event)"
    />

    <template v-if="emailStatus">
      <Alert v-if="emailStatus.configured" kind="success">
        {{ t('settings.server.email.configured') }}
      </Alert>
      <Alert v-else kind="warning">
        {{ t('settings.server.email.notConfigured') }}
        <ul class="mt-1 list-disc pl-5">
          <li v-for="problem in emailStatus.problems" :key="problem">{{ problem }}</li>
        </ul>
      </Alert>

      <div class="flex flex-col gap-2 sm:flex-row sm:items-center">
        <Button
          type="button"
          variant="outline"
          class="w-full sm:w-auto"
          :disabled="!emailStatus.configured || testMutation.isPending.value"
          @click="sendTest"
        >
          <LoaderCircle
            v-if="testMutation.isPending.value"
            class="size-4 animate-spin"
            aria-hidden="true"
          />
          <Mail v-else class="size-4" aria-hidden="true" />
          {{ t('settings.server.email.send') }}
        </Button>
        <p class="text-hint">{{ t('settings.server.email.sendHint') }}</p>
      </div>

      <Alert v-if="testMutation.isError.value" kind="error">
        {{ t('settings.server.email.failed') }}:
        {{ failureDetail ?? t('settings.server.email.failedUnknown') }}
      </Alert>
    </template>
  </SectionCard>
</template>
