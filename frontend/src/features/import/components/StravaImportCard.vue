<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'
import { RouterLink } from 'vue-router'

import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { INTEGRATION_LOGOS } from '@/constants/integrationLogos'
import { Spinner } from '@/components/ui/spinner'
import UploadProgress from '@/components/UploadProgress.vue'
import { useToasts } from '@/composables/useToasts'
import BulkImportProgress from '@/features/import/components/BulkImportProgress.vue'
import {
  useBulkImportFromArchiveMutation,
  useBulkImportFromFolderMutation,
  useBulkImportJob,
  useImportStravaBikesMutation,
  useImportStravaComponentsMutation,
  useImportStravaShoesMutation,
} from '@/features/import/composables/useImport'
import { isTerminalIngestionJob } from '@/features/upload/types'
import { bulkImportStartErrorKey } from '@/features/import/services/startError'

type PendingChoice = 'archive' | 'bikes' | 'shoes' | 'components'

const { t } = useI18n()
const toasts = useToasts()

const fromFolder = useBulkImportFromFolderMutation()
const { mutate: importArchive, percent } = useBulkImportFromArchiveMutation('strava', {
  onAccepted,
  onError: onActivitiesError,
})
const bikesMutation = useImportStravaBikesMutation()
const shoesMutation = useImportStravaShoesMutation()
const componentsMutation = useImportStravaComponentsMutation()

const job = useBulkImportJob('strava')
const fileInput = ref<HTMLInputElement | null>(null)
const pendingChoice = ref<PendingChoice | null>(null)

const importing = computed(
  () =>
    fromFolder.isPending.value ||
    percent.value !== null ||
    (job.value !== null && !isTerminalIngestionJob(job.value)),
)
const isUploadingCsv = computed(
  () =>
    bikesMutation.isPending.value ||
    shoesMutation.isPending.value ||
    componentsMutation.isPending.value,
)
const isPending = computed(() => importing.value || isUploadingCsv.value)
const accept = computed(() =>
  pendingChoice.value === 'archive' ? '.zip,application/zip' : '.csv,text/csv',
)

function onAccepted(): void {
  toasts.info(t('settings.import.strava.activitiesQueued'))
}

function onActivitiesError(error: Error): void {
  toasts.error(
    t(bulkImportStartErrorKey(error, 'strava') ?? 'settings.import.strava.activitiesError'),
  )
}

function importFromFolder(): void {
  fromFolder.mutate('strava', {
    onSuccess: onAccepted,
    onError: onActivitiesError,
  })
}

function choose(choice: PendingChoice): void {
  pendingChoice.value = choice
  // The input's `accept` is bound to the choice, so let Vue apply it first.
  void Promise.resolve().then(() => fileInput.value?.click())
}

function onFileChosen(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  const choice = pendingChoice.value
  input.value = ''
  pendingChoice.value = null
  if (!file || choice === null) {
    return
  }
  if (choice === 'archive') {
    importArchive(file)
  } else if (choice === 'bikes') {
    bikesMutation.mutate(file, {
      onSuccess: (result) => toasts.success(t('settings.import.strava.bikesSuccess', result)),
      onError: () => toasts.error(t('settings.import.strava.bikesError')),
    })
  } else if (choice === 'shoes') {
    shoesMutation.mutate(file, {
      onSuccess: (result) => toasts.success(t('settings.import.strava.shoesSuccess', result)),
      onError: () => toasts.error(t('settings.import.strava.shoesError')),
    })
  } else {
    componentsMutation.mutate(file, {
      onSuccess: (result) => toasts.success(t('settings.import.strava.componentsSuccess', result)),
      onError: () => toasts.error(t('settings.import.strava.componentsError')),
    })
  }
}
</script>

<template>
  <Card class="flex flex-col gap-3">
    <div class="flex items-center justify-between gap-3">
      <div class="flex min-w-0 items-center gap-3">
        <img
          :src="INTEGRATION_LOGOS.stravaMark"
          :alt="t('settings.import.strava.title')"
          class="size-10 shrink-0 object-contain rounded"
        />
        <div class="min-w-0">
          <h2 class="text-card-heading">{{ t('settings.import.strava.title') }}</h2>
          <p class="text-hint">{{ t('settings.import.strava.subtitle') }}</p>
        </div>
      </div>

      <input ref="fileInput" type="file" :accept="accept" class="hidden" @change="onFileChosen" />

      <DropdownMenu>
        <DropdownMenuTrigger as-child>
          <Button variant="outline" size="sm" :disabled="isPending">
            {{ t('settings.import.menu') }}
            <ChevronDown class="size-4" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" class="w-64">
          <DropdownMenuItem @select="choose('archive')">
            {{ t('settings.import.strava.everythingUpload') }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="importFromFolder">
            {{ t('settings.import.strava.everythingFolder') }}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem @select="choose('bikes')">
            {{ t('settings.import.strava.bikes') }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="choose('shoes')">
            {{ t('settings.import.strava.shoes') }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="choose('components')">
            {{ t('settings.import.strava.components') }}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>

    <Alert kind="info">
      {{ t('settings.import.strava.privacyNotice') }}
      <RouterLink
        :to="{ name: 'settings-profile', query: { tab: 'privacy' } }"
        class="font-medium underline"
      >
        {{ t('settings.import.strava.privacyNoticeLink') }}
      </RouterLink>
    </Alert>

    <p v-if="isUploadingCsv" role="status" class="flex items-center gap-2 text-hint">
      <Spinner size="sm" />
      {{ t('app.upload.uploading') }}
    </p>
    <UploadProgress v-if="percent !== null" :percent="percent" />
    <BulkImportProgress v-else-if="job" :job="job" />
  </Card>
</template>
