import { test, expect } from '@playwright/test';

// Separate platform baselines avoid hiding font/raster differences with broad tolerances.
for (const [story, width, marker] of [
  ['setup', 320, 'Find paperwork in your photos'],
  ['loading', 768, 'Finding documents…'],
  ['empty', 768, 'No paperwork identified in these photos.'],
  ['error', 320, 'Generated server failure.'],
  ['partially-paused', 768, 'Indexing is paused.'],
  ['results', 1280, '4 documents'],
] as const) {
  test(`Documents ${story} visual baseline`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/iframe.html?id=orchard-documents--${story}&viewMode=story`);
    const view = page.getByRole('region', { name: 'Documents', exact: true });
    await expect(view.getByText(marker, { exact: false })).toBeVisible();
    await expect(page).toHaveScreenshot(`documents-${story}.png`, { animations: 'disabled', fullPage: true });
  });
}
test('People selection visual baseline', async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto('/iframe.html?id=orchard-people--named-and-unnamed&viewMode=story');
  await page.getByRole('button', { name: 'Amy 1 photo', exact: true }).click();
  await page.getByRole('button', { name: 'Select all', exact: true }).click();
  await expect(page.getByRole('checkbox', { name: 'Select possible match 1' })).toBeChecked();
  await expect(page.locator('.picture')).toHaveCount(1);
  await expect(page).toHaveScreenshot('people-selection.png', { animations: 'disabled', fullPage: true });
});
