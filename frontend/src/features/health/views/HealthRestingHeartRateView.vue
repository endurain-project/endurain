<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { HeartPulse } from '@lucide/vue'

import type { HealthInterval } from '@/features/health/types'

import HealthChartPending from '@/features/health/components/HealthChartPending.vue'
import HealthDetailNote from '@/features/health/components/HealthDetailNote.vue'
import HealthEmptyState from '@/features/health/components/HealthEmptyState.vue'
import HealthIntervalSelect from '@/features/health/components/HealthIntervalSelect.vue'
import HealthRestingHeartRateChart from '@/features/health/components/HealthRestingHeartRateChart.vue'
import HealthRestingHeartRateListItem from '@/features/health/components/HealthRestingHeartRateListItem.vue'
import { ListPanel } from '@/components/ui/list-panel'
import { PageHeader } from '@/components/ui/page-header'
import { useChartProvider } from '@/composables/useChartProvider'
import { useListPagination } from '@/composables/useListPagination'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import { useDataSourceLabels } from '@/features/health/composables/useDataSourceLabels'
import { useHealthChartQuery, useRhrDaysQuery } from '@/features/health/composables/useHealth'
import { useHealthDetailWindow } from '@/features/health/composables/useHealthDetailWindow'

const { t } = useI18n()
const chart = useChartProvider()
const { labelOf } = useDataSourceLabels()

const interval = ref<HealthInterval>('last_7_days')
const page = ref(1)

// Page size follows the server's enforced `num_records_per_page` setting.
const { recordsPerPage } = useRecordsPerPage()

const listQuery = useRhrDaysQuery(page, recordsPerPage, interval)
const chartQuery = useHealthChartQuery('rhr', interval)

/** The night used for each day on the current page (newest first), which gives its heart rate. */
const entries = computed(() =>
  (listQuery.data.value?.records ?? []).flatMap((day) => day.records.slice(0, 1)),
)
/** Server-reported number of days across all pages. */
const totalCount = computed(() => listQuery.data.value?.total ?? 0)

// Numbered pagination: derives the page count and clamps the page when the
// total shrinks.
const { totalPages, reset: resetPage } = useListPagination(page, totalCount, recordsPerPage)

const isPending = computed(() => listQuery.isPending.value)
const isError = computed(() => listQuery.isError.value)
const isEmpty = computed(() => !isPending.value && !isError.value && entries.value.length === 0)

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
</script>

<template>
  <section class="flex flex-col gap-3">
    <PageHeader :title="t('health.rhr.title')" :description="t('health.rhr.subtitle')" />

    <HealthIntervalSelect v-model="interval" />

    <!-- The chart shows this in place of the days it leaves out, where a screen reader cannot read it. -->
    <HealthDetailNote v-if="chartSeries" :detail-days="detailDays" class="sr-only" />
    <HealthRestingHeartRateChart v-if="chartSeries" :series="chartSeries" :locked="locked" />
    <HealthChartPending
      v-else-if="chart.isAvailable && !chartQuery.isSuccess.value"
      :title="t('health.rhr.chartTitle')"
      :is-error="chartQuery.isError.value"
      @retry="chartQuery.refetch()"
    />

    <ListPanel
      v-model:page="page"
      :is-loading="isPending"
      :is-error="isError"
      :is-empty="isEmpty"
      :show-header="false"
      :error-title="t('health.rhr.error.title')"
      :error-description="t('health.rhr.error.description')"
      :retry-label="t('health.rhr.error.retry')"
      paginated
      :total-pages="totalPages"
      @retry="listQuery.refetch()"
    >
      <template #empty>
        <HealthEmptyState
          :title="t('health.rhr.empty.title')"
          :description="t('health.rhr.empty.description')"
          :detail-days="detailDays"
        >
          <template #icon>
            <HeartPulse class="size-8" aria-hidden="true" />
          </template>
        </HealthEmptyState>
      </template>

      <ul class="divide-y divide-border">
        <li v-for="entry in entries" :key="entry.id">
          <HealthRestingHeartRateListItem :entry="entry" :label-of="labelOf" />
        </li>
      </ul>
      <HealthDetailNote v-if="page === totalPages" :detail-days="detailDays" class="px-4 py-3" />
    </ListPanel>
  </section>
</template>
