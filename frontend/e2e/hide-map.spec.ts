import { provisionUser } from './support/api'
import { expect, test } from './support/test'
import { signIn, uploadActivity } from './support/ui'

test('hiding the map hides it from other users', async ({ page, browser, baseURL }) => {
  const owner = await provisionUser('owner')
  const viewer = await provisionUser('viewer')
  const name = `Hidden map ${owner.username}`

  await signIn(page, owner)
  await uploadActivity(page, name)
  const activityPath = new URL(page.url()).pathname
  await expect(page.getByRole('img', { name: 'Activity route map' })).toBeVisible()

  await page.getByRole('button', { name: 'Activity actions' }).click()
  await page.getByRole('menuitem', { name: 'Edit activity' }).click()
  const dialog = page.getByRole('dialog', { name: 'Edit activity' })
  await dialog.getByLabel('Visibility').selectOption({ label: 'Public' })
  // The switch input is visually hidden; its label is what a user clicks.
  await dialog.getByText('Hide map', { exact: true }).click()
  await expect(dialog.getByRole('switch', { name: 'Hide map' })).toBeChecked()
  await dialog.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('Activity updated')).toBeVisible()

  // The owner still sees the map.
  await expect(page.getByRole('img', { name: 'Activity route map' })).toBeVisible()

  const viewerContext = await browser.newContext({ baseURL })
  const viewerPage = await viewerContext.newPage()
  await signIn(viewerPage, viewer)
  await viewerPage.goto(activityPath)
  await expect(viewerPage.getByRole('heading', { level: 1, name })).toBeVisible()
  await expect(viewerPage.getByRole('img', { name: 'Activity route map' })).toHaveCount(0)
  await viewerContext.close()
})
