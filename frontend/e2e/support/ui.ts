import { expect, type Page } from '@playwright/test'

import type { Account } from './credentials'

/**
 * Signs in through the login page and waits for the app to open.
 *
 * @param page - Page of a fresh browser context.
 * @param account - Account to sign in as.
 */
export async function signIn(page: Page, account: Pick<Account, 'username' | 'password'>) {
  await page.goto('/login')
  await page.getByLabel('Username').fill(account.username)
  await page.getByLabel(/^Password/).fill(account.password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('button', { name: 'User menu' })).toBeVisible()
}

/**
 * Signs out from the user menu and waits for the login page.
 *
 * @param page - Signed-in page.
 */
export async function signOut(page: Page) {
  await page.getByRole('button', { name: 'User menu' }).click()
  await page.getByRole('menuitem', { name: 'Logout' }).click()
  await expect(page).toHaveURL(/\/login/)
}

/**
 * Builds a small GPX loop that has a map track, heart rate and elevation, so
 * the activity page has a map and stats. The start time is randomised so two
 * files never collide as the same activity.
 *
 * @param name - Activity name stored in the file.
 * @returns The GPX document.
 */
export function buildGpx(name: string): string {
  const start = Date.now() - Math.floor(Math.random() * 1e9) - 86_400_000
  const points = Array.from({ length: 120 }, (_, i) => {
    const angle = (2 * Math.PI * i) / 119
    const lat = 38.7223 + 0.004 * Math.sin(angle)
    const lon = -9.1393 + 0.005 * (1 - Math.cos(angle))
    const time = new Date(start + i * 10_000).toISOString().replace(/\.\d+Z$/, 'Z')
    const hr = 130 + Math.round(20 * Math.sin(angle))
    return (
      `<trkpt lat="${lat.toFixed(6)}" lon="${lon.toFixed(6)}"><ele>${(20 + 5 * Math.sin(2 * angle)).toFixed(1)}</ele>` +
      `<time>${time}</time><extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>${hr}</gpxtpx:hr>` +
      '</gpxtpx:TrackPointExtension></extensions></trkpt>'
    )
  })
  return (
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<gpx version="1.1" creator="endurain-e2e" xmlns="http://www.topografix.com/GPX/1/1" ' +
    'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">' +
    `<trk><name>${name}</name><type>running</type><trkseg>${points.join('')}</trkseg></trk></gpx>\n`
  )
}

/**
 * Uploads a generated GPX from the home page and opens the resulting activity
 * once ingestion has produced it.
 *
 * @param page - Signed-in page.
 * @param name - Unique activity name, also stored in the file.
 */
export async function uploadActivity(page: Page, name: string) {
  await page.goto('/')
  // The bottom bar, hidden at this width, has an input of its own.
  await page
    .getByRole('main')
    .locator('input[type="file"]')
    .setInputFiles({
      name: 'run.gpx',
      mimeType: 'application/gpx+xml',
      buffer: Buffer.from(buildGpx(name)),
    })
  const link = page.getByRole('link', { name: new RegExp(name) }).first()
  await expect(link).toBeVisible({ timeout: 60_000 })
  await link.click()
  await expect(page).toHaveURL(/\/activity\//)
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
}
