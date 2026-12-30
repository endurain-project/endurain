/**
 * First path segment of every route of the application. `vite.config.ts` reads it at build time,
 * where the router itself cannot be loaded.
 */
export const APP_ROOT_SEGMENTS = [
  'account-deleted',
  'activities',
  'activity',
  'calendar',
  'cancel-email-change',
  'confirm-email-change',
  'gear',
  'gears',
  'globalmap',
  'health',
  'heatmap',
  'login',
  'menu',
  'mfa-enrolment',
  'notifications',
  'onboarding',
  'reset-password',
  'search',
  'settings',
  'signup',
  'strava',
  'summary',
  'training',
  'user',
] as const

/** Patterns of the path and query of the pages the application serves: its root and everything under its segments. */
export const APP_PATH_PATTERNS: RegExp[] = [
  /^\/(?:\?|$)/,
  new RegExp(`^/(?:${APP_ROOT_SEGMENTS.join('|')})(?:[/?]|$)`, 'i'),
]
