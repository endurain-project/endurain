import { mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import type { ClientApp } from '@/utils/clientApp'

import i18n from '@/i18n'
import SessionsCard from '@/features/security/components/SessionsCard.vue'
import UserSessionsList from '@/features/users/components/UserSessionsList.vue'

const mocks = vi.hoisted(() => ({ sessions: [] as unknown[] }))

const query = () => ({
  data: ref(mocks.sessions),
  isPending: ref(false),
  isError: ref(false),
  refetch: vi.fn<() => void>(),
})
const idle = () => ({ mutate: vi.fn<() => void>(), isPending: ref(false) })

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('@/features/security/composables/useSecurity', () => ({
  useSessionsQuery: () => query(),
  useRevokeSessionMutation: () => idle(),
  useRevokeOtherSessionsMutation: () => idle(),
  useSignOutEverywhereMutation: () => idle(),
}))
vi.mock('@/features/users/composables/useUserSessions', () => ({
  useUserSessionsQuery: () => query(),
  useRevokeUserSessionMutation: () => idle(),
  useRevokeOtherUserSessionsMutation: () => idle(),
}))
vi.mock('@/features/security/composables/useAdminStepUp', () => ({
  useAdminStepUp: () => ({ requirePassword: ref(true), requireMfa: ref(false) }),
  useResumeOnce: () => undefined,
}))
vi.mock('@/features/security/composables/useIdpStepUp', () => ({
  isStepUpFailed: () => false,
  isStepUpLocked: () => false,
  useIdpReauthChallenge: () => () => false,
}))

/** The text of a sessions list that holds one session of an app. */
function listText(component: typeof SessionsCard | typeof UserSessionsList, app: ClientApp) {
  mocks.sessions = [
    {
      id: 's-1',
      ipAddress: '203.0.113.5',
      deviceType: 'mobile',
      operatingSystem: 'Android',
      operatingSystemVersion: '16',
      browser: 'Dart',
      browserVersion: '3',
      createdAt: '2026-06-01T10:00:00Z',
      lastActivityAt: '2026-06-02T11:00:00Z',
      expiresAt: '2026-06-08T10:00:00Z',
      app,
      appRedirectUri: 'org.example.app:/callback',
      isCurrent: false,
    },
  ]
  return mount(component, {
    props: { userId: 'u-1', resume: null },
    global: {
      plugins: [i18n, createPinia()],
      stubs: { ConfirmDialog: true, StepUpDialog: true },
    },
  }).text()
}

describe.each([
  ['the own sessions', SessionsCard],
  ['the sessions an administrator reads', UserSessionsList],
])('the app in %s', (_name, component) => {
  it('is named above the browser, the address and the redirect address, which all stay', () => {
    const text = listText(component, { appId: 'org.example.app', appName: 'Example' })

    expect(text).toMatch(
      /Example \(org\.example\.app\).*Dart 3 · Android 16.*203\.0\.113\.5.*org\.example\.app:\/callback/s,
    )
  })

  it('reads as unknown when the session names none', () => {
    const text = listText(component, { appId: null, appName: null })

    expect(text).toMatch(/Unknown app.*Dart 3 · Android 16/s)
  })
})
