<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { Lock } from '@lucide/vue'

import type { ActivitySummary } from '@/features/activities/types'
import type { DayMetricValues } from '@/features/calendar/composables/useDayMetricValues'

import { activityBadgeClasses } from '@/components/ui/activity-type-badge'
import { Skeleton } from '@/components/ui/skeleton'
import { presentActivityType } from '@/features/activities/utils/activityType'
import { useDayMetricFormat } from '@/features/calendar/composables/useDayMetricFormat'
import { cn } from '@/lib/utils'
import { parseIsoDate } from '@/utils/datetime'

/** How many lines of activities a day has room for; the last one tells how many more there are. */
const ACTIVITY_LINES = 3

/** The tint behind a value on a narrow screen, from a light day to the heaviest of the month. */
const TINTS = ['bg-effort/10', 'bg-effort/20', 'bg-effort/30', 'bg-effort/40'] as const

/**
 * One day of the month: its activities and a few metrics. On a narrow screen it has room for the first activity's sport
 * and one metric. The whole day is a button that selects it; its activities are links of their own.
 */
const props = defineProps<{
  /** The day as `YYYY-MM-DD`. */
  day: string
  activities: readonly ActivitySummary[]
  /** The metrics shown in the day. */
  metrics: readonly DayMetricValues[]
  /** The one metric shown on a narrow screen, if it has been read. */
  focused: DayMetricValues | undefined
  /** The highest value of `focused` over the month. */
  focusedMax: number
  /** Whether the day belongs to the month, not to the weeks around it. */
  inMonth: boolean
  today: string
  selected: boolean
}>()

const emit = defineEmits<{
  select: []
}>()

const { t, locale } = useI18n()
const { metricLabel, metricValue } = useDayMetricFormat()

const isToday = computed(() => props.day === props.today)
/** A day still to come has nothing measured, so it shows no metrics. */
const isFuture = computed(() => props.day > props.today)

const dayNumber = computed(() => parseIsoDate(props.day).getUTCDate())
const label = computed(() => {
  const day = new Intl.DateTimeFormat(locale.value, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(parseIsoDate(props.day))
  const count = props.activities.length
  return t('calendar.dayLabel', {
    day,
    activities: t('activities.list.resultCount', { count }, count),
  })
})

const lines = computed(() => {
  const { activities } = props
  const visible = activities.length > ACTIVITY_LINES ? ACTIVITY_LINES - 1 : activities.length
  return activities
    .slice(0, visible)
    .map((activity) => ({ activity, sport: presentActivityType(activity.activityType) }))
})
const hiddenCount = computed(() => props.activities.length - lines.value.length)

/** Prepares a metric for the day: its value, or why there is none. */
function readDay(entry: DayMetricValues) {
  const value = entry.values.get(props.day)
  return {
    id: entry.metric.id,
    icon: entry.metric.icon,
    label: metricLabel(entry.metric),
    state: entry.isPending
      ? 'pending'
      : entry.locked && props.day < entry.locked.before
        ? 'locked'
        : value === undefined
          ? 'empty'
          : 'value',
    text: value === undefined ? null : metricValue(entry.metric, value),
  } as const
}

const cells = computed(() => (isFuture.value ? [] : props.metrics.map(readDay)))
const focusedCell = computed(() =>
  isFuture.value || !props.focused ? null : readDay(props.focused),
)
/** Only a metric that adds up has a light and a heavy day. */
const focusedTint = computed(() => {
  const value = props.focused?.values.get(props.day) ?? 0
  if (props.focused?.metric.week !== 'sum' || value <= 0 || props.focusedMax <= 0) return ''
  return TINTS[Math.min(TINTS.length - 1, Math.floor((value / props.focusedMax) * TINTS.length))]
})
</script>

<template>
  <div
    :data-testid="`calendar-day-${day}`"
    :aria-current="isToday ? 'date' : undefined"
    :class="
      cn(
        'relative flex min-h-20 min-w-0 flex-col items-center gap-1 border-t border-l border-border p-1 first:border-l-0 lg:min-h-36 lg:items-stretch lg:p-2',
        inMonth ? 'bg-card' : 'bg-background',
        selected && 'z-10 outline-2 -outline-offset-2 outline-primary',
      )
    "
  >
    <button
      type="button"
      :aria-label="label"
      :aria-pressed="selected"
      class="flex cursor-pointer self-center outline-none after:absolute after:inset-0 hover:after:bg-foreground/5 focus-visible:after:ring-3 focus-visible:after:ring-ring/50 focus-visible:after:ring-inset lg:self-start"
      @click="emit('select')"
    >
      <span
        :class="
          cn(
            'inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-xs font-medium',
            isToday
              ? 'bg-primary text-primary-foreground'
              : inMonth
                ? 'text-foreground'
                : 'text-muted-foreground',
          )
        "
      >
        {{ dayNumber }}
      </span>
    </button>

    <!-- Narrow screens: the first sport and one metric. -->
    <div
      v-if="lines[0]"
      class="flex items-center gap-0.5 lg:hidden"
      :class="!inMonth && 'opacity-60'"
      aria-hidden="true"
    >
      <span
        :class="
          cn(
            'flex size-6 items-center justify-center rounded-full',
            activityBadgeClasses[lines[0].sport.badge],
          )
        "
      >
        <component :is="lines[0].sport.icon" class="size-3.5" />
      </span>
      <span v-if="activities.length > 1" class="text-micro text-muted-foreground">
        +{{ activities.length - 1 }}
      </span>
    </div>
    <div
      v-if="focusedCell"
      class="mt-auto max-w-full text-micro lg:hidden"
      :class="!inMonth && 'opacity-60'"
    >
      <Skeleton v-if="focusedCell.state === 'pending'" class="h-4 w-8" />
      <span v-else-if="focusedCell.state === 'locked'">
        <Lock class="size-3 text-muted-foreground" aria-hidden="true" />
        <span class="sr-only">{{ focusedCell.label }}: {{ t('calendar.locked') }}</span>
      </span>
      <span
        v-else-if="focusedCell.text"
        :class="cn('block truncate rounded px-1 font-medium text-foreground', focusedTint)"
      >
        <span class="sr-only">{{ focusedCell.label }}: </span>{{ focusedCell.text.value
        }}<span class="sr-only"> {{ focusedCell.text.unit }}</span>
      </span>
    </div>

    <!-- Wide screens: the activities by name and every chosen metric. -->
    <ul v-if="activities.length" class="hidden flex-col gap-1 lg:flex">
      <li v-for="{ activity, sport } in lines" :key="activity.id">
        <RouterLink
          :to="{ name: 'activity', params: { id: activity.id } }"
          :title="activity.name ?? undefined"
          :class="
            cn(
              'relative flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50',
              activityBadgeClasses[sport.badge],
              !inMonth && 'opacity-60',
            )
          "
        >
          <component :is="sport.icon" class="size-3.5 shrink-0" aria-hidden="true" />
          <span class="truncate">{{ activity.name || t(sport.labelKey) }}</span>
        </RouterLink>
      </li>
      <li v-if="hiddenCount" class="px-1.5 text-hint">
        {{ t('calendar.more', { count: hiddenCount }) }}
      </li>
    </ul>
    <dl
      v-if="cells.length"
      class="mt-auto hidden grid-cols-2 gap-x-2 gap-y-0.5 border-t border-border pt-1 text-micro lg:grid"
      :class="!inMonth && 'opacity-60'"
    >
      <div
        v-for="cell in cells"
        :key="cell.id"
        class="flex min-w-0 items-center gap-1"
        :data-state="cell.state"
      >
        <dt class="shrink-0 text-muted-foreground">
          <component :is="cell.icon" class="size-3" aria-hidden="true" />
          <span class="sr-only">{{ cell.label }}</span>
        </dt>
        <dd class="min-w-0 truncate text-foreground">
          <Skeleton v-if="cell.state === 'pending'" class="h-3 w-6" />
          <template v-else-if="cell.state === 'locked'">
            <Lock class="size-3 text-muted-foreground" aria-hidden="true" />
            <span class="sr-only">{{ t('calendar.locked') }}</span>
          </template>
          <template v-else-if="cell.text">
            {{ cell.text.value }}<span class="sr-only"> {{ cell.text.unit }}</span>
          </template>
          <span v-else class="text-muted-foreground">–</span>
        </dd>
      </div>
    </dl>
  </div>
</template>
