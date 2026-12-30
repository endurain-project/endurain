<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import PasswordInput from '@/features/security/components/PasswordInput.vue'
import PasswordStrengthMeter from '@/features/security/components/PasswordStrengthMeter.vue'
import { FormField } from '@/components/ui/form-field'
import { Label } from '@/components/ui/label'
import { SectionCard } from '@/components/ui/section-card'
import { SubmitButton } from '@/components/ui/submit-button'
import { Switch } from '@/components/ui/switch'
import { useToasts } from '@/composables/useToasts'
import MfaCodeInput from '@/features/auth/components/MfaCodeInput.vue'
import { isMfaCodeComplete, normalizeMfaCode } from '@/features/auth/utils/mfaCode'
import { isStepUpFailed, isStepUpLocked } from '@/features/security/composables/useIdpStepUp'
import { useChangePasswordMutation } from '@/features/security/composables/useSecurity'
import {
  usePasswordConfirmation,
  usePasswordPolicy,
} from '@/features/security/composables/usePasswordPolicy'

const props = defineProps<{
  /** Whether the account has MFA enabled (gates the MFA-code field). */
  mfaEnabled: boolean
  /** The account's access type, so the right length policy is enforced. */
  accessType: string
}>()

const { t } = useI18n()
const toasts = useToasts()
const mutation = useChangePasswordMutation()

const currentPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const mfaCode = ref('')
const revokeOtherSessions = ref(true)

const {
  hint: requirementsHint,
  isValid: isValidPassword,
  policyError,
} = usePasswordPolicy(() => props.accessType)
const { matches: passwordsMatch, error: confirmError } = usePasswordConfirmation(
  newPassword,
  confirmPassword,
)

// Only surface validation messages once the field has content (live, like the
// reset-password screen) so the form doesn't shout before the user has typed.
const showInvalid = computed(
  () => newPassword.value.length > 0 && !isValidPassword(newPassword.value),
)

const canSubmit = computed(
  () =>
    currentPassword.value.length > 0 &&
    isValidPassword(newPassword.value) &&
    passwordsMatch.value &&
    (!props.mfaEnabled || isMfaCodeComplete(mfaCode.value)) &&
    !mutation.isPending.value,
)

/** Clears every field after a successful change. */
function resetForm(): void {
  currentPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
  mfaCode.value = ''
  revokeOtherSessions.value = true
}

/** Submits the change-password request and reports the outcome. */
async function submit(): Promise<void> {
  if (!canSubmit.value) {
    return
  }
  try {
    await mutation.mutateAsync({
      currentPassword: currentPassword.value,
      newPassword: newPassword.value,
      mfaCode: props.mfaEnabled ? normalizeMfaCode(mfaCode.value) : null,
      revokeOtherSessions: revokeOtherSessions.value,
    })
    toasts.success(t('settings.security.password.success'))
    resetForm()
  } catch (error) {
    // A code works once, so the next attempt needs a new one.
    mfaCode.value = ''
    const passwordProblem = policyError(error)
    if (passwordProblem) {
      toasts.error(passwordProblem)
    } else if (isStepUpLocked(error)) {
      toasts.error(t('settings.security.stepUp.tooManyAttempts'))
    } else if (isStepUpFailed(error)) {
      toasts.error(t('settings.security.password.invalidCredentials'))
    } else {
      toasts.error(t('settings.security.password.error'))
    }
  }
}
</script>

<template>
  <SectionCard
    as="form"
    novalidate
    :title="t('settings.security.password.title')"
    :description="t('settings.security.password.subtitle')"
    @submit.prevent="submit"
  >
    <FormField class="sm:max-w-xs" :label="t('settings.security.password.current')">
      <template #default="{ fieldId }">
        <PasswordInput
          :id="fieldId"
          v-model="currentPassword"
          autocomplete="current-password"
          :disabled="mutation.isPending.value"
        />
      </template>
    </FormField>

    <FormField
      class="sm:max-w-xs"
      :label="t('settings.security.password.new')"
      :hint="requirementsHint"
      :error="showInvalid ? requirementsHint : undefined"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <PasswordInput
          :id="fieldId"
          v-model="newPassword"
          autocomplete="new-password"
          :disabled="mutation.isPending.value"
          :aria-invalid="invalid"
          :aria-describedby="describedBy"
        />
        <PasswordStrengthMeter :password="newPassword" />
      </template>
    </FormField>

    <FormField
      class="sm:max-w-xs"
      :label="t('settings.security.password.confirm')"
      :error="confirmError"
    >
      <template #default="{ fieldId, describedBy, invalid }">
        <PasswordInput
          :id="fieldId"
          v-model="confirmPassword"
          autocomplete="new-password"
          :disabled="mutation.isPending.value"
          :aria-invalid="invalid"
          :aria-describedby="describedBy"
        />
      </template>
    </FormField>

    <Switch v-model="revokeOtherSessions" :disabled="mutation.isPending.value">
      {{ t('settings.security.password.revokeOthers') }}
    </Switch>

    <div v-if="mfaEnabled" class="flex flex-col gap-1.5">
      <Label for="security-password-mfa">{{ t('settings.security.mfaCode') }}</Label>
      <MfaCodeInput
        id="security-password-mfa"
        v-model="mfaCode"
        :disabled="mutation.isPending.value"
      />
    </div>

    <SubmitButton :pending="mutation.isPending.value" :disabled="!canSubmit">
      {{ t('settings.security.password.submit') }}
    </SubmitButton>
  </SectionCard>
</template>
