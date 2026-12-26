<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartLockedDays } from '@/composables/useChartProvider'

import TrainingLoadChart from '@/features/training/components/TrainingLoadChart.vue'
import TrainingLoadSummary from '@/features/training/components/TrainingLoadSummary.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { todayIsoDate } from '@/utils/datetime'
import { loadRangeFor, type LoadRangeKey } from '@/features/training/utils/loadRange'
import { useTrainingLoadQuery } from '@/features/training/composables/useTrainingLoad'

const props = defineProps<{
  /** The window the series spans, ending today. */
  range: LoadRangeKey
  /** Whether the daily load chart shows under the fitness, fatigue and form curve. */
  daily?: boolean
}>()

const { t } = useI18n()

// The window ends today; it is fixed for the life of the panel so a range switch changes only its start.
const today = todayIsoDate()
const loadQuery = useTrainingLoadQuery(() => loadRangeFor(props.range, today))
const loadDays = computed(() => loadQuery.data.value?.days ?? [])
const lastDay = computed(() => loadDays.value[loadDays.value.length - 1] ?? null)
const lockedDays = computed(() => loadQuery.data.value?.lockedDays ?? 0)
/** The part of the window the charts leave out, or `undefined` when the whole window is served. */
const locked = computed<ChartLockedDays | undefined>(() => {
  const days = loadQuery.data.value?.detailDays ?? null
  if (days === null || lockedDays.value === 0) {
    return undefined
  }
  return {
    share: lockedDays.value / (lockedDays.value + loadDays.value.length),
    message: t('activities.alerts.detailDays', { count: days }, days),
  }
})
// Days that are left out may have a load, so their window is never called empty.
const hasLoad = computed(
  () => lockedDays.value > 0 || loadDays.value.some((day) => day.load > 0 || day.fitness > 0),
)
const updating = computed(() => loadQuery.data.value?.updating ?? false)
</script>

<template>
  <Card v-if="loadQuery.isError.value">
    <ErrorState
      :title="t('training.load.error.title')"
      :description="t('training.load.error.description')"
    >
      <template #action>
        <Button variant="outline" @click="loadQuery.refetch()">
          {{ t('training.error.retry') }}
        </Button>
      </template>
    </ErrorState>
  </Card>
  <div v-else-if="loadQuery.isPending.value" class="flex flex-col gap-3" aria-busy="true">
    <Skeleton class="h-24 rounded-card" />
    <Skeleton class="h-72 rounded-card" />
  </div>
  <template v-else>
    <p
      v-if="updating"
      class="text-meta text-muted-foreground"
      role="status"
      aria-live="polite"
      data-testid="training-load-updating"
    >
      {{ t('training.load.updating') }}
    </p>
    <Card v-if="!hasLoad" data-testid="training-load-empty">
      <EmptyState
        :title="t('training.load.empty.title')"
        :description="t('training.load.empty.description')"
      />
    </Card>
    <template v-else>
      <TrainingLoadSummary v-if="lastDay" :day="lastDay" />
      <!-- The charts show this in place of the days they leave out, where a screen reader cannot read it. -->
      <p v-if="locked" class="sr-only" data-testid="training-load-locked">{{ locked.message }}</p>
      <TrainingLoadChart :days="loadDays" :locked="locked" variant="curve" />
      <TrainingLoadChart v-if="daily" :days="loadDays" :locked="locked" variant="daily" />
    </template>
  </template>
</template>
