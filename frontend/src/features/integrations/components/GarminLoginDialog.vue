<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import { FormDialog } from '@/components/ui/form-dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useToasts } from '@/composables/useToasts'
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

const { t } = useI18n()
const toasts = useToasts()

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

const canSubmit = computed(() =>
  method.value === 'api-key'
    ? apiKey.value.trim().length > 0
    : username.value.trim().length > 0 && password.value.length > 0,
)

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

function reset(): void {
  method.value = 'api-key'
  apiKey.value = ''
  username.value = ''
  password.value = ''
  isCn.value = false
  mfaCode.value = ''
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

/** Starts the link with the active method; the dialog then follows its job until it completes or fails. */
function onSubmit(): void {
  const callbacks = {
    onSuccess: (job: { id: string }) => {
      linkJobId.value = job.id
    },
    onError: () => {
      toasts.error(t('settings.integrations.garmin.linkError'))
    },
  }
  if (method.value === 'api-key') {
    apiKeyMutation.mutate({ apiKey: apiKey.value.trim(), isCn: isCn.value }, callbacks)
  } else {
    linkMutation.mutate(
      { username: username.value.trim(), password: password.value, isCn: isCn.value },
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
  <FormDialog
    v-model:open="open"
    :title="t('settings.integrations.garmin.connectTitle')"
    :description="t('settings.integrations.garmin.connectDescription')"
    :submit-label="t('settings.integrations.garmin.connect')"
    :cancel-label="t('settings.integrations.cancel')"
    :close-label="t('settings.integrations.close')"
    :submitting="busy"
    :can-submit="canSubmit"
    @submit="onSubmit"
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
        </div>

        <ul class="flex list-disc flex-col gap-1 pl-5 text-hint">
          <li>{{ t('settings.integrations.garmin.apiKeyNoteStored') }}</li>
          <li>{{ t('settings.integrations.garmin.apiKeyNoteExpiry') }}</li>
          <li>{{ t('settings.integrations.garmin.apiKeyNoteGear') }}</li>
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
  </FormDialog>
</template>
