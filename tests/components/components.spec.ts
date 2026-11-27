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
  await expect(page.getByText('No paperwork identified yet. Results update as photos are indexed.')).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(results.violations).toEqual([]);
});
