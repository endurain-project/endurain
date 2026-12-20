<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus } from '@lucide/vue'

import type {
  EffectiveThreshold,
  Threshold,
  ThresholdMetric,
  TrainingSport,
} from '@/features/training/types'

import TrainingLoadChart from '@/features/training/components/TrainingLoadChart.vue'
import TrainingLoadSettingsCard from '@/features/training/components/TrainingLoadSettingsCard.vue'
import TrainingLoadSummary from '@/features/training/components/TrainingLoadSummary.vue'
import ThresholdFormDialog from '@/features/training/components/ThresholdFormDialog.vue'
import ThresholdMetricCard from '@/features/training/components/ThresholdMetricCard.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useToasts } from '@/composables/useToasts'
import { todayIsoDate } from '@/utils/datetime'
import { isStaleWrite } from '@/services/ifMatch'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { THRESHOLD_METRICS } from '@/features/training/constants'
import { currentThreshold } from '@/features/training/utils/thresholdFormat'
import { LOAD_RANGES, loadRangeFor, type LoadRangeKey } from '@/features/training/utils/loadRange'
import { useTrainingLoadQuery } from '@/features/training/composables/useTrainingLoad'
import {
  useDeleteThresholdMutation,
  useEffectiveThresholdsQuery,
  useThresholdsQuery,
} from '@/features/training/composables/useThresholds'

const { t } = useI18n()
const toasts = useToasts()

const { data: currentUser } = useCurrentUser()
const units = computed(() => currentUser.value?.units ?? 'metric')

// The load window ends today; it is fixed for the life of the view so a switch changes only its start.
const today = todayIsoDate()
const rangeKey = ref<LoadRangeKey>('months3')
const loadQuery = useTrainingLoadQuery(() => loadRangeFor(rangeKey.value, today))
const loadDays = computed(() => loadQuery.data.value?.days ?? [])
const lastDay = computed(() => loadDays.value[loadDays.value.length - 1] ?? null)
const hasLoad = computed(() => loadDays.value.some((day) => day.load > 0 || day.fitness > 0))

/**
 * Switches the load window.
 *
 * @param value - The tab value the switcher emitted.
 */
function selectRange(value: string | number): void {
  rangeKey.value = value as LoadRangeKey
}

const thresholdsQuery = useThresholdsQuery()
const effectiveQuery = useEffectiveThresholdsQuery()
// The sports a threshold heart rate is detected for. Their reads only add a line to the card, so neither their
// loading nor their failure counts for the page.
const runEffectiveQuery = useEffectiveThresholdsQuery('run', () => hasDetectedThresholdHr('run'))
const bikeEffectiveQuery = useEffectiveThresholdsQuery('bike', () => hasDetectedThresholdHr('bike'))
const deleteMutation = useDeleteThresholdMutation()

const isLoading = computed(() => thresholdsQuery.isPending.value || effectiveQuery.isPending.value)
const isError = computed(() => thresholdsQuery.isError.value || effectiveQuery.isError.value)

/** Retries whichever of the two queries failed. */
function retry(): void {
  if (thresholdsQuery.isError.value) {
    void thresholdsQuery.refetch()
  }
  if (effectiveQuery.isError.value) {
    void effectiveQuery.refetch()
  }
}

/**
 * The recorded values of one metric.
 *
 * @param metric - The threshold metric.
 * @returns That metric's rows.
 */
function rowsFor(metric: ThresholdMetric): Threshold[] {
  return (thresholdsQuery.data.value ?? []).filter((row) => row.metric === metric)
}

/**
 * Whether a sport's current threshold heart rate was detected.
 *
 * @param sport - The sport.
 * @returns True when it was.
 */
function hasDetectedThresholdHr(sport: TrainingSport): boolean {
  const rows = rowsFor('threshold_hr').filter((row) => row.sport === sport)
  return currentThreshold(rows, today)?.source === 'detected'
}

/**
 * The value in use today of one metric in each sport it was read for.
 *
 * @param metric - The threshold metric.
 * @returns The values by sport.
 */
function effectiveBySport(
  metric: ThresholdMetric,
): Partial<Record<TrainingSport, EffectiveThreshold | null>> {
  return {
    run: runEffectiveQuery.data.value?.[metric] ?? null,
    bike: bikeEffectiveQuery.data.value?.[metric] ?? null,
  }
}

// Add/edit dialog state. A `null` threshold means "add".
const isFormOpen = ref(false)
const thresholdToEdit = ref<Threshold | null>(null)
const metricToAdd = ref<ThresholdMetric | null>(null)

/**
 * Opens the dialog in add mode.
 *
 * @param metric - The metric to preset, or `null` for none.
 */
function openAdd(metric: ThresholdMetric | null = null): void {
  thresholdToEdit.value = null
  metricToAdd.value = metric
  isFormOpen.value = true
}

/** Opens the dialog in edit mode for the given value. */
function openEdit(threshold: Threshold): void {
  thresholdToEdit.value = threshold
  metricToAdd.value = null
  isFormOpen.value = true
}

// Delete confirmation state.
const isDeleteOpen = ref(false)
const thresholdToDelete = ref<Threshold | null>(null)

/** Opens the delete confirmation for the given value. */
function openDelete(threshold: Threshold): void {
  thresholdToDelete.value = threshold
  isDeleteOpen.value = true
}

/** Deletes the pending value and reports the outcome. */
function confirmDelete(): void {
  const threshold = thresholdToDelete.value
  if (!threshold) {
    return
  }
  deleteMutation.mutate(
    { id: threshold.id, version: threshold.version },
    {
      onSuccess: () => {
        isDeleteOpen.value = false
        toasts.success(t('training.delete.success'))
      },
      onError: (error) => {
        if (isStaleWrite(error)) {
          isDeleteOpen.value = false
        }
        toasts.error(isStaleWrite(error) ? t('app.staleError') : t('training.delete.error'))
      },
    },
  )
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-col gap-1">
        <h1 class="text-page-title">{{ t('training.title') }}</h1>
        <p class="text-body">{{ t('training.subtitle') }}</p>
      </div>
      <Button class="w-full sm:w-auto" @click="openAdd()">
        <Plus class="size-4" aria-hidden="true" />
        {{ t('training.buttonAdd') }}
      </Button>
    </div>

    <section class="flex flex-col gap-3" :aria-label="t('training.load.title')">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-section-heading">{{ t('training.load.title') }}</h2>
        <Tabs :model-value="rangeKey" data-testid="load-range" @update:model-value="selectRange">
          <TabsList :aria-label="t('training.load.rangeLabel')">
            <TabsTrigger v-for="key in LOAD_RANGES" :key="key" :value="key">
              {{ t(`training.load.range.${key}`) }}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>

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
      <Card v-else-if="!hasLoad" data-testid="training-load-empty">
        <EmptyState
          :title="t('training.load.empty.title')"
          :description="t('training.load.empty.description')"
        />
      </Card>
      <template v-else>
        <TrainingLoadSummary v-if="lastDay" :day="lastDay" />
        <TrainingLoadChart :days="loadDays" variant="curve" />
        <TrainingLoadChart :days="loadDays" variant="daily" />
      </template>

      <TrainingLoadSettingsCard />
    </section>

    <h2 class="text-section-heading">{{ t('training.thresholdsTitle') }}</h2>

    <Card v-if="isError">
      <ErrorState
        :title="t('training.error.title')"
        :description="t('training.error.description')"
        @retry="retry"
      >
        <template #action="{ retry: onRetry }">
          <Button variant="outline" @click="onRetry">{{ t('training.error.retry') }}</Button>
        </template>
      </ErrorState>
    </Card>

    <div v-else-if="isLoading" class="grid grid-cols-1 gap-3 xl:grid-cols-2" aria-busy="true">
      <Skeleton v-for="metric in THRESHOLD_METRICS" :key="metric" class="h-56 rounded-card" />
    </div>

    <div v-else class="grid grid-cols-1 gap-3 xl:grid-cols-2">
      <ThresholdMetricCard
        v-for="metric in THRESHOLD_METRICS"
        :key="metric"
        :metric="metric"
        :rows="rowsFor(metric)"
        :effective="effectiveQuery.data.value?.[metric] ?? null"
        :effective-by-sport="effectiveBySport(metric)"
        :units="units"
        @add="openAdd"
        @edit="openEdit"
        @delete="openDelete"
      />
    </div>

    <ThresholdFormDialog
      v-model:open="isFormOpen"
      :threshold="thresholdToEdit"
      :metric="metricToAdd"
      :units="units"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />

    <ConfirmDialog
      v-model:open="isDeleteOpen"
      :title="t('training.delete.title')"
      :description="t('training.delete.body')"
      :confirm-label="t('training.delete.confirm')"
      :cancel-label="t('training.delete.cancel')"
      :close-label="t('training.delete.close')"
      :pending="deleteMutation.isPending.value"
      @confirm="confirmDelete"
    />
  </div>
</template>
