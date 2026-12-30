<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { LucideIcon } from '@lucide/vue'

import type { StreakDay, WeeklyStreak } from '@/features/streaks/types'

import { activityBadgeClasses } from '@/components/ui/activity-type-badge'
import { cn } from '@/lib/utils'
import { parseIsoDate } from '@/utils/datetime'
import { presentActivityType } from '@/features/activities/utils/activityType'

/** The days of a streak's current week: the sport of each active day in its colour, and the date of the others. */
const props = defineProps<{
  /** The streak whose current week to show. */
  streak: WeeklyStreak
}>()

const { t, locale } = useI18n()

/** A day prepared for display. */
interface DayCell {
  date: string
  isToday: boolean
  /** The weekday's initial. */
  initial: string
  dayOfMonth: number
  /** The sport's icon, or `null` on a day without an activity. */
  icon: LucideIcon | null
  circleClass: string
  /** The number of activities when there are several, or `null`. */
  count: number | null
  /** The whole day in words. */
  label: string
}

/** Describes a day in words. A day still to come has only its name. */
function dayLabel(day: StreakDay, weekday: string): string {
  if (day.activityType === null) {
    return day.date > props.streak.today ? weekday : t('home.streak.day.none', { day: weekday })
  }
  const type = t(presentActivityType(day.activityType).labelKey)
  return day.activityCount === 1
    ? t('home.streak.day.one', { day: weekday, type })
    : t(
        'home.streak.day.several',
        { day: weekday, count: day.activityCount, type },
        day.activityCount,
      )
}

const cells = computed<DayCell[]>(() => {
  const weekday = (style: 'narrow' | 'long') =>
    new Intl.DateTimeFormat(locale.value, { weekday: style, timeZone: 'UTC' })
  const [narrow, long] = [weekday('narrow'), weekday('long')]

  return props.streak.currentWeekDays.map((day) => {
    const date = parseIsoDate(day.date)
    const isToday = day.date === props.streak.today
    const sport = day.activityType === null ? null : presentActivityType(day.activityType)
    return {
      date: day.date,
      isToday,
      initial: narrow.format(date),
      dayOfMonth: date.getUTCDate(),
      icon: sport?.icon ?? null,
      circleClass: sport
        ? cn(
            'border-border',
            activityBadgeClasses[sport.badge],
            isToday && 'ring-1 ring-foreground ring-offset-2 ring-offset-card',
          )
        : isToday
          ? 'border-foreground text-foreground'
          : 'border-transparent text-muted-foreground',
      count: day.activityCount > 1 ? day.activityCount : null,
      label: dayLabel(day, long.format(date)),
    }
  })
})
</script>

<template>
  <ol
    class="grid min-w-0 grid-cols-7 gap-x-0.5"
    :aria-label="t('home.stats.thisWeek')"
    data-testid="streak-days"
  >
    <li
      v-for="cell in cells"
      :key="cell.date"
      class="flex flex-col items-center gap-1.5"
      :aria-current="cell.isToday ? 'date' : undefined"
      :title="cell.label"
    >
      <span class="sr-only">{{ cell.label }}</span>
      <span
        :class="
          cn('text-micro', cell.isToday ? 'font-medium text-foreground' : 'text-muted-foreground')
        "
        aria-hidden="true"
      >
        {{ cell.initial }}
      </span>
      <span
        :class="
          cn(
            'relative flex aspect-square w-full max-w-7 items-center justify-center rounded-full border text-xs',
            cell.circleClass,
          )
        "
        aria-hidden="true"
      >
        <component :is="cell.icon" v-if="cell.icon" class="size-4" />
        <template v-else>{{ cell.dayOfMonth }}</template>
        <span
          v-if="cell.count"
          class="absolute -top-2 -right-2 h-4 min-w-4 rounded-full bg-foreground px-1 text-center text-micro leading-4 font-medium text-card"
        >
          {{ cell.count }}
        </span>
      </span>
    </li>
  </ol>
</template>
