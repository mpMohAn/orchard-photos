import { test, expect } from '@playwright/test';
import { checkAutomaticPeople } from '../ui/people-automatic';
import { checkPeopleBatch } from '../ui/people-batch';
import { checkDocuments } from '../ui/documents';

// Every run uses the generated library from server.ts; never the installed app or personal index.
test.beforeEach(async ({ page }) => {
  const opened = await page.request.post('/api/folder', { data: { path: process.env.ORCHARD_UI_PHOTOS } });
  expect(opened.ok()).toBe(true);
  await page.goto('/');
  await expect(page.locator('.picture')).toHaveCount(6);
});
test('People: partial additions, select all, search and persistence', async ({ page }) => {
  await checkPeopleBatch(page);
});
test('Documents: setup, browsing, preview and retry', async ({ page }) => {
  await checkDocuments(page);
});

test('People: automatic grouping leaves only uncertain matches for review', async ({ page }) => {
  await checkAutomaticPeople(page);
});
