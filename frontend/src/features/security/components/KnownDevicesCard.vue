<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Monitor, Trash2 } from '@lucide/vue'

import type { IdpReauth, KnownDevice, StepUpInput } from '@/features/security/types'
import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'

import StepUpDialog from '@/features/security/components/StepUpDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import { isProblem } from '@/services/problems'
import {
  isStepUpFailed,
  isStepUpLocked,
  useIdpReauthChallenge,
} from '@/features/security/composables/useIdpStepUp'
import {
  useForgetAllKnownDevicesMutation,
  useForgetKnownDeviceMutation,
  useForgetOtherKnownDevicesMutation,
  useKnownDevicesQuery,
} from '@/features/security/composables/useSecurity'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** Whether the account has a local password (gates the step-up password field). */
  hasLocalPassword: boolean
  /** Whether MFA is enabled (gates the step-up MFA-code field). */
  mfaEnabled: boolean
  /** The identity-provider sign-in the browser just returned from, if any. */
  resume: IdpStepUpResume | null
}>()

/**
 * The Known devices card: the devices the account is known to sign in from, with the
 * current one badged and not forgettable on its own. Forgetting a device needs step-up, signs it
 * out and makes the next sign-in from it count as a new device. Forgetting every device also
 * forgets this one and leaves for the login page.
 */
const { t } = useI18n()
const { formatDateTime } = useDateTimeFormat()
const toasts = useToasts()
const handleIdpChallenge = useIdpReauthChallenge()

const { data, isPending, isError, refetch } = useKnownDevicesQuery()
const devices = computed(() => data.value ?? [])
const forgetMutation = useForgetKnownDeviceMutation()
const forgetOthersMutation = useForgetOtherKnownDevicesMutation()
const forgetAllMutation = useForgetAllKnownDevicesMutation()
/** The number of devices that aren't the current one (forgettable in bulk). */
const otherDevicesCount = computed(() => devices.value.filter((device) => !device.isCurrent).length)

const isStepUpOpen = ref(false)
const idpReauth = ref<IdpReauth | null>(null)
const deviceIdToForget = ref<string | null>(null)
const isForgetOthersOpen = ref(false)
const forgetOthersReauth = ref<IdpReauth | null>(null)
const isForgetAllOpen = ref(false)
const forgetAllReauth = ref<IdpReauth | null>(null)

/** A device label built from browser + OS, falling back to the device type. */
function deviceLabel(device: KnownDevice): string {
  return (
    [device.browser, device.operatingSystem].filter(Boolean).join(' · ') ||
    device.deviceType ||
    t('settings.security.devices.unknown')
  )
}

function openForget(device: KnownDevice): void {
  deviceIdToForget.value = device.id
  idpReauth.value = null
  isStepUpOpen.value = true
}

/** Reopens the dialog for the pending device once the identity-provider sign-in returns. */
onMounted(() => {
  const { resume } = props
  const id = resume?.pending.deviceId
  if (resume?.action === 'profile_device_forget' && typeof id === 'string') {
    deviceIdToForget.value = id
    idpReauth.value = resume.reauth
    isStepUpOpen.value = true
  } else if (resume?.action === 'profile_devices_forget_others') {
    forgetOthersReauth.value = resume.reauth
    isForgetOthersOpen.value = true
  } else if (resume?.action === 'profile_devices_forget_all') {
    forgetAllReauth.value = resume.reauth
    isForgetAllOpen.value = true
  }
})

/** Forgets the pending device after step-up. */
function onConfirm(input: StepUpInput): void {
  const deviceId = deviceIdToForget.value
  if (deviceId === null) {
    return
  }
  forgetMutation.mutate(
    { deviceId, input },
    {
      onSuccess: () => {
        isStepUpOpen.value = false
        idpReauth.value = null
        toasts.success(t('settings.security.devices.forgetSuccess'))
      },
      onError: (error) => {
        if (handleIdpChallenge(error)) {
          return
        }
        if (isStepUpLocked(error)) {
          toasts.error(t('settings.security.stepUp.tooManyAttempts'))
        } else if (isStepUpFailed(error)) {
          toasts.error(t('settings.security.linked.invalidCredentials'))
        } else if (isProblem(error, 'not-found')) {
          isStepUpOpen.value = false
          toasts.error(t('settings.security.devices.forgetNotFound'))
        } else {
          toasts.error(t('settings.security.devices.forgetError'))
        }
      },
    },
  )
}

/** Forgets every device except the current one after step-up. */
function onConfirmOthers(input: StepUpInput): void {
  forgetOthersMutation.mutate(input, {
    onSuccess: () => {
      isForgetOthersOpen.value = false
      forgetOthersReauth.value = null
      toasts.success(t('settings.security.devices.forgetOthersSuccess'))
    },
    onError: (error) => {
      if (handleIdpChallenge(error)) {
        return
      }
      if (isStepUpLocked(error)) {
        toasts.error(t('settings.security.stepUp.tooManyAttempts'))
      } else if (isStepUpFailed(error)) {
        toasts.error(t('settings.security.linked.invalidCredentials'))
      } else {
        toasts.error(t('settings.security.devices.forgetOthersError'))
      }
    },
  })
}

/** Forgets every device, this one included, after step-up; the mutation then leaves for the login page. */
function onConfirmAll(input: StepUpInput): void {
  forgetAllMutation.mutate(input, {
    onError: (error) => {
      if (handleIdpChallenge(error)) {
        return
      }
      if (isStepUpLocked(error)) {
        toasts.error(t('settings.security.stepUp.tooManyAttempts'))
      } else if (isStepUpFailed(error)) {
        toasts.error(t('settings.security.linked.invalidCredentials'))
      } else {
        toasts.error(t('settings.security.devices.forgetAllError'))
      }
    },
  })
}
</script>

<template>
  <Card class="flex flex-col gap-3">
    <div class="flex flex-wrap items-start justify-between gap-2">
      <div class="flex flex-col gap-1">
        <h2 class="text-card-heading">{{ t('settings.security.devices.title') }}</h2>
        <p class="text-hint">{{ t('settings.security.devices.subtitle') }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <Button
          v-if="otherDevicesCount > 0"
          variant="outline"
          size="sm"
          @click="isForgetOthersOpen = true"
        >
          {{ t('settings.security.devices.forgetOthers') }}
        </Button>
        <Button variant="outline" size="sm" @click="isForgetAllOpen = true">
          {{ t('settings.security.devices.forgetAll') }}
        </Button>
      </div>
    </div>

    <!-- Loading -->
    <div v-if="isPending" class="flex flex-col gap-2" aria-busy="true">
      <Skeleton v-for="n in 2" :key="n" class="h-14 w-full rounded-input" />
    </div>

    <!-- Error -->
    <div v-else-if="isError" class="flex flex-col items-start gap-2">
      <p class="text-hint">{{ t('settings.security.devices.error') }}</p>
      <Button variant="outline" size="sm" @click="() => refetch()">
        {{ t('settings.security.retry') }}
      </Button>
    </div>

    <!-- Empty -->
    <p v-else-if="devices.length === 0" class="text-hint">
      {{ t('settings.security.devices.empty') }}
    </p>

    <!-- List -->
    <ul v-else class="divide-y divide-border overflow-hidden rounded-card border border-border">
      <li
        v-for="device in devices"
        :key="device.id"
        class="flex items-center justify-between gap-3 px-4 py-3"
      >
        <div class="flex min-w-0 items-center gap-3">
          <Monitor class="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div class="min-w-0">
            <div class="flex min-w-0 items-center gap-2">
              <p class="text-body">{{ deviceLabel(device) }}</p>
              <Badge v-if="device.isCurrent" variant="secondary" class="shrink-0">
                {{ t('settings.security.devices.current') }}
              </Badge>
            </div>
            <p class="text-hint">
              {{
                t('settings.security.devices.lastSeen', {
                  date: formatDateTime(device.lastSeenAt),
                })
              }}
            </p>
          </div>
        </div>
        <Button
          variant="ghostDestructive"
          size="icon-sm"
          :disabled="device.isCurrent"
          :aria-label="t('settings.security.devices.forget')"
          @click="openForget(device)"
        >
          <Trash2 class="size-4" aria-hidden="true" />
        </Button>
      </li>
    </ul>

    <StepUpDialog
      v-model:open="isStepUpOpen"
      v-model:reauth="idpReauth"
      action="profile_device_forget"
      :pending-context="deviceIdToForget === null ? {} : { deviceId: deviceIdToForget }"
      :title="t('settings.security.devices.forgetTitle')"
      :description="t('settings.security.devices.forgetDescription')"
      :confirm-label="t('settings.security.devices.forgetConfirm')"
      :require-password="props.hasLocalPassword"
      :require-mfa="props.mfaEnabled"
      destructive
      :pending="forgetMutation.isPending.value"
      @confirm="onConfirm"
    />

    <StepUpDialog
      v-model:open="isForgetOthersOpen"
      v-model:reauth="forgetOthersReauth"
      action="profile_devices_forget_others"
      :title="t('settings.security.devices.forgetOthersTitle')"
      :description="t('settings.security.devices.forgetOthersDescription')"
      :confirm-label="t('settings.security.devices.forgetOthersConfirm')"
      :require-password="props.hasLocalPassword"
      :require-mfa="props.mfaEnabled"
      destructive
      :pending="forgetOthersMutation.isPending.value"
      @confirm="onConfirmOthers"
    />

    <StepUpDialog
      v-model:open="isForgetAllOpen"
      v-model:reauth="forgetAllReauth"
      action="profile_devices_forget_all"
      :title="t('settings.security.devices.forgetAllTitle')"
      :description="t('settings.security.devices.forgetAllDescription')"
      :confirm-label="t('settings.security.devices.forgetAllConfirm')"
      :require-password="props.hasLocalPassword"
      :require-mfa="props.mfaEnabled"
      destructive
      :pending="forgetAllMutation.isPending.value"
      @confirm="onConfirmAll"
    />
  </Card>
</template>
