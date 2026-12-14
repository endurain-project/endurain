import { newAccount, newPassword, type Account } from './credentials'
import { requireEnv } from './env'

/** The shape of the sign-in answers the helpers read (`next_step` decides the rest). */
interface SignInAnswer {
  next_step: string
  access_token?: string
  password_change_challenge?: string
}

/**
 * Calls the JSON API of the stack under test.
 *
 * @param path - Path below `/api/v1`.
 * @param init - Fetch options; `token` adds the bearer header.
 * @returns The response, which the caller checks.
 */
export async function api(
  path: string,
  init: RequestInit & { token?: string } = {},
): Promise<Response> {
  const { token, headers, ...rest } = init
  return await fetch(`${requireEnv('E2E_BASE_URL')}/api/v1${path}`, {
    ...rest,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...headers },
  })
}

/**
 * Signs in over the API as a web client and returns an access token, completing
 * the password change an administrator-set password demands.
 *
 * @param username - Account username.
 * @param password - Current password.
 * @param newPasswordValue - Password to choose when the account must change it.
 * @returns The access token of the new session.
 */
export async function signInApi(
  username: string,
  password: string,
  newPasswordValue?: string,
): Promise<string> {
  const login = await api('/auth/login', {
    method: 'POST',
    headers: { 'X-Client-Type': 'web' },
    body: new URLSearchParams({ username, password }),
  })
  let answer = (await expectOk(login)) as SignInAnswer
  if (answer.next_step === 'password_change') {
    const change = await api('/auth/password-change', {
      method: 'POST',
      headers: { 'X-Client-Type': 'web', 'Content-Type': 'application/json' },
      body: JSON.stringify({
        password_change_challenge: answer.password_change_challenge,
        password: newPasswordValue ?? newPassword(),
      }),
    })
    answer = (await expectOk(change)) as SignInAnswer
  }
  if (answer.next_step !== 'tokens' || !answer.access_token) {
    throw new Error(`sign-in ended at step ${answer.next_step}`)
  }
  return answer.access_token
}

/** Signs in as the administrator that global setup onboarded. */
export async function signInAdminApi(): Promise<string> {
  return await signInApi(requireEnv('E2E_ADMIN_USERNAME'), requireEnv('E2E_ADMIN_PASSWORD'))
}

/**
 * Creates a regular user through the API as the administrator, then completes
 * the password change the server requires of an account created with a
 * password, so the returned account signs in directly.
 *
 * @param prefix - Short label for the generated username.
 * @returns The account with the password it ends up with.
 */
export async function provisionUser(prefix: string): Promise<Account> {
  const account = newAccount(prefix)
  const created = await api('/users', {
    method: 'POST',
    token: await signInAdminApi(),
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      name: account.name,
      username: account.username,
      email: account.email,
      password: account.password,
      access_type: 'regular',
      active: true,
      email_verified: true,
    }),
  })
  await expectOk(created)
  const password = newPassword()
  await signInApi(account.username, account.password, password)
  return { ...account, password }
}

/** Parses a successful JSON answer, or fails with the status and body. */
async function expectOk(response: Response): Promise<unknown> {
  if (!response.ok) {
    throw new Error(`${response.url} answered ${response.status}: ${await response.text()}`)
  }
  return await response.json()
}
