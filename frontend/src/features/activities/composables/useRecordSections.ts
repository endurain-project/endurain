import { computed, h, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { MapOverviewLine, MapPin } from '@/composables/useMapProvider'
import type { ActivityRecord, ActivityStreams, RecordType } from '@/features/activities/types'
import type { StreamSection } from '@/features/activities/utils/streams'

import RecordPin from '@/features/activities/components/RecordPin.vue'
import { rankLabelKey, recordLabelKey } from '@/features/activities/utils/records'
import { sectionEnd, sectionPoints } from '@/features/activities/utils/streams'

/** A best effort of the activity on the page, or of one of its legs, as far as its section goes. */
type SectionEffort = Pick<
  ActivityRecord,
  'recordType' | 'activityId' | 'startOffsetSeconds' | 'endOffsetSeconds'
>

/** What {@link useRecordSections} reads. */
interface RecordSectionsSource {
  /** The activity on the page; what was pointed at is forgotten when it changes. */
  activityId: Ref<string | null>
  /** The places it took, which are marked on the map, the best first. */
  records: ComputedRef<readonly ActivityRecord[]>
  /** The rows of its best efforts card, which can be pointed at too. */
  efforts: ComputedRef<readonly SectionEffort[]>
  /** The samples and the line colour of the activity on the page or one of its legs; `null` when it is not drawn. */
  routeOf: (activityId: string) => { streams: ActivityStreams; color: string } | null
}

/**
 * The section of the activity's page a best effort was set in, pointed at from the map or from the best efforts card
 * and shown on the map and the charts. Hovering shows it until the pointer leaves; choosing it keeps it shown.
 *
 * @param source - What the page shows.
 * @returns The marks and the highlighted line of the map, the shown and kept records, and the handlers that change them.
 */
export function useRecordSections({
  activityId,
  records,
  efforts,
  routeOf,
}: RecordSectionsSource): {
  pins: ComputedRef<MapPin[]>
  line: ComputedRef<MapOverviewLine | null>
  shown: ComputedRef<RecordType | null>
  section: ComputedRef<(StreamSection & { activityId: string }) | null>
  kept: Ref<RecordType | null>
  hover: (recordType: RecordType | null) => void
  toggle: (recordType: RecordType) => void
} {
  const { t } = useI18n()
  const hovered = ref<RecordType | null>(null)
  const kept = ref<RecordType | null>(null)
  const shown = computed(() => hovered.value ?? kept.value)

  watch(activityId, () => {
    hovered.value = null
    kept.value = null
  })

  const pins = computed<MapPin[]>(() =>
    records.value.flatMap((record) => {
      const section = sectionOf(record)
      const route = routeOf(record.activityId)
      const point = section && route && sectionEnd(route.streams, section)
      return point
        ? [
            {
              id: record.recordType,
              point,
              label: `${t(rankLabelKey(record.rankWhenSet))} · ${t(recordLabelKey(record.recordType))}`,
              content: () => h(RecordPin, { rank: record.rankWhenSet }),
            },
          ]
        : []
    }),
  )

  const section = computed(() => {
    const effort = [...efforts.value, ...records.value].find(
      ({ recordType }) => recordType === shown.value,
    )
    const found = effort && sectionOf(effort)
    return found ? { ...found, activityId: effort.activityId } : null
  })

  const line = computed<MapOverviewLine | null>(() => {
    const route = section.value && routeOf(section.value.activityId)
    const points = section.value && route ? sectionPoints(route.streams, section.value) : []
    return route && points.length > 1 ? { points, color: route.color } : null
  })

  return {
    pins,
    line,
    shown,
    section,
    kept,
    hover(recordType) {
      hovered.value = recordType
    },
    toggle(recordType) {
      const wasKept = kept.value === recordType
      kept.value = wasKept ? null : recordType
      if (wasKept) {
        // A tap also hovers, and no pointer leaves to end it.
        hovered.value = null
      }
    },
  }
}

/** The section an effort was set in, or `null` for a record of the whole activity. */
function sectionOf({ startOffsetSeconds, endOffsetSeconds }: SectionEffort): StreamSection | null {
  return startOffsetSeconds === null || endOffsetSeconds === null
    ? null
    : { startSeconds: startOffsetSeconds, endSeconds: endOffsetSeconds }
}
