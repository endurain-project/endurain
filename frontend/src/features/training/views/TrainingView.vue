<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus } from '@lucide/vue'

import type {
  EffectiveZones,
  Threshold,
  ThresholdMetric,
  TrainingSport,
  ZoneKind,
  ZoneSet,
} from '@/features/training/types'

import ThresholdFormDialog from '@/features/training/components/ThresholdFormDialog.vue'
import ThresholdMetricCard from '@/features/training/components/ThresholdMetricCard.vue'
import ZoneKindCard from '@/features/training/components/ZoneKindCard.vue'
import ZoneSetFormDialog from '@/features/training/components/ZoneSetFormDialog.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { THRESHOLD_METRICS, ZONE_KINDS } from '@/features/training/constants'
import {
  useDeleteThresholdMutation,
  useEffectiveThresholdsQuery,
  useThresholdsQuery,
} from '@/features/training/composables/useThresholds'
import {
  useDeleteZoneSetMutation,
  useZoneSetsQuery,
} from '@/features/training/composables/useZones'

const { t } = useI18n()
const toasts = useToasts()

const { data: currentUser } = useCurrentUser()
const units = computed(() => currentUser.value?.units ?? 'metric')

const thresholdsQuery = useThresholdsQuery()
const effectiveQuery = useEffectiveThresholdsQuery()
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

const zoneSetsQuery = useZoneSetsQuery()
const deleteZoneSetMutation = useDeleteZoneSetMutation()

/** What the zone form was opened for. */
interface ZoneTarget {
  kind: ZoneKind
  sport: TrainingSport | null
  zoneSet: ZoneSet | null
  current: EffectiveZones | null
}

const isZoneFormOpen = ref(false)
const zoneTarget = ref<ZoneTarget>({
  kind: 'heart_rate',
  sport: null,
  zoneSet: null,
  current: null,
})

/** Opens the zone form for the kind and sport a card has selected. */
function openZoneForm(target: ZoneTarget): void {
  zoneTarget.value = target
  isZoneFormOpen.value = true
}

// Reset confirmation state.
const isResetOpen = ref(false)
const zoneSetToReset = ref<ZoneSet | null>(null)

/** Opens the reset confirmation for the given zone set. */
function openReset(zoneSet: ZoneSet): void {
  zoneSetToReset.value = zoneSet
  isResetOpen.value = true
}

/** Deletes the pending zone set, so the default zones apply again, and reports the outcome. */
function confirmReset(): void {
  const zoneSet = zoneSetToReset.value
  if (!zoneSet) {
    return
  }
  deleteZoneSetMutation.mutate(
    { id: zoneSet.id, version: zoneSet.version },
    {
      onSuccess: () => {
        isResetOpen.value = false
        toasts.success(t('training.zones.reset.success'))
      },
      onError: (error) => {
        if (isStaleWrite(error)) {
          isResetOpen.value = false
        }
        toasts.error(isStaleWrite(error) ? t('app.staleError') : t('training.zones.reset.error'))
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
        :units="units"
        @add="openAdd"
        @edit="openEdit"
        @delete="openDelete"
      />
    </div>

    <section class="mt-3 flex flex-col gap-3" :aria-label="t('training.zones.title')">
      <div class="flex flex-col gap-1">
        <h2 class="text-card-heading">{{ t('training.zones.title') }}</h2>
        <p class="text-body">{{ t('training.zones.subtitle') }}</p>
      </div>

      <Card v-if="zoneSetsQuery.isError.value">
        <ErrorState
          :title="t('training.zones.error.title')"
          :description="t('training.zones.error.description')"
          @retry="zoneSetsQuery.refetch()"
        >
          <template #action="{ retry: onRetry }">
            <Button variant="outline" @click="onRetry">
              {{ t('training.zones.error.retry') }}
            </Button>
          </template>
        </ErrorState>
      </Card>

      <div
        v-else-if="zoneSetsQuery.isPending.value"
        class="grid grid-cols-1 gap-3 xl:grid-cols-3"
        aria-busy="true"
      >
        <Skeleton v-for="kind in ZONE_KINDS" :key="kind" class="h-72 rounded-card" />
      </div>

      <div v-else class="grid grid-cols-1 gap-3 xl:grid-cols-3">
        <ZoneKindCard
          v-for="kind in ZONE_KINDS"
          :key="kind"
          :kind="kind"
          :zone-sets="zoneSetsQuery.data.value ?? []"
          :units="units"
          @edit="openZoneForm"
          @reset="openReset"
        />
      </div>
    </section>

    <ZoneSetFormDialog
      v-model:open="isZoneFormOpen"
      :kind="zoneTarget.kind"
      :sport="zoneTarget.sport"
      :zone-set="zoneTarget.zoneSet"
      :current="zoneTarget.current"
      :units="units"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />

    <ConfirmDialog
      v-model:open="isResetOpen"
      :title="t('training.zones.reset.title')"
      :description="t('training.zones.reset.body')"
      :confirm-label="t('training.zones.reset.confirm')"
      :cancel-label="t('training.zones.reset.cancel')"
      :close-label="t('training.zones.reset.close')"
      :pending="deleteZoneSetMutation.isPending.value"
      @confirm="confirmReset"
    />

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
