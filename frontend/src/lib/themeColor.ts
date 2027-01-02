/**
 * Resolves an Endurain design-token colour (declared in the `@theme` block of
 * `src/assets/main.css`) to a concrete colour string for canvas/JS contexts —
 * Chart.js and similar render to a `<canvas>` and cannot consume `var(--…)`.
 *
 * Reading the live computed value keeps `main.css` the single source of truth,
 * so charts stay in sync with the design tokens instead of duplicating their
 * hex values. A bundled fallback is returned when no document/stylesheet is
 * available (SSR, unit tests).
 */

/** Design-token colours that may be resolved for canvas/JS rendering. */
export type ThemeColorToken =
  | '--color-brand'
  | '--color-brand-mid'
  | '--color-effort'
  | '--color-hr'
  | '--color-info'
  | '--color-goal'
  | '--color-hr-zone-4'
  | '--color-cadence'
  | '--color-temperature'
  | '--color-activity-running-text'
  | '--color-activity-cycling-text'
  | '--color-activity-swimming-text'
  | '--color-activity-hiking-text'
  | '--color-activity-multisport-text'
  | '--color-activity-other-text'
  | '--chart-sport-running'
  | '--chart-sport-cycling'
  | '--chart-sport-swimming'
  | '--chart-sport-hiking'
  | '--chart-sport-multisport'
  | '--chart-sport-other'
  | '--card'
  | '--foreground'
  | '--border'

/**
 * Bundled fallbacks mirroring `main.css`, used when the live stylesheet is not
 * available (SSR, unit tests). The single place these hex values are repeated.
 */
const TOKEN_FALLBACKS: Record<ThemeColorToken, string> = {
  '--color-brand': '#1d9e75',
  '--color-brand-mid': '#0f6e56',
  '--color-effort': '#ef9f27',
  '--color-hr': '#e24b4a',
  '--color-info': '#378add',
  '--color-goal': '#639922',
  '--color-hr-zone-4': '#f97316',
  '--color-cadence': '#a855f7',
  '--color-temperature': '#f97316',
  '--color-activity-running-text': '#b42318',
  '--color-activity-cycling-text': '#466e15',
  '--color-activity-swimming-text': '#185fa5',
  '--color-activity-hiking-text': '#854f0b',
  '--color-activity-multisport-text': '#0f6e56',
  '--color-activity-other-text': '#5f5e5a',
  '--chart-sport-running': '#1d9e75',
  '--chart-sport-cycling': '#ef9f27',
  '--chart-sport-swimming': '#378add',
  '--chart-sport-hiking': '#a855f7',
  '--chart-sport-multisport': '#0f6e56',
  '--chart-sport-other': '#8a8a86',
  '--card': '#ffffff',
  '--foreground': '#2c2c2a',
  '--border': 'rgba(0, 0, 0, 0.08)',
}

/**
 * Resolves a design-token colour to its concrete value.
 *
 * @param token - The CSS custom property name, e.g. `--color-brand-mid`.
 * @returns The live computed token value, or the bundled fallback when no
 *   document/stylesheet is available.
 */
export function themeColor(token: ThemeColorToken): string {
  if (typeof document !== 'undefined') {
    const resolved = getComputedStyle(document.documentElement).getPropertyValue(token).trim()
    if (resolved) {
      return resolved
    }
  }
  return TOKEN_FALLBACKS[token]
}
