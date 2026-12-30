<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityBestEffort, RecordType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { LockedPlaceholder } from '@/components/ui/locked-placeholder'
import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import RecordIcon from '@/features/activities/components/RecordIcon.vue'
import { formatHmsDuration } from '@/features/activities/utils/format'
import {
  BEST_EFFORTS_ANCHOR,
  rankLabelKey,
  recordLabelKey,
} from '@/features/activities/utils/records'
import { cn } from '@/lib/utils'

const props = withDefaults(
  defineProps<{
    /** The activity's best efforts, in catalogue order. */
    efforts: ActivityBestEffort[]
    units: Units
    /** Whether the page has a map or charts to show a section on. */
    canShowSections?: boolean
    /** The effort whose section is shown now. */
    shown?: RecordType | null
    /** The effort whose section stays shown until it is chosen again. */
    kept?: RecordType | null
    /** Why the efforts are not served, shown over a placeholder in their place. */
    lockedMessage?: string
  }>(),
  { canShowSections: false, shown: null, kept: null, lockedMessage: undefined },
)

const emit = defineEmits<{
  /** The pointer or the focus entered an effort with a section, or left it for `null`. */
  hover: [recordType: RecordType | null]
  /** The section of an effort was chosen, to keep it shown or to let it go. */
  toggle: [recordType: RecordType]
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

/** Points at the section of a row, or away from it. */
function point(row: (typeof rows.value)[number] | null): void {
  if (props.canShowSections) {
    emit('hover', row?.section ? row.effort.recordType : null)
  }
}

// The column is shown only when at least one effort lies in a section of the activity.
const showSection = computed(() => rows.value.some((row) => row.section !== null))
</script>

<template>
  <Card :id="BEST_EFFORTS_ANCHOR" class="flex flex-col gap-3" data-testid="activity-best-efforts">
    <h2 class="text-card-heading">{{ t('activities.bestEfforts.title') }}</h2>
    <LockedPlaceholder v-if="lockedMessage" shape="rows" :message="lockedMessage" class="h-56" />
    <div v-else class="overflow-x-auto">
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
            :class="
              cn(
                'border-b border-border/60 transition-colors last:border-0',
                row.effort.recordType === shown && 'bg-muted',
              )
            "
            @mouseenter="point(row)"
            @mouseleave="point(null)"
          >
            <th scope="row" class="py-2 pe-3 text-left font-medium text-foreground">
              <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
                {{ t(recordLabelKey(row.effort.recordType)) }}
                <Badge
                  v-if="row.effort.rankWhenSet !== null"
                  class="gap-1 whitespace-nowrap"
                  :variant="row.effort.rankWhenSet === 1 ? 'goal' : 'outline'"
                >
                  <RecordIcon :rank="row.effort.rankWhenSet" class="size-3.5" />
                  {{ t(rankLabelKey(row.effort.rankWhenSet)) }}
                </Badge>
              </span>
            </th>
            <td class="py-2 pe-3">
              <RecordEffortValue :effort="row.effort" :units="units" />
            </td>
            <td v-if="showSection" class="whitespace-nowrap py-2 pe-3 text-muted-foreground">
              <button
                v-if="row.section && canShowSections"
                type="button"
                class="inline-flex items-center gap-1.5 rounded-input underline decoration-dotted underline-offset-4 hover:text-foreground focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/30 aria-pressed:text-foreground aria-pressed:decoration-solid"
                :aria-pressed="row.effort.recordType === kept"
                :aria-label="t('activities.bestEfforts.showSection', { section: row.section })"
                :title="t('activities.bestEfforts.showSection', { section: row.section })"
                @click="emit('toggle', row.effort.recordType)"
                @focus="point(row)"
                @blur="point(null)"
              >
                {{ row.section }}
              </button>
              <template v-else>{{ row.section ?? '--' }}</template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </Card>
</template>
