import { api, signInApi, provisionUser } from './support/api'
import { expect, test } from './support/test'
import { signIn, uploadActivity } from './support/ui'

test('an activity is edited and a stale edit is refused', async ({ page }) => {
  const user = await provisionUser('editor')
  const name = `Edit ${user.username}`

  await signIn(page, user)
  await uploadActivity(page, name)
  const activityId = new URL(page.url()).pathname.split('/').pop()!

  // A plain edit saves.
  await page.getByRole('button', { name: 'Activity actions' }).click()
  await page.getByRole('menuitem', { name: 'Edit activity' }).click()
  const dialog = page.getByRole('dialog', { name: 'Edit activity' })
  await dialog.getByLabel('Name').fill(`${name} renamed`)
  await dialog.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('Activity updated')).toBeVisible()
  await expect(page.getByRole('heading', { level: 1, name: `${name} renamed` })).toBeVisible()

  // Open the dialog again, then change the activity elsewhere before saving.
  await page.getByRole('button', { name: 'Activity actions' }).click()
  await page.getByRole('menuitem', { name: 'Edit activity' }).click()
  await expect(dialog.getByLabel('Name')).toHaveValue(`${name} renamed`)

  const token = await signInApi(user.username, user.password)
  const current = await api(`/activities/${activityId}`, { token })
  const patched = await api(`/activities/${activityId}`, {
    method: 'PATCH',
    token,
    headers: { 'Content-Type': 'application/json', 'If-Match': current.headers.get('ETag')! },
    body: JSON.stringify({ name: `${name} elsewhere` }),
  })
  expect(patched.ok).toBe(true)

  await dialog.getByLabel('Name').fill(`${name} stale`)
  await dialog.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText(/changed elsewhere while you were editing/)).toBeVisible()
  await expect(dialog).toBeHidden()
})
