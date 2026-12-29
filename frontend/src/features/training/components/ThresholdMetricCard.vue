<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { ChevronDown, ExternalLink, Pencil, Plus, Trash2 } from '@lucide/vue'

import type {
  EffectiveThreshold,
  Threshold,
  ThresholdMetric,
  ThresholdSource,
  TrainingSport,
} from '@/features/training/types'
import type { Schemas } from '@/types'

import { Badge, type BadgeVariants } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { todayIsoDate } from '@/utils/datetime'
import { cn } from '@/lib/utils'
import { ALLOWED_SPORTS, TRAINING_SPORTS } from '@/features/training/constants'
import { currentThreshold, formatThresholdValue } from '@/features/training/utils/thresholdFormat'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The metric this card shows. */
  metric: ThresholdMetric
  /** This metric's recorded values, in any order. */
  rows: Threshold[]
  /** The value in use today, or `null` when none is known. */
  effective: EffectiveThreshold | null
  /** The value in use today of each sport it was read for. */
  effectiveBySport: Partial<Record<TrainingSport, EffectiveThreshold | null>>
  /** The viewer's measurement system, used for the pace display. */
  units: Schemas['Units']
}>()

const emit = defineEmits<{
  add: [metric: ThresholdMetric]
  edit: [threshold: Threshold]
  delete: [threshold: Threshold]
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { withUnit, formatMetric } = useUnitFormat()

/** The badge style of each value source. */
const SOURCE_VARIANTS: Record<ThresholdSource, NonNullable<BadgeVariants['variant']>> = {
  entered: 'secondary',
  detected: 'info',
  measured: 'info',
  estimated: 'outline',
}

/** One scope of recorded values: all sports, or a single sport. */
interface Scope {
  key: string
  sport: TrainingSport | null
  label: string
  current: Threshold
  /** What the current value is worth today when it is a detected heart rate lowered with age, else `null`. */
  agedText: string | null
  /** Every row of the scope, newest first. */
  history: Threshold[]
}

const today = todayIsoDate()

/** The scopes that have rows: "All sports" first, then each sport in display order. */
const scopes = computed<Scope[]>(() => {
  const sports: (TrainingSport | null)[] = [null, ...TRAINING_SPORTS]
  const found: Scope[] = []
  for (const sport of sports) {
    const scopeRows = props.rows.filter((row) => row.sport === sport)
    const current = currentThreshold(scopeRows, today)
    if (current) {
      found.push({
        key: sport ?? 'all',
        sport,
        label: sport ? t(`training.sports.${sport}`) : t('training.allSports'),
        current,
        agedText: agedText(current),
        history: [...scopeRows].sort((a, b) => b.effectiveFrom.localeCompare(a.effectiveFrom)),
      })
    }
  }
  return found
})

const metricName = computed(() => t(`training.metric.${props.metric}.name`))

/**
 * Whether the card shows the value in use today. That value is read for all sports, so a metric recorded only per
 * sport (FTP, threshold pace, CSS) has none, and neither has one whose values are all per sport, such as a threshold
 * heart rate detected for running and cycling: each sport shows its own below, with what a detected heart rate is worth
 * today. "Not set" shows only when no sport has a value either.
 */
const showsValueInUse = computed(
  () =>
    ALLOWED_SPORTS[props.metric].includes(null) &&
    (props.effective !== null || scopes.value.length === 0),
)

/** The effective value formatted for the viewer, or `null` when none is known. */
const effectiveText = computed(() =>
  props.effective
    ? formatMetric(formatThresholdValue(props.metric, props.effective.value, props.units))
    : null,
)

/** The line under the effective value: when it applies from, or the night it was measured on. */
const effectiveHint = computed(() => {
  if (!props.effective) {
    return null
  }
  const date = formatDate(props.effective.asOf, 'UTC')
  if (props.effective.source === 'entered') {
    return t('training.card.enteredSince', { date })
  }
  if (props.effective.source === 'detected') {
    return t('training.card.detectedSince', { date })
  }
  return props.effective.source === 'measured' ? t('training.card.measuredOn', { date }) : null
})

/** The hint explaining how to get a value when none is known. */
const emptyHint = computed(() => {
  if (props.metric === 'max_hr') {
    return t('training.card.maxHrHint')
  }
  return props.metric === 'resting_hr' ? t('training.card.restingHrHint') : null
})

/** Formats one stored value. */
function valueText(row: Threshold): string {
  const { value, unit } = formatThresholdValue(row.metric, row.value, props.units)
  return withUnit(value, unit)
}

/**
 * What a detected value is worth today, or `null` when that reads the same. The value in force can be another one,
 * such as a value entered for all sports, even of the same day, so it counts only when it is this very measure. An
 * entered row is never aged, whatever an older answer still in the cache says of its day.
 */
function agedText(row: Threshold): string | null {
  const inForce = row.sport ? props.effectiveBySport[row.sport] : props.effective
  if (
    row.source !== 'detected' ||
    inForce?.source !== 'detected' ||
    inForce.asOf !== row.effectiveFrom
  ) {
    return null
  }
  const text = valueText({ ...row, value: inForce.value })
  return text === valueText(row) ? null : text
}

const expanded = ref<ReadonlySet<string>>(new Set())

/** Shows or hides the history of one scope. */
function toggle(key: string): void {
  const next = new Set(expanded.value)
  if (!next.delete(key)) {
    next.add(key)
  }
  expanded.value = next
}

const actionButtonClass =
  'inline-flex size-8 items-center justify-center rounded-input text-muted-foreground transition-colors focus-visible:outline-none focus-visible:ring-3'
</script>

<template>
  <Card as="section" class="flex flex-col gap-3" :aria-label="metricName">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <h2 class="text-card-heading">{{ metricName }}</h2>
        <p class="text-hint">{{ t(`training.metric.${metric}.description`) }}</p>
      </div>
      <Button
        variant="outline"
        size="sm"
        :aria-label="t('training.card.addFor', { metric: metricName })"
        @click="emit('add', metric)"
      >
        <Plus class="size-4" aria-hidden="true" />
        {{ t('training.card.add') }}
      </Button>
    </div>

    <div v-if="showsValueInUse" class="flex flex-col gap-1 border-t border-border pt-3">
      <p class="text-caption">{{ t('training.card.inUse') }}</p>
      <template v-if="effective && effectiveText">
        <div class="flex flex-wrap items-center gap-2">
          <p class="text-metric text-foreground">{{ effectiveText }}</p>
          <Badge :variant="SOURCE_VARIANTS[effective.source]">
            {{ t(`training.source.${effective.source}`) }}
          </Badge>
        </div>
        <p v-if="effectiveHint" class="text-hint">{{ effectiveHint }}</p>
      </template>
      <template v-else>
        <p class="text-metric text-muted-foreground">{{ t('training.card.notSet') }}</p>
        <p v-if="emptyHint" class="text-hint">{{ emptyHint }}</p>
      </template>
    </div>

    <div class="flex flex-col gap-2 border-t border-border pt-3">
      <p class="text-caption">{{ t('training.card.recorded') }}</p>
      <p v-if="scopes.length === 0" class="text-hint">{{ t('training.card.noValues') }}</p>
      <ul v-else class="flex flex-col divide-y divide-border">
        <li v-for="scope in scopes" :key="scope.key" class="py-2 first:pt-0 last:pb-0">
          <div class="flex items-center justify-between gap-3">
            <div class="min-w-0">
              <p class="text-item-title">{{ scope.label }}</p>
              <p class="text-hint">
                {{ valueText(scope.current) }} ·
                {{
                  t('training.card.since', {
                    date: formatDate(scope.current.effectiveFrom, 'UTC'),
                  })
                }}
              </p>
              <p v-if="scope.agedText" class="text-hint">
                {{ t('training.card.agedToday', { value: scope.agedText }) }}
              </p>
            </div>
            <button
              type="button"
              :class="
                cn(
                  actionButtonClass,
                  'hover:bg-accent hover:text-accent-foreground focus-visible:ring-ring/30',
                )
              "
              :aria-expanded="expanded.has(scope.key)"
              :aria-label="
                t(
                  expanded.has(scope.key)
                    ? 'training.card.hideHistory'
                    : 'training.card.showHistory',
                  { scope: scope.label },
                )
              "
              @click="toggle(scope.key)"
            >
              <ChevronDown
                :class="cn('size-4 transition-transform', expanded.has(scope.key) && 'rotate-180')"
                aria-hidden="true"
              />
            </button>
          </div>

          <ul v-if="expanded.has(scope.key)" class="mt-2 flex flex-col">
            <li
              v-for="row in scope.history"
              :key="row.id"
              class="flex items-center justify-between gap-3 py-1"
            >
              <p class="min-w-0 truncate text-body">
                {{ formatDate(row.effectiveFrom, 'UTC') }} ·
                <span class="text-foreground">{{ valueText(row) }}</span>
              </p>
              <div v-if="row.source === 'detected'" class="flex shrink-0 items-center gap-2">
                <Badge :variant="SOURCE_VARIANTS.detected">
                  {{ t('training.source.detected') }}
                </Badge>
                <RouterLink
                  :to="{ name: 'activity', params: { id: row.activityId } }"
                  :class="
                    cn(
                      actionButtonClass,
                      'hover:bg-accent hover:text-accent-foreground focus-visible:ring-ring/30',
                    )
                  "
                  :aria-label="
                    t('training.card.openActivity', {
                      date: formatDate(row.effectiveFrom, 'UTC'),
                    })
                  "
                >
                  <ExternalLink class="size-4" aria-hidden="true" />
                </RouterLink>
              </div>
              <div v-else class="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  :class="
                    cn(
                      actionButtonClass,
                      'hover:bg-accent hover:text-accent-foreground focus-visible:ring-ring/30',
                    )
                  "
                  :aria-label="
                    t('training.card.edit', {
                      date: formatDate(row.effectiveFrom, 'UTC'),
                    })
                  "
                  @click="emit('edit', row)"
                >
                  <Pencil class="size-4" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  :class="
                    cn(
                      actionButtonClass,
                      'hover:bg-destructive/10 hover:text-destructive focus-visible:ring-destructive/30',
                    )
                  "
                  :aria-label="
                    t('training.card.delete', {
                      date: formatDate(row.effectiveFrom, 'UTC'),
                    })
                  "
                  @click="emit('delete', row)"
                >
                  <Trash2 class="size-4" aria-hidden="true" />
                </button>
              </div>
            </li>
          </ul>
        </li>
      </ul>
    </div>
  </Card>
</template>
