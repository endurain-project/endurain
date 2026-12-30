<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown, FolderInput } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { SectionCard } from '@/components/ui/section-card'
import { INTEGRATION_LOGOS } from '@/constants/integrationLogos'
import UploadProgress from '@/components/UploadProgress.vue'
import { useToasts } from '@/composables/useToasts'
import BulkImportProgress from '@/features/import/components/BulkImportProgress.vue'
import {
  useBulkImportFromArchiveMutation,
  useBulkImportFromFolderMutation,
  useBulkImportJob,
} from '@/features/import/composables/useImport'
import type { BulkImportSource } from '@/features/import/services/import'
import { isTerminalIngestionJob } from '@/features/upload/types'
import { bulkImportStartErrorKey } from '@/features/import/services/startError'

/** The layouts this card imports; a Strava export has its own card, for its gear files. */
type CardSource = Exclude<BulkImportSource, 'strava'>

const props = defineProps<{
  /** The layout of the files this card imports. */
  source: CardSource
}>()

/** The texts of each card; a Garmin export also brings its gear, which its menu items say. */
const TEXTS: Record<
  CardSource,
  { title: string; subtitle: string; upload: string; folder: string }
> = {
  generic: {
    title: 'settings.import.bulk.title',
    subtitle: 'settings.import.bulk.subtitle',
    upload: 'settings.import.activitiesUpload',
    folder: 'settings.import.activitiesFolder',
  },
  garmin: {
    title: 'settings.import.garmin.title',
    subtitle: 'settings.import.garmin.subtitle',
    upload: 'settings.import.garmin.upload',
    folder: 'settings.import.garmin.folder',
  },
}

const { t } = useI18n()
const toasts = useToasts()

const fromFolder = useBulkImportFromFolderMutation()
const { mutate: importArchive, percent } = useBulkImportFromArchiveMutation(props.source, {
  onAccepted,
  onError,
})

const texts = computed(() => TEXTS[props.source])
const job = useBulkImportJob(props.source)
const archiveInput = ref<HTMLInputElement | null>(null)

const running = computed(
  () =>
    fromFolder.isPending.value ||
    percent.value !== null ||
    (job.value !== null && !isTerminalIngestionJob(job.value)),
)

function onAccepted(): void {
  toasts.info(t('settings.import.bulk.started'))
}

function onError(error: Error): void {
  toasts.error(t(bulkImportStartErrorKey(error, props.source) ?? 'settings.import.bulk.error'))
}

function importFromFolder(): void {
  fromFolder.mutate(props.source, {
    onSuccess: onAccepted,
    onError,
  })
}

function chooseArchive(): void {
  archiveInput.value?.click()
}

function onArchiveChosen(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  // Reset so choosing the same file again still fires `change`.
  input.value = ''
  if (!file) {
    return
  }
  importArchive(file)
}
</script>

<template>
  <SectionCard :title="t(texts.title)" :description="t(texts.subtitle)">
    <template #media>
      <img
        v-if="source === 'garmin'"
        :src="INTEGRATION_LOGOS.garminApp"
        :alt="t(texts.title)"
        class="size-10 shrink-0 object-contain rounded"
      />
      <div
        v-else
        class="flex size-10 shrink-0 items-center justify-center rounded-full bg-muted-foreground/15 text-muted-foreground"
      >
        <FolderInput class="size-5" aria-hidden="true" />
      </div>
    </template>
    <template #actions>
      <DropdownMenu>
        <DropdownMenuTrigger as-child>
          <Button variant="outline" size="sm" :disabled="running">
            {{ t('settings.import.menu') }}
            <ChevronDown class="size-4" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" class="w-64">
          <DropdownMenuItem @select="chooseArchive">
            {{ t(texts.upload) }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="importFromFolder">
            {{ t(texts.folder) }}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </template>

    <input
      ref="archiveInput"
      type="file"
      accept=".zip,application/zip"
      class="hidden"
      :aria-label="t(texts.upload)"
      @change="onArchiveChosen"
    />

    <UploadProgress v-if="percent !== null" :percent="percent" />
    <BulkImportProgress v-else-if="job" :job="job" />
  </SectionCard>
</template>
