<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, Plus } from '@lucide/vue'

import type {
  HealthChartMetric,
  HealthDay,
  HealthSourcedEntry,
  WaterEntry,
  WeightEntry,
} from '@/features/health/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import HealthDashboardCard from '@/features/health/components/HealthDashboardCard.vue'
import HealthPoopFormDialog from '@/features/health/components/HealthPoopFormDialog.vue'
import HealthWaterFormDialog from '@/features/health/components/HealthWaterFormDialog.vue'
import HealthWeightFormDialog from '@/features/health/components/HealthWeightFormDialog.vue'
import { useNow } from '@/composables/useNow'
import { useToasts } from '@/composables/useToasts'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatRelativeDay, todayIsoDate } from '@/utils/datetime'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import {
  useHealthChartQuery,
  useHealthDashboardQuery,
  useWaterDaysQuery,
  useWeightDaysQuery,
} from '@/features/health/composables/useHealth'
import { dailyValues } from '@/features/health/utils/healthTrend'
import {
  bmiCategoryKey,
  fastingElapsedSeconds,
  formatBmi,
  formatHoursMinutes,
  formatHrv,
  formatRestingHeartRate,
  formatSkinTempDeviation,
  formatSteps,
  formatWater,
  formatWeight,
  hrvStatusKey,
} from '@/features/health/utils/healthFormat'

/**
 * Health dashboard zone. Groups today's health stats into recovery, body and daily habits. Each
 * card links to its zone and combines the value with the user's target (a progress bar for what
 * builds up during the day, an up/down arrow otherwise), the last week's trend, and for water,
 * bowel movements and weight a quick way to log one, in the user's unit system.
 */
const { t, locale } = useI18n()
const { duration, unitLabel } = useUnitFormat()
const toasts = useToasts()

const dashboardQuery = useHealthDashboardQuery()
const { data: user } = useCurrentUser()

const units = computed(() => user.value?.units ?? 'metric')
const weightUnits = computed(() => user.value?.weightUnits ?? 'metric')
const dashboard = computed(() => dashboardQuery.data.value ?? null)

// The fasting card shows minutes, so a once-a-minute clock keeps an in-progress fast current.
const now = useNow(() => (dashboard.value?.fasting?.status === 'in_progress' ? 60_000 : null))
const targets = computed(() => dashboard.value?.targets ?? null)

const isLoading = computed(() => dashboardQuery.isPending.value)
const isError = computed(() => dashboardQuery.isError.value)

/** Refetches the dashboard (the error state's retry affordance). */
function refetch(): void {
  void dashboardQuery.refetch()
}

const today = todayIsoDate()

/** How many days a card's trend line spans, today included. */
const TREND_DAYS = 7

// The same series the zones chart by default, so either finds them cached.
const trendQueries = {
  sleep: useHealthChartQuery('sleep', 'last_7_days'),
  rhr: useHealthChartQuery('rhr', 'last_7_days'),
  hrv: useHealthChartQuery('hrv', 'last_7_days'),
  steps: useHealthChartQuery('steps', 'last_7_days'),
  weight: useHealthChartQuery('weight', 'last_7_days'),
  water: useHealthChartQuery('water', 'last_7_days'),
  poop: useHealthChartQuery('poop', 'last_7_days'),
} satisfies Record<HealthChartMetric, unknown>

/**
 * A metric's daily values over the last week, for its trend line. A failed or pending read has none,
 * so the card shows without it.
 *
 * @param metric - The charted metric.
 * @returns One value per day, oldest first, or `null` before the series is read.
 */
function trendOf(metric: HealthChartMetric): (number | null)[] | null {
  const series = trendQueries[metric].data.value
  return series ? dailyValues(series.points, today, TREND_DAYS) : null
}

/**
 * How much of a target is reached, or `null` when either side is unknown.
 *
 * @param actual - The current value, or `null`.
 * @param target - The target, or `null`.
 * @returns The fraction of the target reached.
 */
function progressOf(actual: number | null, target: number | null): number | null {
  return actual === null || target === null || target <= 0 ? null : actual / target
}

// What the user entered for water and weight today, from the same first page the zones list by
// default. The user has one record of each per day, so the quick action edits it when there is one;
// another source's record is not theirs to edit, so they log one of their own next to it.
const { recordsPerPage } = useRecordsPerPage()
const waterQuery = useWaterDaysQuery(1, recordsPerPage, 'last_7_days')
const weightQuery = useWeightDaysQuery(1, recordsPerPage, 'last_7_days')

/**
 * The record the user entered for today.
 *
 * @param days - The days read so far, or `undefined` before the read finishes.
 * @returns The manual record of today, or `null` without one.
 */
function enteredToday<Entry extends HealthSourcedEntry>(
  days: HealthDay<Entry>[] | undefined,
): Entry | null {
  const records = days?.find((day) => day.date === today)?.records
  return records?.find((record) => record.source === 'manual') ?? null
}

const todayWater = computed<WaterEntry | null>(() => enteredToday(waterQuery.data.value?.records))
const todayWeight = computed<WeightEntry | null>(() =>
  enteredToday(weightQuery.data.value?.records),
)

/** A metric a card can log from the dashboard. */
type QuickAction = 'water' | 'poop' | 'weight'

const openDialog = ref<QuickAction | null>(null)

/** Today's records as they were when a form was opened, so a save is checked against the copy the form shows. */
const editingWater = shallowRef<WaterEntry | null>(null)
const editingWeight = shallowRef<WeightEntry | null>(null)

/**
 * Opens a card's form, on today's record when it has one.
 *
 * @param action - The card's quick action.
 */
function openQuickAction(action: QuickAction): void {
  editingWater.value = todayWater.value
  editingWeight.value = todayWeight.value
  openDialog.value = action
}

/**
 * The quick action's accessible name: editing today's record when it has one, logging otherwise.
 *
 * @param action - The card's quick action.
 * @returns The translated label.
 */
function actionLabel(action: QuickAction): string {
  if (action === 'water' && todayWater.value) {
    return t('health.water.form.editTitle')
  }
  if (action === 'weight' && todayWeight.value) {
    return t('health.weight.form.editTitle')
  }
  return t(`health.${action}.form.addTitle`)
}

/**
 * Whether the quick action edits today's record rather than logging a new one.
 *
 * @param action - The card's quick action.
 * @returns True when it edits.
 */
function actionEdits(action: QuickAction): boolean {
  return (
    (action === 'water' && todayWater.value !== null) ||
    (action === 'weight' && todayWeight.value !== null)
  )
}

/** Whether one quick-action dialog is open, for its `v-model:open`. */
function dialogOpen(action: QuickAction) {
  return computed({
    get: () => openDialog.value === action,
    set: (open: boolean) => {
      openDialog.value = open ? action : null
    },
  })
}
const isWaterOpen = dialogOpen('water')
const isPoopOpen = dialogOpen('poop')
const isWeightOpen = dialogOpen('weight')

/** The line under the weight and BMI: the day the latest weight was measured. */
const weightMeasured = computed(() => {
  const day = dashboard.value?.weightDate
  return day
    ? t('health.dashboard.measured', { when: formatRelativeDay(day, today, locale.value) })
    : null
})

/**
 * The arrow direction comparing an actual value against its target.
 *
 * @param actual - The current metric value, or `null`.
 * @param target - The target value, or `null`.
 * @returns `'up'` at/above target, `'down'` below, or `null` when incomparable.
 */
function arrow(actual: number | null, target: number | null): 'up' | 'down' | null {
  if (actual === null || target === null) return null
  return actual >= target ? 'up' : 'down'
}

/** Resolves an HRV status to its translated label, or `null`. */
function hrvLabel(status: string | null): string | null {
  const key = status ? hrvStatusKey(status) : null
  switch (key) {
    case 'hrvBalanced':
      return t('health.dashboard.hrvBalanced')
    case 'hrvUnbalanced':
      return t('health.dashboard.hrvUnbalanced')
    case 'hrvLow':
      return t('health.dashboard.hrvLow')
    case 'hrvPoor':
      return t('health.dashboard.hrvPoor')
    default:
      return null
  }
}

/** Resolves a BMI value to its translated category label, or `null`. */
function bmiLabel(bmi: number | null): string | null {
  if (bmi === null) return null
  switch (bmiCategoryKey(bmi)) {
    case 'bmiUnderweight':
      return t('health.dashboard.bmiUnderweight')
    case 'bmiNormalWeight':
      return t('health.dashboard.bmiNormalWeight')
    case 'bmiOverweight':
      return t('health.dashboard.bmiOverweight')
    case 'bmiObesityClass1':
      return t('health.dashboard.bmiObesityClass1')
    case 'bmiObesityClass2':
      return t('health.dashboard.bmiObesityClass2')
    case 'bmiObesityClass3':
      return t('health.dashboard.bmiObesityClass3')
    default:
      return null
  }
}

/** Shape of a single dashboard card, matching {@link HealthDashboardCard}'s props. */
interface CardModel {
  key: string
  title: string
  zone: string
  value: string | null
  noDataLabel: string
  subtitle?: string | null
  trend?: (number | null)[] | null
  targetDisplayValue?: string | null
  noTargetLabel?: string | null
  progress?: number | null
  footerText?: string | null
  arrowDirection?: 'up' | 'down' | null
  action?: QuickAction
}

/** A labelled group of cards. */
interface CardGroup {
  key: 'recovery' | 'body' | 'daily'
  cards: CardModel[]
}

/** The dashboard's cards in their groups, derived from the dashboard stats, targets and trends. */
const groups = computed<CardGroup[]>(() => {
  const d = dashboard.value
  const tg = targets.value
  const u = units.value
  const wu = weightUnits.value
  const noData = t('health.dashboard.labelNoData')
  const fastingSeconds = d?.fasting ? fastingElapsedSeconds(d.fasting, now.value) : null
  const bmi = d?.bmi ?? null

  const recovery: CardModel[] = [
    {
      key: 'sleep',
      title: t('health.dashboard.sleep'),
      zone: 'health-sleep',
      value: d?.sleepSeconds != null ? formatHoursMinutes(d.sleepSeconds, duration) : null,
      noDataLabel: noData,
      trend: trendOf('sleep'),
      noTargetLabel: t('health.dashboard.noSleepTarget'),
      targetDisplayValue:
        tg?.sleepSeconds != null ? formatHoursMinutes(tg.sleepSeconds, duration) : null,
      arrowDirection: arrow(d?.sleepSeconds ?? null, tg?.sleepSeconds ?? null),
    },
    {
      key: 'rhr',
      title: t('health.dashboard.restingHeartRate'),
      zone: 'health-rhr',
      value:
        d?.restingHeartRate != null ? formatRestingHeartRate(d.restingHeartRate, unitLabel) : null,
      noDataLabel: noData,
      trend: trendOf('rhr'),
    },
    {
      key: 'hrv',
      title: t('health.dashboard.overnightHrv'),
      zone: 'health-hrv',
      value: d?.overnightHrv != null ? formatHrv(d.overnightHrv, unitLabel) : null,
      noDataLabel: noData,
      trend: trendOf('hrv'),
      footerText: hrvLabel(d?.hrvStatus ?? null),
    },
    {
      key: 'skinTemp',
      title: t('health.dashboard.avgSkinTemperatureDeviation'),
      zone: 'health-sleep',
      value:
        d?.skinTempDeviation != null
          ? formatSkinTempDeviation(d.skinTempDeviation, u, unitLabel)
          : null,
      noDataLabel: noData,
    },
  ]

  const body: CardModel[] = [
    {
      key: 'weight',
      title: t('health.dashboard.weight'),
      zone: 'health-weight',
      value: d?.weightKg != null ? formatWeight(d.weightKg, wu, unitLabel) : null,
      noDataLabel: noData,
      subtitle: weightMeasured.value,
      trend: trendOf('weight'),
      noTargetLabel: t('health.dashboard.noWeightTarget'),
      targetDisplayValue: tg?.weightKg != null ? formatWeight(tg.weightKg, wu, unitLabel) : null,
      arrowDirection: arrow(d?.weightKg ?? null, tg?.weightKg ?? null),
      action: 'weight',
    },
    {
      key: 'bmi',
      title: t('health.dashboard.bmi'),
      zone: 'health-weight',
      value: bmi != null ? formatBmi(bmi) : null,
      noDataLabel:
        d?.weightKg != null
          ? t('health.dashboard.noHeightData')
          : t('health.dashboard.noWeightData'),
      subtitle: bmi != null ? weightMeasured.value : null,
      footerText: bmiLabel(bmi),
    },
  ]

  const daily: CardModel[] = [
    {
      key: 'steps',
      title: t('health.dashboard.steps'),
      zone: 'health-steps',
      value: d?.steps != null ? formatSteps(d.steps) : null,
      noDataLabel: noData,
      trend: trendOf('steps'),
      noTargetLabel: t('health.dashboard.noStepsTarget'),
      targetDisplayValue:
        tg?.steps != null
          ? `${formatSteps(tg.steps)} ${t('health.dashboard.stepsTargetLabel')}`
          : null,
      progress: progressOf(d?.steps ?? null, tg?.steps ?? null),
    },
    {
      key: 'water',
      title: t('health.dashboard.water'),
      zone: 'health-water',
      value: d?.waterMl != null ? formatWater(d.waterMl, u, unitLabel) : null,
      noDataLabel: noData,
      trend: trendOf('water'),
      noTargetLabel: t('health.dashboard.noWaterTarget'),
      targetDisplayValue: tg?.waterMl != null ? formatWater(tg.waterMl, u, unitLabel) : null,
      progress: progressOf(d?.waterMl ?? null, tg?.waterMl ?? null),
      action: 'water',
    },
    {
      key: 'fasting',
      title: t('health.dashboard.fasting'),
      zone: 'health-fasting',
      value: fastingSeconds != null ? formatHoursMinutes(fastingSeconds, duration) : null,
      noDataLabel: noData,
      noTargetLabel: t('health.dashboard.noFastingTarget'),
      targetDisplayValue:
        tg?.fastingSeconds != null ? formatHoursMinutes(tg.fastingSeconds, duration) : null,
      progress: progressOf(fastingSeconds, tg?.fastingSeconds ?? null),
    },
    {
      key: 'poop',
      title: t('health.dashboard.poop'),
      zone: 'health-poop',
      value: d?.poopCount != null ? String(d.poopCount) : null,
      noDataLabel: noData,
      trend: trendOf('poop'),
      noTargetLabel: t('health.dashboard.noPoopTarget'),
      targetDisplayValue:
        tg?.poopCount != null ? `${tg.poopCount} ${t('health.dashboard.poopTargetLabel')}` : null,
      arrowDirection: arrow(d?.poopCount ?? null, tg?.poopCount ?? null),
      action: 'poop',
    },
  ]

  return [
    { key: 'recovery', cards: recovery },
    { key: 'body', cards: body },
    { key: 'daily', cards: daily },
  ]
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('health.dashboard.title') }}</h1>
      <p class="text-body">{{ t('health.dashboard.subtitle') }}</p>
    </header>
    <Card v-if="isError">
      <ErrorState
        :title="t('health.dashboard.errorTitle')"
        :description="t('health.dashboard.errorDescription')"
        @retry="refetch"
      >
        <template #action="{ retry }">
          <Button variant="outline" size="sm" @click="retry">
            {{ t('health.dashboard.retry') }}
          </Button>
        </template>
      </ErrorState>
    </Card>

    <template v-else>
      <section
        v-for="group in groups"
        :key="group.key"
        class="flex flex-col gap-3"
        :aria-labelledby="`health-group-${group.key}`"
      >
        <h2 :id="`health-group-${group.key}`" class="text-section-heading">
          {{ t(`health.dashboard.groups.${group.key}`) }}
        </h2>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <HealthDashboardCard
            v-for="card in group.cards"
            :key="card.key"
            :title="card.title"
            :zone="card.zone"
            :value="card.value"
            :no-data-label="card.noDataLabel"
            :is-loading="isLoading"
            :subtitle="card.subtitle"
            :trend="card.trend"
            :target-display-value="card.targetDisplayValue"
            :no-target-label="card.noTargetLabel"
            :progress="card.progress"
            :footer-text="card.footerText"
            :arrow-direction="card.arrowDirection"
          >
            <template v-if="card.action" #action>
              <Button
                variant="ghost"
                size="icon-sm"
                :aria-label="actionLabel(card.action)"
                :data-testid="`quick-${card.action}`"
                @click="openQuickAction(card.action)"
              >
                <component
                  :is="actionEdits(card.action) ? Pencil : Plus"
                  class="size-4"
                  aria-hidden="true"
                />
              </Button>
            </template>
          </HealthDashboardCard>
        </div>
      </section>
    </template>

    <HealthWaterFormDialog
      v-model:open="isWaterOpen"
      :entry="editingWater"
      :units="units"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />
    <HealthPoopFormDialog
      v-model:open="isPoopOpen"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />
    <HealthWeightFormDialog
      v-model:open="isWeightOpen"
      :entry="editingWeight"
      :weight-units="weightUnits"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />
  </div>
</template>
