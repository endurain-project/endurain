<script setup lang="ts">
import { defineAsyncComponent, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { PencilLine, Upload } from '@lucide/vue'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useToasts } from '@/composables/useToasts'
import {
  uploadErrorMessage,
  useIsUploading,
  useUploadActivityFileMutation,
} from '@/features/upload/composables/useUpload'
import { ACTIVITY_FILE_ACCEPT } from '@/features/upload/types'

const ActivityCreateDialog = defineAsyncComponent(
  () => import('@/features/activities/components/ActivityCreateDialog.vue'),
)

/**
 * The menu to add an activity, by uploading a file or entering it by hand. The
 * default slot is the button that opens it; the `items` slot adds entries after
 * the two.
 */
defineProps<{
  /** The edge of the button the menu lines up with. */
  align: 'start' | 'center'
}>()

const { t } = useI18n()
const toasts = useToasts()

const isCreateOpen = ref(false)
/** Whether the manual-entry dialog was opened once; it mounts then, so a visit that adds none never reads the profile. */
const isCreateMounted = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const uploadMutation = useUploadActivityFileMutation()
const isUploading = useIsUploading()

/** Opens the manual-entry dialog. */
function openCreateDialog(): void {
  isCreateMounted.value = true
  isCreateOpen.value = true
}

/** Opens the hidden file picker. */
function pickFile(): void {
  fileInput.value?.click()
}

/** Uploads the chosen file, surfacing the outcome as a toast. */
function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) {
    return
  }
  uploadMutation.mutate(file, {
    onSuccess: () => toasts.success(t('home.upload.success')),
    onError: (error) => toasts.error(uploadErrorMessage(error, t)),
  })
}
</script>

<template>
  <DropdownMenu>
    <DropdownMenuTrigger as-child>
      <slot />
    </DropdownMenuTrigger>
    <DropdownMenuContent :align="align">
      <DropdownMenuItem :disabled="isUploading" @select="pickFile">
        <Upload class="size-4" aria-hidden="true" />
        <span>{{ t('home.addActivityMenu.upload') }}</span>
      </DropdownMenuItem>
      <DropdownMenuItem @select="openCreateDialog">
        <PencilLine class="size-4" aria-hidden="true" />
        <span>{{ t('home.addActivityMenu.manual') }}</span>
      </DropdownMenuItem>
      <slot name="items" />
    </DropdownMenuContent>
  </DropdownMenu>
  <input
    ref="fileInput"
    type="file"
    class="hidden"
    :accept="ACTIVITY_FILE_ACCEPT"
    @change="onFileChange"
  />
  <ActivityCreateDialog v-if="isCreateMounted" v-model:open="isCreateOpen" />
</template>
