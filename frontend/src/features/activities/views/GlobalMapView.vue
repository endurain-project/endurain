<script setup lang="ts">
import { computed, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MapOverviewTrack } from '@/composables/useMapProvider'

import GlobalMapCanvas from '@/features/activities/components/GlobalMapCanvas.vue'
import GlobalMapPanel from '@/features/activities/components/GlobalMapPanel.vue'
import GlobalMapTimeline from '@/features/activities/components/GlobalMapTimeline.vue'
import { activityTrackColors } from '@/components/ui/activity-type-badge'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'
import { useActivityTracksQuery } from '@/features/activities/composables/useActivities'
import { useGlobalMap } from '@/features/activities/composables/useGlobalMap'
import { activityBadgeCategory } from '@/features/activities/utils/activityType'
import { monthLabel, yearLabel } from '@/utils/datetime'

const { t, locale } = useI18n()
const { data: currentUser } = useCurrentUser()
const { formatDate } = useDateTimeFormat()
const units = computed(() => currentUser.value?.units ?? 'metric')
const firstDayOfWeek = computed(() => currentUser.value?.firstDayOfWeek ?? 'monday')

const { data, detailDays, isPending, isError, retry } = useActivityTracksQuery()
const tracks = computed(() => data.value ?? [])
/** Why older routes are missing from the map; nothing while every route is drawn. */
const lockedMessage = computed(() =>
  detailDays.value !== null && tracks.value.some((track) => track.detailLocked)
    ? t('activities.alerts.detailDays', { count: detailDays.value }, detailDays.value)
    : undefined,
)

const {
  size,
  index,
  periods,
  counts,
  period,
  hasJourneys,
  journeysOnly,
  hiddenCategories,
  visibleTracks,
  activityCount,
  journeyCount,
  categoryCounts,
  previousIndex,
  nextIndex,
  selectedIds,
  outings,
  journeyOutings,
  highlighted,
} = useGlobalMap(tracks, firstDayOfWeek)

/** The track colour of each activity category, from the same tokens as the activity badges. */
const trackColors = activityTrackColors()

const canvas = useTemplateRef<InstanceType<typeof GlobalMapCanvas>>('canvas')
// Picking another period size, or switching between activities and journeys, fits the map to what it then shows;
// moving through time keeps the viewport.
watch([size, journeysOnly], () => canvas.value?.recenter(), { flush: 'post' })

// Each line is drawn in the sport it was recorded in, the legs of a multisport activity in theirs, and the dot a track
// becomes when too small to read in the activity's own.
const mapTracks = computed<MapOverviewTrack[]>(() =>
  visibleTracks.value
    .filter((track) => !track.detailLocked)
    .map((track) => ({
      id: track.activityId,
      color: trackColors[activityBadgeCategory(track.activityType)],
      lines: track.lines.map((line) => ({
        points: line.points,
        color: trackColors[activityBadgeCategory(line.activityType)],
      })),
    })),
)

const periodLabel = computed(() => {
  const current = period.value
  if (!current) {
    return t('activities.globalMap.allTime')
  }
  if (size.value === 'year') {
    return yearLabel(current.startDate, locale.value)
  }
  if (size.value === 'month') {
    return monthLabel(current.startDate, locale.value)
  }
  return t('activities.globalMap.weekRange', {
    start: formatDate(current.startDate, 'UTC'),
    end: formatDate(current.endDate, 'UTC'),
  })
})
</script>

<template>
  <!-- On large screens the view fills the window between the navbar and the footer, and the map takes what the title
       and timeline leave, down to a floor under which the page scrolls. -->
  <div class="flex flex-col gap-4 lg:flex-1">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('activities.globalMap.title') }}</h1>
      <p class="text-body">{{ t('activities.globalMap.subtitle') }}</p>
    </header>

    <Skeleton
      v-if="isPending"
      class="h-112 w-full rounded-card lg:h-auto lg:flex-1"
      aria-busy="true"
    />
    <ErrorState
      v-else-if="isError && !data"
      :title="t('activities.globalMap.error')"
      @retry="retry()"
    >
      <template #action="{ retry }">
        <Button variant="outline" size="sm" @click="retry">{{ t('app.error.retry') }}</Button>
      </template>
    </ErrorState>
    <template v-else>
      <!-- A failed refresh keeps the tracks read before on screen. -->
      <Alert
        v-if="isError"
        kind="warning"
        class="flex flex-wrap items-center justify-between gap-2"
      >
        <span>{{ t('activities.globalMap.refreshError') }}</span>
        <Button variant="outline" size="sm" @click="retry()">{{ t('app.error.retry') }}</Button>
      </Alert>
      <Alert v-if="lockedMessage" kind="info" data-testid="detail-locked">
        {{ lockedMessage }}
      </Alert>
      <EmptyState
        v-if="tracks.length === 0"
        :title="t('activities.globalMap.empty.title')"
        :description="t('activities.globalMap.empty.description')"
      />
      <div v-else class="flex flex-col gap-4 lg:flex-1 lg:flex-row">
        <section
          class="flex min-w-0 flex-1 flex-col overflow-hidden rounded-card border border-border bg-card"
        >
          <div class="h-112 lg:h-auto lg:min-h-96 lg:flex-1">
            <GlobalMapCanvas
              ref="canvas"
              :tracks="mapTracks"
              :highlighted="highlighted"
              :dots="!journeysOnly"
              @select="selectedIds = $event"
            />
          </div>
          <GlobalMapTimeline
            v-model:size="size"
            v-model:index="index"
            :periods="periods"
            :counts="counts"
            :label="periodLabel"
            :previous="previousIndex"
            :next="nextIndex"
          />
        </section>
        <!-- On large screens the panel takes the map's height and scrolls inside it. -->
        <div class="relative lg:w-96 lg:shrink-0">
          <GlobalMapPanel
            class="lg:absolute lg:inset-0"
            :activity-count="activityCount"
            v-model:journeys-only="journeysOnly"
            v-model:hidden-categories="hiddenCategories"
            :journey-count="journeyCount"
            :category-counts="categoryCounts"
            :outings="outings"
            :journey-outings="journeyOutings"
            :has-journeys="hasJourneys"
            :units="units"
            @clear="selectedIds = []"
          />
        </div>
      </div>
    </template>
  </div>
</template>
