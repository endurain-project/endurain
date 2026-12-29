import type { AuthTokenResponse, Schemas } from '@/types'

import {
  clearAuthTokens,
  getAccessToken,
  getSessionId,
  isWebTokenAnswer,
  SessionReplacedError,
  setAuthTokens,
  UnsupportedTokenAnswerError,
} from './authTokens'
import { emitMfaEnrolmentRequired } from './mfaEnrolment'
import { getApiBaseUrl } from './runtime'
import { emitSessionExpired } from './sessionExpiry'
import { emitSessionReplaced } from './sessionReplaced'
import { emitUpgradeInProgress } from './upgradeInProgress'

const REFRESH_PATH = '/auth/refresh'

/** Problem type of a 401 caused by the access token of a resource route (missing, expired, malformed): refresh once and replay. */
const INVALID_TOKEN_PROBLEM = 'urn:endurain:error:invalid-token'

/** Problem type of a 401 saying the sign-in or the refresh credential is final: sign in again, never retry. */
const SESSION_ENDED_PROBLEM = 'urn:endurain:error:session-ended'

/** Problem type of a 403 saying the server requires MFA of this account, which has none yet. */
const MFA_ENROLMENT_REQUIRED_PROBLEM = 'urn:endurain:error:mfa-enrolment-required'

/** Problem type of a 503 saying the server is upgrading its stored data and serves the API once it is done. */
const UPGRADE_IN_PROGRESS_PROBLEM = 'urn:endurain:error:upgrade-in-progress'

/**
 * Default per-request timeout. Caps a hung backend so requests fail fast
 * instead of leaving the UI (and TanStack Query) waiting forever. Override or
 * disable (`0`) per call via {@link ApiFetchOptions.timeoutMs}.
 */
const DEFAULT_TIMEOUT_MS = 30_000

type ResponseType = 'json' | 'text' | 'blob' | 'void'

export interface ApiFetchOptions extends RequestInit {
  auth?: boolean
  responseType?: ResponseType
  retryOnUnauthorized?: boolean
  /** Request timeout in ms; `0` disables it. Defaults to {@link DEFAULT_TIMEOUT_MS}. */
  timeoutMs?: number
  /**
   * Sends an `Idempotency-Key`, so a repeat of this call (the 401-refresh replay inside {@link apiFetch}) is
   * answered with the first outcome instead of creating the resource twice. The key is generated once per call.
   */
  idempotent?: boolean
  /**
   * Called with the whole percentage (0–100) of the body sent so far; 100 means the server has all of it and its
   * answer is awaited. A replay after a 401 refresh starts again from the beginning.
   */
  onUploadProgress?: (percent: number) => void
}

/** Error thrown for non-2xx API responses, carrying the HTTP status. */
export class HttpError extends Error {
  /**
   * @param status - The HTTP status code of the failed response.
   * @param statusText - The HTTP status text.
   * @param detail - Backend-provided error detail, when available.
   * @param type - RFC 9457 problem type URN, e.g. `urn:endurain:error:conflict`.
   *   This is the member to branch on; `status` alone cannot distinguish two
   *   different 409s.
   * @param requestId - The backend's `X-Request-ID` for this failure. Quoting it
   *   in a bug report resolves to the exact server log line.
   * @param errors - Per-field validation failures of a 422 response; empty otherwise.
   * @param retryAfterSeconds - Seconds the server asked the client to wait (`Retry-After`, as
   *   sent with a 429 or 503); `null` when absent or unusable.
   * @param jobId - The running job a `409` conflict names (`job_id`), so a client can follow it;
   *   `null` when the response names none.
   * @param activityId - The activity a `409` same-effort refusal names (`activity_id`), so a client can
   *   link to it; `null` when the response names none.
   */
  constructor(
    readonly status: number,
    statusText: string,
    readonly detail: unknown = null,
    readonly type: string | null = null,
    readonly requestId: string | null = null,
    readonly errors: readonly Schemas['FieldError'][] = [],
    readonly retryAfterSeconds: number | null = null,
    readonly jobId: string | null = null,
    readonly activityId: string | null = null,
  ) {
    super(getErrorMessage(status, statusText, detail))
    this.name = 'HttpError'
  }
}

/** An RFC 9457 problem document, as returned by every API error path. */
interface ProblemDocument {
  type?: unknown
  detail?: unknown
  request_id?: unknown
  errors?: unknown
  job_id?: unknown
  activity_id?: unknown
}

/** The parsed pieces of a failed response the client keeps. */
interface ParsedError {
  detail: unknown
  type: string | null
  requestId: string | null
  errors: Schemas['FieldError'][]
  jobId: string | null
  activityId: string | null
}

/**
 * Converts backend error details into a compact error message.
 *
 * @param status - HTTP status code.
 * @param statusText - HTTP status text.
 * @param detail - Backend error detail.
 * @returns A safe diagnostic message for logs and developer tooling.
 */
function getErrorMessage(status: number, statusText: string, detail: unknown): string {
  if (typeof detail === 'string' && detail.length > 0) {
    return `HTTP ${status} ${detail}`
  }
  return `HTTP ${status} ${statusText}`
}

/**
 * Parses a non-2xx response body into its problem-document parts.
 *
 * Tolerates a non-conforming body (a plain string, or `{detail}` without the
 * other members) so a proxy or gateway error page does not become an unhandled
 * parse failure.
 *
 * @param response - Failed response.
 * @returns The problem type, detail and request id, as far as they are present.
 */
async function parseError(response: Response): Promise<ParsedError> {
  const empty: ParsedError = {
    detail: null,
    type: null,
    requestId: null,
    errors: [],
    jobId: null,
    activityId: null,
  }
  const text = await response.text()
  if (!text) {
    return empty
  }
  try {
    const parsed = JSON.parse(text) as ProblemDocument
    return {
      detail: parsed.detail ?? parsed,
      type: typeof parsed.type === 'string' ? parsed.type : null,
      requestId: typeof parsed.request_id === 'string' ? parsed.request_id : null,
      errors: Array.isArray(parsed.errors) ? (parsed.errors as Schemas['FieldError'][]) : [],
      jobId: typeof parsed.job_id === 'string' ? parsed.job_id : null,
      activityId: typeof parsed.activity_id === 'string' ? parsed.activity_id : null,
    }
  } catch {
    return { ...empty, detail: text }
  }
}

/**
 * Reads a `Retry-After` header, sent either as delta-seconds or as an HTTP date.
 *
 * @param value - The header value, or `null` when absent.
 * @returns Whole seconds to wait, or `null` when the header is absent, malformed or already past.
 */
function parseRetryAfter(value: string | null): number | null {
  if (value === null) {
    return null
  }
  const trimmed = value.trim()
  const seconds = /^\d+$/.test(trimmed)
    ? Number(trimmed)
    : (Date.parse(trimmed) - Date.now()) / 1000
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : null
}

/**
 * Builds request headers shared by every API call.
 *
 * @param init - Fetch options supplied by the caller.
 * @returns A normalized mutable `Headers` instance.
 */
function buildHeaders(init: ApiFetchOptions): Headers {
  const headers = new Headers(init.headers)

  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json')
  }
  headers.set('X-Client-Type', 'web')

  if (
    init.body &&
    !headers.has('Content-Type') &&
    !(init.body instanceof FormData) &&
    !(init.body instanceof URLSearchParams)
  ) {
    headers.set('Content-Type', 'application/json')
  }

  if (init.auth !== false) {
    const accessToken = getAccessToken()
    if (accessToken) {
      headers.set('Authorization', `Bearer ${accessToken}`)
    }
  }

  return headers
}

/**
 * Builds the abort signal for a request, composing the caller's signal (e.g.
 * TanStack Query cancellation) with a timeout so a hung backend never leaves
 * the request pending forever.
 *
 * @param init - Fetch options supplied by the caller.
 * @returns A combined signal, or `undefined` when no timeout or signal applies.
 */
function buildSignal(init: ApiFetchOptions): AbortSignal | undefined {
  const timeoutMs = init.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const timeoutSignal = timeoutMs > 0 ? AbortSignal.timeout(timeoutMs) : undefined

  if (init.signal && timeoutSignal) {
    return AbortSignal.any([init.signal, timeoutSignal])
  }
  return init.signal ?? timeoutSignal
}

/**
 * Returns a random version 4 UUID.
 *
 * Built from `crypto.getRandomValues`, which browsers expose in every context, because `crypto.randomUUID` exists
 * only in secure ones and Endurain may be served over plain http.
 *
 * @returns The UUID in its lowercase hyphenated form.
 */
function randomUuid(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6]! & 0x0f) | 0x40
  bytes[8] = (bytes[8]! & 0x3f) | 0x80
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/**
 * Returns the options with a fresh `Idempotency-Key` header when the call is idempotent.
 *
 * The header value is an RFC 9651 Structured Field String, so the key is sent in double quotes. Generating it
 * here, once per call, makes every replay of the call carry the same key.
 *
 * @param init - Fetch options supplied by the caller.
 * @returns The options to send, with the key set on `headers` when `idempotent` is true.
 */
function withIdempotencyKey(init: ApiFetchOptions): ApiFetchOptions {
  if (!init.idempotent) {
    return init
  }
  const headers = new Headers(init.headers)
  headers.set('Idempotency-Key', `"${randomUuid()}"`)
  return { ...init, headers }
}

let refreshPromise: Promise<AuthTokenResponse> | null = null

/**
 * Refreshes in-memory auth tokens using the HTTP-only refresh cookie.
 *
 * Concurrent callers share one in-flight refresh. Only a `session-ended` refusal of the refresh
 * or an answer that is not a web token answer clears the tokens and signals session expiry. Any
 * other failure, such as a network error, a timeout, or a 429 or 5xx response,
 * is re-thrown unchanged and leaves the tokens in place, so a transient outage
 * does not log the user out.
 *
 * An answer for another session than this page holds is refused: someone signed in elsewhere in this browser, and
 * the tabs share one refresh cookie. The page's own session stays recorded, so every later refresh is refused too
 * and nothing is sent as the other account until the page is loaded again.
 *
 * @returns The refreshed auth token response.
 * @throws {SessionReplacedError} When the refresh answers tokens of another session.
 * @throws {unknown} The refresh failure. An {@link HttpError} for a non-2xx response,
 *   or the fetch rejection (TypeError, timeout or abort DOMException) otherwise.
 */
async function refreshAuthTokens(): Promise<AuthTokenResponse> {
  refreshPromise ??= rawApiFetch<AuthTokenResponse>(REFRESH_PATH, {
    method: 'POST',
    retryOnUnauthorized: false,
  })
    .then((response) => {
      if (!isWebTokenAnswer(response)) {
        throw new UnsupportedTokenAnswerError()
      }
      const heldSessionId = getSessionId()
      if (heldSessionId !== null && response.session_id !== heldSessionId) {
        throw new SessionReplacedError()
      }
      setAuthTokens(response.access_token, response.session_id)
      return response
    })
    .catch((error: unknown) => {
      if (error instanceof SessionReplacedError) {
        emitSessionReplaced()
      } else if (
        error instanceof UnsupportedTokenAnswerError ||
        (error instanceof HttpError && error.type === SESSION_ENDED_PROBLEM)
      ) {
        clearAuthTokens()
        emitSessionExpired()
      }
      throw error
    })
    .finally(() => {
      refreshPromise = null
    })

  return refreshPromise
}

/**
 * Sends a request like `fetch`, reporting how much of its body was sent, which `fetch` cannot tell.
 *
 * @param url - The absolute or same-origin URL.
 * @param init - The method, headers, body and abort signal; credentials are always included.
 * @param onUploadProgress - Called with the whole percentage of the body sent so far.
 * @returns The response, as `fetch` would resolve it.
 * @throws {TypeError} When the network fails.
 * @throws {unknown} The signal's reason when the request is aborted.
 */
function fetchWithUploadProgress(
  url: string,
  init: { method?: string; headers: Headers; body?: BodyInit | null; signal?: AbortSignal },
  onUploadProgress: (percent: number) => void,
): Promise<Response> {
  const { signal } = init
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted()
    const request = new XMLHttpRequest()
    request.open(init.method ?? 'GET', url)
    request.withCredentials = true
    request.responseType = 'arraybuffer'
    init.headers.forEach((value, name) => request.setRequestHeader(name, value))
    request.upload.onprogress = ({ lengthComputable, loaded, total }) => {
      if (lengthComputable) {
        onUploadProgress(Math.floor((loaded / total) * 100))
      }
    }
    request.onload = () => {
      const headers = new Headers()
      for (const line of request.getAllResponseHeaders().split('\r\n')) {
        const separator = line.indexOf(':')
        if (separator > 0) {
          headers.append(line.slice(0, separator), line.slice(separator + 1).trim())
        }
      }
      const { status, statusText } = request
      // A Response refuses a body, even an empty one, for a status that has none.
      const body = status === 204 ? null : (request.response as ArrayBuffer)
      resolve(new Response(body, { status, statusText, headers }))
    }
    request.onerror = () => reject(new TypeError('Failed to fetch'))
    request.onabort = () => reject(signal?.reason)
    signal?.addEventListener('abort', () => request.abort(), { once: true })
    request.send(init.body as XMLHttpRequestBodyInit | null | undefined)
  })
}

/**
 * Performs one request without retry handling.
 *
 * @typeParam T - Expected response body.
 * @param path - Path relative to the API base URL.
 * @param init - Fetch options.
 * @returns The parsed response body.
 * @throws {HttpError} When the response status is not 2xx.
 */
async function rawApiFetch<T>(path: string, init: ApiFetchOptions = {}): Promise<T> {
  const url = `${getApiBaseUrl()}${path}`
  const headers = buildHeaders(init)
  const signal = buildSignal(init)
  const response = init.onUploadProgress
    ? await fetchWithUploadProgress(url, { ...init, headers, signal }, init.onUploadProgress)
    : await fetch(url, { ...init, credentials: 'include', headers, signal })

  if (!response.ok) {
    const parsed = await parseError(response)
    if (parsed.type === MFA_ENROLMENT_REQUIRED_PROBLEM) {
      emitMfaEnrolmentRequired()
    }
    if (parsed.type === UPGRADE_IN_PROGRESS_PROBLEM) {
      emitUpgradeInProgress()
    }
    throw new HttpError(
      response.status,
      response.statusText,
      parsed.detail,
      parsed.type,
      parsed.requestId,
      parsed.errors,
      parseRetryAfter(response.headers.get('Retry-After')),
      parsed.jobId,
      parsed.activityId,
    )
  }

  if (init.responseType === 'void' || response.status === 204) {
    return undefined as T
  }
  if (init.responseType === 'blob') {
    return (await response.blob()) as T
  }
  if (init.responseType === 'text') {
    return (await response.text()) as T
  }

  const text = await response.text()
  if (!text) {
    return undefined as T
  }
  try {
    return JSON.parse(text) as T
  } catch {
    // A 2xx response that isn't JSON (e.g. an SPA/proxy HTML fallback served for
    // a missing endpoint) — surface a clear error instead of a raw SyntaxError.
    throw new HttpError(response.status, 'Invalid JSON response')
  }
}

/**
 * Performs a JSON request against the API.
 *
 * Sends and receives JSON, includes credentials so the backend's HTTP-only
 * auth cookies travel with the request, and throws {@link HttpError} on
 * non-2xx responses.
 *
 * A 401 whose problem type is `urn:endurain:error:invalid-token` (the access token of a resource route
 * is missing, expired or malformed) refreshes the tokens once and replays the
 * request. Any other 401, such as a wrong step-up password, is thrown as-is. Opt out with
 * `auth: false` or `retryOnUnauthorized: false`; `/auth/refresh` never retries.
 *
 * With `idempotent: true` the call sends one `Idempotency-Key` (a quoted UUID) that the 401 replay reuses, so a repeat
 * of the call that the server already served is answered with its first outcome.
 *
 * With `onUploadProgress` the caller is told how much of the body was sent; everything else stays the same.
 *
 * A 403 whose problem type is `urn:endurain:error:mfa-enrolment-required` (the server requires MFA of this
 * account, which has none) signals the handler registered with `onMfaEnrolmentRequired`, then is thrown as-is.
 * A 503 whose problem type is `urn:endurain:error:upgrade-in-progress` (the server is upgrading its stored data)
 * signals the handler registered with `onUpgradeInProgress`, then is thrown as-is.
 *
 * @typeParam T - Expected shape of the parsed JSON response.
 * @param path - Path relative to the API base URL (e.g. `/config`).
 * @param options - Standard `fetch` options plus auth, retry and idempotency options.
 * @returns The parsed JSON response body.
 * @throws {HttpError} When the response status is not 2xx.
 */
export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const init = withIdempotencyKey(options)
  try {
    return await rawApiFetch<T>(path, init)
  } catch (error) {
    const shouldRetry =
      error instanceof HttpError &&
      error.type === INVALID_TOKEN_PROBLEM &&
      init.auth !== false &&
      init.retryOnUnauthorized !== false &&
      path !== REFRESH_PATH

    if (!shouldRetry) {
      throw error
    }

    await refreshAuthTokens()
    return rawApiFetch<T>(path, init)
  }
}
