import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import LoginView from '@/features/auth/views/LoginView.vue'

const { mailConfigured } = vi.hoisted(() => ({ mailConfigured: { value: false } }))

vi.mock('@/features/config/composables/usePublicServerSettings', () => ({
  usePublicServerSettings: () => ({
    serverSettings: ref({
      local_login_enabled: true,
      signup_enabled: false,
      sso_enabled: false,
      mail_configured: mailConfigured.value,
    }),
    ssoProviders: ref([]),
    isSettingsLoading: ref(false),
    isSsoLoading: ref(false),
    loginImageUrl: ref(''),
    load: vi.fn<() => Promise<void>>(() => Promise.resolve()),
  }),
}))

vi.mock('@/features/config/composables/useAppConfig', () => ({
  useAppConfig: () => ({ config: ref({ branding: { appName: 'Endurain' } }) }),
}))

vi.mock('@/features/auth/composables/useSsoLogin', () => ({
  useSsoLogin: () => ({
    startSsoLogin: vi.fn<() => Promise<void>>(),
    processSsoCallback: vi.fn<() => Promise<{ status: string }>>(() =>
      Promise.resolve({ status: 'none' }),
    ),
    maybeAutoRedirect: vi.fn<() => void>(),
  }),
}))

vi.mock('@/features/auth/composables/useLoginRouteMessages', () => ({
  useLoginRouteMessages: () => ({
    resolveInitialAlert: () => null,
    shouldForceLocalLogin: () => false,
  }),
}))

vi.mock('@/composables/useSafeRedirect', () => ({
  useSafeRedirect: () => ({ navigateAfterLogin: vi.fn<() => Promise<void>>() }),
}))

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, fullPath: '/login' }),
  useRouter: () => ({ replace: vi.fn<() => void>() }),
  RouterLink: { template: '<a><slot /></a>' },
}))

/**
 * Mounts the login view with the mocked public settings.
 *
 * @returns The mounted wrapper.
 */
function mountView() {
  return mount(LoginView, {
    global: {
      plugins: [i18n],
      stubs: {
        AuthScreenLayout: { template: '<div><slot /></div>' },
        ForgotPasswordDialog: true,
      },
    },
  })
}

describe('LoginView forgot password link', () => {
  it('is offered when the server has mail configured', () => {
    mailConfigured.value = true

    expect(mountView().text()).toContain(i18n.global.t('login.forgotPassword'))
  })

  it('is not offered when the server has no mail configured', () => {
    mailConfigured.value = false

    expect(mountView().text()).not.toContain(i18n.global.t('login.forgotPassword'))
  })
})
