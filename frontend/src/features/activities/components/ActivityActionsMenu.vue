<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import {
  CloudDownload,
  Download,
  EllipsisVertical,
  ImagePlus,
  Pencil,
  Scissors,
  Trash2,
} from '@lucide/vue'

import type { Activity, ActivityDownloads, ActivitySummary } from '@/features/activities/types'

import { downloadBlob } from '@/lib/download'
import { IMAGE_ACCEPTED_TYPES } from '@/lib/imageTypes'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Spinner } from '@/components/ui/spinner'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import {
  type ActivityFileDownload,
  isOriginalFileMissing,
  useDeleteActivityMutation,
  useDownloadActivityFileMutation,
  useRefetchActivityFileMutation,
  useUploadActivityMediaMutation,
} from '@/features/activities/composables/useActivityDetail'
import { activityTypeIsMultisport } from '@/features/activities/utils/activityType'
import ActivityEditDialog from '@/features/activities/components/ActivityEditDialog.vue'

const props = withDefaults(
  defineProps<{
    /** The activity (a list row or the full read) these owner-only actions apply to. */
    activity: ActivitySummary | Activity
    /** The files the owner can download; none are offered without it, as on a feed card. */
    downloads?: ActivityDownloads
    /** Whether this activity can be trimmed, which the detail view knows and a feed card does not. */
    trimmable?: boolean
  }>(),
  { downloads: undefined, trimmable: false },
)

/** Whether the detail view is showing the trim strip; the item reads as the state it leads to. */
const trimming = defineModel<boolean>('trimming', { default: false })

const { t } = useI18n()
const router = useRouter()
const toasts = useToasts()

const deleteMutation = useDeleteActivityMutation()
const uploadMutation = useUploadActivityMediaMutation(() => props.activity.id)
const downloadMutation = useDownloadActivityFileMutation()
const refetchMutation = useRefetchActivityFileMutation()
const isDeleteOpen = ref(false)
const isEditOpen = ref(false)
/** A leg is deleted only with its multisport activity, so it offers no delete. */
const canDelete = computed(() => props.activity.parentActivityId === null)
const deleteBodyKey = computed(() =>
  activityTypeIsMultisport(props.activity.activityType)
    ? 'activities.actions.deleteMultisportBody'
    : 'activities.actions.deleteBody',
)
const fileInput = ref<HTMLInputElement | null>(null)
/** Offered while the original file is missing and Garmin Connect can serve it again. */
const canRefetch = computed(
  () =>
    !!props.downloads && !props.downloads.originalFormat && props.downloads.canRefetchFromGarmin,
)

/** Opens the native file picker for the Add photo action. */
function openFilePicker(): void {
  fileInput.value?.click()
}

/** Uploads the chosen image, resetting the input so the same file re-selects. */
async function onFileSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  input.value = ''
  if (!file) {
    return
  }
  if (!file.type.startsWith('image/')) {
    toasts.error(t('activities.media.invalidType'))
    return
  }
  try {
    await uploadMutation.mutateAsync(file)
    toasts.success(t('activities.media.uploadSuccess'))
  } catch {
    toasts.error(t('activities.media.uploadError'))
  }
}

/**
 * Downloads one of the activity's files and saves it as `activity_<id>.<extension>`.
 *
 * @param file - The original file, or the format to write the activity as.
 * @param extension - The saved file's extension.
 */
async function download(file: ActivityFileDownload, extension: string): Promise<void> {
  try {
    const blob = await downloadMutation.mutateAsync({ id: props.activity.id, file })
    downloadBlob(blob, `activity_${props.activity.id}.${extension}`)
  } catch (error) {
    if (!isOriginalFileMissing(error)) {
      toasts.error(t('activities.actions.downloadError'))
    } else if (props.downloads?.canRefetchFromGarmin) {
      toasts.error(t('activities.actions.originalMissingRefetch'))
    } else {
      toasts.error(t('activities.actions.originalMissingUpload'))
    }
  }
}

/**
 * Fetches the missing original file from Garmin Connect again. When the activity was a leg of a
 * Garmin Connect multisport activity stored on its own, it is now grouped under a new multisport
 * activity, which is opened.
 */
async function refetchOriginal(): Promise<void> {
  toasts.info(t('activities.actions.refetchStarted'))
  try {
    const refetched = await refetchMutation.mutateAsync(props.activity.id)
    if (refetched?.parentActivityId) {
      toasts.success(t('activities.actions.refetchGrouped'))
      await router.push({ name: 'activity', params: { id: refetched.parentActivityId } })
    } else {
      toasts.success(t('activities.actions.refetchSuccess'))
    }
  } catch {
    toasts.error(t('activities.actions.refetchError'))
  }
}

/** Deletes the activity, then returns to the home feed. */
async function confirmDelete(): Promise<void> {
  try {
    await deleteMutation.mutateAsync({
      id: props.activity.id,
      version: props.activity.version,
    })
    isDeleteOpen.value = false
    toasts.success(t('activities.actions.deleteSuccess'))
    await router.push({ name: 'home' })
  } catch (error) {
    if (isStaleWrite(error)) {
      isDeleteOpen.value = false
    }
    toasts.error(isStaleWrite(error) ? t('app.staleError') : t('activities.actions.deleteError'))
  }
}
</script>

<template>
  <span
    v-if="uploadMutation.isPending.value"
    role="status"
    class="flex items-center gap-1 text-hint"
  >
    <Spinner size="sm" />
    <span class="sr-only sm:not-sr-only">{{ t('app.upload.uploading') }}</span>
  </span>
  <DropdownMenu>
    <DropdownMenuTrigger
      class="flex cursor-pointer items-center rounded-input p-1 text-muted-foreground outline-none transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/30"
      :aria-label="t('activities.actions.menu')"
    >
      <EllipsisVertical class="size-5" />
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end">
      <DropdownMenuItem :disabled="uploadMutation.isPending.value" @select="openFilePicker">
        <ImagePlus class="size-4" />
        <span>{{ t('activities.media.addMedia') }}</span>
      </DropdownMenuItem>
      <DropdownMenuItem @select="isEditOpen = true">
        <Pencil class="size-4" />
        <span>{{ t('activities.actions.edit') }}</span>
      </DropdownMenuItem>
      <!-- Trim needs the activity's samples, which only the detail view has loaded, so a feed
           card never offers it. The item carries the toggle: it names where it takes you. -->
      <DropdownMenuItem v-if="trimmable" data-testid="trim-item" @select="trimming = !trimming">
        <Scissors class="size-4" />
        <span>{{ t(trimming ? 'activities.trim.close' : 'activities.trim.title') }}</span>
      </DropdownMenuItem>
      <template v-if="downloads">
        <DropdownMenuSeparator />
        <DropdownMenuItem
          v-if="downloads.originalFormat"
          :disabled="downloadMutation.isPending.value"
          @select="download('original', downloads.originalFormat)"
        >
          <Download class="size-4" />
          <span>{{
            t('activities.actions.downloadOriginal', {
              format: downloads.originalFormat.toUpperCase(),
            })
          }}</span>
        </DropdownMenuItem>
        <DropdownMenuItem
          v-if="canRefetch"
          :disabled="refetchMutation.isPending.value"
          @select="refetchOriginal"
        >
          <CloudDownload class="size-4" />
          <span>{{ t('activities.actions.refetchFromGarmin') }}</span>
        </DropdownMenuItem>
        <DropdownMenuItem
          v-if="downloads.canExportGpx"
          :disabled="downloadMutation.isPending.value"
          @select="download('gpx', 'gpx')"
        >
          <Download class="size-4" />
          <span>{{ t('activities.actions.exportGpx') }}</span>
        </DropdownMenuItem>
        <DropdownMenuItem
          :disabled="downloadMutation.isPending.value"
          @select="download('tcx', 'tcx')"
        >
          <Download class="size-4" />
          <span>{{ t('activities.actions.exportTcx') }}</span>
        </DropdownMenuItem>
      </template>
      <DropdownMenuSeparator v-if="canDelete" />
      <DropdownMenuItem
        v-if="canDelete"
        class="text-destructive hover:bg-destructive/10 hover:text-destructive focus:bg-destructive/10 focus:text-destructive data-[highlighted]:bg-destructive/10 data-[highlighted]:text-destructive"
        @select="isDeleteOpen = true"
      >
        <Trash2 class="size-4" />
        <span>{{ t('activities.actions.delete') }}</span>
      </DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>

  <input
    ref="fileInput"
    type="file"
    :accept="IMAGE_ACCEPTED_TYPES.join(',')"
    class="hidden"
    @change="onFileSelected"
  />

  <ActivityEditDialog v-model:open="isEditOpen" :activity="activity" />

  <ConfirmDialog
    v-model:open="isDeleteOpen"
    :title="t('activities.actions.deleteTitle')"
    :description="t(deleteBodyKey, { name: activity.name })"
    :confirm-label="t('activities.actions.delete')"
    :cancel-label="t('app.cancel')"
    :close-label="t('app.close')"
    :pending="deleteMutation.isPending.value"
    @confirm="confirmDelete"
  />
</template>
