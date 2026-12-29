<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import type { ChartLockedDays } from '@/composables/useChartProvider'
import type { RecordType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { LockedPlaceholder } from '@/components/ui/locked-placeholder'
import { Skeleton } from '@/components/ui/skeleton'
import BestEffortHistoryChart from '@/features/activities/components/BestEffortHistoryChart.vue'
import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import { useBestEffortHistoryQuery } from '@/features/activities/composables/useBestEfforts'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The user whose efforts they are. */
  userId: string
  recordType: RecordType
  units: Units
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()

const query = useBestEffortHistoryQuery(
  () => props.userId,
  () => props.recordType,
)
/** The efforts loaded so far, newest first. */
const efforts = computed(() => query.data.value?.pages.flatMap((slice) => slice.items) ?? [])
const oldestFirst = computed(() => [...efforts.value].reverse())

/** What says how far back the efforts go, for an owner with a limit; `undefined` otherwise. */
const limitMessage = computed(() => {
  const days = query.data.value?.pages[0]?.detailDays ?? null
  return days === null ? undefined : t('activities.alerts.detailDays', { count: days }, days)
})
/**
 * The time before the oldest effort that is not served. While there are slices left to load, what comes before the
 * oldest one on the chart is still to come. How far back the efforts go is not known, so it counts as left out in
 * full.
 */
const locked = computed<ChartLockedDays | undefined>(() =>
  limitMessage.value && !query.hasNextPage.value
    ? { share: 1, message: limitMessage.value }
    : undefined,
)
</script>

<template>
  <div class="flex flex-col gap-3">
    <div v-if="query.isPending.value" class="flex flex-col gap-2" aria-busy="true">
      <Skeleton class="h-56 w-full rounded-input" />
      <Skeleton v-for="n in 3" :key="n" class="h-6 w-full" />
    </div>

    <ErrorState
      v-else-if="query.isError.value && efforts.length === 0"
      :title="t('activities.records.historyError')"
      class="py-4"
    >
      <template #action>
        <Button variant="outline" size="sm" @click="query.refetch()">
          {{ t('activities.error.retry') }}
        </Button>
      </template>
    </ErrorState>

    <template v-else-if="efforts.length === 0">
      <!-- Efforts older than the limit are left out, so this is never said to be empty. -->
      <LockedPlaceholder v-if="limitMessage" shape="curve" :message="limitMessage" class="h-56" />
      <EmptyState v-else variant="filtered" :title="t('activities.records.historyEmpty')" />
    </template>

    <template v-else>
      <BestEffortHistoryChart
        :efforts="oldestFirst"
        :record-type="recordType"
        :units="units"
        :locked="locked"
      />
      <!-- A screen reader cannot read the message inside the chart. -->
      <p v-if="locked" class="sr-only" data-testid="history-detail-days">{{ locked.message }}</p>

      <div class="overflow-x-auto">
        <table class="w-full border-collapse text-meta">
          <thead>
            <tr class="text-caption border-b border-border text-left">
              <th scope="col" class="py-2 pe-3 font-medium">{{ t('activities.records.date') }}</th>
              <th scope="col" class="py-2 font-medium">{{ t('activities.bestEfforts.result') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="effort in efforts"
              :key="effort.activityId"
              class="border-b border-border/60 last:border-0"
            >
              <td class="py-2 pe-3">
                <RouterLink
                  :to="{ name: 'activity', params: { id: effort.activityId } }"
                  class="text-foreground underline underline-offset-2"
                >
                  {{ formatDate(effort.activityStartAt, effort.timezone) || '--' }}
                </RouterLink>
              </td>
              <td class="py-2">
                <RecordEffortValue :effort="effort" :units="units" />
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="query.hasNextPage.value" class="flex justify-center">
        <Button
          variant="outline"
          size="sm"
          :disabled="query.isFetchingNextPage.value"
          @click="query.fetchNextPage()"
        >
          {{ t('activities.records.loadMore') }}
        </Button>
      </div>
      <p
        v-else-if="limitMessage"
        class="text-meta text-muted-foreground"
        data-testid="history-detail-days"
      >
        {{ limitMessage }}
      </p>
    </template>
  </div>
</template>
