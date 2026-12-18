import { computed, ref, watch, type Ref } from 'vue'

import type { ActivityBadgeType } from '@/components/ui/activity-type-badge'
import type { ActivityTrack, ActivityType, Journey, Outing } from '@/features/activities/types'
import type { PeriodSize } from '@/features/activities/utils/mapPeriods'
import type { Schemas } from '@/types'
import type { PeriodRange } from '@/utils/datetime'

import { activityBadgeRecord } from '@/components/ui/activity-type-badge'
import { activityBadgeCategory } from '@/features/activities/utils/activityType'
import { findJourneys } from '@/features/activities/utils/journeys'
import {
  nearestNonEmpty,
  overlapsPeriod,
  periodCounts,
  periodsBetween,
} from '@/features/activities/utils/mapPeriods'

/**
 * One track with the dates it is drawn under: its journey's for a journey's track, so a journey shows whole in every
 * period it overlaps, else the local date the activity started on, so it shows in the period it happened in.
 *
 * @property track - The track.
 */
interface FiledTrack extends PeriodRange {
  track: ActivityTrack
}

/**
 * The sport categories an activity counts in, as the summary counts them: its own, and for a multisport activity the
 * sport of each of its legs as well, a leg without a track included.
 *
 * @param track - The activity.
 * @returns One category per count it adds.
 */
function categoriesOf(track: ActivityTrack): ActivityBadgeType[] {
  return [track.activityType, ...track.legTypes].map(activityBadgeCategory)
}

/**
 * The global map's derived state: the journeys among the viewer's tracks, the period shown on the timeline, the
 * tracks it draws and what happened in it, and the outings the viewer selected.
 *
 * An activity happened in the period holding its local start date, as on the Summary page: it is counted there, and
 * drawn there unless it belongs to a journey, which is drawn whole in every period it overlaps. A new list of periods,
 * after a refetch or a change of period size, keeps the time shown: it moves to the latest period with activities
 * within the period shown before, else to the period holding its start, else to the latest period. A selection belongs
 * to the period it was made in, so a change of period clears it.
 *
 * The viewer can turn sports off, and show only the activities of journeys while they have any. The periods, their
 * counts and the tracks drawn take only the activities shown, and the selection keeps only those. Each sport draws what
 * its chip counts: multisport turned on draws a multisport activity whole, and otherwise only the legs of the sports
 * turned on are drawn, the activity leaving the map once none is left. The number of activities in the period takes
 * every sport turned on, journey or not, and the number of journeys those with such an activity. Each sport keeps its
 * own count, of journeys' activities alone while only journeys are shown, a multisport activity counting as multisport
 * and each of its legs in its own sport, as the summary counts them.
 *
 * @param tracks - Every track of the viewer.
 * @param firstDayOfWeek - The viewer's first weekday, for weekly periods.
 * @returns The journey of each activity; the period size and index (both writable); the periods and the number of
 *   activities shown in each; the period shown (`null` for all time); whether the viewer has any journey; whether only
 *   journeys are shown and the sports turned off (both writable); the tracks the period draws, its number of
 *   activities and journeys, and its activities per sport category; the nearest earlier and later periods with
 *   activities (`null` when there is none); the selected activity ids (writable) and their outings; the period's
 *   journeys as outings, both most recent first; and the ids the selection highlights.
 */
export function useGlobalMap(
  tracks: Readonly<Ref<readonly ActivityTrack[]>>,
  firstDayOfWeek: Readonly<Ref<Schemas['WeekDay']>>,
) {
  const journeyOf = computed(() => {
    const byActivity = new Map<string, Journey>()
    for (const journey of findJourneys(tracks.value)) {
      for (const id of journey.activityIds) {
        byActivity.set(id, journey)
      }
    }
    return byActivity
  })

  /** Whether the viewer has any journey. */
  const hasJourneys = computed(() => journeyOf.value.size > 0)
  /** Whether the map draws and counts only the activities of journeys. */
  const journeysOnly = ref(false)
  // With no journey left, after a refetch, there is nothing to show but every activity.
  watch(hasJourneys, (has) => {
    if (!has) {
      journeysOnly.value = false
    }
  })
  /** The sports turned off. */
  const hiddenCategories = ref<ReadonlySet<ActivityBadgeType>>(new Set())
  /** Whether the sport of an activity type is turned on. */
  const typeShown = (type: ActivityType): boolean =>
    !hiddenCategories.value.has(activityBadgeCategory(type))
  /**
   * A track as the sports turned on leave it, each sport drawing what its chip counts. An activity whose sport is on
   * is drawn whole, a multisport activity included. A multisport activity is otherwise drawn by the legs of the sports
   * turned on, and is `null` once none is left; any other activity is `null` while its sport is off.
   */
  const withSportsShown = (track: ActivityTrack): ActivityTrack | null => {
    if (typeShown(track.activityType)) {
      return track
    }
    if (track.legTypes.length === 0) {
      return null
    }
    const lines = track.lines.filter((line) => typeShown(line.activityType))
    if (lines.length === 0) {
      return null
    }
    return lines.length === track.lines.length ? track : { ...track, lines }
  }
  /** Whether a track is drawn under the sports turned on. */
  const sportShown = (track: ActivityTrack): boolean => withSportsShown(track) !== null
  /** Whether a track is shown under the journeys filter. */
  const journeyShown = (track: ActivityTrack): boolean =>
    !journeysOnly.value || journeyOf.value.has(track.activityId)
  /** The tracks the map draws and counts: those of the sports turned on, of journeys alone while asked. */
  const shownTracks = computed<readonly ActivityTrack[]>(() =>
    tracks.value.flatMap((track) => (journeyShown(track) ? (withSportsShown(track) ?? []) : [])),
  )

  const filed = computed<FiledTrack[]>(() =>
    shownTracks.value.map((track) => {
      const journey = journeyOf.value.get(track.activityId)
      return {
        track,
        startDate: journey?.startDate ?? track.startDate,
        endDate: journey?.endDate ?? track.startDate,
      }
    }),
  )

  const size = ref<PeriodSize | 'all'>('all')
  const index = ref(0)

  const periods = computed<PeriodRange[]>(() => {
    const periodSize = size.value
    if (periodSize === 'all' || filed.value.length === 0) {
      return []
    }
    let first = '9999-12-31'
    let last = '0000-01-01'
    for (const { startDate, endDate } of filed.value) {
      first = startDate < first ? startDate : first
      last = endDate > last ? endDate : last
    }
    return periodsBetween(first, last, periodSize, firstDayOfWeek.value)
  })
  const counts = computed(() =>
    periodCounts(
      periods.value,
      shownTracks.value.map((track) => track.startDate),
    ),
  )
  const period = computed<PeriodRange | null>(() => periods.value[index.value] ?? null)

  watch(periods, (next, previous) => {
    const before = previous[index.value]
    const latest = Math.max(0, next.length - 1)
    if (!before) {
      index.value = latest
      return
    }
    const overlapping = next.flatMap((candidate, position) =>
      overlapsPeriod(candidate, before) ? [position] : [],
    )
    const withActivities = overlapping.filter((position) => (counts.value[position] ?? 0) > 0)
    index.value = withActivities[withActivities.length - 1] ?? overlapping[0] ?? latest
  })

  const visibleTracks = computed<readonly ActivityTrack[]>(() => {
    const current = period.value
    if (!current) {
      return shownTracks.value
    }
    return filed.value.filter((entry) => overlapsPeriod(current, entry)).map(({ track }) => track)
  })

  /** Every activity that happened in the period shown, whether or not it is shown: every one for all time. */
  const periodTracks = computed<readonly ActivityTrack[]>(() => {
    const current = period.value
    return current
      ? tracks.value.filter(
          ({ startDate }) => startDate >= current.startDate && startDate <= current.endDate,
        )
      : tracks.value
  })
  /** The activities of the sports turned on that happened in the period shown, journey or not. */
  const periodSportTracks = computed(() => periodTracks.value.filter(sportShown))
  const activityCount = computed(() => periodSportTracks.value.length)
  /** The journeys with an activity of a sport turned on in the period shown. */
  const periodJourneys = computed(
    () =>
      new Set(
        periodSportTracks.value.flatMap((track) => journeyOf.value.get(track.activityId) ?? []),
      ),
  )
  const journeyCount = computed(() => periodJourneys.value.size)
  const categoryCounts = computed(() => {
    const result = activityBadgeRecord(() => 0)
    for (const track of periodTracks.value.filter(journeyShown)) {
      for (const category of categoriesOf(track)) {
        result[category] += 1
      }
    }
    return result
  })

  const previousIndex = computed(() => nearestNonEmpty(counts.value, index.value, -1))
  const nextIndex = computed(() => nearestNonEmpty(counts.value, index.value, 1))

  /** The ids of the tracks under the last click. */
  const selectedIds = ref<string[]>([])
  watch(
    () => `${size.value}:${period.value?.startDate ?? ''}`,
    () => {
      selectedIds.value = []
    },
  )
  // A track no longer shown leaves the selection, so the list matches what the map draws.
  watch(shownTracks, (shown) => {
    const ids = new Set(shown.map((track) => track.activityId))
    const kept = selectedIds.value.filter((id) => ids.has(id))
    if (kept.length < selectedIds.value.length) {
      selectedIds.value = kept
    }
  })

  const trackOf = computed(() => new Map(tracks.value.map((track) => [track.activityId, track])))
  /** The tracks of some activities, in order. */
  const tracksOf = (ids: readonly string[]): ActivityTrack[] =>
    ids.flatMap((id) => trackOf.value.get(id) ?? [])
  /** Outings in the order to list them: the most recent first. */
  const byRecency = (list: Outing[]): Outing[] => {
    const started = (outing: Outing): number =>
      Date.parse(outing.activities[0]?.startTime ?? '') || 0
    return list.sort((a, b) => started(b) - started(a))
  }
  /** The selected outings: a journey once however many of its tracks were hit, or a single activity. */
  const outings = computed<Outing[]>(() => {
    const seen = new Map<string, Outing>()
    for (const id of selectedIds.value) {
      const journey = journeyOf.value.get(id) ?? null
      const key = journey?.id ?? id
      if (!seen.has(key)) {
        seen.set(key, { id: key, journey, activities: tracksOf(journey?.activityIds ?? [id]) })
      }
    }
    return byRecency([...seen.values()])
  })
  /** The journeys with an activity in the period shown, as outings. */
  const journeyOutings = computed<Outing[]>(() =>
    byRecency(
      [...periodJourneys.value].map((journey) => ({
        id: journey.id,
        journey,
        activities: tracksOf(journey.activityIds),
      })),
    ),
  )
  const highlighted = computed<ReadonlySet<string>>(
    () =>
      new Set(
        outings.value.flatMap((outing) => outing.activities.map((track) => track.activityId)),
      ),
  )

  return {
    journeyOf,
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
  }
}
