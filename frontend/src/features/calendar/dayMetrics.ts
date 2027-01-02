import type { Component } from 'vue'
import {
  Activity,
  BatteryLow,
  Droplets,
  Footprints,
  Gauge,
  HeartPulse,
  Hourglass,
  Moon,
  Scale,
  Toilet,
  TrendingUp,
  Zap,
} from '@lucide/vue'

import type { Schemas } from '@/types'
import type { FormattedMetric } from '@/features/activities/utils/format'
import type { WeekTotal } from '@/features/calendar/utils/calendarDays'
import type { HealthChartMetric } from '@/features/health/types'
import type { TrainingLoadDay } from '@/features/training/types'

import { splitWater, splitWeight } from '@/features/health/utils/healthFormat'
import { secondsToHoursMinutes } from '@/utils/datetime'
import { formatNumber } from '@/utils/formatNumber'

/** A metric a day of the calendar can show. */
export type DayMetricId =
  | 'load'
  | 'form'
  | 'fitness'
  | 'fatigue'
  | 'sleep'
  | 'rhr'
  | 'hrv'
  | 'steps'
  | 'weight'
  | 'water'
  | 'fasting'
  | 'poop'

/** Where a metric's daily values come from. */
export type DayMetricSource =
  | { read: 'training'; field: Exclude<keyof TrainingLoadDay, 'date' | 'byType'> }
  | { read: 'health'; chart: HealthChartMetric }
  | { read: 'fasting' }

/** The unit systems the user reads values in. */
export interface MetricUnits {
  units: Schemas['Units']
  weightUnits: Schemas['Units']
}

/** One metric of a day: where it comes from, how it is written and how a week sums it up. */
export interface DayMetric {
  id: DayMetricId
  labelKey: string
  icon: Component
  source: DayMetricSource
  week: WeekTotal
  /** Whether it is sensitive: neither read nor shown until the user picks it. */
  optIn: boolean
  format: (value: number, units: MetricUnits) => FormattedMetric
}

/** A whole number without a unit; adding 0 turns a rounded -0 into 0. */
const whole = (value: number): FormattedMetric => ({
  value: formatNumber(Math.round(value) + 0),
  unit: null,
})

/** A whole number with a plus sign when it is above zero. */
const signed = (value: number): FormattedMetric => ({
  value: `${Math.round(value) > 0 ? '+' : ''}${whole(value).value}`,
  unit: null,
})

/** Seconds as `7:41` hours, short enough for a day. */
const clock = (seconds: number): FormattedMetric => {
  const { hours, minutes } = secondsToHoursMinutes(seconds)
  return { value: `${hours}:${String(minutes).padStart(2, '0')}`, unit: 'h' }
}

/**
 * Every metric the calendar offers, in display order. This is the one place to add one:
 * see `docs/developer-guide/calendar.md`.
 */
export const DAY_METRICS: readonly DayMetric[] = [
  {
    id: 'load',
    labelKey: 'training.load.title',
    icon: Gauge,
    source: { read: 'training', field: 'load' },
    week: 'sum',
    optIn: false,
    format: whole,
  },
  {
    id: 'form',
    labelKey: 'training.load.form',
    icon: TrendingUp,
    source: { read: 'training', field: 'form' },
    week: 'last',
    optIn: false,
    format: signed,
  },
  {
    id: 'fitness',
    labelKey: 'training.load.fitness',
    icon: Zap,
    source: { read: 'training', field: 'fitness' },
    week: 'last',
    optIn: false,
    format: whole,
  },
  {
    id: 'fatigue',
    labelKey: 'training.load.fatigue',
    icon: BatteryLow,
    source: { read: 'training', field: 'fatigue' },
    week: 'last',
    optIn: false,
    format: whole,
  },
  {
    id: 'sleep',
    labelKey: 'health.dashboard.sleep',
    icon: Moon,
    source: { read: 'health', chart: 'sleep' },
    week: 'average',
    optIn: false,
    format: clock,
  },
  {
    id: 'rhr',
    labelKey: 'health.dashboard.restingHeartRate',
    icon: HeartPulse,
    source: { read: 'health', chart: 'rhr' },
    week: 'average',
    optIn: false,
    format: (bpm) => ({ value: formatNumber(bpm), unit: 'bpm' }),
  },
  {
    id: 'hrv',
    labelKey: 'health.dashboard.overnightHrv',
    icon: Activity,
    source: { read: 'health', chart: 'hrv' },
    week: 'average',
    optIn: false,
    format: (ms) => ({ value: formatNumber(ms), unit: 'ms' }),
  },
  {
    id: 'steps',
    labelKey: 'health.dashboard.steps',
    icon: Footprints,
    source: { read: 'health', chart: 'steps' },
    week: 'sum',
    optIn: false,
    format: whole,
  },
  {
    id: 'weight',
    labelKey: 'health.dashboard.weight',
    icon: Scale,
    source: { read: 'health', chart: 'weight' },
    week: 'average',
    optIn: false,
    format: (kg, { weightUnits }) => splitWeight(kg, weightUnits),
  },
  {
    id: 'water',
    labelKey: 'health.dashboard.water',
    icon: Droplets,
    source: { read: 'health', chart: 'water' },
    week: 'average',
    optIn: false,
    format: (ml, { units }) => splitWater(ml, units),
  },
  {
    id: 'fasting',
    labelKey: 'health.dashboard.fasting',
    icon: Hourglass,
    source: { read: 'fasting' },
    week: 'average',
    optIn: true,
    format: clock,
  },
  {
    id: 'poop',
    labelKey: 'health.dashboard.poop',
    icon: Toilet,
    source: { read: 'health', chart: 'poop' },
    week: 'average',
    optIn: true,
    format: (count) => ({
      value: formatNumber(count, { minimumFractionDigits: 0, maximumFractionDigits: 1 }),
      unit: null,
    }),
  },
]
