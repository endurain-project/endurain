<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useI18n } from 'vue-i18n'
import { RouterLink, useRoute } from 'vue-router'
import { Route } from '@lucide/vue'

import type { MapTrack } from '@/composables/useMapProvider'
import type {
  ActivityDownloads,
  ActivityOwner,
  RecordType,
  StreamMetric,
  TrimWindow,
  ZoneBucket,
} from '@/features/activities/types'
import type { TrimDraft } from '@/features/activities/utils/trim'
import type { StreamChart } from '@/features/activities/utils/streams'

import { activityTrackColors } from '@/components/ui/activity-type-badge'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { LockedPlaceholder } from '@/components/ui/locked-placeholder'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useDebouncedRef } from '@/composables/useDebouncedRef'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useAuthStore } from '@/features/auth/stores/auth'
import BackLink from '@/components/BackLink.vue'
import ActivityBestEfforts from '@/features/activities/components/ActivityBestEfforts.vue'
import { useToasts } from '@/composables/useToasts'
import { isProblem } from '@/services/problems'
import ActivityDetailHeader from '@/features/activities/components/ActivityDetailHeader.vue'
import ActivityGallery from '@/features/activities/components/ActivityGallery.vue'
import ActivityGearCard from '@/features/activities/components/ActivityGearCard.vue'
import ActivityGoalBanner from '@/features/goals/components/ActivityGoalBanner.vue'
import ActivityTrainingLoadCard from '@/features/training/components/ActivityTrainingLoadCard.vue'
import ActivityLegSwitcher from '@/features/activities/components/ActivityLegSwitcher.vue'
import ActivityLegsTable from '@/features/activities/components/ActivityLegsTable.vue'
import ActivityLapsTable from '@/features/activities/components/ActivityLapsTable.vue'
import ActivityMetricsGrid from '@/features/activities/components/ActivityMetricsGrid.vue'
import ActivityRecordBanner from '@/features/activities/components/ActivityRecordBanner.vue'
import ActivityRatingsCard from '@/features/activities/components/ActivityRatingsCard.vue'
import ActivityPrivacyAlerts from '@/features/activities/components/ActivityPrivacyAlerts.vue'
import ActivityStreamChart from '@/features/activities/components/ActivityStreamChart.vue'
import ActivityClimbs from '@/features/activities/components/ActivityClimbs.vue'
import ActivityTrimCard from '@/features/activities/components/ActivityTrimCard.vue'
import ActivityWorkoutSets from '@/features/activities/components/ActivityWorkoutSets.vue'
import ActivityZones from '@/features/activities/components/ActivityZones.vue'
import ActivitySocialBar from '@/features/activitySocial/components/ActivitySocialBar.vue'
import { useStreamChartBasis } from '@/features/activities/composables/useStreamChartBasis'
import {
  useActivityDetailLockQuery,
  useActivityLapsQuery,
  useActivityLegsQuery,
  useActivityLegsStreams,
  useActivityLengthsQuery,
  useActivityOriginalFileQuery,
  useActivityOwnerQuery,
  useActivityQuery,
  useActivityClimbsQuery,
  useActivitySetsQuery,
  useActivityStreamsQuery,
  useActivityWorkoutStepsQuery,
  useDisplayUnits,
  useTrimActivityMutation,
  useTrimPreviewQuery,
} from '@/features/activities/composables/useActivityDetail'
import { useActivityBestEffortsQuery } from '@/features/activities/composables/useBestEfforts'
import { useRecordSections } from '@/features/activities/composables/useRecordSections'
import { legsRouteTrack, singleRouteTrack } from '@/features/activities/utils/activityMap'
import {
  activityBadgeCategory,
  activityTypeIsMultisport,
} from '@/features/activities/utils/activityType'
import { isManualEntry } from '@/features/activities/utils/manualEntry'
import {
  buildMetricVisibility,
  canViewField,
  isActivityOwner,
  streamMetricVisibility,
} from '@/features/activities/utils/privacy'
import {
  buildStreamCharts,
  CHART_BASIS_LABEL_KEY,
  chartBases,
  chartSection,
  extractTrackPoints,
} from '@/features/activities/utils/streams'
import { buildLengthsChart, type LengthsChart } from '@/features/activities/utils/swim'
import type { TimedRoute } from '@/features/activities/utils/photos'
import { BEST_EFFORTS_ANCHOR } from '@/features/activities/utils/records'
import { formatPaceRange, formatWholeRange } from '@/features/activities/utils/zones'
import { scrollBehavior } from '@/lib/motion'
import { isUuid } from '@/utils/validation'
import { useActivityTrainingLoadQuery } from '@/features/training/composables/useTrainingLoad'

const route = useRoute()
const { isAuthenticated } = storeToRefs(useAuthStore())
const { t } = useI18n()
const { unitLabel } = useUnitFormat()
const { data: currentUser } = useCurrentUser()
const units = useDisplayUnits()

const activityId = computed(() => {
  const raw = route.params.id
  return typeof raw === 'string' && isUuid(raw) ? raw.toLowerCase() : null
})

// `isLoading` (not `isPending`) so a malformed id, whose query never runs, shows not-found instead of the skeleton.
const { data: activity, isLoading, isError, refetch } = useActivityQuery(activityId)

const activityLoaded = computed(() => !!activity.value)
// A multisport activity has no streams of its own: its map draws its legs and the rest is its legs'.
const isMultisport = computed(
  () => !!activity.value && activityTypeIsMultisport(activity.value.activityType),
)
const ownDataLoaded = computed(() => activityLoaded.value && !isMultisport.value)
const { data: streams } = useActivityStreamsQuery(activityId, ownDataLoaded)
const { data: laps } = useActivityLapsQuery(activityId, ownDataLoaded)
const { data: lengths } = useActivityLengthsQuery(activityId, ownDataLoaded)

const currentUserId = computed(() => currentUser.value?.id ?? null)

// Only the owner manages gear; non-owners (incl. public viewers) never see the
// gear card.
const isOwner = computed(
  () => !!activity.value && isActivityOwner(activity.value, currentUserId.value),
)

// The load is the owner's alone; the route answers 404 to anyone else, so only the owner asks.
const { data: trainingLoad } = useActivityTrainingLoadQuery(activityId, isOwner)

const ownerQuery = useActivityOwnerQuery(activity)
const owner = computed<ActivityOwner | null>(() => {
  if (!activity.value) {
    return null
  }
  // Self: build the identity from the cached current user.
  if (currentUser.value && isActivityOwner(activity.value, currentUserId.value)) {
    return {
      name: currentUser.value.name,
      avatarUrl: currentUser.value.avatarUrl,
    }
  }
  // Other viewers (authenticated or public): the fetched owner, or null when
  // the "show user info on public links" setting withholds it.
  return ownerQuery.data.value ?? null
})

const metricVisibility = computed(() =>
  activity.value ? buildMetricVisibility(activity.value, currentUserId.value) : null,
)

// A leg opens under its multisport activity; the switcher and the legs table read the same legs. The parent's
// detail seeds the legs, so a leg's legs query waits for it and reads the cache instead of requesting them again.
const parentId = computed(() => activity.value?.parentActivityId ?? null)
const { data: parentActivity } = useActivityQuery(parentId)
const multisportId = computed(() => (isMultisport.value ? activityId.value : parentId.value))
const hasLegsContext = computed(
  // The parent reads as `null` when this viewer cannot read it; its legs are then not read either.
  () => isMultisport.value || (parentId.value !== null && !!parentActivity.value),
)
const legsQuery = useActivityLegsQuery(multisportId, hasLegsContext)
const legs = computed(() => legsQuery.data.value ?? [])
/** The legs card shows while the legs load or fail to, and once loaded only when there are any. */
const showLegsCard = computed(
  () => isMultisport.value && (legsQuery.data.value === undefined || legs.value.length > 0),
)

const canViewMap = computed(
  () => !!activity.value && canViewField(activity.value, 'hideMap', currentUserId.value),
)
/** The track colour of each activity category, from the same tokens as the activity badges. */
const trackColors = activityTrackColors()

// The legs' routes are read on the multisport activity's page and on each leg's page, which shows the whole race.
const legStreams = useActivityLegsStreams(
  () => legs.value.map((leg) => leg.id),
  () => hasLegsContext.value && canViewMap.value,
)
const legRoutes = computed(() => legStreams.value.map(extractTrackPoints))
const ownPoints = computed(() => extractTrackPoints(streams.value))

const mapTrack = computed<MapTrack | null>(() => {
  if (!activity.value || !canViewMap.value) {
    return null
  }
  if (hasLegsContext.value && legs.value.length > 0) {
    return legsRouteTrack(
      legs.value.map((leg, index) => ({
        id: leg.id,
        activityType: leg.activityType,
        points: legRoutes.value[index] ?? [],
      })),
      isMultisport.value ? null : activity.value.id,
      trackColors,
    )
  }
  // A leg whose multisport activity this viewer cannot read, or whose legs are still loading, shows its own route.
  return isMultisport.value
    ? null
    : singleRouteTrack(activity.value.activityType, ownPoints.value, trackColors)
})

/** The points a GPX export holds: the activity's own, or a multisport activity's legs' joined. */
const exportPoints = computed(() => (isMultisport.value ? legRoutes.value.flat() : ownPoints.value))

const { data: originalFileFormat } = useActivityOriginalFileQuery(activityId)
const { data: detailLock } = useActivityDetailLockQuery(activityId)
/** The files the menu offers; none while the detail is locked, as the server refuses them all. */
const downloads = computed<ActivityDownloads | undefined>(() =>
  detailLock.value?.locked
    ? undefined
    : {
        originalFormat: originalFileFormat.value ?? null,
        canExportGpx: exportPoints.value.length > 0,
        canRefetchFromGarmin:
          !!activity.value?.garminActivityId &&
          activity.value.parentActivityId === null &&
          !!currentUser.value?.isGarminConnectLinked,
      },
)
/** Why the map, the charts and the tables are missing on a locked activity. Only its owner is given the days. */
const detailLockMessage = computed(() => {
  if (!detailLock.value?.locked) {
    return undefined
  }
  const { days } = detailLock.value
  return days === null
    ? t('activities.alerts.detailUnavailable')
    : t('activities.alerts.detailDays', { count: days }, days)
})
/** Whether a locked activity would have a map. Its thumbnail is drawn from the route, and is withheld with it. */
const hasLockedMap = computed(
  () =>
    !!detailLockMessage.value &&
    !!(activity.value?.mapThumbnailUrl ?? parentActivity.value?.mapThumbnailUrl),
)
/**
 * Whether a locked activity would have charts: one that was recorded. Its owner can tell by its sources; to anyone
 * else, who is not given them, only a route or its pool lengths show it.
 */
const hasLockedCharts = computed(
  () =>
    !!detailLockMessage.value &&
    !!activity.value &&
    !isMultisport.value &&
    (isOwner.value
      ? !isManualEntry(activity.value)
      : !!activity.value.mapThumbnailUrl || !!detailLock.value?.lengths),
)
/** The titles of the tables a locked activity has below its charts and is not served with; empty when there is none. */
const lockedTablesTitle = computed(() =>
  [
    detailLock.value?.climbs && t('activities.climbs.title'),
    detailLock.value?.laps && t('activities.laps.title'),
    detailLock.value?.workout && t('activities.workout.title'),
  ]
    .filter(Boolean)
    .join(' · '),
)

const chartBasisOptions = computed(() => (streams.value ? chartBases(streams.value) : []))
const chartBasis = useStreamChartBasis(chartBasisOptions)
/** The switch's model: the tabs hand back a string, kept only when it names a basis on offer. */
const chartBasisModel = computed<string>({
  get: () => chartBasis.value,
  set: (value) => {
    const match = chartBasisOptions.value.find((basis) => basis === value)
    if (match) {
      chartBasis.value = match
    }
  },
})

const streamCharts = computed(() => {
  if (!activity.value || !streams.value) {
    return []
  }
  return buildStreamCharts(
    streams.value,
    activity.value,
    units.value,
    unitLabel,
    streamMetricVisibility(activity.value, currentUserId.value),
    chartBasis.value,
  )
})

/** The samples of the activity on the page or one of its legs, and the colour its line is drawn in. */
function routeOf(id: string) {
  const index = legs.value.findIndex((leg) => leg.id === id)
  const own = id === activity.value?.id
  const type = own ? activity.value?.activityType : legs.value[index]?.activityType
  const samples = own ? streams.value : legStreams.value[index]
  return type && samples
    ? { streams: samples, color: trackColors[activityBadgeCategory(type)] }
    : null
}

/** The routes on the map that place a photo by its time: the activity's own and its legs'. */
const photoRoutes = computed<TimedRoute[]>(() =>
  [...(activity.value ? [activity.value] : []), ...legs.value].flatMap(({ id, startTime }) => {
    const samples = routeOf(id)?.streams
    return samples ? [{ startTime, streams: samples }] : []
  }),
)

// The trim strip is the owner's own: it writes the activity, and a multisport activity and a leg are
// refused by the route. Its series is what the strip draws and measures, and it is handed over only
// once the streams have arrived, so the strip never offers a stretch of nothing.
const trimStreams = computed(() =>
  isOwner.value &&
  !isMultisport.value &&
  activity.value?.parentActivityId === null &&
  !detailLockMessage.value
    ? (streams.value ?? null)
    : null,
)
/** Whether the map may offer the trim toggle. */
const trimAvailable = computed(() => trimStreams.value !== null)
/** How long a handle must hold still before its stretch is asked about, in milliseconds. */
const TRIM_PREVIEW_DEBOUNCE_MS = 150

/** Whether the owner opened the strip from the map; the strip only exists while it is on. */
const trimming = ref(false)
/** The stretch the open strip is drafting, for the map to draw and the figures to ask about. */
const trimDraft = ref<TrimDraft | null>(null)

// Closing the strip drops its draft with it, so neither the map nor the tiles keep a cut that was abandoned.
watch(trimming, (open) => {
  if (!open) {
    trimDraft.value = null
  }
})

// A leg tab or a multisport activity renders in this same view, and neither can be trimmed:
// starting one with the previous activity's strip open would leave its draft on the map.
watch(activityId, () => {
  trimming.value = false
  trimDraft.value = null
})

// The figures of the stretch being drafted, asked once the handle stops moving: a drag draws one
// request rather than one per pixel, while the caption beside the handles keeps reacting instantly.
const settledWindow = useDebouncedRef(
  () => trimDraft.value?.window ?? null,
  null,
  TRIM_PREVIEW_DEBOUNCE_MS,
)
const trimPreviewQuery = useTrimPreviewQuery(activityId, settledWindow)

/**
 * The preview the tiles read, or `null` to read the activity's own values.
 *
 * Only a draft being asked about has figures: an answer outlives the handle position it was made for, and
 * figures of a stretch nobody is drafting would read like the activity's own. Figures held while a new
 * stretch's question is in flight are of the stretch before it, which is a step behind but still the cut
 * being moved towards; once that question is refused, they are of a stretch nobody drafted, so the tiles
 * fall back to what the activity really says until a question is answered.
 */
const trimFigures = computed(() => {
  if (trimDraft.value === null || trimPreviewQuery.isError.value) {
    return null
  }
  return trimPreviewQuery.data.value ?? null
})

const trimMutation = useTrimActivityMutation()
const toasts = useToasts()

/** Applies a stretch the strip picked, or the whole recording again, and says which happened. */
function onTrim(window: TrimWindow | null): void {
  if (!activity.value) {
    return
  }
  // The cut is real now, so the draft overlay is not: the served route is about to
  // shrink to it, and a preview left on the map would draw over the fresh route.
  trimDraft.value = null
  trimMutation.mutate(
    { activity: activity.value, window },
    {
      onSuccess: () =>
        toasts.success(t(window === null ? 'activities.trim.cleared' : 'activities.trim.success')),
      // A refusal the route makes for this kind of activity is worth its own words: the generic one
      // reads like a network failure, and nothing a user can do about it follows from that.
      onError: (error) =>
        toasts.error(
          t(isProblem(error, 'conflict') ? 'activities.trim.refused' : 'activities.trim.error'),
        ),
    },
  )
}

const showLaps = computed(
  () =>
    !!activity.value &&
    canViewField(activity.value, 'hideLaps', currentUserId.value) &&
    (laps.value?.length ?? 0) > 0,
)

// Workout steps/sets. Fetched for every activity (like laps/streams); the
// section self-hides when there is no data, so data presence drives display
// regardless of activity type.
const { data: workoutSteps } = useActivityWorkoutStepsQuery(activityId, ownDataLoaded)
const { data: workoutSets } = useActivitySetsQuery(activityId, ownDataLoaded)
const hasWorkoutData = computed(
  () => (workoutSteps.value?.length ?? 0) > 0 || (workoutSets.value?.length ?? 0) > 0,
)

const showWorkout = computed(
  () =>
    !!activity.value &&
    canViewField(activity.value, 'hideWorkoutSetsSteps', currentUserId.value) &&
    hasWorkoutData.value,
)

// Climbs. They follow the workout sets' privacy flag, as they are what a climbing session is made of.
const { data: climbs } = useActivityClimbsQuery(activityId, ownDataLoaded)
const showClimbs = computed(
  () =>
    !!activity.value &&
    canViewField(activity.value, 'hideWorkoutSetsSteps', currentUserId.value) &&
    (climbs.value?.length ?? 0) > 0,
)

// Best efforts, for signed-in viewers. The server has already blanked what the owner hides.
const { data: bestEfforts } = useActivityBestEffortsQuery(activityId, ownDataLoaded)
const recordSections = useRecordSections({
  activityId,
  records: computed(() => activity.value?.personalRecords ?? []),
  efforts: computed(() => bestEfforts.value ?? []),
  routeOf,
})
const { pins: recordPins, line: recordLine, shown: shownRecord, kept: keptRecord } = recordSections
/** The section shown on the charts, which plot the activity on the page. */
const shownChartSection = computed(() => {
  const section = recordSections.section.value
  return section && activity.value && streams.value && section.activityId === activity.value.id
    ? chartSection(
        streams.value,
        section,
        chartBasis.value,
        activity.value.activityType,
        units.value,
      )
    : null
})
const bestEffortsCard = useTemplateRef('bestEffortsCard')
// A link to the card is followed before the activity has loaded, so the router finds nothing to scroll to.
watch(
  bestEffortsCard,
  (card) => {
    if (card && route.hash === `#${BEST_EFFORTS_ANCHOR}`) {
      card.$el.scrollIntoView({ behavior: scrollBehavior(), block: 'center' })
    }
  },
  { flush: 'post' },
)

/** The tables the activity has, each a tab when there are several; the first is the one open. */
const tables = computed(() => [
  ...(showClimbs.value ? [{ key: 'climbs', title: t('activities.climbs.title') }] : []),
  ...(showLaps.value ? [{ key: 'laps', title: t('activities.laps.title') }] : []),
  ...(showWorkout.value ? [{ key: 'sets', title: t('activities.workout.title') }] : []),
])
const chosenTable = ref<string | null>(null)
const openTable = computed({
  get: () => (tables.value.find(({ key }) => key === chosenTable.value) ?? tables.value[0])?.key,
  set: (key) => {
    chosenTable.value = key ?? null
  },
})

// One chart-grid panel: either a metric chart or a zones card. Each chart with a
// zones card comes first, directly followed by its card, so the two share a row
// of the two-column grid; the charts without zones fill the rows after them.
interface ZonesPanel {
  kind: 'zones'
  key: string
  /** Metric whose chart the card follows. */
  after: StreamMetric
  titleKey: string
  /** Colour of the dot before the title: the channel's chart colour. */
  dotClass: string
  zones: ZoneBucket[]
  formatRange: (zone: ZoneBucket) => string
}
type ChartGridPanel =
  | { kind: 'chart'; key: string; chart: StreamChart }
  | { kind: 'lengths'; key: string; chart: LengthsChart }
  | ZonesPanel

// Zones come with the streams; each is gated by the privacy fields of its
// channel, as its chart is, so a privacy-restricted viewer never sees them.
const zonesPanels = computed<ZonesPanel[]>(() => {
  const current = activity.value
  const loaded = streams.value
  if (!current || !loaded) {
    return []
  }
  const canView = (field: Parameters<typeof canViewField>[1]) =>
    canViewField(current, field, currentUserId.value)
  const panels: ZonesPanel[] = []
  if (loaded.hrZones?.length && canView('hideHr')) {
    panels.push({
      kind: 'zones',
      key: 'hr-zones',
      after: 'hr',
      titleKey: 'activities.zones.heartRate',
      dotClass: 'bg-hr',
      zones: loaded.hrZones,
      formatRange: formatWholeRange,
    })
  }
  if (loaded.powerZones?.length && canView('hidePower')) {
    panels.push({
      kind: 'zones',
      key: 'power-zones',
      after: 'power',
      titleKey: 'activities.zones.power',
      dotClass: 'bg-effort',
      zones: loaded.powerZones,
      formatRange: formatWholeRange,
    })
  }
  if (loaded.paceZones?.length && canView('hidePace') && canView('hideSpeed')) {
    panels.push({
      kind: 'zones',
      key: 'pace-zones',
      after: streamCharts.value.some((chart) => chart.metric === 'pace') ? 'pace' : 'velocity',
      titleKey: 'activities.zones.pace',
      dotClass: 'bg-brand',
      zones: loaded.paceZones,
      formatRange: (zone) => formatPaceRange(zone, current.activityType, units.value),
    })
  }
  return panels
})

// The server has already left out what the owner hides, so a viewer's lengths hold only what they may see.
const lengthsChart = computed(() =>
  activity.value
    ? buildLengthsChart(lengths.value ?? [], laps.value ?? [], activity.value, units.value, t)
    : null,
)

const chartPanels = computed<ChartGridPanel[]>(() => {
  const paired: ChartGridPanel[] = []
  // The lengths are what a pool swim is about, so they come before its other charts.
  const unpaired: ChartGridPanel[] = lengthsChart.value
    ? [{ kind: 'lengths', key: 'lengths', chart: lengthsChart.value }]
    : []
  const placed = new Set<string>()
  for (const chart of streamCharts.value) {
    const zones = zonesPanels.value.find((panel) => panel.after === chart.metric)
    if (zones) {
      paired.push({ kind: 'chart', key: chart.metric, chart }, zones)
      placed.add(zones.key)
    } else {
      unpaired.push({ kind: 'chart', key: chart.metric, chart })
    }
  }
  // Zones with no chart to follow still surface, at the end.
  const orphanZones = zonesPanels.value.filter((zones) => !placed.has(zones.key))
  return [...paired, ...unpaired, ...orphanZones]
})

// `data` is `null` (not `undefined`) once a fetch resolves to a missing or
// non-shareable activity; distinguish that from the still-loading state.
const notFound = computed(() => !isLoading.value && !isError.value && !activity.value)
</script>

<template>
  <div class="flex flex-col gap-3">
    <!-- A visitor with a shared link has no page of Endurain to go back to. -->
    <BackLink
      v-if="isAuthenticated"
      previous
      :to="{ name: 'activities' }"
      :label="t('activities.back')"
    />

    <!-- Loading: mirror the summary (athlete header + metrics), the map, the
         charts grid, and the splits table so the placeholder matches the load. -->
    <template v-if="isLoading">
      <!-- Summary: athlete header + at-a-glance metrics (one card, as loaded). -->
      <Card class="flex flex-col gap-3" aria-busy="true">
        <div class="flex items-start justify-between gap-3">
          <div class="flex min-w-0 items-center gap-3">
            <Skeleton class="size-14 shrink-0 rounded-full" />
            <div class="space-y-2">
              <Skeleton class="h-4 w-32" />
              <Skeleton class="h-5 w-40 rounded-full" />
              <Skeleton class="h-3 w-48" />
            </div>
          </div>
          <Skeleton class="size-8 shrink-0 rounded-input" />
        </div>
        <Skeleton class="h-7 w-2/3" />
        <div class="border-t border-border pt-4">
          <div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Skeleton v-for="n in 6" :key="n" class="h-16 rounded-input" />
          </div>
        </div>
        <div class="flex items-center gap-4 border-t border-border pt-2">
          <Skeleton class="size-8 rounded-input" />
          <Skeleton class="h-4 w-20" />
          <Skeleton class="h-4 w-24" />
        </div>
      </Card>

      <!-- Map zone: matches the gallery's height. -->
      <Skeleton class="h-72 w-full rounded-card lg:h-150" />

      <!-- Charts grid: two-column stream-chart placeholders. -->
      <div class="grid gap-3 lg:grid-cols-2" aria-busy="true">
        <Card v-for="n in 4" :key="n" class="flex min-w-0 flex-col gap-3">
          <div class="flex items-center gap-2">
            <Skeleton class="size-2.5 rounded-full" />
            <Skeleton class="h-5 w-32" />
          </div>
          <Skeleton class="h-56 w-full rounded-input" />
          <div class="flex flex-wrap gap-x-6 gap-y-2">
            <div class="space-y-1">
              <Skeleton class="h-3 w-12" />
              <Skeleton class="h-4 w-16" />
            </div>
            <div class="space-y-1">
              <Skeleton class="h-3 w-12" />
              <Skeleton class="h-4 w-16" />
            </div>
          </div>
        </Card>
      </div>

      <!-- Splits/laps table. -->
      <Card class="flex flex-col gap-3" aria-busy="true">
        <Skeleton class="h-5 w-24" />
        <div class="space-y-2">
          <Skeleton v-for="n in 4" :key="n" class="h-8 w-full" />
        </div>
      </Card>
    </template>

    <!-- Network error -->
    <Card v-else-if="isError" padding="none">
      <ErrorState
        :title="t('activities.error.title')"
        :description="t('activities.error.description')"
        :retry-label="t('app.error.retry')"
        @retry="refetch()"
      />
    </Card>

    <!-- Not found / not shareable -->
    <Card v-else-if="notFound" class="flex flex-col items-center gap-3 py-12 text-center">
      <p class="text-item-title">{{ t('activities.notFound.title') }}</p>
      <p class="max-w-prose text-body">
        {{ t('activities.notFound.description') }}
      </p>
      <Button as-child variant="outline" size="sm">
        <RouterLink :to="{ name: 'home' }">{{ t('activities.notFound.action') }}</RouterLink>
      </Button>
    </Card>

    <!-- Content -->
    <template v-else-if="activity && metricVisibility">
      <!-- A leg links back to the multisport activity it is part of. -->
      <RouterLink
        v-if="parentActivity"
        :to="{ name: 'activity', params: { id: parentActivity.id } }"
        class="flex items-center gap-1.5 self-start text-body hover:underline"
      >
        <Route class="size-4 shrink-0" aria-hidden="true" />
        {{ t('activities.multisport.partOf', { name: parentActivity.name }) }}
      </RouterLink>

      <!-- Summary: title/user + at-a-glance metrics, before the map. -->
      <Card class="flex flex-col gap-3">
        <ActivityDetailHeader
          :activity="activity"
          :units="units"
          :current-user-id="currentUserId"
          :owner="owner"
          :downloads="downloads"
          :trimmable="trimAvailable"
          v-model:trimming="trimming"
        />
        <div class="border-t border-border pt-4">
          <ActivityMetricsGrid
            :activity="activity"
            :units="units"
            :visibility="metricVisibility"
            :trim-preview="trimFigures"
          />
        </div>
        <ActivityRecordBanner :records="activity.personalRecords" :units="units" />
        <ActivityGoalBanner :goals="activity.completedGoals" />
        <ActivitySocialBar
          :activity="activity"
          :current-user-id="currentUserId"
          :owner="owner"
          :open-comments="route.hash === '#comments'"
        />
      </Card>

      <!-- Leg switcher: Overview plus one tab per leg. -->
      <ActivityLegSwitcher
        v-if="multisportId && legs.length > 0"
        :parent-id="multisportId"
        :legs="legs"
        :active-id="activity.id"
      />

      <ActivityPrivacyAlerts :activity="activity" :current-user-id="currentUserId" />

      <!-- No area of the page to say it in: the activity may never have had a map, charts or tables. -->
      <Alert
        v-if="
          detailLockMessage &&
          !hasLockedMap &&
          !hasLockedCharts &&
          !lockedTablesTitle &&
          !detailLock?.bestEfforts
        "
        kind="info"
        data-testid="detail-locked"
      >
        {{ detailLockMessage }}
      </Alert>

      <ActivityBestEfforts
        v-if="bestEfforts?.length || detailLock?.bestEfforts"
        ref="bestEffortsCard"
        :efforts="bestEfforts ?? []"
        :units="units"
        :can-show-sections="mapTrack !== null || streamCharts.length > 0"
        :shown="shownRecord"
        :kept="keptRecord"
        :locked-message="detailLock?.bestEfforts ? detailLockMessage : undefined"
        @hover="recordSections.hover"
        @toggle="recordSections.toggle"
      />

      <ActivityTrimCard
        v-if="trimming && trimStreams"
        :activity="activity"
        :streams="trimStreams"
        :units="units"
        :pending="trimMutation.isPending.value"
        @trim="onTrim"
        @clear="onTrim(null)"
        @close="trimming = false"
        @preview="trimDraft = $event"
      />

      <ActivityGallery
        :track="mapTrack"
        :pins="recordPins"
        :photo-routes="photoRoutes"
        :highlight="recordLine"
        :locked-message="hasLockedMap ? detailLockMessage : undefined"
        :activity-id="activity.id"
        :is-owner="isOwner"
        :trim-preview="trimDraft?.points ?? null"
        @pin-hover="recordSections.hover($event as RecordType | null)"
        @pin-select="recordSections.toggle($event as RecordType)"
      />

      <Card v-if="showLegsCard" class="flex flex-col gap-3">
        <h2 class="text-card-heading">{{ t('activities.multisport.legs') }}</h2>
        <div v-if="legsQuery.isPending.value" class="space-y-2" aria-busy="true">
          <Skeleton v-for="n in 3" :key="n" class="h-8 w-full" />
        </div>
        <ErrorState
          v-else-if="legsQuery.isError.value"
          :title="t('activities.multisport.error')"
          class="py-4"
          :retry-label="t('app.error.retry')"
          @retry="legsQuery.refetch()"
        />
        <ActivityLegsTable v-else :legs="legs" :units="units" :current-user-id="currentUserId" />
      </Card>

      <!-- Each card grows to share the row; one alone takes all of it. -->
      <div v-if="isOwner" class="flex flex-col gap-3 empty:hidden lg:flex-row">
        <ActivityRatingsCard :activity="activity" />
        <ActivityGearCard v-if="!isMultisport" :activity="activity" />
      </div>

      <!-- A multisport activity shows the sum of its legs, with no method or threshold of its own. -->
      <ActivityTrainingLoadCard
        v-if="isOwner && trainingLoad"
        :load="trainingLoad"
        :units="units"
        :locked-message="detailLockMessage"
      />

      <Card v-if="hasLockedCharts" class="flex flex-col gap-3" data-testid="locked-charts">
        <h2 class="text-card-heading">{{ t('activities.streams.title') }}</h2>
        <LockedPlaceholder shape="curve" :message="detailLockMessage" class="h-56" />
      </Card>

      <div v-if="chartPanels.length > 0" class="flex flex-col gap-3">
        <!-- Both bases available → switch every chart between distance and time. -->
        <Tabs
          v-if="chartBasisOptions.length > 1"
          v-model="chartBasisModel"
          class="self-end"
          data-testid="chart-basis"
        >
          <TabsList :aria-label="t('activities.streams.basisLabel')">
            <TabsTrigger v-for="basis in chartBasisOptions" :key="basis" :value="basis">
              {{ t(CHART_BASIS_LABEL_KEY[basis]) }}
            </TabsTrigger>
          </TabsList>
        </Tabs>
        <div class="grid gap-3 lg:grid-cols-2">
          <template v-for="panel in chartPanels" :key="panel.key">
            <ActivityStreamChart
              v-if="panel.kind === 'chart'"
              :title="t(panel.chart.titleKey)"
              :render="panel.chart.render"
              :stats="panel.chart.stats"
              :section="shownChartSection"
            />
            <!-- Plotted by length, so a section of the distance or time has no place on it, and as wide as the
                 grid, as a swim has many bars. -->
            <ActivityStreamChart
              v-else-if="panel.kind === 'lengths'"
              class="lg:col-span-2"
              :title="t(panel.chart.titleKey)"
              :render="panel.chart.render"
              :stats="panel.chart.stats"
            />
            <Card v-else class="flex min-w-0 flex-col gap-3">
              <div class="flex items-center gap-2">
                <span :class="[panel.dotClass, 'size-2.5 rounded-full']" aria-hidden="true" />
                <h3 class="text-card-heading">{{ t(panel.titleKey) }}</h3>
              </div>
              <div class="flex flex-1 items-center">
                <ActivityZones
                  :zones="panel.zones"
                  :format-range="panel.formatRange"
                  class="w-full"
                />
              </div>
            </Card>
          </template>
        </div>
      </div>

      <Card v-if="lockedTablesTitle" class="flex flex-col gap-3" data-testid="locked-tables">
        <h2 class="text-card-heading">{{ lockedTablesTitle }}</h2>
        <LockedPlaceholder shape="rows" :message="detailLockMessage" class="h-56" />
      </Card>

      <Card v-if="tables.length > 0" class="flex flex-col gap-3" data-testid="activity-tables">
        <!-- Several available → switch between them; a single one gets a plain title. -->
        <Tabs v-if="tables.length > 1" v-model="openTable">
          <TabsList>
            <TabsTrigger v-for="table in tables" :key="table.key" :value="table.key">
              {{ table.title }}
            </TabsTrigger>
          </TabsList>
          <TabsContent value="climbs">
            <ActivityClimbs :climbs="climbs ?? []" />
          </TabsContent>
          <TabsContent value="laps">
            <ActivityLapsTable
              :laps="laps ?? []"
              :lengths="lengths ?? []"
              :activity="activity"
              :units="units"
            />
          </TabsContent>
          <TabsContent value="sets">
            <ActivityWorkoutSets
              :workout-steps="workoutSteps ?? []"
              :workout-sets="workoutSets ?? []"
            />
          </TabsContent>
        </Tabs>
        <template v-else>
          <h2 class="text-card-heading">{{ tables[0]?.title }}</h2>
          <ActivityClimbs v-if="showClimbs" :climbs="climbs ?? []" />
          <ActivityLapsTable
            v-else-if="showLaps"
            :laps="laps ?? []"
            :lengths="lengths ?? []"
            :activity="activity"
            :units="units"
          />
          <ActivityWorkoutSets
            v-else
            :workout-steps="workoutSteps ?? []"
            :workout-sets="workoutSets ?? []"
          />
        </template>
      </Card>
    </template>
  </div>
</template>
