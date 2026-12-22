<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { ActivitySummary } from '@/features/activities/types'

import { Card } from '@/components/ui/card'
import { MetricPill } from '@/components/ui/metric-pill'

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
        :value="activity.workoutRpe"
      />
      <MetricPill
        v-if="activity.workoutFeeling !== null"
        :label="t('activities.ratings.feeling')"
        :value="activity.workoutFeeling"
      />
    </div>
  </Card>
</template>
