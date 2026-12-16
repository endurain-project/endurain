import { newAccount, newPassword } from './support/credentials'
import { expect, test } from './support/test'

import { requireEnv } from './support/env'
import { signIn } from './support/ui'

test('an admin creates a user who then signs in', async ({ page, browser, baseURL }) => {
  const user = newAccount('member')
  const chosenPassword = newPassword()

  await signIn(page, {
    username: requireEnv('E2E_ADMIN_USERNAME'),
    password: requireEnv('E2E_ADMIN_PASSWORD'),
  })
  await page.goto('/settings/users')
  await page.getByRole('button', { name: 'Add user' }).click()

  const dialog = page.getByRole('dialog', { name: 'Add user' })
  await dialog.getByLabel(/^Name/).fill(user.name)
  await dialog.getByRole('textbox', { name: 'Username' }).fill(user.username)
  await dialog.getByRole('textbox', { name: 'Email' }).fill(user.email)
  await dialog.getByLabel(/^Password/).fill(user.password)
  await dialog.getByLabel('Confirm password').fill(user.password)
  await dialog.getByRole('button', { name: 'Add user' }).click()
  await expect(page.getByText('User added')).toBeVisible()

  // The new user, in a browser of their own, must replace the admin-set password.
  const context = await browser.newContext({ baseURL })
  const userPage = await context.newPage()
  await userPage.goto('/login')
  await userPage.getByLabel('Username').fill(user.username)
  await userPage.getByLabel(/^Password/).fill(user.password)
  await userPage.getByRole('button', { name: 'Sign in' }).click()
  await userPage.getByLabel(/^New password/).fill(chosenPassword)
  await userPage.getByLabel('Confirm new password').fill(chosenPassword)
  await userPage.getByRole('button', { name: 'Change password and sign in' }).click()
  await expect(userPage.getByRole('button', { name: 'User menu' })).toBeVisible()
  await context.close()
})
