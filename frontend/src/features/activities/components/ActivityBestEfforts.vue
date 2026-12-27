<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Medal, Trophy } from '@lucide/vue'

import type { ActivityBestEffort } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import { formatHmsDuration } from '@/features/activities/utils/format'
import {
  BEST_EFFORTS_ANCHOR,
  rankLabelKey,
  recordLabelKey,
} from '@/features/activities/utils/records'

const props = defineProps<{
  /** The activity's best efforts, in catalogue order. */
  efforts: ActivityBestEffort[]
  units: Units
}>()

const { t } = useI18n()

const rows = computed(() =>
  props.efforts.map((effort) => ({
    effort,
    section:
      effort.startOffsetSeconds === null || effort.endOffsetSeconds === null
        ? null
        : `${formatHmsDuration(effort.startOffsetSeconds)} – ${formatHmsDuration(effort.endOffsetSeconds)}`,
  })),
)

// The column is shown only when at least one effort lies in a section of the activity.
const showSection = computed(() => rows.value.some((row) => row.section !== null))
</script>

<template>
  <Card :id="BEST_EFFORTS_ANCHOR" class="flex flex-col gap-3" data-testid="activity-best-efforts">
    <h2 class="text-card-heading">{{ t('activities.bestEfforts.title') }}</h2>
    <div class="overflow-x-auto">
      <table class="w-full min-w-[20rem] border-collapse text-meta">
        <thead>
          <tr class="text-caption border-b border-border text-left">
            <th scope="col" class="py-2 pe-3 font-medium">
              {{ t('activities.bestEfforts.record') }}
            </th>
            <th scope="col" class="py-2 pe-3 font-medium">
              {{ t('activities.bestEfforts.result') }}
            </th>
            <th v-if="showSection" scope="col" class="py-2 pe-3 font-medium">
              {{ t('activities.bestEfforts.section') }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.effort.recordType"
            class="border-b border-border/60 last:border-0"
          >
            <th scope="row" class="py-2 pe-3 text-left font-medium text-foreground">
              <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
                {{ t(recordLabelKey(row.effort.recordType)) }}
                <Badge
                  v-if="row.effort.rankWhenSet !== null"
                  class="gap-1 whitespace-nowrap"
                  :variant="row.effort.rankWhenSet === 1 ? 'goal' : 'outline'"
                >
                  <Trophy
                    v-if="row.effort.rankWhenSet === 1"
                    class="size-3.5 text-goal"
                    aria-hidden="true"
                  />
                  <Medal v-else class="size-3.5 text-muted-foreground" aria-hidden="true" />
                  {{ t(rankLabelKey(row.effort.rankWhenSet)) }}
                </Badge>
              </span>
            </th>
            <td class="py-2 pe-3">
              <RecordEffortValue :effort="row.effort" :units="units" />
            </td>
            <td v-if="showSection" class="whitespace-nowrap py-2 pe-3 text-muted-foreground">
              {{ row.section ?? '--' }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </Card>
</template>
