import { computed, onScopeDispose, toValue, watch, type MaybeRefOrGetter, type Ref } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { useI18n } from 'vue-i18n'

import type {
  ActivityRefreshJob,
  DateRange,
  GarminApiKeyLinkInput,
  GarminLinkStatus,
  GarminLoginInput,
  GarminSyncStatus,
  StravaSyncStatus,
} from '@/features/integrations/types'
import type { StepUpInput } from '@/features/security/types'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { useJobQuery } from '@/composables/useJobQuery'
import { useRealtime } from '@/composables/useRealtime'
import { useToasts } from '@/composables/useToasts'
import {
  followJob,
  JobTimeoutError,
  listOpenJobs,
  rateLimitedUntil,
  runningJobId,
  seedJob,
  type JobKind,
  type JobOf,
} from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'
import { formatMediumDateTime } from '@/utils/datetime'
import {
  linkGarmin,
  linkGarminApiKey,
  retrieveGarminActivities,
  retrieveGarminGear,
  retrieveGarminHealth,
  submitGarminMfa,
  unlinkGarmin,
} from '@/features/integrations/services/garmin'
import {
  retrieveStravaActivities,
  retrieveStravaGear,
  unlinkStrava,
} from '@/features/integrations/services/strava'

/**
 * Returns a callback that invalidates the self-profile so the integration link
 * status (read from `useProfileQuery`) refreshes after a link/unlink.
 */
function useProfileInvalidation(): () => void {
  const client = useQueryClient()
  return () => {
    void client.invalidateQueries({ queryKey: queryKeys.profile.all() })
  }
}

/**
 * Reports how a queued retrieval from a provider ended. The data it brings in refreshes through
 * the realtime hints, so this only tells the user the outcome.
 *
 * @param provider - The provider's name, as shown to the user.
 * @returns `follow`: follows a job to its end and toasts success or failure, or, for a job that waits
 *   for a rate limit, says when it continues; `resumeOnConflict`:
 *   when a start request failed because the same retrieval is already running, follows that job
 *   and returns `true`, otherwise returns `false` and leaves the failure to the caller;
 *   `reportAlreadyRunning`: the same check for a date-range retrieval, which says so without
 *   following the job.
 */
export function useRetrievalOutcome(provider: string) {
  const { t, locale } = useI18n()
  const toasts = useToasts()

  async function follow(jobId: string): Promise<void> {
    try {
      const job = await followJob(jobId, { until: (read) => rateLimitedUntil(read) !== null })
      const until = rateLimitedUntil(job)
      if (until !== null) {
        toasts.info(
          t('settings.integrations.retrieveRateLimited', {
            provider,
            time: formatMediumDateTime(until, locale.value),
          }),
        )
      } else if (job.status === 'succeeded') {
        toasts.success(t('settings.integrations.retrieveFinished', { provider }))
      } else {
        toasts.error(t('settings.integrations.retrieveFailed', { provider }))
      }
    } catch (error) {
      // Giving up on a job that keeps running says nothing about its outcome, so stay quiet.
      if (!(error instanceof JobTimeoutError)) {
        toasts.error(t('settings.integrations.retrieveFailed', { provider }))
      }
    }
  }

  /**
   * Tells the user a date-range retrieval is already open when a start request failed with the
   * `409` that names it. The card shows the open sync and a notification reports its end, so
   * nothing is followed here.
   */
  function reportAlreadyRunning(error: Error): boolean {
    if (runningJobId(error) === null) {
      return false
    }
    toasts.info(t('settings.integrations.retrieveAlreadyRunning', { provider }))
    return true
  }

  function resumeOnConflict(error: Error): boolean {
    const jobId = runningJobId(error)
    if (jobId === null) {
      return false
    }
    toasts.info(t('settings.integrations.retrieveAlreadyRunning', { provider }))
    void follow(jobId)
    return true
  }

  return { follow, resumeOnConflict, reportAlreadyRunning }
}

/** Imports Strava activities for a date window (background task on the server). */
export function useRetrieveStravaActivitiesMutation() {
  return useInvalidatingMutation<ActivityRefreshJob, DateRange>({
    mutationKey: queryKeys.jobs.open('activity_refresh'),
    mutationFn: (range) => retrieveStravaActivities(range),
  })
}

/** Imports the user's Strava gear (background task on the server). */
export function useRetrieveStravaGearMutation() {
  return useMutation<StravaSyncStatus, Error, void>({ mutationFn: () => retrieveStravaGear() })
}

/**
 * Disconnects Strava and refreshes the profile link status. A disconnect that waits for Strava's
 * rate limit resolves with when it continues, and the profile is refreshed again when the server
 * announces its end.
 */
export function useUnlinkStravaMutation() {
  const client = useQueryClient()
  const invalidateProfile = useProfileInvalidation()
  const stopListening = useRealtime().on('JOB_STATUS_CHANGED', (event) => {
    if (event.kind === 'strava_unlink') {
      invalidateProfile()
    }
  })
  onScopeDispose(stopListening)
  return useMutation<string | null, Error, StepUpInput>({
    mutationFn: (stepUp) => unlinkStrava(stepUp),
    onSuccess: () => {
      invalidateProfile()
      void client.invalidateQueries({ queryKey: queryKeys.jobs.open('strava_unlink') })
    },
  })
}

/**
 * Reads the caller's open Strava disconnects, so a card can hold back a reconnect the server would
 * refuse while one is still running or waiting for Strava's rate limit.
 *
 * @returns The TanStack Query result; `data` holds the open unlink jobs.
 */
export function useOpenStravaUnlinks() {
  return useOpenJobsQuery('strava_unlink', true, () => true)
}

/** How often the Garmin Connect link job is read while it runs and no hint can arrive. */
const GARMIN_LINK_POLL_MS = 1_500

/**
 * Starts linking a Garmin Connect account. It resolves as soon as the background login is
 * accepted, with the link job, which it seeds into the cache; {@link useGarminLinkQuery} then
 * follows it to its outcome.
 */
export function useLinkGarminMutation() {
  const client = useQueryClient()
  return useMutation<GarminLinkStatus, Error, GarminLoginInput>({
    mutationFn: (input) => linkGarmin(input),
    onSuccess: (job) => seedJob(client, job),
  })
}

/**
 * Starts linking a Garmin Connect account with a personal API key. Like
 * {@link useLinkGarminMutation} it seeds the accepted link job into the cache for
 * {@link useGarminLinkQuery} to follow.
 */
export function useLinkGarminApiKeyMutation() {
  const client = useQueryClient()
  return useMutation<GarminLinkStatus, Error, GarminApiKeyLinkInput>({
    mutationFn: (input) => linkGarminApiKey(input),
    onSuccess: (job) => seedJob(client, job),
  })
}

/**
 * Follows a Garmin Connect link job until it completes or fails. A succeeded link refreshes the
 * profile's link status.
 *
 * @param jobId - The link job's id from the 202, or `null` while none is followed.
 * @returns The TanStack Query result for the job.
 */
export function useGarminLinkQuery(jobId: Ref<string | null>) {
  const invalidateProfile = useProfileInvalidation()
  const query = useJobQuery<'garmin_link'>(jobId, { intervalMs: GARMIN_LINK_POLL_MS })
  watch(
    () => query.data.value?.status,
    (status) => {
      if (status === 'succeeded') {
        invalidateProfile()
      }
    },
  )
  return query
}

/** Submits a Garmin Connect MFA code, unblocking a pending link request. */
export function useSubmitGarminMfaMutation() {
  return useMutation<void, Error, string>({ mutationFn: (code) => submitGarminMfa(code) })
}

/** Imports Garmin Connect activities for a date window (background task). */
export function useRetrieveGarminActivitiesMutation() {
  return useInvalidatingMutation<ActivityRefreshJob, DateRange>({
    mutationKey: queryKeys.jobs.open('activity_refresh'),
    mutationFn: (range) => retrieveGarminActivities(range),
  })
}

/** Imports the user's Garmin Connect gear (background task). */
export function useRetrieveGarminGearMutation() {
  return useMutation<GarminSyncStatus, Error, void>({ mutationFn: () => retrieveGarminGear() })
}

/** Imports Garmin Connect health data for a date window (background task). */
export function useRetrieveGarminHealthMutation() {
  return useInvalidatingMutation<GarminSyncStatus, DateRange>({
    mutationKey: queryKeys.jobs.open('garmin_sync_health'),
    mutationFn: (range) => retrieveGarminHealth(range),
  })
}

/** Disconnects Garmin Connect and refreshes the profile link status. */
export function useUnlinkGarminMutation() {
  const invalidateProfile = useProfileInvalidation()
  return useMutation<void, Error, StepUpInput>({
    mutationFn: (stepUp) => unlinkGarmin(stepUp),
    onSuccess: invalidateProfile,
  })
}

/** How often the open range syncs are read while one is shown and no hint can arrive. */
const OPEN_SYNC_REFETCH_MS = 60_000

/**
 * Reads the caller's queued and running jobs of one kind that a card shows. The server announces
 * a job ending, a deferral for a rate limit and the redispatch after it, so the list follows those
 * hints; it is also read again every minute while one is shown, in case a hint is lost.
 *
 * @param kind - What the jobs do.
 * @param enabled - Whether to read at all.
 * @param keep - Whether a job is one the card shows.
 * @returns The TanStack Query result; `data` holds the jobs to show.
 */
function useOpenJobsQuery<K extends JobKind>(
  kind: K,
  enabled: MaybeRefOrGetter<boolean>,
  keep: (job: JobOf<K>) => boolean,
) {
  const client = useQueryClient()
  const query = useQuery<JobOf<K>[], Error, JobOf<K>[]>({
    queryKey: queryKeys.jobs.open(kind),
    queryFn: ({ signal }) => listOpenJobs(kind, signal),
    enabled: computed(() => toValue(enabled)),
    select: (jobs) => jobs.filter(keep),
    refetchInterval: (state) => (state.state.data?.some(keep) ? OPEN_SYNC_REFETCH_MS : false),
  })
  const stopListening = useRealtime().on('JOB_STATUS_CHANGED', (event) => {
    if (event.kind === kind) {
      void client.invalidateQueries({ queryKey: queryKeys.jobs.open(kind) })
    }
  })
  onScopeDispose(stopListening)
  return query
}

/**
 * Follows the date-range syncs of one provider that are open: its activity sync (a refresh with a
 * window) and, for Garmin Connect, its health sync.
 *
 * @param provider - The provider whose syncs to show, as its activity refresh jobs name it.
 * @param options - `enabled`: whether the account is linked; `health`: whether to read the
 *   provider's health range syncs too.
 * @returns `activities`: the open range activity syncs; `health`: the open health range syncs.
 */
export function useOpenRangeSyncs(
  provider: 'garminconnect' | 'strava',
  options: { enabled: MaybeRefOrGetter<boolean>; health: boolean },
) {
  const activities = useOpenJobsQuery(
    'activity_refresh',
    options.enabled,
    (job) => job.provider === provider && job.window_start != null,
  )
  const health = useOpenJobsQuery(
    'garmin_sync_health',
    () => options.health && toValue(options.enabled),
    // A query that is not enabled still returns what another card has read under the same key.
    () => options.health,
  )
  return { activities, health }
}
