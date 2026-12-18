import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { storeToRefs } from 'pinia'
import { useQuery } from '@tanstack/vue-query'

import type { TrainingSport, ZoneSet, ZoneSetEdit, ZoneSetInput } from '@/features/training/types'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  createZoneSet,
  deleteZoneSet,
  fetchEffectiveZones,
  fetchZoneSets,
  replaceZoneSet,
} from '@/features/training/services/zones'
import { trainingSportOf } from '@/features/training/utils/trainingSport'

/**
 * The authenticated user's saved zone sets. Gated on authentication so it never fires on the
 * login screen.
 *
 * @returns The TanStack Query result for the zone set list.
 */
export function useZoneSetsQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.training.zoneSets(),
    queryFn: ({ signal }) => fetchZoneSets(signal),
    enabled: isAuthenticated,
  })
}

/**
 * The zones in force today for a sport, per kind. Gated on authentication.
 *
 * @param sport - The sport, reactive; `null` for all sports.
 * @returns The TanStack Query result for the effective zones.
 */
export function useEffectiveZonesQuery(sport: MaybeRefOrGetter<TrainingSport | null>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => queryKeys.training.zonesEffective(toValue(sport))),
    // The sport comes from the key: a retry must not fetch a sport another card has moved to.
    queryFn: ({ queryKey, signal }) => fetchEffectiveZones(trainingSportOf(queryKey[2]), signal),
    enabled: isAuthenticated,
  })
}

/**
 * Create mutation. Invalidates every training query on settle so the sets and the effective zones
 * refetch, and the activities, whose time in zones derives from the sets.
 *
 * @returns The TanStack Query mutation for saving a zone set.
 */
export function useCreateZoneSetMutation() {
  return useInvalidatingMutation<ZoneSet, ZoneSetInput>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: (input) => createZoneSet(input),
  })
}

/**
 * Replace mutation. Invalidates every training query on settle, and the activities, whose time in
 * zones derives from the sets.
 *
 * @returns The TanStack Query mutation for replacing a zone set.
 */
export function useReplaceZoneSetMutation() {
  return useInvalidatingMutation<ZoneSet, { id: string; edit: ZoneSetEdit; version: number }>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: ({ id, edit, version }) => replaceZoneSet(id, edit, version),
  })
}

/**
 * Delete mutation. Invalidates every training query on settle, and the activities, whose time in
 * zones derives from the sets.
 *
 * @returns The TanStack Query mutation for deleting a zone set.
 */
export function useDeleteZoneSetMutation() {
  return useInvalidatingMutation<void, { id: string; version: number }>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: ({ id, version }) => deleteZoneSet(id, version),
  })
}
