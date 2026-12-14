import { provisionUser } from './support/api'
import { newPassword } from './support/credentials'
import { expect, test } from './support/test'
import { signIn, signOut } from './support/ui'

test('a user changes their password and signs in with it', async ({ page }) => {
  const user = await provisionUser('changer')
  const password = newPassword()

  await signIn(page, user)
  await page.goto('/settings/security')
  const card = page.locator('form').filter({
    has: page.getByRole('heading', { name: 'Change password' }),
  })
  await card.getByLabel('Current password').fill(user.password)
  await card.getByLabel(/^New password/).fill(password)
  await card.getByLabel('Confirm new password').fill(password)
  await card.getByRole('button', { name: 'Change password' }).click()
  await expect(page.getByText('Password changed')).toBeVisible()

  await signOut(page)

  // The old password no longer works; the new one does.
  await page.getByLabel('Username').fill(user.username)
  await page.getByLabel(/^Password/).fill(user.password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Username or password is incorrect')).toBeVisible()

  await signIn(page, { username: user.username, password })
})
