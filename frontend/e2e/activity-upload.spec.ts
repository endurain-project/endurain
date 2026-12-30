import { provisionUser } from './support/api'
import { expect, test } from './support/test'
import { signIn, uploadActivity } from './support/ui'

test('an uploaded GPX file becomes an activity with a map and stats', async ({ page }) => {
  const user = await provisionUser('uploader')
  const name = `Upload ${user.username}`

  await signIn(page, user)
  await uploadActivity(page, name)

  await expect(page.getByRole('img', { name: 'Activity route map' })).toBeVisible()
  await expect(page.getByRole('paragraph').filter({ hasText: 'Distance' })).toBeVisible()
  await expect(page.getByRole('paragraph').filter({ hasText: /^\d+\.\d+ km$/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Heart rate', exact: true })).toBeVisible()
})
