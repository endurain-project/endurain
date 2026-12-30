<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { Alert } from '@/components/ui/alert'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { SectionCard } from '@/components/ui/section-card'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import PrivacyDefaultsCard from '@/features/serverSettings/components/PrivacyDefaultsCard.vue'
import { useServerSettingsFormContext } from '@/features/serverSettings/composables/useServerSettingsForm'

const { t } = useI18n()
const { values, errors, isSubmitting, handleSubmit, handleBlur } = useServerSettingsFormContext()

/** Minimum-length options for both access tiers: 8–128 (the backend bounds). */
const PASSWORD_LENGTHS = Array.from({ length: 121 }, (_, index) => index + 8)
/** The values of the MFA requirement, in the order they are offered. */
const REQUIRE_MFA_OPTIONS = ['off', 'administrators', 'everyone'] as const
</script>

<template>
  <form class="flex flex-col gap-3" novalidate @submit.prevent="handleSubmit">
    <SectionCard data-setting="section-sso" :title="t('settings.server.sso.title')">
      <div class="flex flex-col gap-1">
        <Switch v-model="values.ssoEnabled" data-setting="sso-enabled" :disabled="isSubmitting">
          {{ t('settings.server.sso.enabled') }}
        </Switch>
        <p class="text-hint">{{ t('settings.server.sso.enabledInfo') }}</p>
      </div>
      <Switch
        v-model="values.localLoginEnabled"
        data-setting="sso-local-login"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.sso.localLogin') }}
      </Switch>
      <Alert v-if="!values.localLoginEnabled" kind="warning">
        {{ t('settings.server.sso.localLoginWarning') }}
      </Alert>
      <div class="flex flex-col gap-1">
        <Switch
          v-model="values.ssoAutoRedirect"
          data-setting="sso-auto-redirect"
          :disabled="isSubmitting"
        >
          {{ t('settings.server.sso.autoRedirect') }}
        </Switch>
        <p class="text-hint">{{ t('settings.server.sso.autoRedirectInfo') }}</p>
      </div>
    </SectionCard>

    <SectionCard data-setting="section-signup" :title="t('settings.server.signup.title')">
      <Switch v-model="values.signupEnabled" data-setting="signup-enabled" :disabled="isSubmitting">
        {{ t('settings.server.signup.enabled') }}
      </Switch>
      <Switch
        v-model="values.signupSsoEnabled"
        data-setting="signup-sso-enabled"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.signup.ssoEnabled') }}
      </Switch>
      <Switch
        v-model="values.signupRequireAdminApproval"
        data-setting="signup-admin-approval"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.signup.adminApproval') }}
      </Switch>
      <Switch
        v-model="values.signupRequireEmailVerification"
        data-setting="signup-email-verification"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.signup.emailVerification') }}
      </Switch>
    </SectionCard>

    <SectionCard data-setting="section-mfa" :title="t('settings.server.mfa.title')">
      <FormField
        class="sm:max-w-xs"
        data-setting="require-mfa"
        :label="t('settings.server.mfa.require')"
        :hint="t('settings.server.mfa.requireHint')"
      >
        <template #default="{ fieldId, describedBy }">
          <Select
            :id="fieldId"
            v-model="values.requireMfa"
            :aria-describedby="describedBy"
            :disabled="isSubmitting"
          >
            <option v-for="option in REQUIRE_MFA_OPTIONS" :key="option" :value="option">
              {{ t(`settings.server.mfa.options.${option}`) }}
            </option>
          </Select>
        </template>
      </FormField>
      <Alert v-if="values.requireMfa !== 'off'" kind="warning">
        {{ t('settings.server.mfa.enabledWarning') }}
      </Alert>
    </SectionCard>

    <SectionCard data-setting="section-password" :title="t('settings.server.password.title')">
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <FormField
          data-setting="password-length-regular"
          :label="t('settings.server.password.lengthRegular')"
        >
          <template #default="{ fieldId }">
            <Select
              :id="fieldId"
              v-model="values.passwordLengthRegularUsers"
              :disabled="isSubmitting"
            >
              <option v-for="length in PASSWORD_LENGTHS" :key="length" :value="length">
                {{ length }}
              </option>
            </Select>
          </template>
        </FormField>

        <FormField
          data-setting="password-length-admin"
          :label="t('settings.server.password.lengthAdmin')"
        >
          <template #default="{ fieldId }">
            <Select
              :id="fieldId"
              v-model="values.passwordLengthAdminUsers"
              :disabled="isSubmitting"
            >
              <option v-for="length in PASSWORD_LENGTHS" :key="length" :value="length">
                {{ length }}
              </option>
            </Select>
          </template>
        </FormField>
      </div>

      <div class="flex flex-col gap-1">
        <Switch
          v-model="values.passwordBreachCheckEnabled"
          data-setting="password-breach-check"
          :disabled="isSubmitting"
        >
          {{ t('settings.server.password.breachCheck') }}
        </Switch>
        <p class="text-hint">{{ t('settings.server.password.breachCheckHint') }}</p>
      </div>
    </SectionCard>

    <SectionCard
      data-setting="section-session"
      :title="t('settings.server.session.title')"
      :description="t('settings.server.session.description')"
    >
      <Switch
        v-model="values.sessionIdleTimeoutEnabled"
        data-setting="session-timeouts-enabled"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.session.idleTimeoutEnabled') }}
      </Switch>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <FormField
          data-setting="session-idle-hours"
          :label="t('settings.server.session.idleHours')"
          :hint="t('settings.server.session.idleHoursHint')"
          :error="errors.sessionIdleTimeoutHours"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.sessionIdleTimeoutHours"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              inputmode="numeric"
              maxlength="4"
              :disabled="isSubmitting || !values.sessionIdleTimeoutEnabled"
              @blur="handleBlur('sessionIdleTimeoutHours')"
            />
          </template>
        </FormField>

        <FormField
          data-setting="session-absolute-hours"
          :label="t('settings.server.session.absoluteHours')"
          :hint="t('settings.server.session.absoluteHoursHint')"
          :error="errors.sessionAbsoluteTimeoutHours"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.sessionAbsoluteTimeoutHours"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              inputmode="numeric"
              maxlength="4"
              :disabled="isSubmitting"
              @blur="handleBlur('sessionAbsoluteTimeoutHours')"
            />
          </template>
        </FormField>

        <FormField
          data-setting="session-access-minutes"
          :label="t('settings.server.session.accessMinutes')"
          :error="errors.accessTokenExpireMinutes"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.accessTokenExpireMinutes"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              inputmode="numeric"
              maxlength="4"
              :disabled="isSubmitting"
              @blur="handleBlur('accessTokenExpireMinutes')"
            />
          </template>
        </FormField>

        <FormField
          data-setting="session-refresh-days"
          :label="t('settings.server.session.refreshDays')"
          :error="errors.refreshTokenExpireDays"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.refreshTokenExpireDays"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              inputmode="numeric"
              maxlength="3"
              :disabled="isSubmitting"
              @blur="handleBlur('refreshTokenExpireDays')"
            />
          </template>
        </FormField>

        <FormField
          data-setting="session-api-key-days"
          :label="t('settings.server.session.apiKeyDays')"
          :hint="t('settings.server.session.apiKeyDaysHint')"
          :error="errors.apiKeyMaxLifetimeDays"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.apiKeyMaxLifetimeDays"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              inputmode="numeric"
              maxlength="4"
              :disabled="isSubmitting"
              @blur="handleBlur('apiKeyMaxLifetimeDays')"
            />
          </template>
        </FormField>
      </div>
    </SectionCard>

    <SectionCard data-setting="section-sharing" :title="t('settings.server.sharing.title')">
      <Switch
        v-model="values.publicShareableLinks"
        data-setting="sharing-enabled"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.sharing.enabled') }}
      </Switch>
      <Alert v-if="values.publicShareableLinks" kind="warning">
        {{ t('settings.server.sharing.enabledWarning') }}
      </Alert>
      <Switch
        v-model="values.publicShareableLinksUserInfo"
        data-setting="sharing-user-info"
        :disabled="isSubmitting || !values.publicShareableLinks"
      >
        {{ t('settings.server.sharing.userInfo') }}
      </Switch>
      <Alert
        v-if="values.publicShareableLinks && values.publicShareableLinksUserInfo"
        kind="warning"
      >
        {{ t('settings.server.sharing.userInfoWarning') }}
      </Alert>
    </SectionCard>

    <PrivacyDefaultsCard />
  </form>
</template>
