<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Target, type LucideIcon } from '@lucide/vue'

import type { ActivityType } from '@/features/activities/types'
import type { GoalMetric, GoalProgress } from '@/features/goals/types'
import type { Units } from '@/features/activities/utils/format'
import type { UnitKey } from '@/i18n'

import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatNumber } from '@/utils/formatNumber'
import { activityTypeIcon } from '@/features/activities/utils/activityType'
import {
  formatDistance,
  formatElevation,
  formatHmsDuration,
} from '@/features/activities/utils/format'
import { GOAL_ACTIVITY_TYPE } from '@/features/goals/utils/goalFormat'

const props = defineProps<{
  /** The viewer's per-goal progress for the current interval. */
  goals: GoalProgress[]
  /** The viewer's unit system. */
  units: Units
  /** Whether the goal-results query is still loading. */
  isLoading?: boolean
  /** Whether the goal-results query failed. */
  isError?: boolean
}>()

const emit = defineEmits<{
  /** The user asked to read the data again after a failure. */
  retry: []
}>()

const { t } = useI18n()
const { unitLabel, percent } = useUnitFormat()

/** A goal prepared for display: localized labels, formatted values, and an icon. */
interface GoalRow {
  goalId: string
  icon: LucideIcon
  label: string
  metricLabel: string
  total: string
  target: string
  unit: string
  percentage: number
  reached: boolean
}

/** Formats one numeric value for the goal's metric (value only, no unit). */
function formatByMetric(value: number, goalType: GoalMetric, activityType: ActivityType): string {
  if (goalType === 'distance') {
    return formatDistance(value, activityType, props.units).value
  }
  if (goalType === 'elevation') {
    return formatElevation(value, props.units).value
  }
  if (goalType === 'duration') {
    return formatHmsDuration(value)
  }
  return formatNumber(value)
}

/** Resolves the unit shown after the total/target values, or `null` when unitless. */
function unitFor(goalType: GoalMetric, activityType: ActivityType): UnitKey | null {
  if (goalType === 'distance') {
    return formatDistance(0, activityType, props.units).unit
  }
  if (goalType === 'elevation') {
    return formatElevation(0, props.units).unit
  }
  if (goalType === 'calories') {
    return 'kcal'
  }
  return null
}

const rows = computed<GoalRow[]>(() =>
  props.goals.map((goal) => {
    const activityType = GOAL_ACTIVITY_TYPE[goal.activityType]
    const unitKey = unitFor(goal.goalType, activityType)
    return {
      goalId: goal.goalId,
      icon: activityTypeIcon(activityType),
      label: `${t(`settings.goals.activityType.${goal.activityType}`)} · ${t(`settings.goals.interval.${goal.interval}`)}`,
      metricLabel: t(`settings.goals.metric.${goal.goalType}`),
      total: formatByMetric(goal.total, goal.goalType, activityType),
      target: goal.target === null ? '—' : formatByMetric(goal.target, goal.goalType, activityType),
      unit: unitKey === null ? '' : unitLabel(unitKey),
      percentage: Math.round(goal.percentageCompleted),
      reached: goal.percentageCompleted >= 100,
    }
  }),
)

/** Clamps a completion percentage to the 0–100 bar range. */
function barWidth(percentage: number): string {
  return `${Math.min(100, Math.max(0, percentage))}%`
}
</script>

<template>
  <Card class="flex flex-col gap-3">
    <h2 class="text-card-heading">{{ t('home.goals.title') }}</h2>

    <!-- Loading -->
    <div v-if="isLoading" class="space-y-4" aria-busy="true">
      <div v-for="n in 3" :key="n" class="space-y-2">
        <Skeleton class="h-4 w-1/2" />
        <Skeleton class="h-2 w-full" />
      </div>
    </div>

    <!-- Error -->
    <ErrorState
      v-else-if="isError"
      class="py-4"
      :title="t('app.error.title')"
      :retry-label="t('app.error.retry')"
      @retry="emit('retry')"
    />

    <!-- Empty -->
    <EmptyState
      v-else-if="rows.length === 0"
      :title="t('home.goals.empty.title')"
      :description="t('home.goals.empty.description')"
    >
      <template #icon>
        <Target class="size-8" aria-hidden="true" />
      </template>
    </EmptyState>

    <!-- Goal list -->
    <ul v-else class="space-y-4">
      <li v-for="row in rows" :key="row.goalId" class="space-y-1.5">
        <div class="flex items-center gap-2">
          <component
            :is="row.icon"
            class="size-4 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span class="min-w-0 flex-1 truncate text-item-title">{{ row.label }}</span>
          <span class="text-caption">{{ percent(row.percentage) }}</span>
        </div>

        <div class="h-2 w-full overflow-hidden rounded-full bg-muted">
          <div
            class="h-full rounded-full transition-all"
            :class="row.reached ? 'bg-goal' : 'bg-brand'"
            :style="{ width: barWidth(row.percentage) }"
          />
        </div>

        <p class="text-hint">
          {{ row.metricLabel }}: {{ row.total }} / {{ row.target
          }}<span v-if="row.unit"> {{ row.unit }}</span>
        </p>
      </li>
    </ul>
  </Card>
</template>
