import { readonly, ref } from 'vue'

import { invalidateExcept } from '@/composables/useInvalidatingMutation'
import { queryClient } from '@/plugins/vueQuery'
import { getAccessToken } from '@/services/authTokens'
import { apiFetch } from '@/services/http'
import {
  ACTIVITY_FEED_SEEDED_KEYS,
  ACTIVITY_ROW_INDEPENDENT_KEYS,
  queryKeys,
} from '@/services/queryKeys'
import { getWebSocketUrl } from '@/services/runtime'
import type { Schemas } from '@/types'

import { useTelemetry } from './useTelemetry'

/** Connection state of the realtime channel. */
export type RealtimeStatus = 'idle' | 'connecting' | 'open' | 'closed'

/**
 * A parsed realtime frame. The backend tags every message with a `message`
 * discriminator; additional fields vary per event type.
 */
export interface RealtimeEvent {
  message: string
  [key: string]: unknown
}

/**
 * The hint the server sends when a background job changes. It carries the job's id and kind, not
 * its state: read the job (`GET /jobs/{id}`) for that.
 */
export interface JobStatusChangedEvent extends RealtimeEvent {
  message: 'JOB_STATUS_CHANGED'
  job_id: string
  kind: Schemas['JobKind']
}

/**
 * Whether a realtime event is a `JOB_STATUS_CHANGED` hint for one job.
 *
 * @param event - The event a handler received.
 * @param jobId - The job's id, as the 202 that started it returned it.
 * @returns `true` when the event announces a change of that job.
 */
export function isJobHintFor(event: RealtimeEvent, jobId: string): boolean {
  return event.message === 'JOB_STATUS_CHANGED' && (event as JobStatusChangedEvent).job_id === jobId
}

/** Handler invoked for a subscribed realtime event. */
export type RealtimeHandler = (event: RealtimeEvent) => void

/**
 * How often a background job is checked while the socket is open. The server announces the
 * job's change, so the check is only the fallback for a hint that never arrives (it is
 * best-effort): the longest a user can wait for a lost hint.
 */
export const JOB_POLL_CONNECTED_MS = 5_000

const RECONNECT_BASE_MS = 1_000
const RECONNECT_MAX_MS = 30_000
const RECONNECT_JITTER_RATIO = 0.3
// Close code the server sends to a connection pushed out by a newer one (more tabs than it
// allows). Reconnecting would evict another tab in turn, so the loop would never settle.
const EVICTED_CLOSE_CODE = 4001
// Close code the server sends when the connection's session was revoked or its user deactivated or
// deleted. A new ticket needs a valid session, so reconnecting at once would only be refused; the tab
// waits until it is visible again, when the ticket request either succeeds or signs the user out.
const SESSION_ENDED_CLOSE_CODE = 4401

/** A cache invalidation a realtime event triggers. */
interface Invalidation {
  /** The domain prefix to invalidate. */
  queryKey: readonly unknown[]
  /** Key prefixes under `queryKey` the event cannot have changed, or that another invalidation of it covers. */
  excludeKeys?: ReadonlyArray<readonly unknown[]>
  /** Run at most once per this many milliseconds, for events that arrive in bursts. */
  coalesceMs?: number
  /**
   * `none` marks the queries stale without refetching the ones on screen; they are read when next shown. It waits for
   * a read in flight, whose end would mark them fresh again.
   */
  refetchType?: 'none'
}

const NOTIFICATIONS: Invalidation = { queryKey: queryKeys.notifications.all() }

/**
 * A stored activity changes the lists, feeds, stats and summaries. A bulk import announces one
 * activity at a time, so the refetch is coalesced instead of restarting for every one.
 */
const ACTIVITIES: Invalidation = {
  queryKey: queryKeys.activities.all(),
  excludeKeys: [...ACTIVITY_ROW_INDEPENDENT_KEYS, queryKeys.activities.tracks()],
  coalesceMs: 1_000,
}

/**
 * The global map reads every one of the user's tracks, slice after slice, so refetching them for each activity a bulk
 * import announces would restart that walk every second and spend the route's rate limit. A stored activity marks
 * them stale instead, and the map reads them again when it is next shown.
 */
const ACTIVITY_TRACKS: Invalidation = {
  queryKey: queryKeys.activities.tracks(),
  coalesceMs: 1_000,
  refetchType: 'none',
}

/** Goal progress counts activities, so a stored activity changes it too. */
const GOAL_RESULTS: Invalidation = { queryKey: queryKeys.goals.results(), coalesceMs: 1_000 }

/** A provider gear sync changes the gears; the component-type catalogue is static. */
const GEARS: Invalidation = {
  queryKey: queryKeys.gears.all(),
  excludeKeys: [queryKeys.gears.componentTypes()],
}

const HEALTH: Invalidation = { queryKey: queryKeys.health.all() }

/** The resting heart rate and the zones and load that follow from it are measured from the health data. */
const TRAINING: Invalidation = { queryKey: queryKeys.training.all() }

/**
 * A like or comment on one of the viewer's activities changes its counts on the lists, feeds and
 * detail, and its likers or comments; the hint does not say which activity, so every activity's
 * data is refetched except the photos, the owners' identities, the tracks and the best efforts, which
 * neither changes. Coalesced, since interactions arrive in bursts.
 */
const ACTIVITY_SOCIAL: Invalidation = {
  queryKey: queryKeys.activities.all(),
  excludeKeys: [
    ...ACTIVITY_FEED_SEEDED_KEYS,
    queryKeys.activities.tracks(),
    queryKeys.activities.bestEfforts(),
  ],
  coalesceMs: 1_000,
}

/**
 * A re-rendered map thumbnail makes the cached image stale: the trim that moved the route retired the
 * old render and its answer carried a null thumbnail URL, so the lists, feeds and that activity's
 * detail all refetch and pick up the render's new cache-busted address. The hint names the activity,
 * but the lists are keyed by filter and the card sits in one, so every activity's data is refetched
 * except the owners' identities and the tracks, whose route did not change. Coalesced, since several renders can land
 * in one burst.
 */
const ACTIVITY_THUMBNAIL: Invalidation = {
  queryKey: queryKeys.activities.all(),
  excludeKeys: [queryKeys.activities.owners(), queryKeys.activities.tracks()],
  coalesceMs: 1_000,
}

/**
 * Invalidations to run when a realtime event arrives, so server push keeps
 * TanStack Query caches fresh without manual refetching. Keys come from the
 * central {@link queryKeys} factory so an invalidation can never drift from the
 * key a query registers under. Extend this map as views adopt realtime-backed
 * queries; invalidating a key with no active query is a harmless no-op.
 */
const EVENT_QUERY_INVALIDATIONS: Record<string, ReadonlyArray<Invalidation>> = {
  NEW_ACTIVITY_NOTIFICATION: [NOTIFICATIONS, ACTIVITIES, ACTIVITY_TRACKS, GOAL_RESULTS],
  NEW_ACTIVITY_LIKE_NOTIFICATION: [NOTIFICATIONS, ACTIVITY_SOCIAL],
  NEW_ACTIVITY_COMMENT_NOTIFICATION: [NOTIFICATIONS, ACTIVITY_SOCIAL],
  // The activity itself refreshes through its own hint; only the bell is new.
  PERSONAL_RECORD_NOTIFICATION: [NOTIFICATIONS],
  NEW_FOLLOWER_REQUEST_NOTIFICATION: [NOTIFICATIONS],
  NEW_FOLLOWER_REQUEST_REMOVED_NOTIFICATION: [NOTIFICATIONS],
  NEW_FOLLOWER_REQUEST_ACCEPTED_NOTIFICATION: [NOTIFICATIONS],
  ADMIN_NEW_SIGN_UP_APPROVAL_REQUEST_NOTIFICATION: [NOTIFICATIONS],
  ADMIN_USER_PROMOTED_NOTIFICATION: [NOTIFICATIONS],
  // The synced data refreshes through its own hints (new activities, `HEALTH_CHANGED`); only the bell is new.
  PROVIDER_SYNC_FINISHED_NOTIFICATION: [NOTIFICATIONS],
  // What an import brings in sends no hint of its own, so the end of the import refreshes it all at once.
  BULK_IMPORT_FINISHED_NOTIFICATION: [
    NOTIFICATIONS,
    ACTIVITIES,
    ACTIVITY_TRACKS,
    GOAL_RESULTS,
    GEARS,
    HEALTH,
    TRAINING,
  ],
  GARMIN_TOKEN_EXPIRED_NOTIFICATION: [NOTIFICATIONS],
  STRAVA_TOKEN_EXPIRED_NOTIFICATION: [NOTIFICATIONS],
  STRAVA_DATA_DELETED_NOTIFICATION: [NOTIFICATIONS],
  IDP_LINKED_NOTIFICATION: [NOTIFICATIONS],
  ACCOUNT_SECURITY_CHANGED_NOTIFICATION: [NOTIFICATIONS],
  NEW_DEVICE_SIGN_IN_NOTIFICATION: [NOTIFICATIONS],
  GEARS_CHANGED: [GEARS],
  HEALTH_CHANGED: [HEALTH, TRAINING],
  ACTIVITY_THUMBNAIL_CHANGED: [ACTIVITY_THUMBNAIL],
}

/** What a re-connect refetches: the data the hints missed while the socket was down may have changed. */
const RECONNECT_INVALIDATIONS: ReadonlyArray<Invalidation> = [
  ACTIVITIES,
  ACTIVITY_TRACKS,
  GOAL_RESULTS,
  GEARS,
  HEALTH,
  TRAINING,
]

// Module-level state guarantees a single connection per browser tab regardless
// of how many components call useRealtime().
const status = ref<RealtimeStatus>('idle')
const handlers = new Map<string, Set<RealtimeHandler>>()
let socket: WebSocket | null = null
let reconnectAttempts = 0
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let intentionalClose = false
// Set when the server ended this tab's connection for good (evicted, or its session ended); the tab
// reconnects once it is visible again.
let evicted = false
// Guards against overlapping ticket fetches while a connection is being opened.
let connecting = false
// Set once the socket has opened in this session; a later open is a re-connect that may have missed hints.
let hasOpened = false
// Coalesced invalidations waiting for their window to end.
const pendingInvalidations = new Map<Invalidation, ReturnType<typeof setTimeout>>()

/**
 * Runs an invalidation, or schedules it once when it is coalesced and one is already waiting.
 *
 * @param invalidation - The invalidation a realtime event triggers.
 */
function invalidate(invalidation: Invalidation): void {
  const run = () => {
    if (invalidation.excludeKeys) {
      void invalidateExcept(
        queryClient,
        invalidation.queryKey,
        invalidation.excludeKeys,
        invalidation.refetchType,
      )
    } else {
      void queryClient.invalidateQueries({
        queryKey: invalidation.queryKey,
        refetchType: invalidation.refetchType,
      })
    }
  }
  if (!invalidation.coalesceMs) {
    run()
  } else if (!pendingInvalidations.has(invalidation)) {
    pendingInvalidations.set(
      invalidation,
      setTimeout(() => {
        pendingInvalidations.delete(invalidation)
        if (
          invalidation.refetchType === 'none' &&
          queryClient.isFetching({ queryKey: invalidation.queryKey }) > 0
        ) {
          invalidate(invalidation)
        } else {
          run()
        }
      }, invalidation.coalesceMs),
    )
  }
}

/**
 * Routes a parsed frame to its query invalidations and subscribed handlers.
 *
 * @param event - The parsed realtime event.
 */
function dispatch(event: RealtimeEvent): void {
  for (const invalidation of EVENT_QUERY_INVALIDATIONS[event.message] ?? []) {
    invalidate(invalidation)
  }
  for (const handler of Array.from(handlers.get(event.message) ?? [])) {
    handler(event)
  }
}

/**
 * Cancels any pending reconnect attempt.
 */
function clearReconnectTimer(): void {
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
}

/**
 * Schedules a reconnect with exponential backoff and jitter, unless the socket
 * was closed intentionally or a reconnect is already pending.
 */
function scheduleReconnect(): void {
  if (intentionalClose || reconnectTimer !== null) {
    return
  }
  const backoff = Math.min(RECONNECT_BASE_MS * 2 ** reconnectAttempts, RECONNECT_MAX_MS)
  const delay = backoff + Math.random() * RECONNECT_JITTER_RATIO * backoff
  reconnectAttempts += 1
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null
    void openSocket()
  }, delay)
}

/**
 * Requests a short-lived, single-use WebSocket ticket from the backend. The
 * ticket authenticates the handshake so the access token never appears in a
 * URL. Routed through {@link apiFetch}, so it carries the bearer token automatically.
 *
 * @returns The opaque ticket string.
 */
async function fetchTicket(): Promise<string> {
  const { ticket } = await apiFetch<Schemas['WsTicketRead']>('/ws/ticket', { method: 'POST' })
  return ticket
}

/**
 * Opens the WebSocket. Fetches a single-use ticket first, then connects with
 * `?ticket=`. No-ops when unauthenticated or when a connection is already
 * open, connecting, or mid-handshake.
 */
async function openSocket(): Promise<void> {
  if (!getAccessToken()) {
    // No session yet; a post-login connect() will start the socket.
    status.value = 'idle'
    return
  }
  if (
    connecting ||
    (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING))
  ) {
    return
  }

  intentionalClose = false
  connecting = true
  status.value = 'connecting'

  let ticket: string
  try {
    ticket = await fetchTicket()
  } catch (error) {
    connecting = false
    useTelemetry().captureError(error, { scope: 'realtime.ticket' })
    // A logout clears the token, so the retried attempt short-circuits to idle.
    scheduleReconnect()
    return
  }

  // The session may have ended (logout) while the ticket request was in flight.
  if (intentionalClose || !getAccessToken()) {
    connecting = false
    if (intentionalClose) {
      status.value = 'idle'
    }
    return
  }

  let next: WebSocket
  try {
    const url = `${getWebSocketUrl()}?ticket=${encodeURIComponent(ticket)}`
    next = new WebSocket(url)
  } catch (error) {
    connecting = false
    useTelemetry().captureError(error, { scope: 'realtime.open' })
    scheduleReconnect()
    return
  }
  socket = next
  connecting = false

  next.onopen = () => {
    reconnectAttempts = 0
    status.value = 'open'
    evicted = false
    // Hints sent before the first connection or while it was down are not replayed.
    void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all() })
    if (hasOpened) {
      for (const invalidation of RECONNECT_INVALIDATIONS) {
        invalidate(invalidation)
      }
    }
    hasOpened = true
  }
  next.onmessage = (event: MessageEvent) => {
    // A socket that was disconnected or superseded no longer feeds the channel.
    if (socket !== next) {
      return
    }
    try {
      const data = JSON.parse(String(event.data)) as RealtimeEvent
      if (data && typeof data.message === 'string') {
        dispatch(data)
      }
    } catch (error) {
      useTelemetry().captureError(error, { scope: 'realtime.message' })
    }
  }
  next.onclose = (event: CloseEvent) => {
    // A superseded socket closing must not clear or reconnect the current connection.
    if (socket !== next) {
      return
    }
    socket = null
    status.value = 'closed'
    if (event.code === EVICTED_CLOSE_CODE || event.code === SESSION_ENDED_CLOSE_CODE) {
      evicted = true
    } else {
      scheduleReconnect()
    }
  }
}

// A tab the server ended stays closed while hidden; showing it again is the user's signal that it wants live updates.
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && evicted && !intentionalClose) {
      evicted = false
      void openSocket()
    }
  })
}

/**
 * Subscribes a handler to a named realtime event.
 *
 * @param event - The backend event name (the frame's `message` value).
 * @param handler - Callback invoked with each matching event.
 * @returns An unsubscribe function.
 */
function subscribe(event: string, handler: RealtimeHandler): () => void {
  const set = handlers.get(event) ?? new Set<RealtimeHandler>()
  set.add(handler)
  handlers.set(event, set)
  return () => {
    set.delete(handler)
    if (set.size === 0) {
      handlers.delete(event)
    }
  }
}

/**
 * How long to wait between checks of a background job's status.
 *
 * While the socket is open the server announces the job's change, so the check slows to
 * {@link JOB_POLL_CONNECTED_MS}; without the socket nothing would announce it, so it keeps
 * the given interval. Never longer than the interval given.
 *
 * @param fastMs - The interval to use when no hint can arrive.
 * @returns The interval to wait.
 */
export function jobPollInterval(fastMs: number): number {
  return status.value === 'open' ? Math.max(fastMs, JOB_POLL_CONNECTED_MS) : fastMs
}

/** A follow of one background job's hints; see {@link watchJob}. */
export interface JobWatch {
  /**
   * Waits until it is time to check the job's status again: the poll interval
   * ({@link jobPollInterval}) passes, or a hint for the job has arrived, including one that
   * arrived since the last wait.
   *
   * @param fastMs - The interval to use when no hint can arrive.
   * @returns A promise that resolves when the job should be checked.
   */
  wait: (fastMs: number) => Promise<void>
  /** Stops listening for the job's hints. */
  stop: () => void
}

/**
 * Follows the server's `JOB_STATUS_CHANGED` hints for one background job. The job's id is known
 * only once the request that starts it answers `202`, so start the watch right after that: a
 * hint that arrives while the first status read is in flight is remembered and ends the next
 * {@link JobWatch.wait} at once, instead of being lost.
 *
 * @param jobId - The job's id, as the 202 and the server's hint carry it.
 * @returns The watch; call `stop` when the job is done.
 */
export function watchJob(jobId: string): JobWatch {
  let hinted = false
  let wake: (() => void) | null = null
  const unsubscribe = subscribe('JOB_STATUS_CHANGED', (event) => {
    if (isJobHintFor(event, jobId)) {
      hinted = true
      wake?.()
    }
  })
  return {
    wait: (fastMs) => {
      if (hinted) {
        hinted = false
        return Promise.resolve()
      }
      return new Promise((resolve) => {
        const done = () => {
          clearTimeout(timer)
          hinted = false
          wake = null
          resolve()
        }
        const timer = setTimeout(done, jobPollInterval(fastMs))
        wake = done
      })
    },
    stop: unsubscribe,
  }
}

/**
 * Single-connection realtime channel over the backend WebSocket. Manages one
 * connection per tab with automatic reconnection (exponential backoff + jitter),
 * dispatches typed events to subscribers, and invalidates the relevant
 * TanStack Query keys so the cache stays fresh from server push.
 *
 * Components subscribe to event *names* via {@link on} rather than touching raw
 * socket frames, so the transport can evolve without changing call sites.
 *
 * @returns The reactive connection status plus connect, disconnect, and
 *   subscribe helpers.
 */
export function useRealtime() {
  /**
   * Connects (or reconnects) the realtime channel. Safe to call repeatedly;
   * a connection that is already open is reused.
   */
  function connect(): void {
    intentionalClose = false
    void openSocket()
  }

  /**
   * Closes the realtime channel and stops reconnecting. Call on logout.
   */
  function disconnect(): void {
    intentionalClose = true
    evicted = false
    clearReconnectTimer()
    reconnectAttempts = 0
    hasOpened = false
    for (const timer of pendingInvalidations.values()) {
      clearTimeout(timer)
    }
    pendingInvalidations.clear()
    if (socket) {
      // Detach onclose first so closing doesn't schedule a reconnect.
      socket.onclose = null
      socket.close()
      socket = null
    }
    status.value = 'idle'
  }

  /**
   * Subscribes a handler to a named realtime event.
   *
   * @param event - The backend event name (the frame's `message` value).
   * @param handler - Callback invoked with each matching event.
   * @returns An unsubscribe function.
   */
  function on(event: string, handler: RealtimeHandler): () => void {
    return subscribe(event, handler)
  }

  return { status: readonly(status), connect, disconnect, on }
}
