import { ref } from 'vue'
import { defineStore } from 'pinia'

import type { AuthTokenResponse } from '@/types'
import type { LoginResponse, User } from '@/features/auth/types'

import { useTelemetry } from '@/composables/useTelemetry'
import { useRealtime } from '@/composables/useRealtime'
import { getLocaleForBackendLanguage, loadLocaleMessages, setI18nLocale } from '@/i18n'
import { broadcastSessionEnded } from '@/lib/sessionChannel'
import { clearUserScopedStorage } from '@/lib/storage'
import { queryClient } from '@/plugins/vueQuery'
import {
  clearAuthTokens,
  isWebTokenAnswer,
  setAuthTokens,
  UnsupportedTokenAnswerError,
} from '@/services/authTokens'
import { HttpError } from '@/services/http'
import { exchangeSessionForTokens } from '@/services/identityProviders'
import { queryKeys } from '@/services/queryKeys'
import { fetchCurrentUser } from '@/features/auth/services/profile'
import {
  changePasswordAtLogin,
  loginWithPassword,
  logoutSession,
  refreshSession,
  verifyMfaLogin,
} from '@/features/auth/services/session'

export interface AuthCompletedResult {
  status: 'authenticated'
  user: User
}

export interface MfaRequiredResult {
  status: 'mfa-required'
  /** Names this login; the MFA step must send it back. */
  challenge: string
}

export interface PasswordChangeRequiredResult {
  status: 'password-change-required'
  /** Names this login; the password-change step must send it back. */
  challenge: string
}

/** The server asked for a step this client does not know, so the sign-in cannot continue. */
export interface UnsupportedStepResult {
  status: 'unsupported-step'
}

export type LoginResult =
  AuthCompletedResult | MfaRequiredResult | PasswordChangeRequiredResult | UnsupportedStepResult

type LoginMethod = 'password' | 'mfa' | 'password_change' | 'sso'

/**
 * Checks whether the server refused the session itself (HTTP 401 or 403), as opposed to a
 * network error, a timeout, a 429 or a 5xx, which say nothing about whether the session is valid.
 *
 * @param error - The caught error.
 * @returns Whether the server ruled the session invalid.
 */
function isSessionRefused(error: unknown): boolean {
  return error instanceof HttpError && (error.status === 401 || error.status === 403)
}

/**
 * Accepts only an absolute `https:` URL, so a malformed or non-TLS value from
 * the server never becomes a navigation target.
 *
 * @param url - Candidate URL, or `null`.
 * @returns The URL when it is `https:`, otherwise `null`.
 */
function httpsUrlOrNull(url: string | null): string | null {
  if (!url) {
    return null
  }
  try {
    return new URL(url).protocol === 'https:' ? url : null
  } catch {
    return null
  }
}

let restorePromise: Promise<void> | null = null

/**
 * Applies the authenticated user's preferred backend language when the app supports it.
 *
 * @param nextUser - Hydrated authenticated user.
 */
async function applyPreferredLocale(nextUser: User): Promise<void> {
  const locale = getLocaleForBackendLanguage(nextUser.preferredLanguage)
  if (!locale) {
    return
  }
  await loadLocaleMessages(locale)
  setI18nLocale(locale)
}

/**
 * Authentication *session authority* for the app shell. The store owns only
 * client-side session state (`isAuthenticated`, `sessionId`, `isReady`) plus
 * the credential lifecycle (login, refresh, logout). The authenticated user's
 * profile is **server state**: it is seeded into the TanStack Query cache here
 * and read everywhere through {@link useCurrentUser}, so Pinia is never a
 * server cache and there is a single source of truth for the user.
 */
export const useAuthStore = defineStore('auth', () => {
  const sessionId = ref<string | null>(null)
  const isReady = ref(false)
  const isAuthenticated = ref(false)
  /** Set when the page-load restore failed for a reason other than a refused session. */
  const restoreFailed = ref(false)
  /** Set while the server requires MFA of this account and it has none: the app shows only the enrolment page. */
  const mfaEnrolmentRequired = ref(false)

  /**
   * Completes a token response by storing tokens and hydrating the profile.
   * The resolved profile is written to the Query cache (the canonical read
   * path) rather than held on the store.
   *
   * @param response - Token response from login, MFA, or refresh.
   * @returns Authenticated result containing the current user.
   */
  async function completeTokenLogin(response: AuthTokenResponse): Promise<AuthCompletedResult> {
    setAuthTokens(response.access_token, response.session_id)
    sessionId.value = response.session_id
    let nextUser: User
    try {
      nextUser = await fetchCurrentUser()
    } catch (error) {
      // The tokens are valid but the profile fetch failed. Never leave tokens
      // in memory with no resolved user — reset to a clean logged-out state so
      // the UI doesn't get stuck half-authenticated.
      clearLocalSession()
      throw error
    }
    // A signed-out read of an activity is cached under the key a signed-in one uses, and holds less: a "not found"
    // or the public view.
    queryClient.removeQueries({ queryKey: queryKeys.activities.all() })
    // Seed the Query cache so useCurrentUser() resolves without a redundant
    // fetch; the store stays out of the server-state business beyond this.
    queryClient.setQueryData(queryKeys.currentUser(), nextUser)
    isAuthenticated.value = true
    await applyPreferredLocale(nextUser)
    isReady.value = true
    // Open the realtime channel now that a session is established.
    useRealtime().connect()
    return { status: 'authenticated', user: nextUser }
  }

  /**
   * Continues a sign-in from the answer of the server, by its `next_step`. An
   * unknown step (a newer server) ends the attempt without touching the
   * session, so a later step can be added without breaking this client.
   *
   * @param response - Answer of the login, MFA, password-change or SSO token-exchange request.
   * @param method - The step that produced the answer, for telemetry.
   * @returns Authenticated result, or the next step to show.
   */
  async function continueLogin(response: LoginResponse, method: LoginMethod): Promise<LoginResult> {
    switch (response.next_step) {
      case 'mfa':
        return { status: 'mfa-required', challenge: response.mfa_challenge }
      case 'password_change':
        return {
          status: 'password-change-required',
          challenge: response.password_change_challenge,
        }
      case 'tokens': {
        if (!isWebTokenAnswer(response)) {
          return { status: 'unsupported-step' }
        }
        const result = await completeTokenLogin(response)
        useTelemetry().trackEvent('login_succeeded', { method })
        return result
      }
      default:
        return { status: 'unsupported-step' }
    }
  }

  /**
   * Authenticates with username/password.
   *
   * @param username - Username supplied by the user.
   * @param password - Password supplied by the user.
   * @returns Login result, including the MFA or password-change step when one is needed.
   * @throws {HttpError} When credentials are invalid or auth is unavailable.
   */
  async function login(username: string, password: string): Promise<LoginResult> {
    return continueLogin(await loginWithPassword(username, password), 'password')
  }

  /**
   * Completes a pending MFA login.
   *
   * @param challenge - The challenge the password step or the SSO token exchange returned.
   * @param mfaCode - TOTP or backup code.
   * @returns Authenticated result, or the password-change step when the account needs one.
   * @throws {HttpError} 400 when the MFA code is wrong and the challenge is still live; 401
   * (`session-ended`) when the challenge is unknown, expired, ended after three wrong codes, presented
   * from another network or client type, or its SSO session expired or was used, so the sign-in
   * starts again.
   */
  async function verifyMfa(challenge: string, mfaCode: string): Promise<LoginResult> {
    return continueLogin(
      await verifyMfaLogin({ mfa_challenge: challenge, mfa_code: mfaCode }),
      'mfa',
    )
  }

  /**
   * Continues an identity-provider sign-in by exchanging its session with the PKCE verifier stored
   * before the provider redirect.
   *
   * @param sessionId - Session the provider callback created.
   * @param codeVerifier - The stored PKCE verifier.
   * @returns Authenticated result, or the MFA step when the account has MFA enabled.
   * @throws {HttpError} When the exchange is refused.
   */
  async function exchangeSsoSession(sessionId: string, codeVerifier: string): Promise<LoginResult> {
    return continueLogin(await exchangeSessionForTokens(sessionId, codeVerifier), 'sso')
  }

  /**
   * Chooses the new password an administrator-set password requires and completes the sign-in.
   *
   * @param challenge - The challenge the earlier step returned.
   * @param password - The new password.
   * @returns Authenticated result.
   * @throws {HttpError} 401 when the challenge is unknown or expired; 422 when the password is refused.
   */
  async function changePassword(challenge: string, password: string): Promise<LoginResult> {
    return continueLogin(
      await changePasswordAtLogin({ password_change_challenge: challenge, password }),
      'password_change',
    )
  }

  /**
   * Restores a session after page reload using the HTTP-only refresh cookie. Only the server
   * refusing the session (401 or 403) ends it; any other failure leaves the session as it is
   * and sets {@link restoreFailed}, so the user is offered a retry instead of being signed out.
   */
  async function restoreSession(): Promise<void> {
    if (isReady.value) {
      return
    }

    restorePromise ??= refreshSession()
      .then(async (response) => {
        if (!isWebTokenAnswer(response)) {
          throw new UnsupportedTokenAnswerError()
        }
        await completeTokenLogin(response)
      })
      .catch((error: unknown) => {
        if (isSessionRefused(error) || error instanceof UnsupportedTokenAnswerError) {
          clearLocalSession()
          return
        }
        restoreFailed.value = true
        useTelemetry().captureError(error, { scope: 'restoreSession' })
      })
      .finally(() => {
        isReady.value = true
        restorePromise = null
      })

    await restorePromise
  }

  /**
   * Clears local auth state without contacting the backend. Clearing the Query
   * cache also drops the cached user profile, keeping a single source of truth.
   */
  function clearLocalSession(): void {
    isAuthenticated.value = false
    mfaEnrolmentRequired.value = false
    sessionId.value = null
    clearAuthTokens()
    clearUserScopedStorage()
    useRealtime().disconnect()
    queryClient.clear()
  }

  /** Records that the server requires MFA of this account, so navigation is limited to the enrolment page. */
  function requireMfaEnrolment(): void {
    mfaEnrolmentRequired.value = true
  }

  /** Records that the account has MFA now, so the whole app is open to it again. */
  function completeMfaEnrolment(): void {
    mfaEnrolmentRequired.value = false
  }

  /**
   * Handles a terminal session expiry signalled by the HTTP layer (a
   * mid-session token refresh that failed). Clears local auth state and
   * reports whether a user had been authenticated, so the caller can decide
   * whether to redirect to the login screen.
   *
   * @returns Whether a user session was active when it expired.
   */
  function handleSessionExpired(): boolean {
    const wasAuthenticated = isAuthenticated.value
    clearLocalSession()
    isReady.value = true
    return wasAuthenticated
  }

  /**
   * Handles a session that expired in this tab: drops it here and tells the other tabs.
   *
   * @returns Whether a user session was active when it expired.
   */
  function expireSession(): boolean {
    const wasAuthenticated = handleSessionExpired()
    if (wasAuthenticated) {
      broadcastSessionEnded()
    }
    return wasAuthenticated
  }

  /**
   * Ends the session in this browser once it no longer exists on the server: drops it here and
   * tells the other tabs. Does not contact the backend.
   */
  function endSession(): void {
    clearLocalSession()
    isReady.value = true
    broadcastSessionEnded()
  }

  /**
   * Logs out from the backend, clears local auth state and tells the other tabs.
   *
   * The server answers a logout with a dead refresh token like any other, so every answer that
   * reaches here has ended the session. Any failure (network error, 403, 429, 5xx) leaves the
   * server session alive, and its HTTP-only refresh cookie would restore it on the next page
   * load, so the local session is kept and the error is thrown for the caller to report.
   *
   * @returns The identity provider's end-session URL when the session signed in
   *   through a provider and the URL is `https:`, otherwise `null`.
   * @throws {unknown} The logout failure when the server may still hold the session.
   */
  async function logout(): Promise<string | null> {
    let idpLogoutUrl: string | null
    try {
      idpLogoutUrl = httpsUrlOrNull((await logoutSession()).idp_logout_url)
    } catch (error) {
      useTelemetry().captureError(error, { scope: 'logout' })
      throw error
    }
    endSession()
    useTelemetry().trackEvent('logout')
    return idpLogoutUrl
  }

  return {
    sessionId,
    isReady,
    isAuthenticated,
    restoreFailed,
    mfaEnrolmentRequired,
    requireMfaEnrolment,
    completeMfaEnrolment,
    completeTokenLogin,
    login,
    verifyMfa,
    exchangeSsoSession,
    changePassword,
    restoreSession,
    handleSessionExpired,
    expireSession,
    endSession,
    logout,
  }
})
