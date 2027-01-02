<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Activity, ActivityStreams, TrimWindow } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { TrimDraft } from '@/features/activities/utils/trim'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { useUnitFormat } from '@/composables/useUnitFormat'
import {
  keptSpan,
  keptSpanParts,
  keptTrackPoints,
  profileChannel,
  recordingBounds,
  snapToSample,
} from '@/features/activities/utils/trim'

const props = defineProps<{
  /** The activity the owner trims, for the window it keeps and the version to send. */
  activity: Activity
  /** The activity's samples as served, which the strip draws and measures. */
  streams: ActivityStreams
  /** The unit system to present the kept stretch's distance in. */
  units: Units
  /** Whether a trim is in flight, which parks every control. */
  pending: boolean
}>()

const emit = defineEmits<{
  /** Asks for a stretch, its bounds measured from the instant the recording began. */
  trim: [window: TrimWindow]
  /** Asks for the whole recording back. */
  clear: []
  /** Asks to put the strip away, leaving the activity as it stands. */
  close: []
  /** The stretch being drafted, as bounds for the figures and positions for the map, or `null` when none is. */
  preview: [draft: TrimDraft | null]
}>()

const { t } = useI18n()
const { withUnit } = useUnitFormat()

/** The handle a pointer is moving. */
type Edge = 'start' | 'end'

const profileBox = ref<HTMLElement | null>(null)
const dragging = ref<Edge | null>(null)

/** The window a drag is setting, on the served series; `null` while nothing is being dragged. */
const draft = ref<TrimWindow | null>(null)

/** The span of the served series, its first sample to its last, the frame the charts run on. */
const span = computed(() => {
  const offsets = props.streams.offsetsMs
  return { from: offsets[0] ?? 0, to: offsets[offsets.length - 1] ?? 0 }
})

/**
 * The window the activity keeps, on the served series, or `null` when it keeps every sample.
 *
 * A trimmed activity's series starts at its first kept sample, so there the window begins at 0 and ends
 * at the recording's length less what was cut off its tail.
 */
const stored = computed<TrimWindow | null>(() => {
  if (props.activity.trimStartMs === null || props.activity.trimEndMs === null) {
    return null
  }
  return { startMs: 0, endMs: props.activity.trimEndMs - props.activity.trimStartMs }
})

/** The window to draw: a drag in progress, else what the activity keeps, else the whole series. */
const shown = computed<TrimWindow>(
  () => draft.value ?? stored.value ?? { startMs: span.value.from, endMs: span.value.to },
)

/** Whether the strip offers a choice: a series of one sample has no stretch to pick. */
const usable = computed(() => span.value.to > span.value.from)

/** Whether the drag asks for something other than what the activity keeps. */
const dirty = computed(() => {
  const wanted = draft.value
  if (wanted === null) {
    return false
  }
  const current = stored.value ?? { startMs: span.value.from, endMs: span.value.to }
  return wanted.startMs !== current.startMs || wanted.endMs !== current.endMs
})

// A draft is handed over whole — where the cut falls for the map, and which bounds to ask the
// server about for the figures — so the two can never describe different stretches. Only a draft
// that changes something is handed over: a window over every sample would draw the route exactly as
// it already stands and ask for figures the activity already gives. It follows the draft, not
// whether that draft differs, so every step of a drag redraws and re-asks.
watch(
  draft,
  () => {
    const wanted = dirty.value ? draft.value : null
    emit(
      'preview',
      wanted === null
        ? null
        : {
            window: recordingBounds(props.activity, wanted.startMs, wanted.endMs),
            points: keptTrackPoints(props.streams, wanted.startMs, wanted.endMs),
          },
    )
  },
  { immediate: true },
)

const profile = computed(() => {
  const values = profileChannel(props.streams)
  if (!values || values.length < 2) {
    return ''
  }
  const present = values.filter((value): value is number => value !== null && value !== undefined)
  if (present.length < 2) {
    return ''
  }
  const min = Math.min(...present)
  const range = Math.max(...present) - min || 1
  const width = span.value.to - span.value.from || 1
  const points: string[] = []
  values.forEach((value, index) => {
    if (value === null || value === undefined) {
      return
    }
    const x = (((props.streams.offsetsMs[index] ?? 0) - span.value.from) / width) * 100
    points.push(`${x.toFixed(2)},${(29 - ((value - min) / range) * 28).toFixed(2)}`)
  })
  return points.join(' ')
})

/** The kept stretch as a fraction of the strip, which CSS turns into the shaded band and handles. */
const geometry = computed(() => {
  const width = span.value.to - span.value.from || 1
  return {
    shadeLeft: ((shown.value.startMs - span.value.from) / width) * 100,
    shadeWidth: ((shown.value.endMs - shown.value.startMs) / width) * 100,
    startLeft: ((shown.value.startMs - span.value.from) / width) * 100,
    endLeft: ((shown.value.endMs - span.value.from) / width) * 100,
  }
})

function parts(startMs: number, endMs: number) {
  return keptSpanParts(
    keptSpan(props.streams, startMs, endMs),
    props.activity.activityType,
    props.units,
    withUnit,
  )
}

/** What the kept stretch adds up to, as the samples say it. */
const kept = computed(() => parts(shown.value.startMs, shown.value.endMs))

/** What the activity is without a trim, so the caption can name what the cut takes away. */
const whole = computed(() => parts(span.value.from, span.value.to))

/** The instant a handle sits at, for the label a screen reader reads out. */
function handleValue(edge: Edge): string {
  return formatClock(edge === 'start' ? shown.value.startMs : shown.value.endMs)
}

/** An offset as `h:mm:ss` or `m:ss`, the way the durations beside it read. */
function formatClock(ms: number): string {
  const seconds = Math.round(ms / 1000)
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const secs = String(seconds % 60).padStart(2, '0')
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${secs}` : `${minutes}:${secs}`
}

/**
 * The sample offset a pointer sits over, snapped to a stored sample.
 *
 * @param clientX - The pointer's horizontal position in the page.
 * @returns The offset on the served series.
 */
function offsetAt(clientX: number): number {
  const box = profileBox.value?.getBoundingClientRect()
  if (!box || box.width === 0) {
    return span.value.from
  }
  const ratio = Math.min(1, Math.max(0, (clientX - box.left) / box.width))
  const ms = span.value.from + ratio * (span.value.to - span.value.from)
  return snapToSample(props.streams.offsetsMs, ms)
}

/** Moves the handle a pointer holds, which never crosses the other one. */
function moveTo(clientX: number): void {
  const edge = dragging.value
  if (edge === null) {
    return
  }
  const at = offsetAt(clientX)
  draft.value =
    edge === 'start'
      ? { startMs: Math.min(at, shown.value.endMs), endMs: shown.value.endMs }
      : { startMs: shown.value.startMs, endMs: Math.max(at, shown.value.startMs) }
}

function onPointerMove(event: PointerEvent): void {
  moveTo(event.clientX)
}

function stopDrag(): void {
  dragging.value = null
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', stopDrag)
}

/** Takes the handle the pointer is on, then follows that pointer anywhere on the page. */
function onPointerDown(event: PointerEvent, edge: Edge): void {
  if (!usable.value || props.pending) {
    return
  }
  dragging.value = edge
  moveTo(event.clientX)
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', stopDrag)
}

/** One keyboard step: a hundredth of the recording, never less than a second. */
const stepMs = computed(() => Math.max(1000, Math.round((span.value.to - span.value.from) / 100)))

/** Moves a handle by the arrow keys, which is how a trim is set without a pointer. */
function onKeyDown(event: KeyboardEvent, edge: Edge): void {
  const forward = event.key === 'ArrowRight' || event.key === 'ArrowUp'
  const back = event.key === 'ArrowLeft' || event.key === 'ArrowDown'
  if (!forward && !back) {
    return
  }
  event.preventDefault()
  const delta = (forward ? 1 : -1) * stepMs.value
  const current = shown.value
  draft.value =
    edge === 'start'
      ? {
          startMs: clamp(current.startMs + delta, span.value.from, current.endMs),
          endMs: current.endMs,
        }
      : {
          startMs: current.startMs,
          endMs: clamp(current.endMs + delta, current.startMs, span.value.to),
        }
}

function clamp(value: number, low: number, high: number): number {
  return Math.min(high, Math.max(low, value))
}

/** Asks for the stretch the strip shows, in the frame the route measures it in. */
function apply(): void {
  emit('trim', recordingBounds(props.activity, shown.value.startMs, shown.value.endMs))
  draft.value = null
}

/** Asks for every sample back, dropping whatever a drag was setting. */
function clear(): void {
  draft.value = null
  emit('clear')
}

onBeforeUnmount(stopDrag)
</script>

<template>
  <Card v-if="usable" class="flex flex-col gap-3">
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h2 class="text-card-heading">{{ t('activities.trim.title') }}</h2>
      <p class="text-caption text-muted-foreground">
        {{
          t('activities.trim.kept', {
            duration: kept.duration,
            distance: kept.distance === null ? '' : ` · ${kept.distance}`,
            total: whole.duration,
          })
        }}
      </p>
    </div>

    <div
      ref="profileBox"
      class="relative h-16 w-full touch-none overflow-hidden rounded-md bg-muted select-none"
      data-testid="trim-track"
    >
      <svg
        v-if="profile"
        class="absolute inset-0 size-full text-muted-foreground"
        viewBox="0 0 100 30"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <polyline
          :points="profile"
          fill="none"
          stroke="currentColor"
          stroke-width="1"
          vector-effect="non-scaling-stroke"
        />
      </svg>
      <div
        class="absolute inset-y-0 bg-primary/15"
        :style="{ left: `${geometry.shadeLeft}%`, width: `${geometry.shadeWidth}%` }"
        aria-hidden="true"
      />
      <div
        v-for="edge in ['start', 'end'] as const"
        :key="edge"
        class="absolute inset-y-0 w-1.5 -translate-x-1/2 cursor-ew-resize rounded-full bg-primary focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        :style="{ left: `${edge === 'start' ? geometry.startLeft : geometry.endLeft}%` }"
        role="slider"
        tabindex="0"
        :aria-label="t(edge === 'start' ? 'activities.trim.start' : 'activities.trim.end')"
        :aria-valuemin="span.from"
        :aria-valuemax="span.to"
        :aria-valuenow="edge === 'start' ? shown.startMs : shown.endMs"
        :aria-valuetext="handleValue(edge)"
        @pointerdown="onPointerDown($event, edge)"
        @keydown="onKeyDown($event, edge)"
      />
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <Button data-testid="trim-apply" size="sm" :disabled="!dirty || pending" @click="apply">
        {{ t('activities.trim.apply') }}
      </Button>
      <Button
        v-if="stored"
        data-testid="trim-clear"
        size="sm"
        variant="outline"
        :disabled="pending"
        @click="clear"
      >
        {{ t('activities.trim.clear') }}
      </Button>
      <Button
        data-testid="trim-close"
        size="sm"
        variant="link"
        :disabled="pending"
        @click="emit('close')"
      >
        {{ t('activities.trim.close') }}
      </Button>
      <p class="text-caption text-muted-foreground">{{ t('activities.trim.hint') }}</p>
    </div>
  </Card>
</template>
