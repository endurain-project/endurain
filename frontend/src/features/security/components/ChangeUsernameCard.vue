<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { IdpReauth } from '@/features/security/types'
import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'

import IdpStepUpSection from '@/features/security/components/IdpStepUpSection.vue'
import PasswordInput from '@/features/security/components/PasswordInput.vue'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { SectionCard } from '@/components/ui/section-card'
import { SubmitButton } from '@/components/ui/submit-button'
import { Switch } from '@/components/ui/switch'
import { useToasts } from '@/composables/useToasts'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isProblem } from '@/services/problems'
import MfaCodeInput from '@/features/auth/components/MfaCodeInput.vue'
import { isMfaCodeComplete, normalizeMfaCode } from '@/features/auth/utils/mfaCode'
import {
  isStepUpFailed,
  isStepUpLocked,
  useIdpReauthChallenge,
} from '@/features/security/composables/useIdpStepUp'
import { useChangeUsernameMutation } from '@/features/security/composables/useSecurity'

/** Letters, digits, dots, hyphens and underscores, as the server accepts. */
const USERNAME_PATTERN = /^[a-zA-Z0-9._-]+$/

const props = defineProps<{
  /** The account's current username. */
  username: string
  /** Whether the account has a local password (gates the step-up password field). */
  hasLocalPassword: boolean
  /** Whether MFA is enabled (gates the step-up MFA-code field). */
  mfaEnabled: boolean
  /** The identity-provider sign-in the browser just returned from, if any. */
  resume: IdpStepUpResume | null
}>()

const { t } = useI18n()
const toasts = useToasts()
const changeMutation = useChangeUsernameMutation()
const handleIdpChallenge = useIdpReauthChallenge()

const newUsername = ref('')
const currentPassword = ref('')
const mfaCode = ref('')
const revokeOtherSessions = ref(true)
// The server's refusal of the username, shown under the field until it is edited.
const usernameServerError = ref<string | null>(null)
watch(newUsername, () => {
  usernameServerError.value = null
})

// The new username is typed after the identity-provider sign-in and never stored; the sessions switch is not
// a secret, so it survives the round-trip.
const idpReauth = ref<IdpReauth | null>(null)
const pendingContext = computed(() => ({ revokeOtherSessions: revokeOtherSessions.value }))
onMounted(() => {
  if (props.resume?.action === 'username_change') {
    idpReauth.value = props.resume.reauth
    revokeOtherSessions.value = props.resume.pending.revokeOtherSessions === true
  }
})

// The server stores usernames in lower case, so a change of case alone is not a change.
const trimmedUsername = computed(() => newUsername.value.trim())
const isUsernameValid = computed(() => USERNAME_PATTERN.test(trimmedUsername.value))
/** What is wrong with the typed value: its form first, then the server's refusal. */
const usernameError = computed(() =>
  trimmedUsername.value.length > 0 && !isUsernameValid.value
    ? t('settings.users.form.usernameInvalid')
    : (usernameServerError.value ?? undefined),
)
const isCurrentUsername = computed(
  () => trimmedUsername.value.toLowerCase() === props.username.toLowerCase(),
)

const canSubmit = computed(
  () =>
    isUsernameValid.value &&
    !isCurrentUsername.value &&
    (!props.hasLocalPassword || currentPassword.value.length > 0) &&
    (props.hasLocalPassword || idpReauth.value !== null) &&
    (!props.mfaEnabled || isMfaCodeComplete(mfaCode.value)) &&
    !changeMutation.isPending.value,
)

/** Clears every field after a successful change. */
function resetForm(): void {
  newUsername.value = ''
  currentPassword.value = ''
  mfaCode.value = ''
  revokeOtherSessions.value = true
  idpReauth.value = null
}

/** Changes the username after step-up; it applies at once. */
function submit(): void {
  if (!canSubmit.value) {
    return
  }
  changeMutation.mutate(
    {
      username: trimmedUsername.value,
      stepUp: {
        currentPassword: props.hasLocalPassword ? currentPassword.value : null,
        mfaCode: props.mfaEnabled ? normalizeMfaCode(mfaCode.value) : null,
        idpReauth: props.hasLocalPassword ? null : idpReauth.value,
      },
      revokeOtherSessions: revokeOtherSessions.value,
    },
    {
      onSuccess: () => {
        toasts.success(t('settings.security.username.success'))
        resetForm()
      },
      onError: (error) => {
        // A code works once, so the next attempt needs a new one.
        mfaCode.value = ''
        if (handleIdpChallenge(error)) {
          return
        }
        if (
          applyServerFieldErrors<{ username: string }>(
            error,
            (fieldErrors) => {
              usernameServerError.value = fieldErrors.username ?? null
            },
            t,
            ['username'],
          )
        ) {
          return
        }
        if (isProblem(error, 'conflict')) {
          toasts.error(t('settings.security.username.conflict'))
        } else if (isStepUpLocked(error)) {
          toasts.error(t('settings.security.stepUp.tooManyAttempts'))
        } else if (isStepUpFailed(error)) {
          toasts.error(t('settings.security.linked.invalidCredentials'))
        } else {
          toasts.error(t('settings.security.username.error'))
        }
      },
    },
  )
}
</script>

<template>
  <SectionCard
    as="form"
    novalidate
    :title="t('settings.security.username.title')"
    :description="t('settings.security.username.subtitle')"
    @submit.prevent="submit"
  >
    <FormField class="sm:max-w-xs" :label="t('settings.security.username.current')">
      <template #default="{ fieldId }">
        <Input :id="fieldId" :model-value="props.username" disabled readonly />
      </template>
    </FormField>

    <IdpStepUpSection
      v-if="!hasLocalPassword"
      v-model:reauth="idpReauth"
      action="username_change"
      :pending-context="pendingContext"
      :disabled="changeMutation.isPending.value"
    />

    <FormField
      v-if="hasLocalPassword || idpReauth"
      class="sm:max-w-xs"
      :label="t('settings.security.username.new')"
      :error="usernameError"
      :hint="isCurrentUsername ? t('settings.security.username.sameAsCurrent') : undefined"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <Input
          :id="fieldId"
          v-model="newUsername"
          maxlength="250"
          autocomplete="username"
          :aria-describedby="describedBy"
          :aria-invalid="invalid"
          :disabled="changeMutation.isPending.value"
        />
      </template>
    </FormField>

    <FormField
      v-if="hasLocalPassword"
      class="sm:max-w-xs"
      :label="t('settings.security.password.current')"
    >
      <template #default="{ fieldId }">
        <PasswordInput
          :id="fieldId"
          v-model="currentPassword"
          autocomplete="current-password"
          :disabled="changeMutation.isPending.value"
        />
      </template>
    </FormField>

    <Switch v-model="revokeOtherSessions" :disabled="changeMutation.isPending.value">
      {{ t('settings.security.password.revokeOthers') }}
    </Switch>

    <div v-if="mfaEnabled && (hasLocalPassword || idpReauth)" class="flex flex-col gap-1.5">
      <Label for="security-username-mfa">{{ t('settings.security.mfaCode') }}</Label>
      <MfaCodeInput
        id="security-username-mfa"
        v-model="mfaCode"
        :disabled="changeMutation.isPending.value"
      />
    </div>

    <SubmitButton :pending="changeMutation.isPending.value" :disabled="!canSubmit">
      {{ t('settings.security.username.action') }}
    </SubmitButton>
  </SectionCard>
</template>
