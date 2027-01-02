import type { Schemas } from '@/types'

/**
 * Centralised TanStack Query key factories — the single source of truth for
 * every server-state cache key in the app.
 *
 * Why this exists: query keys are how TanStack Query identifies, caches, and
 * invalidates server data. When keys are hand-written as ad-hoc string arrays
 * (`['notifications']`) scattered across composables and realtime handlers,
 * they silently drift — a typo or a shape change in one place stops matching
 * the other, and invalidations quietly stop working. Routing every key through
 * this factory keeps reads, writes, and invalidations referring to the exact
 * same key.
 *
 * The canonical server-state pattern every feature should follow:
 *   1. service fn   — `apiFetch` + a mapper, in `@/services/<domain>.ts`
 *      (DTO → clean model boundary, e.g. {@link mapUserProfile}).
 *   2. key factory  — a domain entry in {@link queryKeys} below.
 *   3. composable    — `useXxxQuery()` in `@/composables/` calling `useQuery`
 *      with `queryFn` (the service fn) and `queryKey` (the factory).
 *   4. view          — consumes the composable; never calls `fetch`/`apiFetch`
 *      directly and never holds server data in Pinia.
 *
 * For writes, follow the mutation reference in `@/composables/useNotifications`
 * (`useMarkNotificationReadMutation`): optimistic `onMutate` + snapshot,
 * `onError` rollback, and `onSettled` invalidation of the domain's `all()` key.
 *
 * Adding a domain: follow the `notifications` shape — `all()` is the broad
 * prefix used for "invalidate everything in this domain"; `list(filters)` and
 * `detail(id)` narrow from it so partial invalidation (`all()`) cascades to
 * every list and detail query for that domain.
 */
export const queryKeys = {
  /** The authenticated user's profile (seeded by the auth store on login). */
  currentUser: () => ['current-user'] as const,

  /** Unauthenticated settings consumed by the login / sign-up screens. */
  public: {
    serverSettings: () => ['public-server-settings'] as const,
    identityProviders: () => ['public-identity-providers'] as const,
    /** Whether the installation still needs its first administrator. */
    onboarding: () => ['public-onboarding'] as const,
    /** How far the server's upgrade of its stored data is. */
    upgrade: () => ['public-upgrade'] as const,
  },

  /**
   * Health domain — the consolidated daily dashboard stats and the user's
   * health targets. Same shape as {@link queryKeys.notifications}: `all()` is
   * the broad prefix so a targets write can cascade to the dashboard.
   */
  health: {
    /** Broad prefix; invalidating this cascades to every health query. */
    all: () => ['health'] as const,
    /** The user's health targets (sleep/steps/weight/… goals). */
    targets: () => ['health', 'targets'] as const,
    /** The consolidated daily dashboard stats (today's metrics + last weight). */
    dashboard: () => ['health', 'dashboard'] as const,
    /**
     * @param metric - The charted health metric.
     * @param interval - The charted time window.
     * @returns An aggregated chart-series key for the metric and window.
     */
    chart: (metric: string, interval: string) => ['health', 'chart', metric, interval] as const,
    /**
     * @param metric - The charted health metric.
     * @param startDate - First day of the range (`YYYY-MM-DD`).
     * @param endDate - Last day of the range (`YYYY-MM-DD`).
     * @returns A key for the metric's chart series between two dates.
     */
    chartRange: (metric: string, startDate: string, endDate: string) =>
      ['health', 'chart', metric, startDate, endDate] as const,
    /** Broad prefix for every paginated weight-history query. */
    weightLists: () => ['health', 'weight'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A weight-history list key scoped to the given filters.
     */
    weight: (filters: Record<string, unknown> = {}) => ['health', 'weight', filters] as const,
    /** Every source of the user's health data. */
    dataSources: () => ['health', 'dataSources'] as const,
    /** The order the data sources are used in, per metric. */
    sourcePriorities: () => ['health', 'sourcePriorities'] as const,
    /** Broad prefix for every paginated steps-history query. */
    stepsLists: () => ['health', 'steps'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A steps-history list key scoped to the given filters.
     */
    steps: (filters: Record<string, unknown> = {}) => ['health', 'steps', filters] as const,
    /** Broad prefix for every paginated water-history query. */
    waterLists: () => ['health', 'water'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A water-history list key scoped to the given filters.
     */
    water: (filters: Record<string, unknown> = {}) => ['health', 'water', filters] as const,
    /** Broad prefix for every paginated bowel-movement-history query. */
    poopLists: () => ['health', 'poop'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A bowel-movement-history list key scoped to the given filters.
     */
    poop: (filters: Record<string, unknown> = {}) => ['health', 'poop', filters] as const,
    /** Broad prefix for every paginated resting-heart-rate-history query. */
    rhrLists: () => ['health', 'rhr'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A resting-heart-rate-history list key scoped to the given filters.
     */
    rhr: (filters: Record<string, unknown> = {}) => ['health', 'rhr', filters] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns An overnight-HRV-history list key scoped to the given filters.
     */
    hrv: (filters: Record<string, unknown> = {}) => ['health', 'hrv', filters] as const,
    /** Broad prefix for every fasting query (history, active session, stats). */
    fastingLists: () => ['health', 'fasting'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A fasting-history list key scoped to the given filters.
     */
    fasting: (filters: Record<string, unknown> = {}) => ['health', 'fasting', filters] as const,
    /** The user's active (in-progress) fasting session, or `null`. */
    fastingActive: () => ['health', 'fasting', 'active'] as const,
    /** Aggregate fasting statistics (streaks, totals, completion rate). */
    fastingStats: () => ['health', 'fasting', 'stats'] as const,
    /** Broad prefix for every paginated sleep-history query. */
    sleepLists: () => ['health', 'sleep'] as const,
    /**
     * @param filters - Serializable list filters (page, size, interval).
     * @returns A sleep-history list key scoped to the given filters.
     */
    sleep: (filters: Record<string, unknown> = {}) => ['health', 'sleep', filters] as const,
    /**
     * @param id - The sleep record id.
     * @returns The key of one sleep record read with its stage timeline.
     */
    sleepItem: (id: string) => ['health', 'sleep', 'item', id] as const,
  },

  /** Reference domain factory — copy this shape for activities, gears, etc. */
  notifications: {
    /** Broad prefix; invalidating this cascades to every notifications query. */
    all: () => ['notifications'] as const,
    lists: () => ['notifications', 'list'] as const,
    /**
     * @param filters - Serializable list filters (paging, type, etc.).
     * @returns A list query key scoped to the given filters.
     */
    list: (filters: Record<string, unknown> = {}) => ['notifications', 'list', filters] as const,
    /**
     * Unread badge count. Deliberately outside the `list` prefix so the
     * optimistic mark-read updater (which rewrites `lists()`) leaves it alone;
     * the mutation's `onSettled` invalidates `all()`, refetching this for the
     * server-authoritative count.
     */
    unreadCount: () => ['notifications', 'unread-count'] as const,
    details: () => ['notifications', 'detail'] as const,
    /**
     * @param id - Notification identifier.
     * @returns A detail query key for a single notification.
     */
    detail: (id: string) => ['notifications', 'detail', id] as const,
  },

  /**
   * Activities domain. New activities are created via the file-upload reference
   * (`@/features/upload`); its mutation invalidates `all()` on settle so every
   * activities list refetches. Same shape as {@link queryKeys.notifications} —
   * extend with `details`/`detail` when the activities feature lands.
   */
  activities: {
    /** Broad prefix; invalidating this cascades to every activities query. */
    all: () => ['activities'] as const,
    /** Prefix for combined user-profile reads that depend on activity data. */
    profileOverviews: () => ['activities', 'profile-overview'] as const,
    /** The profile overview depends on this user's visible activity aggregates. */
    profileOverview: (userId: string) => ['activities', 'profile-overview', userId] as const,
    /** The viewer's own weekly streak, counted from their activities. */
    streak: () => ['activities', 'streak'] as const,
    lists: () => ['activities', 'list'] as const,
    /**
     * @param filters - Serializable list filters (paging, type, etc.).
     * @returns A list query key scoped to the given filters.
     */
    list: (filters: Record<string, unknown> = {}) => ['activities', 'list', filters] as const,
    details: () => ['activities', 'detail'] as const,
    /** Every simplified track of the viewer's own activities, drawn by the global map. */
    tracks: () => ['activities', 'tracks'] as const,
    /**
     * @param id - Activity identifier.
     * @returns A detail query key for a single activity.
     */
    detail: (id: string) => ['activities', 'detail', id] as const,
    /**
     * @param id - Activity identifier.
     * @returns A key for the full activity (with private notes) read before an edit from a list row.
     */
    full: (id: string) => ['activities', 'detail', id, 'full'] as const,
    /**
     * @param id - Activity identifier.
     * @returns A query key for an activity's metric streams.
     */
    streams: (id: string) => ['activities', 'detail', id, 'streams'] as const,
    /**
     * @param id - Activity identifier.
     * @returns A query key for an activity's laps.
     */
    laps: (id: string) => ['activities', 'detail', id, 'laps'] as const,
    /**
     * @param id - Multisport activity identifier.
     * @returns A query key for a multisport activity's legs.
     */
    legs: (id: string) => ['activities', 'detail', id, 'legs'] as const,
    /** Planned workout steps for one activity. */
    workoutSteps: (id: string) => ['activities', 'detail', id, 'workout-steps'] as const,
    /** Performed workout sets for one activity. */
    sets: (id: string) => ['activities', 'detail', id, 'sets'] as const,
    /** Pool lengths for one activity. */
    lengths: (id: string) => ['activities', 'detail', id, 'lengths'] as const,
    /** Climbs for one activity. */
    climbs: (id: string) => ['activities', 'detail', id, 'climbs'] as const,
    /**
     * Prefix of every best-effort read. They are kept apart from {@link details}: an edit, a delete or a new activity
     * can change the records and places of any activity, so a change of activity rows refreshes them all.
     */
    bestEfforts: () => ['activities', 'best-efforts'] as const,
    /** The best efforts of one activity. */
    activityBestEfforts: (id: string) => ['activities', 'best-efforts', 'activity', id] as const,
    /**
     * @param userId - The user whose records they are.
     * @param sport - The sport.
     * @returns A key for the records of one sport of a user.
     */
    userRecords: (userId: string, sport: Schemas['RecordSport']) =>
      ['activities', 'best-efforts', 'records', userId, sport] as const,
    /**
     * @param userId - The user whose efforts they are.
     * @param recordType - The record.
     * @returns A key for a user's efforts for one record, read as an infinite list.
     */
    bestEffortHistory: (userId: string, recordType: Schemas['RecordType']) =>
      ['activities', 'best-efforts', 'history', userId, recordType] as const,
    /** Every activity's media; prefix of {@link media}. */
    allMedia: () => ['activities', 'media'] as const,
    /**
     * Media (photos) attached to one activity. Outside the `detail` prefix because the feeds seed it
     * for every card on screen, so an invalidation can refresh the details without the galleries.
     */
    media: (id: string) => ['activities', 'media', id] as const,
    /** The likers of one activity, read as an infinite list. */
    likes: (id: string) => ['activities', 'detail', id, 'likes'] as const,
    /** The comments of one activity, read as an infinite list. */
    comments: (id: string) => ['activities', 'detail', id, 'comments'] as const,
    /** Mutation key of a like or unlike, so a settling one can tell whether another is still pending. */
    toggleLike: () => ['activities', 'toggle-like'] as const,
    /** Mutation key of a file upload, so any component can tell whether one is running. */
    upload: () => ['activities', 'upload'] as const,
    /** The format of one activity's original file, which only its detail read carries. */
    originalFile: (id: string) => ['activities', 'detail', id, 'original-file'] as const,
    /** Whether one activity's streams and files are served, which only its detail read carries. */
    detailLock: (id: string) => ['activities', 'detail', id, 'detail-lock'] as const,
    /**
     * Prefix of an activity's trim previews, so a write to the activity can drop them all: their figures
     * were computed from the row as it stood.
     *
     * @param id - Activity identifier.
     * @returns A key covering every stretch of one activity that was previewed.
     */
    trimPreviews: (id: string) => ['activities', 'detail', id, 'trim-preview'] as const,
    /**
     * What an activity would say about itself for a stretch it does not keep yet. Keyed on the stretch,
     * since every stretch answers its own figures and a handle dragged back over one it passed reuses
     * the answer already had.
     *
     * @param id - Activity identifier.
     * @param startMs - Start of the stretch being previewed, in offsets from the recording's start.
     * @param endMs - End of the stretch being previewed, in offsets from the recording's start.
     * @returns A query key for one stretch's preview.
     */
    trimPreview: (id: string, startMs: number, endMs: number) =>
      [...queryKeys.activities.trimPreviews(id), startMs, endMs] as const,
    /** Every activity owner's identity; prefix of {@link owner}. */
    owners: () => ['activities', 'owner'] as const,
    /** The activity's owner user (public or authenticated), keyed by user id. */
    owner: (userId: string) => ['activities', 'owner', userId] as const,
    /** The user's activity-type code→name map (type filter options and summary type filter). */
    types: () => ['activities', 'types'] as const,
    /**
     * An aggregated activity summary for a view type + period + optional type
     * filter (the `/summary` view). Under the `activities` prefix so an `all()`
     * invalidation after an upload/delete refetches it.
     *
     * @param params - Serializable summary params (view type, date/year, type).
     * @returns A summary query key scoped to those params.
     */
    summary: (params: Record<string, unknown> = {}) => ['activities', 'summary', params] as const,
    /** Prefix for every route heatmap, which can depend on whom the caller follows. */
    heatmaps: () => ['activities', 'heatmap'] as const,
    /**
     * The route heatmap for one fetch area and filters (the `/heatmap`
     * view). Under the `activities` prefix so an `all()` invalidation after an
     * upload/delete refetches it.
     *
     * @param params - Serializable heatmap params (area and filters).
     * @returns A heatmap query key scoped to those params.
     */
    heatmap: (params: Record<string, unknown> = {}) => ['activities', 'heatmap', params] as const,
    /**
     * The home dashboard's infinite feed of a user's own activities. Under the
     * `list` prefix so an `all()` invalidation (e.g. after upload/delete)
     * refetches it.
     *
     * @param userId - The feed owner's user id.
     * @param pageSize - Records per page (the only paging filter; the infinite
     *   query keys on size, not page number, so all pages share one entry).
     * @returns A list query key for the user's home feed.
     */
    userFeed: (userId: string, pageSize: number) =>
      ['activities', 'list', { scope: 'user-feed', userId, pageSize }] as const,
    /**
     * The home dashboard's feed of activities from people the user follows.
     *
     * @param userId - The viewer's user id.
     * @param pageSize - Records per page.
     * @returns A list query key for the followed-users feed.
     */
    followersFeed: (userId: string, pageSize: number) =>
      ['activities', 'list', { scope: 'followers-feed', userId, pageSize }] as const,
    /**
     * A user's per-sport aggregated stats for a timeframe (home dashboard).
     *
     * @param userId - The user whose stats to key.
     * @param timeframe - `week` or `month`.
     * @returns A stats query key.
     */
    stats: (userId: string, timeframe: 'week' | 'month') =>
      ['activities', 'stats', userId, timeframe] as const,
    /**
     * A user's activities for a configured week (public-profile week browser).
     * Under the `list` prefix so an `all()` invalidation refetches it.
     *
     * @param userId - The profile owner's user id.
     * @param week - Week offset (0 = this week).
     * @param firstDayOfWeek - The viewer's first weekday, which sets the week's bounds.
     * @returns A list query key for that week's activities.
     */
    weekActivities: (userId: string, week: number, firstDayOfWeek: string) =>
      ['activities', 'list', { scope: 'user-week', userId, week, firstDayOfWeek }] as const,
  },

  /**
   * Gears domain. Same shape as {@link queryKeys.notifications}: `all()` is the
   * broad prefix for "invalidate every gears query", which the create/update/
   * delete mutations invalidate on settle so lists, the nickname search, and
   * detail views all refetch the server-authoritative state.
   */
  gears: {
    /** Broad prefix; invalidating this cascades to every gears query. */
    all: () => ['gears'] as const,
    lists: () => ['gears', 'list'] as const,
    /**
     * @param filters - Serializable list filters (page size, show-inactive).
     * @returns A list query key scoped to the given filters.
     */
    list: (filters: Record<string, unknown> = {}) => ['gears', 'list', filters] as const,
    /**
     * @param nickname - The nickname search term.
     * @returns A query key for a nickname "contains" search.
     */
    search: (nickname: string) => ['gears', 'search', nickname] as const,
    details: () => ['gears', 'detail'] as const,
    /**
     * @param id - Gear identifier.
     * @returns A detail query key for a single gear.
     */
    detail: (id: string) => ['gears', 'detail', id] as const,
    /** Broad prefix for every gear-components query (all gears). */
    componentsLists: () => ['gears', 'components'] as const,
    /**
     * @param gearId - Parent gear identifier.
     * @returns A query key for one gear's component list.
     */
    components: (gearId: string) => ['gears', 'components', gearId] as const,
    /** The static component-type catalogues (cached for the session). */
    componentTypes: () => ['gears', 'component-types'] as const,
    /** Gears grouped by type for the default-gear selectors (under the gears prefix so gear writes refresh it). */
    typeOptions: () => ['gears', 'type-options'] as const,
    /** Gears of a single type, for the per-activity gear picker. */
    byType: (gearType: Schemas['GearType']) => ['gears', 'by-type', gearType] as const,
    /** Broad prefix for every gear-activities query (all gears). */
    activitiesLists: () => ['gears', 'activities'] as const,
    /**
     * @param gearId - Parent gear identifier.
     * @param filters - Serializable list filters (paging).
     * @returns A query key for one gear's paginated activities list.
     */
    activities: (gearId: string, filters: Record<string, unknown> = {}) =>
      ['gears', 'activities', gearId, filters] as const,
  },

  /**
   * Users administration domain (admin settings zone). Same shape as
   * {@link queryKeys.notifications}: `all()` is the broad prefix the create/
   * update/delete mutations invalidate on settle so every list, the username
   * search, and detail views refetch the server-authoritative state.
   */
  users: {
    /** Broad prefix; invalidating this cascades to every users query. */
    all: () => ['users'] as const,
    lists: () => ['users', 'list'] as const,
    /**
     * @param filters - Serializable list filters (page, size, show-inactive).
     * @returns A list query key scoped to the given filters.
     */
    list: (filters: Record<string, unknown> = {}) => ['users', 'list', filters] as const,
    /**
     * @param username - The username search term.
     * @returns A query key for a username "contains" search.
     */
    search: (username: string) => ['users', 'search', username] as const,
    /** Detail-view prefix; invalidating this refetches every user detail. */
    details: () => ['users', 'detail'] as const,
    /**
     * @param id - The user id.
     * @returns A query key for a single user's detail.
     */
    detail: (id: string) => ['users', 'detail', id] as const,
    /**
     * A user's public-facing profile (name/username/city/avatar), as shown on
     * the `/user/:id` page and in follower/following lists. Distinct from
     * {@link detail} (the admin `ManagedUser` shape) so the two never collide in
     * the cache.
     *
     * @param id - The user id.
     * @returns A query key for a single user's public profile.
     */
    publicProfile: (id: string) => ['users', 'public-profile', id] as const,
    /**
     * @param userId - The session owner's id.
     * @returns A query key for a user's active-sessions list.
     */
    sessions: (userId: string) => ['users', 'sessions', userId] as const,
    /**
     * @param userId - The key owner's id.
     * @returns A query key for a user's API-keys list.
     */
    apiKeys: (userId: string) => ['users', 'api-keys', userId] as const,
    /**
     * @param userId - The user whose identity-provider links to key.
     * @returns A query key for a user's linked identity providers.
     */
    identityProviders: (userId: string) => ['users', 'identity-providers', userId] as const,
    /**
     * @param userId - The comments' author.
     * @returns A query key for the activity comments a user wrote, read as an infinite list.
     */
    activityComments: (userId: string) => ['users', 'activity-comments', userId] as const,
  },

  /**
   * Social graph domain (follow relationships). Same shape as
   * {@link queryKeys.notifications}: `all()` is the broad prefix the follow,
   * unfollow, accept, and remove mutations invalidate on settle so every list,
   * count, and relationship-state query refetches the server-authoritative
   * state.
   */
  followers: {
    /** Broad prefix; invalidating this cascades to every follow-graph query. */
    all: () => ['followers'] as const,
    /**
     * The people who follow a user (the user's followers list).
     *
     * @param userId - The profile owner whose followers to key.
     * @returns A query key for a user's followers list.
     */
    followersList: (userId: string) => ['followers', 'followers', userId] as const,
    /**
     * The people a user follows (the user's following list).
     *
     * @param userId - The profile owner whose following list to key.
     * @returns A query key for a user's following list.
     */
    followingList: (userId: string) => ['followers', 'following', userId] as const,
    /**
     * The viewer → target follow relationship state, backing the follow button.
     *
     * @param viewerId - The authenticated viewer's id.
     * @param targetId - The profile owner's id.
     * @returns A query key for the viewer's relationship to the target.
     */
    state: (viewerId: string, targetId: string) =>
      ['followers', 'state', viewerId, targetId] as const,
    /** The users the viewer has blocked. */
    blocked: () => ['followers', 'blocked'] as const,
  },

  /**
   * Server settings domain (admin). The singleton settings object and the
   * static tile-map presets each get a key; the edit mutation invalidates
   * `all()` on settle so the form refetches the server-authoritative state.
   */
  serverSettings: {
    /** Broad prefix; invalidating this cascades to every server-settings query. */
    all: () => ['server-settings'] as const,
    /** The singleton server-settings object. */
    detail: () => ['server-settings', 'detail'] as const,
    /** The static catalogue of selectable tile-server presets. */
    tileTemplates: () => ['server-settings', 'tile-templates'] as const,
    /** The editable mail server settings. */
    mail: () => ['server-settings', 'mail'] as const,
    /** Broad prefix of every accumulated server-log tail. */
    logsAll: () => ['server-settings', 'logs'] as const,
    /** The accumulated server-log tail for one set of filters. */
    logs: (level: string | null, search: string) =>
      ['server-settings', 'logs', level, search] as const,
  },

  /** Background jobs: every job, whatever its kind, is read through `GET /jobs/{id}`. */
  jobs: {
    /** Broad prefix; invalidating this cascades to every background-job query. */
    all: () => ['jobs'] as const,
    /**
     * @param id - The job id the request that started it returned.
     * @returns A query key for one background job's state.
     */
    detail: (id: string) => ['jobs', 'detail', id] as const,
    /**
     * @param kind - What the job does.
     * @returns A query key for the caller's newest job of that kind.
     */
    latest: (kind: Schemas['JobKind']) => ['jobs', 'latest', kind] as const,
    /** Prefix of the caller's newest job of every kind. */
    latestOfAnyKind: () => ['jobs', 'latest'] as const,
    /**
     * @param kind - What the jobs do.
     * @returns A query key for the caller's queued and running jobs of that kind.
     */
    open: (kind: Schemas['JobKind']) => ['jobs', 'open', kind] as const,
    /**
     * @param kind - What the jobs do.
     * @returns A query key for the caller's jobs of that kind, newest first.
     */
    list: (kind: Schemas['JobKind']) => ['jobs', 'list', kind] as const,
  },

  /** What bulk imports created, and what undoing them would delete. */
  bulkImports: {
    /** Broad prefix; invalidating this cascades to every bulk-import query. */
    all: () => ['bulk-imports'] as const,
    /**
     * @param id - The import's job id.
     * @returns A query key for the summary of one import.
     */
    detail: (id: string) => ['bulk-imports', 'detail', id] as const,
    /**
     * @param id - The import's job id.
     * @param filters - The page and its size.
     * @returns A query key for one page of an import's items.
     */
    items: (id: string, filters: Record<string, unknown>) =>
      ['bulk-imports', 'items', id, filters] as const,
  },

  /**
   * Identity providers domain (admin SSO config). `all()` is the broad prefix
   * the create/update/delete mutations invalidate on settle so the list (and
   * any derived view) refetches the server-authoritative state.
   */
  identityProviders: {
    /** Broad prefix; invalidating this cascades to every IdP query. */
    all: () => ['identity-providers'] as const,
    /** The admin list of all configured providers. */
    list: () => ['identity-providers', 'list'] as const,
    /** The static catalogue of provider presets. */
    templates: () => ['identity-providers', 'templates'] as const,
  },

  /**
   * The authenticated user's own settings profile (identity + privacy). Kept
   * separate from {@link queryKeys.currentUser} (the narrow shell model): the
   * profile zone needs the full field set, and its edits invalidate both keys.
   */
  profile: {
    /** Broad prefix; invalidating this cascades to every profile query. */
    all: () => ['profile'] as const,
    /** The full self-profile (identity + privacy). */
    detail: () => ['profile', 'detail'] as const,
    /** The user's per-activity default-gear assignments. */
    defaultGear: () => ['profile', 'default-gear'] as const,
    /** The limits that apply to the user's account. */
    limits: () => ['profile', 'limits'] as const,
    /** What a week needs to keep the user's weekly streak. */
    streakSettings: () => ['profile', 'streak-settings'] as const,
  },

  /**
   * The authenticated user's fitness goals (account settings zone). `all()` is
   * the broad prefix the create/update/delete mutations invalidate on settle so
   * the list refetches the server-authoritative state.
   */
  goals: {
    /** Broad prefix; invalidating this cascades to every goals query. */
    all: () => ['goals'] as const,
    /**
     * @param filters - Serializable list filters (interval, activity type, goal type).
     * @returns A list query key scoped to the given filters.
     */
    list: (filters: Record<string, unknown> = {}) => ['goals', 'list', filters] as const,
    /** Per-goal progress for the current interval (home dashboard panel). */
    results: () => ['goals', 'results'] as const,
  },

  /**
   * The authenticated user's training thresholds (Training page). `all()` is the broad prefix every threshold
   * mutation invalidates, so the history and the effective values both refetch.
   */
  training: {
    /** Broad prefix; invalidating this cascades to every training query. */
    all: () => ['training'] as const,
    /** Every recorded threshold value. */
    thresholds: () => ['training', 'thresholds'] as const,
    /**
     * The values in force today, with their source.
     *
     * @param sport - The sport the values are for; all sports when absent or `null`.
     */
    effective: (sport?: string | null) => ['training', 'effective', sport ?? 'all'] as const,
    /** Every saved zone set. */
    zoneSets: () => ['training', 'zone-sets'] as const,
    /**
     * The zones in force today for a sport.
     *
     * @param sport - The sport, `null` for all sports.
     */
    zonesEffective: (sport: string | null) =>
      ['training', 'zones-effective', sport ?? 'all'] as const,
    /** Broad prefix of the training load queries; an activity change invalidates it. */
    loads: () => ['training', 'load'] as const,
    /** The daily fitness, fatigue and form of the window from `start` to `end`, or to the user's today. */
    loadSeries: (start: string, end: string | null = null) =>
      ['training', 'load', 'series', start, end] as const,
    /** The training load of one activity. */
    activityLoad: (id: string) => ['training', 'load', 'activity', id] as const,
    /** The training loads of the activities from `startDate` to `endDate`. */
    activityLoads: (startDate: string, endDate: string) =>
      ['training', 'load', 'activities', startDate, endDate] as const,
    /** How the training load is measured. */
    loadSettings: () => ['training', 'load', 'settings'] as const,
  },

  /**
   * Core application metadata fetched from the backend and external sources.
   */
  core: {
    /** The running backend's version (`/about`). */
    aboutVersion: () => ['core', 'about-version'] as const,
    /** The latest published stable release tag from the upstream repository. */
    latestRelease: () => ['core', 'latest-release'] as const,
    /** The latest published pre-release tag from the upstream repository. */
    latestPreRelease: () => ['core', 'latest-pre-release'] as const,
  },

  /**
   * The authenticated user's account security state (MFA, backup codes, active
   * sessions). `all()` is the broad prefix the security mutations invalidate so
   * the affected cards refetch the server-authoritative state.
   */
  security: {
    /** Broad prefix; invalidating this cascades to every security query. */
    all: () => ['security'] as const,
    /** Whether MFA (TOTP) is enabled. */
    mfaStatus: () => ['security', 'mfa-status'] as const,
    /** The remaining-backup-codes summary. */
    backupCodeStatus: () => ['security', 'backup-code-status'] as const,
    /** The user's active sessions. */
    sessions: () => ['security', 'sessions'] as const,
    /** The devices the user is known to sign in from. */
    devices: () => ['security', 'devices'] as const,
    /** The user's linked identity providers. */
    linkedProviders: () => ['security', 'linked-providers'] as const,
    /** The user's API keys. */
    apiKeys: () => ['security', 'api-keys'] as const,
  },
} as const

/**
 * Activity cache entries every feed response seeds for its cards: the photos and the owners'
 * identities. Left out of an `activities` invalidation that changes neither, so the cards on screen
 * do not each refetch them.
 */
export const ACTIVITY_FEED_SEEDED_KEYS = [
  queryKeys.activities.allMedia(),
  queryKeys.activities.owners(),
] as const

/**
 * Activity cache entries that a change to activity rows (an edit, a delete, a new activity)
 * cannot change: each activity's own detail with its sub-resources, its photos and the owners'
 * identities. Left out of an `activities` invalidation so it does not refetch them.
 */
export const ACTIVITY_ROW_INDEPENDENT_KEYS = [
  queryKeys.activities.details(),
  ...ACTIVITY_FEED_SEEDED_KEYS,
] as const
