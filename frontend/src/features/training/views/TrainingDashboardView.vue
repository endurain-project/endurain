<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { ArrowRight } from '@lucide/vue'

import type { ThresholdMetric } from '@/features/training/types'

import TrainingLoadPanel from '@/features/training/components/TrainingLoadPanel.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { todayIsoDate } from '@/utils/datetime'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { THRESHOLD_METRICS, TRAINING_SPORTS } from '@/features/training/constants'
import { currentThreshold, formatThresholdValue } from '@/features/training/utils/thresholdFormat'
import {
  useEffectiveThresholdsBySportQueries,
  useEffectiveThresholdsQuery,
  useThresholdsQuery,
} from '@/features/training/composables/useThresholds'

/**
 * Training dashboard zone. Shows today's fitness, fatigue and form with their curve over the last
 * three months, and the value of each threshold in use today, for all sports and for each sport
 * that has values of its own.
 */
const { t } = useI18n()
const { formatMetric } = useUnitFormat()

const { data: currentUser } = useCurrentUser()
const units = computed(() => currentUser.value?.units ?? 'metric')

const today = todayIsoDate()

const thresholdsQuery = useThresholdsQuery()
const effectiveQuery = useEffectiveThresholdsQuery()
const rows = computed(() => thresholdsQuery.data.value ?? [])

/** The sports with values of their own, in display order: each is read for what is in use for it today. */
const sports = computed(() =>
  TRAINING_SPORTS.filter((sport) => rows.value.some((row) => row.sport === sport)),
)
// A sport's read only refines its lines (a detected heart rate lowered with age), so neither its loading nor its
// failure counts for the page.
const effectiveBySport = useEffectiveThresholdsBySportQueries(sports)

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

/** One value in use today: for all sports, or for one sport. */
interface InUseLine {
  key: string
  label: string
  text: string
}

/**
 * The values of one metric in use today: the one for all sports when known, then that of each sport
 * with a value of its own. A sport whose read has not answered shows its recorded value.
 *
 * @param metric - The threshold metric.
 * @returns The lines, empty when no value is known.
 */
function inUseLines(metric: ThresholdMetric): InUseLine[] {
  const format = (value: number) => formatMetric(formatThresholdValue(metric, value, units.value))
  const lines: InUseLine[] = []
  const forAll = effectiveQuery.data.value?.[metric]
  if (forAll) {
    lines.push({ key: 'all', label: t('training.allSports'), text: format(forAll.value) })
  }
  sports.value.forEach((sport, index) => {
    const recorded = currentThreshold(
      rows.value.filter((row) => row.metric === metric && row.sport === sport),
      today,
    )
    if (recorded) {
      const value = effectiveBySport.value[index]?.[metric]?.value ?? recorded.value
      lines.push({ key: sport, label: t(`training.sports.${sport}`), text: format(value) })
    }
  })
  return lines
}

/** Each metric with its values in use today, in display order. */
const cards = computed(() =>
  THRESHOLD_METRICS.map((metric) => ({ metric, lines: inUseLines(metric) })),
)
</script>

<template>
  <div class="flex flex-col gap-3">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('training.nav.dashboard') }}</h1>
      <p class="text-body">{{ t('training.dashboard.subtitle') }}</p>
    </header>

    <section class="flex flex-col gap-3" :aria-label="t('training.load.title')">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-section-heading">{{ t('training.load.title') }}</h2>
        <Button variant="outline" size="sm" as-child>
          <RouterLink :to="{ name: 'training-load' }">
            {{ t('training.dashboard.loadLink') }}
            <ArrowRight class="size-4" aria-hidden="true" />
          </RouterLink>
        </Button>
      </div>

      <TrainingLoadPanel range="months3" />
    </section>

    <section class="flex flex-col gap-3" :aria-label="t('training.thresholdsTitle')">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-section-heading">{{ t('training.thresholdsTitle') }}</h2>
        <Button variant="outline" size="sm" as-child>
          <RouterLink :to="{ name: 'training-thresholds' }">
            {{ t('training.dashboard.thresholdsLink') }}
            <ArrowRight class="size-4" aria-hidden="true" />
          </RouterLink>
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

      <div
        v-else-if="isLoading"
        class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
        aria-busy="true"
      >
        <Skeleton v-for="metric in THRESHOLD_METRICS" :key="metric" class="h-28 rounded-card" />
      </div>

      <div v-else class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Card
          v-for="card in cards"
          :key="card.metric"
          class="flex flex-col gap-2"
          :data-testid="`dashboard-threshold-${card.metric}`"
        >
          <p class="text-caption">{{ t(`training.metric.${card.metric}.name`) }}</p>
          <dl v-if="card.lines.length" class="flex flex-col gap-1">
            <div
              v-for="line in card.lines"
              :key="line.key"
              class="flex items-baseline justify-between gap-3"
            >
              <dt class="text-body">{{ line.label }}</dt>
              <dd class="text-item-title">{{ line.text }}</dd>
            </div>
          </dl>
          <p v-else class="text-metric text-muted-foreground">{{ t('training.card.notSet') }}</p>
        </Card>
      </div>
    </section>
  </div>
</template>
