<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import type { IdpReauth, StepUpInput } from '@/features/security/types'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useToasts } from '@/composables/useToasts'
import StepUpDialog from '@/features/security/components/StepUpDialog.vue'
import {
  isStepUpFailed,
  isStepUpLocked,
  useIdpReauthChallenge,
  type StepUpPending,
} from '@/features/security/composables/useIdpStepUp'
import { HttpError } from '@/services/http'
import { runningJobId } from '@/services/jobStatus'
import PasswordInput from '@/features/security/components/PasswordInput.vue'
import {
  useGarminLinkQuery,
  useLinkGarminApiKeyMutation,
  useLinkGarminMutation,
  useSubmitGarminMfaMutation,
} from '@/features/integrations/composables/useIntegrations'

/** Where a personal API key is created in Garmin Connect. */
const GARMIN_API_KEY_PAGE_URL = 'https://connect.garmin.com/app/settings/personalApiToken'
/** The longest personal API key the server accepts. */
const API_KEY_MAX_LENGTH = 500

type LinkMethod = 'api-key' | 'password'

const open = defineModel<boolean>('open', { required: true })
// The identity-provider sign-in proof, used when the account has no password.
const reauth = defineModel<IdpReauth | null>('reauth', { default: null })

const props = defineProps<{
  /** Whether a password is required; when not, the account signs in again with its identity provider. */
  requirePassword: boolean
  /** Whether an MFA/backup code is required (MFA is enabled). */
  requireMfa: boolean
  /** The context the identity-provider round-trip brought back, which refills the form once. */
  restoredContext?: StepUpPending
}>()

const { t } = useI18n()
const toasts = useToasts()
const handleIdpChallenge = useIdpReauthChallenge()

// The recommended method is shown first.
const method = ref<LinkMethod>('api-key')
const apiKey = ref('')
const username = ref('')
const password = ref('')
const isCn = ref(false)
const mfaCode = ref('')
// The backend asks for an MFA code by reporting `mfa_required` on the link job we follow,
// so the prompt never depends on a realtime push arriving.
const mfaRequired = ref(false)
// True from the moment the MFA code is submitted until the link attempt finishes — the
// `/mfa` POST itself returns instantly, so the button must track the link, not that drop.
const isVerifyingMfa = ref(false)
// The link job being followed to its outcome, from the 202 that started it.
const linkJobId = ref<string | null>(null)

const linkMutation = useLinkGarminMutation()
const apiKeyMutation = useLinkGarminApiKeyMutation()
const mfaMutation = useSubmitGarminMfaMutation()
const statusQuery = useGarminLinkQuery(linkJobId)

/** Whether the credentials are locked: the start request or the background login is running. */
const busy = computed(
  () => linkMutation.isPending.value || apiKeyMutation.isPending.value || linkJobId.value !== null,
)

/** Whether the key holds only the visible ASCII characters (no spaces) the server accepts. */
const apiKeyValid = computed(() => /^[\x21-\x7E]+$/.test(apiKey.value.trim()))
const apiKeyInvalid = computed(() => apiKey.value.trim().length > 0 && !apiKeyValid.value)

const canSubmit = computed(() =>
  method.value === 'api-key'
    ? apiKeyValid.value
    : username.value.trim().length > 0 && password.value.length > 0,
)

// The method, username and region are not secrets, so they survive the identity-provider round-trip;
// the key, password and codes are typed again.
const pendingContext = computed<StepUpPending>(() => ({
  method: method.value,
  username: username.value,
  isCn: isCn.value,
}))
let restored = props.restoredContext

/**
 * String proxy for the Tabs primitive, whose model is a plain `string`. Reads the active
 * method and ignores a value that is not one of the two.
 */
const methodModel = computed<string>({
  get: () => method.value,
  set: (value) => {
    if (value === 'api-key' || value === 'password') {
      method.value = value
    }
  },
})

/** Drops the API key, password and MFA code, so none outlives the attempt that needed it. */
function clearSecrets(): void {
  apiKey.value = ''
  password.value = ''
  mfaCode.value = ''
}

function reset(): void {
  method.value = restored?.method === 'password' ? 'password' : 'api-key'
  clearSecrets()
  username.value = typeof restored?.username === 'string' ? restored.username : ''
  isCn.value = restored?.isCn === true
  restored = undefined
  mfaRequired.value = false
  isVerifyingMfa.value = false
  linkJobId.value = null
}

/** Ends the attempt on screen so the credentials can be corrected and resubmitted. */
function stopFollowing(): void {
  linkJobId.value = null
  mfaRequired.value = false
  isVerifyingMfa.value = false
}

watch(open, (isOpen) => {
  if (isOpen) {
    reset()
  } else {
    // Closing stops following; the server finishes the attempt on its own.
    linkJobId.value = null
    clearSecrets()
  }
})

watch(
  () => statusQuery.data.value,
  (state) => {
    if (state === undefined) {
      return
    }
    if (state.status === 'running' && state.mfa_required) {
      mfaRequired.value = true
    } else if (state.status === 'succeeded') {
      stopFollowing()
      clearSecrets()
      open.value = false
      toasts.success(t('settings.integrations.garmin.linkSuccess'))
    } else if (state.status === 'failed') {
      stopFollowing()
      toasts.error(
        state.error_code === 'invalid_credentials'
          ? t('settings.integrations.garmin.invalidCredentials')
          : state.error_code === 'incorrect_mfa'
            ? t('settings.integrations.garmin.mfaError')
            : state.error_code === 'invalid_api_key'
              ? t('settings.integrations.garmin.invalidApiKey')
              : state.error_code === 'too_many_requests'
                ? t('settings.integrations.garmin.tooManyRequests')
                : t('settings.integrations.garmin.linkError'),
      )
    }
  },
)

// The job is gone (expired) or unreachable: stop waiting instead of polling forever.
watch(
  () => statusQuery.isError.value,
  (failed) => {
    if (failed) {
      stopFollowing()
      toasts.error(t('settings.integrations.garmin.linkError'))
    }
  },
)

/** Starts the link with the active method and the step-up; the dialog then follows its job until it completes or fails. */
function onSubmit(stepUp: StepUpInput): void {
  const callbacks = {
    onSuccess: (job: { id: string }) => {
      linkJobId.value = job.id
    },
    onError: (error: Error) => {
      const runningLink = runningJobId(error)
      if (runningLink !== null) {
        // A link is already in progress: follow it instead of starting another.
        linkJobId.value = runningLink
      } else if (handleIdpChallenge(error)) {
        return
      } else if (isStepUpLocked(error) || (error instanceof HttpError && error.status === 429)) {
        toasts.error(t('settings.security.stepUp.tooManyAttempts'))
      } else if (isStepUpFailed(error)) {
        toasts.error(t('settings.security.linked.invalidCredentials'))
      } else {
        toasts.error(t('settings.integrations.garmin.linkError'))
      }
    },
  }
  if (method.value === 'api-key') {
    apiKeyMutation.mutate({ apiKey: apiKey.value.trim(), isCn: isCn.value, stepUp }, callbacks)
  } else {
    linkMutation.mutate(
      { username: username.value.trim(), password: password.value, isCn: isCn.value, stepUp },
      callbacks,
    )
  }
}

/** Submits the MFA code the backend asked for; the attempt resumes on its own. */
function onSubmitMfa(): void {
  const code = mfaCode.value.trim()
  if (code.length === 0) {
    return
  }
  // Keep the button busy until the attempt resolves (success closes the dialog, failure
  // clears this in stopFollowing); the `/mfa` POST returns at once.
  isVerifyingMfa.value = true
  mfaMutation.mutate(code, {
    onError: () => {
      isVerifyingMfa.value = false
      toasts.error(t('settings.integrations.garmin.mfaError'))
    },
  })
}
</script>

<template>
  <StepUpDialog
    v-model:open="open"
    v-model:reauth="reauth"
    action="garmin_link"
    :title="t('settings.integrations.garmin.connectTitle')"
    :description="t('settings.integrations.garmin.connectDescription')"
    :confirm-label="t('settings.integrations.garmin.connect')"
    :require-password="requirePassword"
    :require-mfa="requireMfa"
    :pending-context="pendingContext"
    :pending="busy"
    :extra-valid="canSubmit"
    @confirm="onSubmit"
  >
    <Tabs v-model="methodModel">
      <TabsList class="grid w-full grid-cols-2">
        <TabsTrigger value="api-key" :disabled="busy">
          {{ t('settings.integrations.garmin.methodApiKey') }}
        </TabsTrigger>
        <TabsTrigger value="password" :disabled="busy">
          {{ t('settings.integrations.garmin.methodPassword') }}
        </TabsTrigger>
      </TabsList>

      <TabsContent value="api-key" class="mt-3 flex flex-col gap-3">
        <ol class="flex list-decimal flex-col gap-1.5 pl-5 text-body">
          <li v-if="isCn">{{ t('settings.integrations.garmin.apiKeyStepOpenCn') }}</li>
          <li v-else>
            <a
              :href="GARMIN_API_KEY_PAGE_URL"
              target="_blank"
              rel="noopener noreferrer"
              class="text-primary underline underline-offset-2"
            >
              {{ t('settings.integrations.garmin.apiKeyStepOpen') }}
            </a>
          </li>
          <li>{{ t('settings.integrations.garmin.apiKeyStepCreate') }}</li>
          <li>{{ t('settings.integrations.garmin.apiKeyStepCopy') }}</li>
        </ol>

        <div class="flex flex-col gap-1.5">
          <Label for="garmin-api-key">{{ t('settings.integrations.garmin.apiKey') }}</Label>
          <PasswordInput
            id="garmin-api-key"
            v-model="apiKey"
            name="garmin-api-key"
            autocomplete="off"
            :maxlength="API_KEY_MAX_LENGTH"
            :disabled="busy"
            :placeholder="t('settings.integrations.garmin.apiKey')"
          />
          <p v-if="apiKeyInvalid" class="text-hint text-destructive" role="alert">
            {{ t('settings.integrations.garmin.apiKeyInvalidCharacters') }}
          </p>
        </div>

        <ul class="flex list-disc flex-col gap-1 pl-5 text-hint">
          <li>{{ t('settings.integrations.garmin.apiKeyNoteStored') }}</li>
          <li>{{ t('settings.integrations.garmin.apiKeyNoteExpiry') }}</li>
          <li>{{ t('settings.integrations.garmin.apiKeyNoteUnavailable') }}</li>
        </ul>
      </TabsContent>

      <TabsContent value="password" class="mt-3 flex flex-col gap-3">
        <div class="flex flex-col gap-1.5">
          <Label for="garmin-username">{{ t('settings.integrations.garmin.username') }}</Label>
          <Input
            id="garmin-username"
            v-model="username"
            autocomplete="username"
            :disabled="busy"
            :placeholder="t('settings.integrations.garmin.username')"
            class="w-full"
          />
        </div>

        <div class="flex flex-col gap-1.5">
          <Label for="garmin-password">{{ t('settings.integrations.garmin.password') }}</Label>
          <PasswordInput
            id="garmin-password"
            v-model="password"
            name="current-password"
            autocomplete="current-password"
            :disabled="busy"
            :placeholder="t('settings.integrations.garmin.password')"
          />
        </div>
        <div v-if="mfaRequired" class="flex flex-col gap-1.5">
          <Label for="garmin-mfa">{{ t('settings.integrations.garmin.mfaCode') }}</Label>
          <div class="flex gap-2">
            <Input
              id="garmin-mfa"
              v-model="mfaCode"
              inputmode="numeric"
              autocomplete="one-time-code"
              :disabled="isVerifyingMfa"
              class="w-full"
            />
            <Button
              type="button"
              :disabled="mfaCode.trim().length === 0 || isVerifyingMfa"
              @click="onSubmitMfa"
            >
              <LoaderCircle v-if="isVerifyingMfa" class="size-4 animate-spin" aria-hidden="true" />
              {{ t('settings.integrations.garmin.submitMfa') }}
            </Button>
          </div>
          <p class="text-hint">{{ t('settings.integrations.garmin.mfaHint') }}</p>
        </div>
      </TabsContent>

      <Switch v-model="isCn" :disabled="busy" class="mt-3">
        {{ t('settings.integrations.garmin.isCn') }}
      </Switch>
    </Tabs>
  </StepUpDialog>
</template>
