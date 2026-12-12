import { expect, test, type Page } from '@playwright/test'
import { ROLES, WRITE_BASE, login } from './support'

const COURSE_PATH = ROLES.instructor.coursePath

async function dismissTour(page: Page) {
  const skip = page.getByRole('button', { name: 'Skip' })
  try {
    await skip.waitFor({ state: 'visible', timeout: 4000 })
    await skip.click({ force: true, timeout: 3000 })
    await page.waitForTimeout(500)
  } catch {
    // No tour this run.
  }
}

async function openCourseContent(page: Page) {
  await login(page, ROLES.instructor, WRITE_BASE)
  await dismissTour(page)
  await page.goto(`${WRITE_BASE}${COURSE_PATH}`)
  await page.waitForSelector('[aria-label^="Reorder module"]', { timeout: 20_000 })
  await dismissTour(page)
}

test.describe('content item delete', () => {
  test('the delete button opens a confirm dialog and cancel keeps the item', async ({ page }) => {
    await openCourseContent(page)

    const handles = page.locator('[aria-label^="Reorder module"]')
    expect(await handles.count()).toBeGreaterThanOrEqual(1)

    // Expand the first module by clicking its title button.
    const card = handles
      .first()
      .locator('xpath=ancestor::div[contains(@class,"rounded-lg")]')
      .first()
    await card.getByRole('button', { name: /^Module \d+: / }).click()
    await page.waitForSelector('[role="button"][aria-expanded="true"]', { timeout: 10_000 })

    // Create a content item so there is something to delete.
    await card.locator('button').filter({ hasText: '+ Content' }).first().click()
    const form = page.getByRole('dialog', { name: 'Add Content Item' })
    await form.waitFor({ state: 'visible', timeout: 10_000 })

    const title = `Temp confirm-delete item ${Date.now()}`
    await form.getByPlaceholder('e.g. Introduction Video').fill(title)
    await form.getByRole('button', { name: /^(Create|Saving)/ }).click()
    await form.waitFor({ state: 'hidden', timeout: 15_000 })

    // The new row must show up before its Delete button can be used.
    const deleteButton = page.getByRole('button', { name: `Delete ${title}` })
    await deleteButton.waitFor({ state: 'visible', timeout: 20_000 })

    await deleteButton.click()

    // The inline confirm dialog is a Modal with role="dialog", not a <dialog>.
    const dialog = page.getByRole('dialog', { name: 'Delete content item' })
    await dialog.waitFor({ state: 'visible', timeout: 5000 })
    expect(((await dialog.textContent()) ?? '').toLowerCase()).toContain('delete')

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await dialog.waitFor({ state: 'hidden', timeout: 5000 })

    // Cancel must keep the item on the page.
    await expect(deleteButton).toBeVisible()

    // Delete it for real, through the same dialog, so runs leave no rows behind.
    await deleteButton.click()
    await dialog.waitFor({ state: 'visible', timeout: 5000 })
    await dialog.getByRole('button', { name: 'Delete item' }).click()
    await dialog.waitFor({ state: 'hidden', timeout: 10_000 })

    await expect(deleteButton).toHaveCount(0, { timeout: 15_000 })
  })
})
