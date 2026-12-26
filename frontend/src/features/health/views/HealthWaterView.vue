<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Droplet, Plus, Target } from '@lucide/vue'

import type { HealthInterval, WaterEntry } from '@/features/health/types'

import HealthDetailNote from '@/features/health/components/HealthDetailNote.vue'
import HealthEmptyState from '@/features/health/components/HealthEmptyState.vue'
import HealthWaterChart from '@/features/health/components/HealthWaterChart.vue'
import HealthWaterFormDialog from '@/features/health/components/HealthWaterFormDialog.vue'
import HealthWaterListItem from '@/features/health/components/HealthWaterListItem.vue'
import HealthWaterTargetDialog from '@/features/health/components/HealthWaterTargetDialog.vue'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ListPanel } from '@/components/ui/list-panel'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useChartProvider } from '@/composables/useChartProvider'
import { useListPagination } from '@/composables/useListPagination'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import { useDataSourceLabels } from '@/features/health/composables/useDataSourceLabels'
import {
  useDeleteWaterEntryMutation,
  useHealthTargetsQuery,
  useWaterDaysQuery,
  useHealthChartQuery,
} from '@/features/health/composables/useHealth'
import { useHealthDetailWindow } from '@/features/health/composables/useHealthDetailWindow'

const { t } = useI18n()
const toasts = useToasts()
const { data: currentUser } = useCurrentUser()
const chart = useChartProvider()
const { labelOf } = useDataSourceLabels()

const units = computed(() => currentUser.value?.units ?? 'metric')

/** Selectable time windows for the water history, in display order. */
const INTERVAL_OPTIONS: HealthInterval[] = [
  'last_7_days',
  'last_30_days',
  'last_90_days',
  'last_year',
  'all_time',
]

const interval = ref<HealthInterval>('last_7_days')
const page = ref(1)

// Page size follows the server's enforced `num_records_per_page` setting.
const { recordsPerPage } = useRecordsPerPage()

const targetsQuery = useHealthTargetsQuery()
const targets = computed(() => targetsQuery.data.value ?? null)
const targetMl = computed(() => targets.value?.waterMl ?? null)

const listQuery = useWaterDaysQuery(page, recordsPerPage, interval)
const chartQuery = useHealthChartQuery('water', interval)

/** Days with water on the current page (newest first), each with the record of every source. */
const days = computed(() => listQuery.data.value?.records ?? [])
/** Server-reported number of days across all pages. */
const totalCount = computed(() => listQuery.data.value?.total ?? 0)

// Numbered pagination: derives the page count and clamps the page when the
// total shrinks (e.g. after deleting the last entry on the final page).
const { totalPages, reset: resetPage } = useListPagination(page, totalCount, recordsPerPage)

const isPending = computed(() => listQuery.isPending.value)
const isError = computed(() => listQuery.isError.value)
const isEmpty = computed(() => !isPending.value && !isError.value && days.value.length === 0)

/**
 * The whole interval's chart series, independent of the list's page. `null` when no chart
 * provider is bundled or the interval holds nothing to plot.
 */
const chartSeries = computed(() => {
  const series = chartQuery.data.value
  return chart.isAvailable && series && series.points.length > 0 ? series : null
})

const { detailDays, locked } = useHealthDetailWindow(interval)

// Changing the interval changes the result set, so restart at the first page.
watch(interval, resetPage)

// Add/edit dialog state. `editingEntry` null means "add".
const isFormOpen = ref(false)
const editingEntry = ref<WaterEntry | null>(null)

function openAdd(): void {
  editingEntry.value = null
  isFormOpen.value = true
}

function openEdit(entry: WaterEntry): void {
  editingEntry.value = entry
  isFormOpen.value = true
}

// Target dialog state.
const isTargetOpen = ref(false)

function openTarget(): void {
  isTargetOpen.value = true
}

function onDialogSuccess(message: string): void {
  toasts.success(message)
}

function onDialogError(message: string): void {
  toasts.error(message)
}

// Delete dialog state.
const isDeleteOpen = ref(false)
const entryToDelete = ref<WaterEntry | null>(null)
const deleteMutation = useDeleteWaterEntryMutation()

function openDelete(entry: WaterEntry): void {
  entryToDelete.value = entry
  isDeleteOpen.value = true
}

function confirmDelete(): void {
  const entry = entryToDelete.value
  if (!entry) {
    return
  }
  deleteMutation.mutate(
    { id: entry.id, version: entry.version },
    {
      onSuccess: () => {
        isDeleteOpen.value = false
        toasts.success(t('health.water.delete.success'))
      },
      onError: (error) => {
        if (isStaleWrite(error)) {
          isDeleteOpen.value = false
        }
        toasts.error(isStaleWrite(error) ? t('app.staleError') : t('health.water.delete.error'))
      },
    },
  )
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('health.water.title') }}</h1>
      <p class="text-body">{{ t('health.water.subtitle') }}</p>
    </header>

    <!-- Action bar: log / set-target buttons on the left, interval filter on the right. -->
    <div class="flex flex-wrap items-center gap-2">
      <Button @click="openAdd">
        <Plus class="size-4" aria-hidden="true" />
        {{ t('health.water.logButton') }}
      </Button>
      <Button variant="outline" :disabled="!targets" @click="openTarget">
        <Target class="size-4" aria-hidden="true" />
        {{ t('health.water.targetButton') }}
      </Button>
      <div class="ms-auto w-full sm:w-36">
        <Select v-model="interval" :aria-label="t('health.water.interval.label')">
          <option v-for="option in INTERVAL_OPTIONS" :key="option" :value="option">
            {{ t(`health.water.interval.${option}`) }}
          </option>
        </Select>
      </div>
    </div>

    <!-- The chart shows this in place of the days it leaves out, where a screen reader cannot read it. -->
    <HealthDetailNote v-if="chartSeries" :detail-days="detailDays" class="sr-only" />
    <HealthWaterChart
      v-if="chartSeries"
      :series="chartSeries"
      :locked="locked"
      :target-ml="targetMl"
      :units="units"
    />
    <Alert v-else-if="chartQuery.isError.value" kind="error">
      {{ t('health.chartError') }}
    </Alert>

    <ListPanel
      v-model:page="page"
      :is-loading="isPending"
      :is-error="isError"
      :is-empty="isEmpty"
      :show-header="false"
      :error-title="t('health.water.error.title')"
      :error-description="t('health.water.error.description')"
      :retry-label="t('health.water.error.retry')"
      paginated
      :total-pages="totalPages"
      @retry="listQuery.refetch()"
    >
      <template #loading>
        <div class="divide-y divide-border" aria-busy="true">
          <div v-for="n in 6" :key="n" class="px-4 py-3">
            <Skeleton class="h-4 w-1/4" />
            <Skeleton class="mt-2 h-3 w-1/3" />
          </div>
        </div>
      </template>

      <template #empty>
        <HealthEmptyState
          :title="t('health.water.empty.title')"
          :description="t('health.water.empty.description')"
          :detail-days="detailDays"
        >
          <template #icon>
            <Droplet class="size-8" aria-hidden="true" />
          </template>
          <template #action>
            <Button @click="openAdd">
              <Plus class="size-4" aria-hidden="true" />
              {{ t('health.water.logButton') }}
            </Button>
          </template>
        </HealthEmptyState>
      </template>

      <ul class="divide-y divide-border">
        <li v-for="day in days" :key="day.date">
          <HealthWaterListItem
            :day="day"
            :label-of="labelOf"
            :units="units"
            @edit="openEdit"
            @delete="openDelete"
          />
        </li>
      </ul>
      <HealthDetailNote v-if="page === totalPages" :detail-days="detailDays" class="px-4 py-3" />
    </ListPanel>

    <HealthWaterFormDialog
      v-model:open="isFormOpen"
      :entry="editingEntry"
      :units="units"
      @success="onDialogSuccess"
      @error="onDialogError"
    />
    <HealthWaterTargetDialog
      v-if="targets"
      v-model:open="isTargetOpen"
      :targets="targets"
      :units="units"
      @success="onDialogSuccess"
      @error="onDialogError"
    />
    <ConfirmDialog
      v-model:open="isDeleteOpen"
      :title="t('health.water.delete.title')"
      :description="t('health.water.delete.body')"
      :confirm-label="t('health.water.delete.confirm')"
      :cancel-label="t('health.water.delete.cancel')"
      :close-label="t('health.water.delete.close')"
      :pending="deleteMutation.isPending.value"
      @confirm="confirmDelete"
    />
  </section>
</template>
