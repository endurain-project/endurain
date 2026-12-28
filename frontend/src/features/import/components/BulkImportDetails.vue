<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ErrorState } from '@/components/ui/error-state'
import { Pagination } from '@/components/ui/pagination'
import { Skeleton } from '@/components/ui/skeleton'
import { useListPagination } from '@/composables/useListPagination'
import { useToasts } from '@/composables/useToasts'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import BulkImportProgress from '@/features/import/components/BulkImportProgress.vue'
import {
  useBulkImportItemsQuery,
  useBulkImportQuery,
  useBulkImportUndo,
} from '@/features/import/composables/useImportHistory'
import type { BulkImportItem, BulkImportItemCounts } from '@/features/import/services/import'
import { type ActivityIngestionJob, isTerminalIngestionJob } from '@/features/upload/types'
import { runningJobId } from '@/services/jobStatus'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The bulk import to show. */
  job: ActivityIngestionJob
}>()

const { t } = useI18n()
const { formatDate, formatDateTime } = useDateTimeFormat()
const toasts = useToasts()

const summaryQuery = useBulkImportQuery(() => props.job.id)
const summary = computed(() => summaryQuery.data.value)

const page = ref(1)
const { recordsPerPage } = useRecordsPerPage()
const itemsQuery = useBulkImportItemsQuery(() => props.job.id, page, recordsPerPage)
const items = computed(() => itemsQuery.data.value?.items ?? [])
const { totalPages } = useListPagination(
  page,
  () => itemsQuery.data.value?.total ?? 0,
  recordsPerPage,
)

const isError = computed(() => summaryQuery.isError.value || itemsQuery.isError.value)

const { start, job: undo, running: undoing } = useBulkImportUndo(props.job.id)
const isConfirmOpen = ref(false)

/** Whether the counts name nothing at all. */
function isNothing(counts: BulkImportItemCounts): boolean {
  return Object.values(counts).every((count) => count === 0)
}

const deletesNothing = computed(() => !summary.value || isNothing(summary.value.undo_deletes))
const canUndo = computed(() => isTerminalIngestionJob(props.job) && items.value.length > 0)

/** What the undo deletes, how much of it the user changed since, and what it leaves. */
const confirmation = computed(() => {
  if (!summary.value) {
    return ''
  }
  const { undo_deletes, undo_deletes_changed, undo_keeps } = summary.value
  const parts = [t('settings.import.undo.deletes', { ...undo_deletes })]
  if (undo_deletes_changed > 0) {
    parts.push(t('settings.import.undo.changed', { changed: undo_deletes_changed }))
  }
  if (!isNothing(undo_keeps)) {
    parts.push(t('settings.import.undo.keeps', { ...undo_keeps }))
  }
  parts.push(t('settings.import.undo.final'))
  return parts.join(' ')
})

/** The line under an item's name: when an activity started, a health record's day, or what else the item is. */
function itemHint(item: BulkImportItem): string {
  if (item.date) {
    return formatDate(item.date, 'UTC')
  }
  return item.kind === 'activity' && item.start_time
    ? formatDateTime(item.start_time)
    : t(`settings.import.history.kind.${item.kind}`)
}

/** Reads the summary and the items again after a failed load. */
function retry(): void {
  void summaryQuery.refetch()
  void itemsQuery.refetch()
}

/** Asks for the undo; its progress then shows in place of the button. */
function confirmUndo(): void {
  start.mutate(undefined, {
    onSuccess: () => {
      isConfirmOpen.value = false
    },
    onError: (error) => {
      isConfirmOpen.value = false
      // A running undo named by the refusal is followed instead.
      if (runningJobId(error) === null) {
        toasts.error(t('settings.import.undo.error'))
      }
    },
  })
}
</script>

<template>
  <div class="flex flex-col gap-3 border-t border-border px-4 py-3">
    <BulkImportProgress :job="job" />

    <ErrorState v-if="isError" :title="t('settings.import.history.error')" @retry="retry">
      <template #action="{ retry: again }">
        <Button variant="outline" @click="again">{{ t('settings.import.history.retry') }}</Button>
      </template>
    </ErrorState>
    <div v-else-if="!summary || itemsQuery.isPending.value" class="space-y-2" aria-busy="true">
      <Skeleton class="h-4 w-1/2" />
      <Skeleton class="h-4 w-1/3" />
    </div>
    <template v-else>
      <p v-if="items.length === 0" class="text-hint">{{ t('settings.import.history.none') }}</p>
      <ul v-else class="divide-y divide-border">
        <li v-for="item in items" :key="item.id" class="py-2">
          <RouterLink
            v-if="item.kind === 'activity' || item.kind === 'gear'"
            :to="{ name: item.kind, params: { id: item.id } }"
            class="text-item-title hover:underline"
          >
            {{ item.name || t(`settings.import.history.kind.${item.kind}`) }}
          </RouterLink>
          <p v-else class="text-item-title">
            {{ item.name || t(`settings.import.history.kind.${item.kind}`) }}
          </p>
          <p class="text-hint">{{ itemHint(item) }}</p>
          <p v-if="item.kept_reason" class="text-hint">
            {{ t(`settings.import.history.reason.${item.kept_reason}`) }}
          </p>
          <p v-else-if="item.changed" class="text-hint">
            {{ t('settings.import.history.changed') }}
          </p>
        </li>
      </ul>
      <Pagination v-if="totalPages > 1" v-model:page="page" :total-pages="totalPages" />

      <div role="status" aria-live="polite" class="text-hint empty:hidden">
        <template v-if="undo?.status === 'succeeded'">{{
          t('settings.import.undo.done', { ...undo.deleted })
        }}</template>
        <template v-else-if="undo?.status === 'failed'">{{
          t('settings.import.undo.failed')
        }}</template>
        <template v-else-if="undo">{{
          t('settings.import.undo.progress', { activities: undo.deleted.activities })
        }}</template>
      </div>

      <div v-if="canUndo" class="flex flex-wrap items-center justify-between gap-3">
        <p class="text-hint">
          <template v-if="deletesNothing">{{ t('settings.import.undo.nothing') }}</template>
          <template v-else-if="summary.undo_until">{{
            t('settings.import.undo.until', { date: formatDate(summary.undo_until) })
          }}</template>
        </p>
        <Button
          variant="destructive"
          size="sm"
          :disabled="undoing || deletesNothing"
          @click="isConfirmOpen = true"
        >
          {{ t('settings.import.undo.button') }}
        </Button>
      </div>
    </template>

    <ConfirmDialog
      v-model:open="isConfirmOpen"
      :title="t('settings.import.undo.title')"
      :description="confirmation"
      :confirm-label="t('settings.import.undo.confirm')"
      :cancel-label="t('settings.import.undo.cancel')"
      :close-label="t('settings.import.undo.close')"
      :pending="start.isPending.value"
      @confirm="confirmUndo"
    />
  </div>
</template>
