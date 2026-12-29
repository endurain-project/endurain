<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type {
  ApiKeyCreateInput,
  ApiKeyDraft,
  ApiKeyScope,
  IdpReauth,
} from '@/features/security/types'

import IdpStepUpSection from '@/features/security/components/IdpStepUpSection.vue'
import PasswordInput from '@/features/security/components/PasswordInput.vue'
import { FormDialog } from '@/components/ui/form-dialog'
import { Input } from '@/components/ui/input'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { Label } from '@/components/ui/label'
import MfaCodeInput from '@/features/auth/components/MfaCodeInput.vue'
import { isMfaCodeComplete, normalizeMfaCode } from '@/features/auth/utils/mfaCode'
import { Switch } from '@/components/ui/switch'
import {
  API_KEY_SCOPE_GROUPS,
  apiKeyScopeLabelKey,
  apiKeyScopesOf,
} from '@/features/security/services/security'

const open = defineModel<boolean>('open', { required: true })
// The identity-provider sign-in proof, used when the account has no password.
const reauth = defineModel<IdpReauth | null>('reauth', { default: null })

const props = withDefaults(
  defineProps<{
    /** Whether a password is required; when not, the account signs in again with its identity provider. */
    requirePassword: boolean
    /** Form values to restore after an identity-provider sign-in. */
    draft?: ApiKeyDraft | null
    /** Whether an MFA/backup code is required (MFA is enabled). */
    requireMfa?: boolean
    /** Whether the create request is in flight. */
    pending: boolean
  }>(),
  { requireMfa: true, draft: null },
)

const emit = defineEmits<{
  submit: [input: ApiKeyCreateInput]
}>()

const { t } = useI18n()

const name = ref('')
const expiresAt = ref('')
const password = ref('')
const mfaCode = ref('')
const selectedScopes = ref<ApiKeyScope[]>([])

/** Adds or removes a scope from the granted set. */
function toggleScope(scope: ApiKeyScope, granted: boolean): void {
  selectedScopes.value = granted
    ? [...selectedScopes.value, scope]
    : selectedScopes.value.filter((value) => value !== scope)
}

/** The earliest selectable expiry: tomorrow (a key must outlive today). */
const minExpiry = computed(() => {
  // Local calendar, not UTC: reading the UTC day let a viewer at UTC+13 pick a
  // key already expiring today, and stopped one at UTC-11 picking tomorrow.
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  const year = tomorrow.getFullYear()
  const month = String(tomorrow.getMonth() + 1).padStart(2, '0')
  const day = String(tomorrow.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
})

const canSubmit = computed(
  () =>
    name.value.trim().length > 0 &&
    selectedScopes.value.length > 0 &&
    (!props.requirePassword || password.value.length > 0) &&
    (props.requirePassword || reauth.value !== null) &&
    (!props.requireMfa || isMfaCodeComplete(mfaCode.value)),
)

// Restored with the draft so the identity-provider round-trip loses nothing typed.
const pendingContext = computed<ApiKeyDraft>(() => ({
  name: name.value.trim(),
  scopes: selectedScopes.value,
  expiresAt: expiresAt.value || null,
}))

// Reset every field each time the dialog opens.
watch(open, (isOpen) => {
  if (isOpen) {
    name.value = props.draft?.name ?? ''
    expiresAt.value = props.draft?.expiresAt ?? ''
    password.value = ''
    mfaCode.value = ''
    selectedScopes.value = props.draft?.scopes ?? []
  }
})

// A code works once, so one that came back with the dialog still open is cleared for the next.
watch(
  () => props.pending,
  (isPending, wasPending) => {
    if (wasPending && !isPending) {
      mfaCode.value = ''
    }
  },
)

/** Emits the collected input; the parent runs the create mutation. */
function onSubmit(): void {
  emit('submit', {
    name: name.value.trim(),
    scopes: selectedScopes.value,
    expiresAt: expiresAt.value || null,
    currentPassword: props.requirePassword ? password.value : null,
    mfaCode: props.requireMfa ? normalizeMfaCode(mfaCode.value) : null,
    idpReauth: props.requirePassword ? null : reauth.value,
  })
}
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('settings.security.apiKeys.createTitle')"
    :description="t('settings.security.apiKeys.createDescription')"
    :submit-label="t('settings.security.apiKeys.create')"
    :cancel-label="t('settings.security.cancel')"
    :close-label="t('settings.security.close')"
    :submitting="pending"
    :can-submit="canSubmit"
    @submit="onSubmit"
  >
    <div class="flex flex-col gap-3">
      <div class="flex flex-col gap-1.5">
        <Label for="apikey-name">{{ t('settings.security.apiKeys.name') }}</Label>
        <Input
          id="apikey-name"
          v-model="name"
          maxlength="100"
          :placeholder="t('settings.security.apiKeys.namePlaceholder')"
          aria-describedby="apikey-name-hint"
          :disabled="pending"
          class="w-full"
        />
        <p id="apikey-name-hint" class="text-hint">
          {{ t('settings.security.apiKeys.nameHint') }}
        </p>
      </div>

      <div class="flex flex-col gap-2">
        <Label>{{ t('settings.security.apiKeys.scopes') }}</Label>
        <div v-for="group in API_KEY_SCOPE_GROUPS" :key="group" class="flex flex-col gap-2">
          <h4 class="text-sm font-medium text-muted-foreground">
            {{ t(`settings.security.apiKeys.scopeGroups.${group}`) }}
          </h4>
          <Switch
            v-for="scope in apiKeyScopesOf(group)"
            :key="scope"
            :model-value="selectedScopes.includes(scope)"
            :disabled="pending"
            @update:model-value="(granted) => toggleScope(scope, granted)"
          >
            <span class="flex flex-col">
              <span class="text-sm">
                {{ t(`settings.security.apiKeys.scopeLabels.${apiKeyScopeLabelKey(scope)}`) }}
              </span>
              <span class="font-mono text-xs text-muted-foreground">{{ scope }}</span>
            </span>
          </Switch>
        </div>
        <p class="text-hint">{{ t('settings.security.apiKeys.scopesHint') }}</p>
      </div>

      <div class="flex flex-col gap-1.5">
        <Label for="apikey-expiry">{{ t('settings.security.apiKeys.expiry') }}</Label>
        <input
          id="apikey-expiry"
          v-model="expiresAt"
          type="date"
          :min="minExpiry"
          :disabled="pending"
          :class="inputFieldClass"
        />
        <p class="text-hint">{{ t('settings.security.apiKeys.expiryHint') }}</p>
      </div>

      <IdpStepUpSection
        v-if="!requirePassword"
        v-model:reauth="reauth"
        action="api_key_create"
        :pending-context="pendingContext"
        :disabled="pending"
      />

      <div v-if="requirePassword" class="flex flex-col gap-1.5">
        <Label for="apikey-password">{{ t('settings.security.password.current') }}</Label>
        <PasswordInput
          id="apikey-password"
          v-model="password"
          autocomplete="current-password"
          :disabled="pending"
        />
      </div>

      <div v-if="requireMfa && (requirePassword || reauth)" class="flex flex-col gap-1.5">
        <Label for="apikey-mfa">{{ t('settings.security.mfaCode') }}</Label>
        <MfaCodeInput id="apikey-mfa" v-model="mfaCode" :disabled="pending" />
      </div>
    </div>
  </FormDialog>
</template>
