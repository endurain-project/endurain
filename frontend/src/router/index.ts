import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'

import type { FeatureFlags } from '@/features/config/types'
import type { User } from '@/features/auth/types'

import { useFeatureFlags } from '@/features/config/composables/useAppConfig'
import { scrollBehavior } from '@/lib/motion'
import { useTelemetry } from '@/composables/useTelemetry'
import { getLoginRedirect } from '@/composables/useRouteQuery'
import { isAdminUser } from '@/features/auth/composables/useCurrentUser'
import { useAuthStore } from '@/features/auth/stores/auth'
import { accessibleSettingsZones } from '@/features/settings/settingsNav'
import { queryClient } from '@/plugins/vueQuery'
import { fetchOnboardingStatus } from '@/features/auth/services/onboarding'
import { queryKeys } from '@/services/queryKeys'

declare module 'vue-router' {
  interface RouteMeta {
    requiresAuth?: boolean
    guestOnly?: boolean
    feature?: keyof FeatureFlags
    /** Render without the app chrome (navbar/footer/bottom nav), e.g. auth screens. */
    bare?: boolean
    /** Skip the shared card container; the view supplies its own surfaces. */
    cardless?: boolean
    /** Restrict the route to administrators; enforced by the global guard. */
    requiresAdmin?: boolean
  }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  // Restore the saved position on back/forward, then scroll to a hash target already on the page,
  // otherwise scroll to top so a new view never opens halfway down the page. A hash target that
  // renders later (the activity's comments) is scrolled to by its own view.
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) {
      return savedPosition
    }
    const target = to.hash ? document.getElementById(to.hash.slice(1)) : null
    return target ? { el: target, behavior: scrollBehavior() } : { top: 0 }
  },
  routes: [
    {
      path: '/',
      name: 'home',
      // Route-level code splitting: each view ships as its own chunk.
      component: () => import('@/features/home/views/HomeView.vue'),
      // Cardless: the dashboard supplies its own three-column card surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/features/auth/views/LoginView.vue'),
      meta: { requiresAuth: false, guestOnly: true, bare: true },
    },
    {
      path: '/onboarding',
      name: 'onboarding',
      component: () => import('@/features/auth/views/OnboardingView.vue'),
      meta: { requiresAuth: false, guestOnly: true, bare: true },
    },
    {
      path: '/signup',
      name: 'signup',
      component: () => import('@/features/auth/views/SignUpView.vue'),
      meta: { requiresAuth: false, guestOnly: true, feature: 'signUp', bare: true },
    },
    {
      path: '/reset-password',
      name: 'reset-password',
      component: () => import('@/features/auth/views/ResetPasswordView.vue'),
      meta: { requiresAuth: false, bare: true },
    },
    {
      path: '/account-deleted',
      name: 'account-deleted',
      component: () => import('@/features/auth/views/AccountDeletedView.vue'),
      meta: { requiresAuth: false, bare: true },
    },
    {
      path: '/signup/confirm',
      name: 'sign-up-confirm',
      component: () => import('@/features/auth/views/SignUpConfirmView.vue'),
      meta: { requiresAuth: false, bare: true },
    },
    {
      path: '/confirm-email-change',
      name: 'confirm-email-change',
      component: () => import('@/features/auth/views/ConfirmEmailChangeView.vue'),
      meta: { requiresAuth: false, bare: true },
    },
    {
      path: '/cancel-email-change',
      name: 'cancel-email-change',
      component: () => import('@/features/auth/views/CancelEmailChangeView.vue'),
      meta: { requiresAuth: false, bare: true },
    },
    {
      path: '/mfa-enrolment',
      name: 'mfa-enrolment',
      component: () => import('@/features/security/views/MfaEnrolmentView.vue'),
      // Bare: the app chrome would fetch data the server refuses until the account has MFA.
      meta: { requiresAuth: true, bare: true },
    },
    {
      path: '/activities',
      name: 'activities',
      component: () => import('@/features/activities/views/ActivitiesView.vue'),
      // Cardless: the view supplies its own filter rail and list surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/globalmap',
      name: 'globalmap',
      component: () => import('@/features/activities/views/GlobalMapView.vue'),
      // Cardless: the view supplies its own controls, map and panel surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/calendar',
      name: 'calendar',
      component: () => import('@/features/calendar/views/CalendarView.vue'),
      // Cardless: the view supplies its own month grid and day panel surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/summary',
      name: 'summary',
      component: () => import('@/features/summary/views/SummaryView.vue'),
      // Cardless: the view supplies its own controls, totals, and table surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/heatmap',
      name: 'heatmap',
      component: () => import('@/features/heatmap/views/HeatmapView.vue'),
      // Cardless: the view supplies its own controls and map surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/gears',
      redirect: { name: 'settings-gears' },
    },
    {
      path: '/gear/:id',
      name: 'gear',
      component: () => import('@/features/gears/views/GearDetailView.vue'),
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/training',
      component: () => import('@/features/training/views/TrainingView.vue'),
      // Cardless: the training shell supplies its own sidebar + content surfaces.
      meta: { requiresAuth: true, cardless: true },
      children: [
        {
          path: '',
          name: 'training',
          // Land on the dashboard zone by default.
          redirect: { name: 'training-dashboard' },
        },
        {
          path: 'dashboard',
          name: 'training-dashboard',
          component: () => import('@/features/training/views/TrainingDashboardView.vue'),
        },
        {
          path: 'load',
          name: 'training-load',
          component: () => import('@/features/training/views/TrainingLoadView.vue'),
        },
        {
          path: 'thresholds',
          name: 'training-thresholds',
          component: () => import('@/features/training/views/TrainingThresholdsView.vue'),
        },
        {
          path: 'zones',
          name: 'training-zones',
          component: () => import('@/features/training/views/TrainingZonesView.vue'),
        },
      ],
    },
    {
      path: '/activity/:id',
      name: 'activity',
      component: () => import('@/features/activities/views/ActivityDetailView.vue'),
      // Auth-optional: public shareable links render for anonymous viewers,
      // gated by the activity's visibility and the public-sharing setting.
      meta: { requiresAuth: false, cardless: true },
    },
    {
      path: '/health',
      component: () => import('@/features/health/views/HealthView.vue'),
      // Cardless: the health shell supplies its own sidebar + content surfaces.
      meta: { requiresAuth: true, cardless: true },
      children: [
        {
          path: '',
          name: 'health',
          // Land on the dashboard zone by default.
          redirect: { name: 'health-dashboard' },
        },
        {
          path: 'dashboard',
          name: 'health-dashboard',
          component: () => import('@/features/health/views/HealthDashboardView.vue'),
        },
        {
          path: 'sleep',
          name: 'health-sleep',
          component: () => import('@/features/health/views/HealthSleepView.vue'),
        },
        {
          path: 'rhr',
          name: 'health-rhr',
          component: () => import('@/features/health/views/HealthRestingHeartRateView.vue'),
        },
        {
          path: 'hrv',
          name: 'health-hrv',
          component: () => import('@/features/health/views/HealthHrvView.vue'),
        },
        {
          path: 'steps',
          name: 'health-steps',
          component: () => import('@/features/health/views/HealthStepsView.vue'),
        },
        {
          path: 'weight',
          name: 'health-weight',
          component: () => import('@/features/health/views/HealthWeightView.vue'),
        },
        {
          path: 'fasting',
          name: 'health-fasting',
          component: () => import('@/features/health/views/HealthFastingView.vue'),
        },
        {
          path: 'water',
          name: 'health-water',
          component: () => import('@/features/health/views/HealthWaterView.vue'),
        },
        {
          path: 'poop',
          name: 'health-poop',
          component: () => import('@/features/health/views/HealthPoopView.vue'),
        },
        {
          path: 'sources',
          name: 'health-sources',
          component: () => import('@/features/health/views/HealthSourcesView.vue'),
        },
      ],
    },
    {
      path: '/search',
      name: 'search',
      component: () => import('@/features/search/views/SearchView.vue'),
      // Cardless: the view supplies its own controls + results surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/settings',
      component: () => import('@/features/settings/views/SettingsView.vue'),
      // Cardless: the settings shell supplies its own sidebar + content surfaces.
      meta: { requiresAuth: true, cardless: true },
      children: [
        {
          path: '',
          name: 'settings',
          // Land on the first zone the user can open (the profile zone for every
          // signed-in user); fall back home only if no zone is accessible.
          redirect: () => {
            const user = queryClient.getQueryData<User>(queryKeys.currentUser())
            const zones = accessibleSettingsZones(isAdminUser(user))
            return zones[0] ? { name: zones[0].name } : { name: 'home' }
          },
        },
        {
          path: 'profile',
          name: 'settings-profile',
          component: () => import('@/features/profile/views/ProfileSettingsView.vue'),
        },
        {
          path: 'goals',
          name: 'settings-goals',
          component: () => import('@/features/goals/views/GoalsSettingsView.vue'),
        },
        {
          path: 'gears',
          name: 'settings-gears',
          component: () => import('@/features/gears/views/GearsSettingsView.vue'),
        },
        {
          path: 'security',
          name: 'settings-security',
          component: () => import('@/features/security/views/SecuritySettingsView.vue'),
        },
        {
          path: 'integrations',
          name: 'settings-integrations',
          component: () => import('@/features/integrations/views/IntegrationsSettingsView.vue'),
        },
        {
          path: 'import',
          name: 'settings-import',
          component: () => import('@/features/import/views/ImportSettingsView.vue'),
        },
        {
          path: 'users',
          name: 'settings-users',
          component: () => import('@/features/users/views/UsersSettingsView.vue'),
          meta: { requiresAdmin: true },
        },
        {
          path: 'users/:id',
          name: 'settings-user-detail',
          component: () => import('@/features/users/views/UserDetailView.vue'),
          meta: { requiresAdmin: true },
        },
        {
          path: 'identity-providers',
          name: 'settings-idp',
          component: () =>
            import('@/features/identityProviders/views/IdentityProvidersSettingsView.vue'),
          meta: { requiresAdmin: true },
        },
        {
          path: 'server',
          name: 'settings-server',
          component: () => import('@/features/serverSettings/views/ServerSettingsView.vue'),
          meta: { requiresAdmin: true },
        },
      ],
    },
    {
      path: '/user/:id',
      name: 'user',
      component: () => import('@/features/users/views/UserProfileView.vue'),
      // Cardless: the profile view supplies its own sidebar + tabbed surfaces.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/strava/callback',
      name: 'strava-callback',
      component: () => import('@/features/integrations/views/StravaCallbackView.vue'),
      // Transient OAuth landing: finishes the link then redirects to settings.
      meta: { requiresAuth: true, bare: true },
    },
    {
      path: '/notifications',
      name: 'notifications',
      component: () => import('@/features/notifications/views/NotificationsView.vue'),
      // Cardless: the view supplies its own list surface instead of the shared card.
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/menu',
      name: 'menu',
      component: () => import('@/views/MenuMobileView.vue'),
      meta: { requiresAuth: true, cardless: true },
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFoundView.vue'),
      meta: { requiresAuth: false },
    },
  ],
})

/**
 * Tells whether the installation still needs its first administrator. The
 * status only ever goes from required to done, so a cached `false` is final
 * and never refetched, while a cached `true` is re-checked on every call.
 * A failed request counts as "not required": an outage must neither trap users
 * on the onboarding screen nor show it to an existing installation.
 *
 * @returns `true` only when the backend confirms no account exists yet.
 */
async function isOnboardingRequired(): Promise<boolean> {
  try {
    const status = await queryClient.fetchQuery({
      queryKey: queryKeys.public.onboarding(),
      queryFn: fetchOnboardingStatus,
      staleTime: (query) => (query.state.data?.onboardingRequired === false ? Infinity : 0),
      retry: false,
    })
    return status.onboardingRequired
  } catch {
    return false
  }
}

/**
 * Global navigation guard. Restores the session on first navigation, sends visitors to
 * first-run onboarding while no account exists, keeps an account the server requires MFA of on the
 * enrolment page until it has enrolled, enforces
 * feature-flag gating, and applies auth/guest-only access rules.
 *
 * @param to - The target route being navigated to.
 * @returns `true` to allow, or a redirect location to block.
 */
export async function authGuard(to: RouteLocationNormalized) {
  const auth = useAuthStore()
  const { isEnabled } = useFeatureFlags()

  if (!auth.isReady) {
    await auth.restoreSession()
  }

  // The session could not be checked (App.vue shows a retry), so neither onboarding nor login applies.
  if (auth.restoreFailed) {
    return true
  }

  // An authenticated session proves an account exists, so only visitors are checked.
  if (!auth.isAuthenticated) {
    const onboardingRequired = await isOnboardingRequired()
    if (onboardingRequired && to.name !== 'onboarding') {
      return { name: 'onboarding' }
    }
    if (!onboardingRequired && to.name === 'onboarding') {
      return { name: 'login' }
    }
  }

  // While the server requires MFA of this account and it has none, the enrolment page is the only place to go.
  if (auth.isAuthenticated && auth.mfaEnrolmentRequired && to.name !== 'mfa-enrolment') {
    return { name: 'mfa-enrolment' }
  }

  if (to.meta.feature && !isEnabled(to.meta.feature)) {
    return { name: 'home' }
  }

  const requiresAuth = to.meta.requiresAuth !== false
  if (requiresAuth && !auth.isAuthenticated) {
    const query: Record<string, string> = { redirect: getLoginRedirect(to) }
    // Preserve the local-login override so an operator can bypass SSO
    // auto-redirect even when landing on an auth-protected route (the flag
    // would otherwise be lost inside the encoded `redirect` param).
    if (to.query.forceLocalLogin === 'true') {
      query.forceLocalLogin = 'true'
    }
    return { name: 'login', query }
  }

  // Admin-only routes: the user is authenticated by here, so the profile is in
  // the Query cache. Deny by default when it is absent or non-admin.
  if (
    to.meta.requiresAdmin &&
    !isAdminUser(queryClient.getQueryData<User>(queryKeys.currentUser()))
  ) {
    return { name: 'home' }
  }

  // An in-progress SSO handoff to the mobile app must be allowed to finish
  // even when the browser already has an authenticated session: this callback
  // only forwards the session_id to the native app's redirect address (a custom scheme or a claimed https link),
  // it never touches the browser session, so it shouldn't be treated as a
  // "guest-only" login attempt.
  const isExternalSsoHandoff = to.query.sso === 'success' && to.query.external_redirect === 'true'

  if (to.meta.guestOnly && auth.isAuthenticated && !isExternalSsoHandoff) {
    return { name: 'home' }
  }

  return true
}

router.beforeEach(authGuard)

// Page-view analytics. The no-op telemetry adapter makes this free on
// self-hosted instances; hosted deployments register a real adapter. Only the
// route name and path are sent — never query strings, which may carry tokens.
router.afterEach((to) => {
  useTelemetry().trackEvent('page_view', { name: String(to.name ?? ''), path: to.path })
})

export default router
