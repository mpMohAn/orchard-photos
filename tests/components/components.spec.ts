import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

test('People scenario supports adding a suggested group without a Python server', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-people--named-and-unnamed&viewMode=story');
  await page.getByRole('button', { name: 'Amy 1 photo' }).click();
  await page.getByRole('button', { name: 'Select all', exact: true }).click();
  await page.getByRole('button', { name: 'Add selected to Amy (1)', exact: true }).click();
  await expect(page.getByText('Added 1 match to Amy. Now 2 photos.', { exact: true })).toBeVisible();
  await expect(page.locator('.possible-match')).toHaveCount(0);
  await expect(page.locator('.picture')).toHaveCount(2);
});

test('Documents empty scenario has no automated WCAG A/AA violations', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-documents--empty&viewMode=story');
  await expect(page.getByText('No paperwork identified in these photos.')).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(results.violations).toEqual([]);
});

test('People loading failure recovers without a stale error', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-people--recover-loading&viewMode=story');
  await expect(page.getByRole('alert')).toContainText('People could not be loaded.');
  await expect(page.getByText('Loading People…', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Retry People', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Amy 1 photo', exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('Possible matches failure offers recovery instead of an endless loading message', async ({ page }) => {
  await page.goto('/iframe.html?id=orchard-people--recover-matches&viewMode=story');
  await page.getByRole('button', { name: 'Amy 1 photo', exact: true }).click();
  const matches = page.getByRole('region', { name: 'Possible matches', exact: true });
  await expect(matches.getByRole('alert')).toContainText('Matches could not be loaded.');
  await expect(matches.getByText('Checking saved faces…')).toHaveCount(0);
  await matches.getByRole('button', { name: 'Retry matches', exact: true }).click();
  await expect(matches.getByRole('checkbox', { name: 'Select possible match 1' })).toBeVisible();
  await expect(matches.getByRole('alert')).toHaveCount(0);
  await expect(page.locator('.picture')).toHaveCount(1);
});

for (const width of [320, 375, 414, 768]) {
  test(`People selection and picker fit a ${width}px window`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/iframe.html?id=orchard-people--named-and-unnamed&viewMode=story');
    await page.getByRole('button', { name: 'Amy 1 photo', exact: true }).click();
    await page.getByRole('button', { name: 'Select all', exact: true }).click();
    await expect(page.getByRole('checkbox', { name: 'Select possible match 1' })).toBeChecked();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.getByText('Correct face matches', { exact: true }).click();
    await page.getByRole('button', { name: 'Change person', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Name or match person', exact: true });
    await expect(dialog).toBeVisible();
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    await expect(dialog.getByRole('button', { name: /Amy Current person 1 photo/ })).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(page.getByRole('button', { name: 'Change person', exact: true })).toBeFocused();
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(results.violations).toEqual([]);
  });
}
