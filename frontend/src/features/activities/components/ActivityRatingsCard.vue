<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { ActivitySummary } from '@/features/activities/types'

import { Card } from '@/components/ui/card'
import { MetricPill } from '@/components/ui/metric-pill'
import { feelingLevelOf, rpeLevelOf } from '@/features/activities/utils/ratings'

defineProps<{
  /** The activity whose ratings are shown; they are set only for its owner. */
  activity: ActivitySummary
}>()

const { t } = useI18n()
</script>

<template>
  <Card
    v-if="activity.workoutRpe !== null || activity.workoutFeeling !== null"
    data-testid="activity-ratings"
    class="flex min-w-0 flex-col gap-3 lg:flex-1"
  >
    <h2 class="text-card-heading">{{ t('activities.ratings.title') }}</h2>
    <div class="grid grid-cols-2 gap-3">
      <MetricPill
        v-if="activity.workoutRpe !== null"
        :label="t('activities.ratings.rpe')"
        :value="t(rpeLevelOf(activity.workoutRpe).labelKey)"
        :unit="t('activities.ratings.rpeOutOf', { level: rpeLevelOf(activity.workoutRpe).level })"
      />
      <MetricPill
        v-if="activity.workoutFeeling !== null"
        :label="t('activities.ratings.feeling')"
        :value="t(feelingLevelOf(activity.workoutFeeling).labelKey)"
      />
    </div>
  </Card>
</template>
