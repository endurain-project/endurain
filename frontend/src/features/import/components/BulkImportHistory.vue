<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { ListPanel } from '@/components/ui/list-panel'
import BulkImportDetails from '@/features/import/components/BulkImportDetails.vue'
import { useBulkImportsQuery } from '@/features/import/composables/useImportHistory'
import { type ActivityIngestionJob, isTerminalIngestionJob } from '@/features/upload/types'
import { cn } from '@/lib/utils'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const { t, te } = useI18n()
const { formatDateTime } = useDateTimeFormat()

const query = useBulkImportsQuery()
const imports = computed(() => query.data.value?.pages.flatMap((slice) => slice.items) ?? [])

/** The import whose details are shown; one at a time. */
const openId = ref<string | null>(null)

/** Shows an import's details, or hides them when they are shown. */
function toggle(id: string): void {
  openId.value = openId.value === id ? null : id
}

/** The name of the files' layout; plain activity files for one this client does not know. */
function sourceLabel(job: ActivityIngestionJob): string {
  const key = `settings.import.history.source.${job.import_source}`
  return t(te(key) ? key : 'settings.import.history.source.generic')
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <div class="flex flex-col gap-1">
      <h2 class="text-section-heading">{{ t('settings.import.history.title') }}</h2>
      <p class="text-hint">{{ t('settings.import.history.subtitle') }}</p>
    </div>

    <ListPanel
      :is-loading="query.isPending.value"
      :is-error="query.isError.value"
      :is-empty="imports.length === 0"
      :error-title="t('settings.import.history.error')"
      :retry-label="t('settings.import.history.retry')"
      :loading-rows="3"
      @retry="query.refetch()"
    >
      <template #empty>
        <EmptyState variant="filtered" :title="t('settings.import.history.empty')" />
      </template>

      <ul class="divide-y divide-border">
        <li v-for="job in imports" :key="job.id">
          <button
            type="button"
            class="flex w-full items-center justify-between gap-3 px-4 py-3 text-left hover:bg-muted"
            :aria-expanded="openId === job.id"
            :aria-controls="`import-${job.id}`"
            @click="toggle(job.id)"
          >
            <span class="min-w-0">
              <span class="block text-item-title">{{ sourceLabel(job) }}</span>
              <span class="block text-hint">{{ formatDateTime(job.created_at) }}</span>
            </span>
            <span class="flex shrink-0 items-center gap-2">
              <Badge v-if="job.status === 'failed'" variant="destructive">
                {{ t('settings.import.history.failed') }}
              </Badge>
              <Badge v-else-if="!isTerminalIngestionJob(job)" variant="secondary">
                {{ t('settings.import.history.running') }}
              </Badge>
              <Badge v-else-if="job.files_failed" variant="warning">
                {{ t('settings.import.history.filesFailed', { count: job.files_failed }) }}
              </Badge>
              <ChevronDown
                :class="cn('size-4 transition-transform', openId === job.id && 'rotate-180')"
                aria-hidden="true"
              />
            </span>
          </button>
          <BulkImportDetails v-if="openId === job.id" :id="`import-${job.id}`" :job="job" />
        </li>
      </ul>
      <div v-if="query.hasNextPage.value" class="flex justify-center px-4 py-3">
        <Button
          variant="outline"
          size="sm"
          :disabled="query.isFetchingNextPage.value"
          @click="query.fetchNextPage()"
        >
          {{ t('settings.import.history.loadMore') }}
        </Button>
      </div>
    </ListPanel>
  </section>
</template>
