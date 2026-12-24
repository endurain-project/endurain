import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/** Loads a fresh module, since it applies the initial theme once for its lifetime. */
async function loadTheme(): Promise<typeof import('@/composables/useTheme')> {
  vi.resetModules()
  return import('@/composables/useTheme')
}

/**
 * Stubs the system color scheme.
 *
 * @param dark - Whether the system starts in dark mode.
 * @returns A function that switches the system scheme.
 */
function stubSystemScheme(dark: boolean): (nextDark: boolean) => void {
  const media = Object.assign(new EventTarget(), { matches: dark })
  vi.stubGlobal('matchMedia', () => media)
  return (nextDark) => {
    media.matches = nextDark
    media.dispatchEvent(Object.assign(new Event('change'), { matches: nextDark }))
  }
}

function isDark(): boolean {
  return document.documentElement.classList.contains('dark')
}

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('dark')
})

afterEach(() => {
  vi.unstubAllGlobals()
})

// The key and the raw values are a public contract: docs/integrate/same-origin-apps.md.
describe('theme preference contract', () => {
  it.each([
    ['light', '"light"'],
    ['dark', '"dark"'],
  ] as const)('stores the %s theme as %s under endurain:theme', async (theme, raw) => {
    const { useTheme } = await loadTheme()

    useTheme().setTheme(theme)

    expect(localStorage.getItem('endurain:theme')).toBe(raw)
  })

  it.each([
    ['"light"', true, false],
    ['"dark"', false, true],
  ])('applies a stored %s over the system setting', async (raw, systemDark, expected) => {
    localStorage.setItem('endurain:theme', raw)
    stubSystemScheme(systemDark)
    const { initTheme } = await loadTheme()

    initTheme()

    expect(isDark()).toBe(expected)
  })

  it('follows the system setting and stores nothing while there is no entry', async () => {
    const setSystemDark = stubSystemScheme(true)
    const { initTheme } = await loadTheme()

    initTheme()
    expect(isDark()).toBe(true)
    setSystemDark(false)

    expect(isDark()).toBe(false)
    expect(localStorage.getItem('endurain:theme')).toBeNull()
  })
})
