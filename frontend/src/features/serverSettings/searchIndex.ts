import type { SettingsTab } from '@/features/serverSettings/settingsTabs'

/**
 * One searchable setting or section. `id` is the `data-setting` attribute of the
 * element the search jumps to.
 *
 * @property id - The `data-setting` value of the target element.
 * @property tab - The tab the target lives on.
 * @property labelKey - i18n key of the setting's label (or the section title).
 * @property sectionId - `id` of the card the setting sits in; absent on a section entry.
 */
export interface SettingsSearchEntry {
  id: string
  tab: SettingsTab
  labelKey: string
  sectionId?: string
}

/** A matched entry with its display strings resolved. */
export interface SettingsSearchResult {
  entry: SettingsSearchEntry
  label: string
  /** The card title the setting sits in, or null for a section entry. */
  section: string | null
  tabLabel: string
}

/** Section cards: the title key of each, shared by the section entry and its fields. */
const SECTIONS = {
  general: { id: 'section-general', tab: 'general', labelKey: 'settings.server.general.title' },
  retention: {
    id: 'section-retention',
    tab: 'general',
    labelKey: 'settings.server.retention.title',
  },
  bulkImport: {
    id: 'section-bulk-import',
    tab: 'general',
    labelKey: 'settings.import.bulk.title',
  },
  activityPhotos: {
    id: 'section-activity-photos',
    tab: 'general',
    labelKey: 'settings.server.activityPhotos.title',
  },
  photo: { id: 'section-photo', tab: 'general', labelKey: 'settings.server.photo.title' },
  sso: { id: 'section-sso', tab: 'access', labelKey: 'settings.server.sso.title' },
  signup: { id: 'section-signup', tab: 'access', labelKey: 'settings.server.signup.title' },
  mfa: { id: 'section-mfa', tab: 'access', labelKey: 'settings.server.mfa.title' },
  password: { id: 'section-password', tab: 'access', labelKey: 'settings.server.password.title' },
  session: { id: 'section-session', tab: 'access', labelKey: 'settings.server.session.title' },
  sharing: { id: 'section-sharing', tab: 'access', labelKey: 'settings.server.sharing.title' },
  privacyDefaults: {
    id: 'section-privacy-defaults',
    tab: 'access',
    labelKey: 'settings.server.privacyDefaults.title',
  },
  maps: { id: 'section-maps', tab: 'maps', labelKey: 'settings.server.maps.title' },
  geocoding: {
    id: 'section-geocoding',
    tab: 'maps',
    labelKey: 'settings.server.geocoding.title',
  },
  email: { id: 'section-email', tab: 'email', labelKey: 'settings.server.email.title' },
} as const satisfies Record<string, SettingsSearchEntry>

type SectionName = keyof typeof SECTIONS

/**
 * Builds a field entry inside a section.
 *
 * @param section - The card the field sits in.
 * @param id - The field's `data-setting` value.
 * @param labelKey - i18n key of the field's label.
 * @returns The search entry.
 */
function field(section: SectionName, id: string, labelKey: string): SettingsSearchEntry {
  const { id: sectionId, tab } = SECTIONS[section]
  return { id, tab, labelKey, sectionId }
}

/** Every searchable section and field, in page order. */
export const SETTINGS_SEARCH_ENTRIES: readonly SettingsSearchEntry[] = [
  SECTIONS.general,
  field('general', 'general-units', 'settings.server.general.units'),
  field('general', 'general-currency', 'settings.server.general.currency'),
  field('general', 'general-num-records', 'settings.server.general.numRecords'),
  SECTIONS.retention,
  field('retention', 'retention-read-notifications', 'settings.server.retention.readNotifications'),
  field('retention', 'retention-activity-files', 'settings.server.retention.activityFiles'),
  SECTIONS.bulkImport,
  field('bulkImport', 'bulk-import-folder-scan', 'settings.server.bulkImport.folderScan'),
  SECTIONS.activityPhotos,
  field('activityPhotos', 'activity-photos-webp', 'settings.server.activityPhotos.webp'),
  SECTIONS.photo,

  SECTIONS.sso,
  field('sso', 'sso-enabled', 'settings.server.sso.enabled'),
  field('sso', 'sso-local-login', 'settings.server.sso.localLogin'),
  field('sso', 'sso-auto-redirect', 'settings.server.sso.autoRedirect'),
  SECTIONS.signup,
  field('signup', 'signup-enabled', 'settings.server.signup.enabled'),
  field('signup', 'signup-admin-approval', 'settings.server.signup.adminApproval'),
  field('signup', 'signup-email-verification', 'settings.server.signup.emailVerification'),
  SECTIONS.mfa,
  field('mfa', 'require-mfa', 'settings.server.mfa.require'),
  SECTIONS.password,
  field('password', 'password-length-regular', 'settings.server.password.lengthRegular'),
  field('password', 'password-length-admin', 'settings.server.password.lengthAdmin'),
  SECTIONS.session,
  field('session', 'session-timeouts-enabled', 'settings.server.session.idleTimeoutEnabled'),
  field('session', 'session-idle-hours', 'settings.server.session.idleHours'),
  field('session', 'session-absolute-hours', 'settings.server.session.absoluteHours'),
  field('session', 'session-access-minutes', 'settings.server.session.accessMinutes'),
  field('session', 'session-refresh-days', 'settings.server.session.refreshDays'),
  SECTIONS.sharing,
  field('sharing', 'sharing-enabled', 'settings.server.sharing.enabled'),
  field('sharing', 'sharing-user-info', 'settings.server.sharing.userInfo'),
  SECTIONS.privacyDefaults,
  field(
    'privacyDefaults',
    'privacy-default-visibility',
    'settings.profile.privacy.defaultVisibility',
  ),
  field(
    'privacyDefaults',
    'privacy-default-hide-start-time',
    'settings.profile.privacy.hideStartTime',
  ),
  field(
    'privacyDefaults',
    'privacy-default-hide-location',
    'settings.profile.privacy.hideLocation',
  ),
  field('privacyDefaults', 'privacy-default-hide-map', 'settings.profile.privacy.hideMap'),
  field('privacyDefaults', 'privacy-default-hide-hr', 'settings.profile.privacy.hideHr'),
  field('privacyDefaults', 'privacy-default-hide-power', 'settings.profile.privacy.hidePower'),
  field('privacyDefaults', 'privacy-default-hide-cadence', 'settings.profile.privacy.hideCadence'),
  field(
    'privacyDefaults',
    'privacy-default-hide-elevation',
    'settings.profile.privacy.hideElevation',
  ),
  field('privacyDefaults', 'privacy-default-hide-speed', 'settings.profile.privacy.hideSpeed'),
  field('privacyDefaults', 'privacy-default-hide-pace', 'settings.profile.privacy.hidePace'),
  field('privacyDefaults', 'privacy-default-hide-laps', 'settings.profile.privacy.hideLaps'),
  field(
    'privacyDefaults',
    'privacy-default-hide-workout-sets-steps',
    'settings.profile.privacy.hideWorkoutSetsSteps',
  ),
  field('privacyDefaults', 'privacy-default-hide-gear', 'settings.profile.privacy.hideGear'),
  field('privacyDefaults', 'privacy-default-hide-photos', 'settings.profile.privacy.hidePhotos'),
  field(
    'privacyDefaults',
    'privacy-default-hide-calories',
    'settings.profile.privacy.hideCalories',
  ),
  field('privacyDefaults', 'privacy-default-discoverable', 'settings.profile.privacy.discoverable'),
  field(
    'privacyDefaults',
    'privacy-default-goal-completions',
    'settings.profile.privacy.goalCompletionsShared',
  ),
  field('privacyDefaults', 'privacy-default-streak', 'settings.profile.privacy.streakShared'),

  SECTIONS.maps,
  field('maps', 'maps-template', 'settings.server.maps.template'),
  field('maps', 'maps-url', 'settings.server.maps.url'),
  field('maps', 'maps-attribution', 'settings.server.maps.attribution'),
  field('maps', 'maps-api-key', 'settings.server.maps.apiKey'),
  field('maps', 'maps-background-color', 'settings.server.maps.backgroundColor'),
  field('maps', 'maps-regenerate-thumbnails', 'settings.server.maps.regenerateThumbnails'),
  SECTIONS.geocoding,
  field('geocoding', 'geocoding-service', 'settings.server.geocoding.service'),
  field('geocoding', 'geocoding-host', 'settings.server.geocoding.host'),
  field('geocoding', 'geocoding-path', 'settings.server.geocoding.path'),
  field('geocoding', 'geocoding-use-https', 'settings.server.geocoding.useHttps'),
  field('geocoding', 'geocoding-rate-limit', 'settings.server.geocoding.rateLimit'),
  field('geocoding', 'geocoding-api-key', 'settings.server.geocoding.apiKey'),
  field('geocoding', 'geocoding-api-key-header', 'settings.server.geocoding.apiKeyHeader'),

  SECTIONS.email,
  field('email', 'email-host', 'settings.server.email.host'),
  field('email', 'email-port', 'settings.server.email.port'),
  field('email', 'email-security', 'settings.server.email.security'),
  field('email', 'email-username', 'settings.server.email.username'),
  field('email', 'email-password', 'settings.server.email.password'),
  field('email', 'email-from-address', 'settings.server.email.fromAddress'),
]

/** Maximum number of results offered at once. */
const MAX_RESULTS = 8

/**
 * Lowercases and strips accents so matching ignores case and diacritics.
 *
 * @param text - The text to normalize.
 * @returns The normalized text.
 */
function normalize(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}

/**
 * Finds the settings matching a query. Every whitespace-separated word must
 * appear in the setting's label, section title or tab name; labels that start with the query rank first, then labels containing every
 * word, then the rest, each in page order.
 *
 * @param query - What the user typed.
 * @param translate - Resolves an i18n key to its text.
 * @param tabLabel - Resolves a tab to its display name.
 * @returns The matches, best first, capped at a handful.
 */
export function searchSettings(
  query: string,
  translate: (key: string) => string,
  tabLabel: (tab: SettingsTab) => string,
): SettingsSearchResult[] {
  const normalizedQuery = normalize(query).trim()
  if (!normalizedQuery) {
    return []
  }
  const words = normalizedQuery.split(/\s+/)
  const sectionTitles = new Map<string, string>(
    Object.values(SECTIONS).map((section) => [section.id, translate(section.labelKey)]),
  )

  const ranked: { result: SettingsSearchResult; rank: number }[] = []
  for (const entry of SETTINGS_SEARCH_ENTRIES) {
    const label = translate(entry.labelKey)
    const section = entry.sectionId ? (sectionTitles.get(entry.sectionId) ?? null) : null
    const tab = tabLabel(entry.tab)
    const normalizedLabel = normalize(label)
    const haystack = normalize([label, section, tab].join(' '))
    if (!words.every((word) => haystack.includes(word))) {
      continue
    }
    let rank = 2
    if (normalizedLabel.startsWith(normalizedQuery)) {
      rank = 0
    } else if (words.every((word) => normalizedLabel.includes(word))) {
      rank = 1
    }
    ranked.push({ result: { entry, label, section, tabLabel: tab }, rank })
  }
  // Array#sort is stable, so equal ranks keep page order.
  return ranked
    .sort((a, b) => a.rank - b.rank)
    .slice(0, MAX_RESULTS)
    .map(({ result }) => result)
}
