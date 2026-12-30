<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityClimb } from '@/features/activities/types'

import { MetricPill } from '@/components/ui/metric-pill'

import { climbResult, summarizeClimbs } from '@/features/activities/utils/climbs'
import { formatHmsDuration } from '@/features/activities/utils/format'

const props = defineProps<{
  climbs: ActivityClimb[]
}>()

const { t } = useI18n()

const summary = computed(() => summarizeClimbs(props.climbs))
const rows = computed(() =>
  props.climbs.map((climb, index) => ({
    index: index + 1,
    id: climb.id,
    grade: climb.grade,
    scale: climb.gradeScale,
    result: climbResult(climb),
    duration: climb.duration === null ? null : formatHmsDuration(climb.duration),
    falls: climb.falls,
  })),
)

// Each optional column is shown only when at least one climb carries that value.
const showGrade = computed(() => rows.value.some((row) => row.grade !== null))
const showResult = computed(() => rows.value.some((row) => row.result !== null))
const showFalls = computed(() => rows.value.some((row) => row.falls !== null))
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap gap-x-6 gap-y-3">
      <MetricPill :label="t('activities.climbs.title')" :value="summary.total" />
      <MetricPill
        v-if="summary.completed !== null"
        :label="t('activities.climbs.completed')"
        :value="summary.completed"
      />
      <MetricPill
        v-for="best in summary.hardest"
        :key="best.scale"
        :label="
          t('activities.climbs.hardest', { scale: t(`activities.climbs.scales.${best.scale}`) })
        "
        :value="best.grade"
      />
    </div>

    <div class="overflow-x-auto">
      <table class="w-full min-w-[20rem] border-collapse text-meta">
        <thead>
          <tr class="text-caption border-b border-border text-left">
            <th class="py-2 pe-3 font-medium">{{ t('activities.workout.number') }}</th>
            <th v-if="showGrade" class="py-2 pe-3 font-medium">
              {{ t('activities.climbs.grade') }}
            </th>
            <th v-if="showResult" class="py-2 pe-3 font-medium">
              {{ t('activities.climbs.result') }}
            </th>
            <th class="py-2 pe-3 font-medium">{{ t('activities.workout.duration') }}</th>
            <th v-if="showFalls" class="py-2 pe-3 font-medium">
              {{ t('activities.climbs.falls') }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id" class="border-b border-border/60 last:border-0">
            <td class="py-2 pe-3 font-medium text-foreground">{{ row.index }}</td>
            <td v-if="showGrade" class="py-2 pe-3 text-foreground">
              {{ row.grade ?? '--' }}
              <span v-if="row.grade && row.scale" class="text-muted-foreground">
                {{ t(`activities.climbs.scales.${row.scale}`) }}
              </span>
            </td>
            <td v-if="showResult" class="py-2 pe-3 text-foreground">
              {{ row.result ? t(`activities.climbs.results.${row.result}`) : '--' }}
            </td>
            <td class="py-2 pe-3 text-foreground">{{ row.duration ?? '--' }}</td>
            <td v-if="showFalls" class="py-2 pe-3 text-foreground">{{ row.falls ?? '--' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
