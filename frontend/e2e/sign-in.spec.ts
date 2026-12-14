import { provisionUser } from './support/api'
import { expect, test } from './support/test'
import { signIn, signOut } from './support/ui'

test('a user signs in and signs out', async ({ page }) => {
  const user = await provisionUser('runner')

  await signIn(page, user)
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('button', { name: 'Add activity' })).toBeVisible()

  await signOut(page)
  await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible()

  // The session is gone: a protected page sends the visitor back to sign in.
  await page.goto('/settings/profile')
  await expect(page).toHaveURL(/\/login/)
})

test('a wrong password is refused', async ({ page }) => {
  const user = await provisionUser('wrongpw')

  await page.goto('/login')
  await page.getByLabel('Username').fill(user.username)
  await page.getByLabel(/^Password/).fill(`${user.password}-wrong`)
  await page.getByRole('button', { name: 'Sign in' }).click()

  await expect(page.getByText('Username or password is incorrect')).toBeVisible()
  await expect(page).toHaveURL(/\/login/)
})
