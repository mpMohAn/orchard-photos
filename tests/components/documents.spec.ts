import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

for (const state of ['loading', 'empty', 'setup', 'paused', 'preparing', 'error', 'partially-paused', 'partially-failed']) {
  test(`Documents ${state} fits a narrow window and is accessible`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 900 });
    await page.goto(`/iframe.html?id=orchard-documents--${state}&viewMode=story`);
    const view = page.getByRole('region', { name: 'Documents', exact: true });
    await expect(view.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible();
    const marker = {
      loading: 'Finding documents…', empty: 'No paperwork identified in these photos.',
      setup: 'Find paperwork in your photos', paused: 'Resume indexing from Background activity to continue.',
      preparing: 'Preparing Documents…', error: 'Generated server failure.',
      'partially-paused': 'Indexing is paused.', 'partially-failed': 'Indexing could not continue.',
    }[state]!;
    await expect(view.getByText(marker, { exact: false })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (state.startsWith('partially')) await expect(view.locator('.picture')).toHaveCount(4);
    if (state === 'preparing' || state === 'paused') await expect(view.getByRole('button', { name: 'Set up Documents' })).toHaveCount(0);
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(results.violations).toEqual([]);
  });
}

test('Documents request failure retries and shows results without stale errors', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-documents--recover&viewMode=story');
  await expect(page.getByRole('alert')).toContainText('Documents could not be loaded.');
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.locator('.picture')).toHaveCount(4);
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByText('Finding documents…')).toHaveCount(0);
});

test('Documents setup failure leaves a usable retry action', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-documents--setup-failure&viewMode=story');
  await page.getByRole('button', { name: 'Set up Documents', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Setup could not start.');
  await expect(page.getByRole('button', { name: 'Set up Documents', exact: true })).toBeEnabled();
});

test('Refreshing empty Documents does not announce an empty result before the request finishes', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-documents--refresh-empty&viewMode=story');
  const empty = page.getByText('No paperwork identified in these photos.', { exact: true });
  await expect(empty).toBeVisible();
  await page.getByRole('button', { name: 'Simulate index update', exact: true }).click();
  await page.getByRole('button', { name: 'Refresh documents', exact: true }).click();
  await expect(page.getByText('Finding documents…', { exact: true })).toBeVisible();
  await expect(empty).toHaveCount(0);
  await expect(empty).toBeVisible();
});
