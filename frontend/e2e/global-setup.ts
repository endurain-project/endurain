import { execFile } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { chromium, expect } from '@playwright/test'

import { newAccount } from './support/credentials'
import { SPLIT_LAYOUT } from './support/env'

const run = promisify(execFile)
const composeFiles = ['compose.yaml', ...(SPLIT_LAYOUT ? ['compose.split.yaml'] : [])].flatMap(
  (name) => ['--file', fileURLToPath(new URL(name, import.meta.url))],
)

/**
 * Starts a throwaway Endurain stack (the image built from `docker/Dockerfile`
 * plus PostgreSQL) on a free local port with secrets generated for this run,
 * then completes first-run onboarding through the UI to create the
 * administrator. The stack is removed again by the returned teardown. With
 * `E2E_LAYOUT=split` the `endurain-web` image serves the app behind a proxy.
 *
 * The compose project name and secrets live only in this process. Specs
 * receive the base URL and the administrator through `E2E_*` variables.
 *
 * Sessions are not saved as a Playwright storage state: a refresh token
 * rotates on use and a reused one ends the session, so every spec signs in
 * itself and gets a session of its own.
 *
 * @returns The teardown that removes the stack and its volumes.
 */
export default async function globalSetup(): Promise<() => Promise<void>> {
  const port = await freePort()
  const baseUrl = `http://localhost:${port}`
  const env = {
    ...process.env,
    E2E_PROJECT: `endurain-e2e-${randomBytes(4).toString('hex')}`,
    E2E_PORT: String(port),
    E2E_DB_PASSWORD: randomBytes(24).toString('hex'),
    E2E_SECRET_KEY: randomBytes(32).toString('hex'),
    E2E_FERNET_KEY: randomBytes(32).toString('base64url') + '=',
  }
  const compose = (...args: string[]) =>
    run('docker', ['compose', ...composeFiles, ...args], { env, maxBuffer: 64 * 1024 * 1024 })

  const teardown = async () => {
    await compose('down', '--volumes', '--remove-orphans')
  }

  try {
    await compose('up', '--detach', '--build')
    await waitForHealth(baseUrl)
    const token = await waitForSetupToken(compose)
    const admin = newAccount('admin')
    await onboard(baseUrl, token, admin)
    process.env.E2E_BASE_URL = baseUrl
    process.env.E2E_ADMIN_USERNAME = admin.username
    process.env.E2E_ADMIN_PASSWORD = admin.password
  } catch (error) {
    await compose('logs', '--no-color', '--tail', '200')
      .then(({ stdout }) => console.error(stdout))
      .catch(() => undefined)
    await teardown().catch((teardownError) => console.error(teardownError))
    throw error
  }
  return teardown
}

/** Asks the OS for a free TCP port. */
async function freePort(): Promise<number> {
  return await new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      server.close(() =>
        typeof address === 'object' && address
          ? resolve(address.port)
          : reject(new Error('no port')),
      )
    })
  })
}

/** Polls `GET /api/v1/health` until the API answers 200. */
async function waitForHealth(baseUrl: string): Promise<void> {
  await expect
    .poll(
      async () => {
        try {
          return (await fetch(`${baseUrl}/api/v1/health`)).status
        } catch {
          return 0
        }
      },
      { message: 'Endurain did not become healthy', timeout: 120_000, intervals: [1_000] },
    )
    .toBe(200)
}

/** Reads the one-time `setup_token` field of the log context from the container's JSON log. */
async function waitForSetupToken(
  compose: (...args: string[]) => Promise<{ stdout: string }>,
): Promise<string> {
  let token = ''
  await expect
    .poll(
      async () => {
        const { stdout } = await compose('logs', '--no-color', 'endurain')
        token = findSetupToken(stdout)
        return token
      },
      { message: 'no setup_token in the Endurain log', timeout: 30_000, intervals: [500] },
    )
    .not.toBe('')
  return token
}

/** Returns the `setup_token` of the last log line that carries one, or an empty string. */
function findSetupToken(log: string): string {
  let token = ''
  for (const line of log.split('\n')) {
    const start = line.indexOf('{')
    if (start === -1 || !line.includes('setup_token')) {
      continue
    }
    try {
      const entry: unknown = JSON.parse(line.slice(start))
      const value = (entry as { context?: { setup_token?: unknown } }).context?.setup_token
      if (typeof value === 'string') {
        token = value
      }
    } catch {
      // Not a JSON log line.
    }
  }
  return token
}

/** Creates the first administrator through the onboarding page. */
async function onboard(
  baseUrl: string,
  token: string,
  admin: ReturnType<typeof newAccount>,
): Promise<void> {
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ baseURL: baseUrl })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Set up Endurain' })).toBeVisible()
    await page.getByLabel('Setup token').fill(token)
    await page.getByLabel(/^Name/).fill(admin.name)
    await page.getByLabel('Username').fill(admin.username)
    await page.getByLabel('Email').fill(admin.email)
    await page.getByLabel(/^Password/).fill(admin.password)
    await page.getByLabel('Confirm password').fill(admin.password)
    await page.getByRole('button', { name: 'Create administrator' }).click()
    await page.getByRole('button', { name: 'Skip for now' }).click()
    await expect(page).toHaveURL(`${baseUrl}/`)
  } finally {
    await browser.close()
  }
}
