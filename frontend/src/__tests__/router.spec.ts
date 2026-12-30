import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import type { RouteLocationNormalized } from 'vue-router'

const { isEnabled } = vi.hoisted(() => ({
  isEnabled: vi.fn<(flag: string) => boolean>(() => true),
}))

vi.mock('@/features/config/composables/useAppConfig', () => ({
  useFeatureFlags: () => ({ isEnabled }),
}))

const { fetchOnboardingStatus } = vi.hoisted(() => ({
  fetchOnboardingStatus: vi.fn<() => Promise<{ onboardingRequired: boolean }>>(),
}))

vi.mock('@/features/auth/services/onboarding', () => ({ fetchOnboardingStatus }))

import router, { authGuard } from '@/router'
import { useAuthStore } from '@/features/auth/stores/auth'
import { HEALTH_ZONES } from '@/features/health/healthNav'
import { queryClient } from '@/plugins/vueQuery'
import { queryKeys } from '@/services/queryKeys'

/**
 * Builds a minimal route location for guard assertions.
 *
 * @param meta - Route meta flags under test.
 * @param fullPath - Target full path.
 * @returns A route location accepted by {@link authGuard}.
 */
function routeTo(
  meta: Record<string, unknown>,
  fullPath = '/target',
  query: Record<string, string> = {},
  hash = '',
): RouteLocationNormalized {
  return {
    fullPath: fullPath + hash,
    path: fullPath,
    name: 'target',
    meta,
    query,
    params: {},
    hash,
    matched: [],
    redirectedFrom: undefined,
  } as unknown as RouteLocationNormalized
}

describe('routes', () => {
  it('serves the global map at /globalmap', () => {
    expect(router.resolve({ name: 'globalmap' }).path).toBe('/globalmap')
  })

  it('serves the gear list under the settings shell, and sends its former address there', () => {
    const gears = router.resolve({ name: 'settings-gears' })

    expect(gears.path).toBe('/settings/gears')
    expect(gears.matched[0]!.path).toBe('/settings')
    expect(gears.meta).toMatchObject({ requiresAuth: true, cardless: true })
    expect(router.resolve('/gears').matched[0]!.redirect).toEqual({ name: 'settings-gears' })
  })

  it('serves each training zone under the training shell, each with a view of its own', async () => {
    const zones = ['dashboard', 'load', 'thresholds', 'zones'].map((zone) =>
      router.resolve({ name: `training-${zone}` }),
    )

    expect(zones.map((zone) => zone.path)).toEqual([
      '/training/dashboard',
      '/training/load',
      '/training/thresholds',
      '/training/zones',
    ])
    const shells = zones.map((zone) => zone.matched[0]!)
    expect(new Set(shells).size).toBe(1)
    expect(shells[0]!.path).toBe('/training')
    expect(zones[0]!.meta).toMatchObject({ requiresAuth: true, cardless: true })

    const views = await Promise.all(
      zones.map((zone) =>
        (zone.matched[1]!.components!.default as () => Promise<{ default: unknown }>)(),
      ),
    )
    expect(new Set(views.map((view) => view.default)).size).toBe(4)
  })

  it('serves every zone of the health sidebar under the health shell', () => {
    const zones = HEALTH_ZONES.map(({ name }) => router.resolve({ name }))

    expect(new Set(zones.map((zone) => zone.matched[0]!.path))).toEqual(new Set(['/health']))
    expect(zones[zones.length - 1]!.path).toBe('/health/sources')
  })

  it('lands /training on the dashboard', () => {
    const landing = router.resolve('/training')

    expect(landing.name).toBe('training')
    expect(landing.matched[landing.matched.length - 1]!.redirect).toEqual({
      name: 'training-dashboard',
    })
  })
})

describe('authGuard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    isEnabled.mockReturnValue(true)
    fetchOnboardingStatus.mockReset()
    fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: false })
  })

  afterEach(() => {
    // The query client is a singleton; drop any seeded current user between tests.
    queryClient.clear()
  })

  it('lets the navigation through, without a login redirect, when the session could not be restored', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.restoreFailed = true

    const result = await authGuard(routeTo({ requiresAuth: true }, '/activities'))

    expect(result).toBe(true)
    expect(fetchOnboardingStatus).not.toHaveBeenCalled()
  })

  it('redirects unauthenticated users to login with a redirect query', async () => {
    const auth = useAuthStore()
    auth.isReady = true

    const result = await authGuard(routeTo({ requiresAuth: true }, '/activities'))

    expect(result).toEqual({ name: 'login', query: { redirect: '/activities' } })
  })

  it('keeps one-time credentials and the fragment out of the login redirect', async () => {
    const auth = useAuthStore()
    auth.isReady = true

    const result = await authGuard(
      routeTo(
        { requiresAuth: true },
        '/settings',
        { code: 'x', state: 'y', tab: '2' },
        '#step_up_ticket=z',
      ),
    )

    expect(result).toEqual({ name: 'login', query: { redirect: '/settings?tab=2' } })
  })

  it('allows authenticated users through protected routes', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true

    const result = await authGuard(routeTo({ requiresAuth: true }))

    expect(result).toBe(true)
  })

  it('redirects authenticated users away from guest-only routes', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true

    const result = await authGuard(routeTo({ requiresAuth: false, guestOnly: true }))

    expect(result).toEqual({ name: 'home' })
  })

  it('lets an in-progress SSO mobile-app handoff reach the login view even when already authenticated', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true

    const result = await authGuard(
      routeTo({ requiresAuth: false, guestOnly: true }, '/login', {
        sso: 'success',
        session_id: '42de30a8-8592-475b-96ba-8dc3d9406051',
        redirect: 'endurain://auth/sso/callback',
        external_redirect: 'true',
      }),
    )

    expect(result).toBe(true)
  })

  it('blocks routes whose feature flag is disabled', async () => {
    isEnabled.mockReturnValue(false)
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true

    const result = await authGuard(routeTo({ requiresAuth: false, feature: 'signUp' }))

    expect(result).toEqual({ name: 'home' })
    expect(isEnabled).toHaveBeenCalledWith('signUp')
  })

  it('allows administrators through admin-only routes', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true
    queryClient.setQueryData(queryKeys.currentUser(), { accessType: 'admin' })

    const result = await authGuard(routeTo({ requiresAuth: true, requiresAdmin: true }))

    expect(result).toBe(true)
  })

  it('redirects non-administrators away from admin-only routes', async () => {
    const auth = useAuthStore()
    auth.isReady = true
    auth.isAuthenticated = true
    queryClient.setQueryData(queryKeys.currentUser(), { accessType: 'regular' })

    const result = await authGuard(routeTo({ requiresAuth: true, requiresAdmin: true }))

    expect(result).toEqual({ name: 'home' })
  })

  describe('MFA enrolment', () => {
    /**
     * Builds a named route location, so the guard can tell the enrolment route apart.
     *
     * @param name - Route name.
     * @returns A route location accepted by {@link authGuard}.
     */
    function namedRoute(name: string): RouteLocationNormalized {
      return { ...routeTo({ requiresAuth: true }, `/${name}`), name }
    }

    it('sends a signed-in user the server requires to enrol to the enrolment page, from anywhere', async () => {
      const auth = useAuthStore()
      auth.isReady = true
      auth.isAuthenticated = true
      auth.requireMfaEnrolment()

      const result = await authGuard(namedRoute('activities'))

      expect(result).toEqual({ name: 'mfa-enrolment' })
    })

    it('lets the user open the enrolment page', async () => {
      const auth = useAuthStore()
      auth.isReady = true
      auth.isAuthenticated = true
      auth.requireMfaEnrolment()

      const result = await authGuard(namedRoute('mfa-enrolment'))

      expect(result).toBe(true)
    })

    it('lets the user go anywhere again once enrolment is complete', async () => {
      const auth = useAuthStore()
      auth.isReady = true
      auth.isAuthenticated = true
      auth.requireMfaEnrolment()
      auth.completeMfaEnrolment()

      const result = await authGuard(namedRoute('activities'))

      expect(result).toBe(true)
    })

    it('does not trap a visitor who is not signed in', async () => {
      const auth = useAuthStore()
      auth.isReady = true
      auth.requireMfaEnrolment()

      const result = await authGuard({ ...namedRoute('login'), meta: { requiresAuth: false } })

      expect(result).toBe(true)
    })
  })

  describe('first-run onboarding', () => {
    const onboardingRoute = { requiresAuth: false, guestOnly: true }

    /**
     * Builds a named route location, so the guard can tell the onboarding route apart.
     *
     * @param name - Route name.
     * @param meta - Route meta flags.
     * @returns A route location accepted by {@link authGuard}.
     */
    function namedRoute(name: string, meta: Record<string, unknown>): RouteLocationNormalized {
      return { ...routeTo(meta, `/${name}`), name }
    }

    it('sends visitors from the login screen to onboarding while no account exists', async () => {
      fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: true })
      useAuthStore().isReady = true

      const result = await authGuard(namedRoute('login', onboardingRoute))

      expect(result).toEqual({ name: 'onboarding' })
    })

    it('sends visitors from a protected route to onboarding while no account exists', async () => {
      fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: true })
      useAuthStore().isReady = true

      const result = await authGuard(namedRoute('activities', { requiresAuth: true }))

      expect(result).toEqual({ name: 'onboarding' })
    })

    it('lets visitors open onboarding while it is required', async () => {
      fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: true })
      useAuthStore().isReady = true

      const result = await authGuard(namedRoute('onboarding', onboardingRoute))

      expect(result).toBe(true)
    })

    it('sends visitors from onboarding to login once an account exists', async () => {
      useAuthStore().isReady = true

      const result = await authGuard(namedRoute('onboarding', onboardingRoute))

      expect(result).toEqual({ name: 'login' })
    })

    it('does not request the status for an authenticated session', async () => {
      const auth = useAuthStore()
      auth.isReady = true
      auth.isAuthenticated = true

      const result = await authGuard(namedRoute('activities', { requiresAuth: true }))

      expect(result).toBe(true)
      expect(fetchOnboardingStatus).not.toHaveBeenCalled()
    })

    it('treats a failed status request as not required', async () => {
      fetchOnboardingStatus.mockRejectedValue(new Error('network'))
      useAuthStore().isReady = true

      const login = await authGuard(namedRoute('login', onboardingRoute))
      const onboarding = await authGuard(namedRoute('onboarding', onboardingRoute))

      expect(login).toBe(true)
      expect(onboarding).toEqual({ name: 'login' })
    })

    it('never refetches a cached "not required" status', async () => {
      useAuthStore().isReady = true

      await authGuard(namedRoute('login', onboardingRoute))
      await authGuard(namedRoute('login', onboardingRoute))

      expect(fetchOnboardingStatus).toHaveBeenCalledTimes(1)
    })

    it('re-checks a cached "required" status on every navigation', async () => {
      fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: true })
      useAuthStore().isReady = true

      await authGuard(namedRoute('login', onboardingRoute))
      fetchOnboardingStatus.mockResolvedValue({ onboardingRequired: false })
      const result = await authGuard(namedRoute('onboarding', onboardingRoute))

      expect(fetchOnboardingStatus).toHaveBeenCalledTimes(2)
      expect(result).toEqual({ name: 'login' })
    })
  })
})
