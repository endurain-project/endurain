<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityBestEffort } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import { formatHmsDuration } from '@/features/activities/utils/format'
import { recordLabelKey } from '@/features/activities/utils/records'

const props = defineProps<{
  /** The activity's best efforts, in catalogue order. */
  efforts: ActivityBestEffort[]
  units: Units
}>()

const { t } = useI18n()

/** The message key of each place a badge names. */
const RANK_LABEL_KEYS: Record<number, string> = {
  1: 'activities.bestEfforts.ranks.first',
  2: 'activities.bestEfforts.ranks.second',
  3: 'activities.bestEfforts.ranks.third',
}

const rows = computed(() =>
  props.efforts.map((effort) => ({
    effort,
    section:
      effort.startOffsetSeconds === null || effort.endOffsetSeconds === null
        ? null
        : `${formatHmsDuration(effort.startOffsetSeconds)} – ${formatHmsDuration(effort.endOffsetSeconds)}`,
    rankKey: effort.rankWhenSet === null ? undefined : RANK_LABEL_KEYS[effort.rankWhenSet],
  })),
)

// Each optional column is shown only when at least one effort carries that value.
const showSection = computed(() => rows.value.some((row) => row.section !== null))
const showRank = computed(() => rows.value.some((row) => row.rankKey !== undefined))
</script>

<template>
  <Card class="flex flex-col gap-3" data-testid="activity-best-efforts">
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
            <th v-if="showRank" scope="col" class="py-2 font-medium">
              {{ t('activities.bestEfforts.rank') }}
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
              {{ t(recordLabelKey(row.effort.recordType)) }}
            </th>
            <td class="py-2 pe-3">
              <RecordEffortValue :effort="row.effort" :units="units" />
            </td>
            <td v-if="showSection" class="whitespace-nowrap py-2 pe-3 text-muted-foreground">
              {{ row.section ?? '--' }}
            </td>
            <td v-if="showRank" class="py-2">
              <Badge
                v-if="row.rankKey"
                class="whitespace-nowrap"
                :variant="row.effort.rankWhenSet === 1 ? 'default' : 'secondary'"
              >
                {{ t(row.rankKey) }}
              </Badge>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </Card>
</template>
