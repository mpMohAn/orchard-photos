import { expect, type Page } from '@playwright/test';

/** UI states use controlled responses; classification and collection filtering have separate real backend tests. */
export async function checkDocuments(page: Page) {
  const status = await (await page.request.get('/api/status')).json();
  const images = (await (await page.request.get('/api/images?limit=80')).json()).items;
  await page.getByRole('button', { name: 'Documents', exact: true }).click();
  const view = page.getByRole('region', { name: 'Documents', exact: true });
  await expect(view.getByRole('button', { name: 'Set up Documents' })).toBeVisible();
  let fail = false;
  let empty = false;
  await page.route('**/api/status', route => route.fulfill({ json: {
    ...status, library: { ...status.library, search: { state: 'ready', indexed: images.length, total: images.length, downloaded: true } },
  } }));
  await page.route('**/api/images?*category=documents*', route => {
    if (fail) return route.fulfill({ status: 503, json: { error: 'Document test unavailable' } });
    const params = new URL(route.request().url()).searchParams;
    const offset = params.has('after') ? images.findIndex((item: { id: string }) => item.id === params.get('after')) + 1 : Number(params.get('offset') || 0);
    return route.fulfill({ json: { items: empty ? [] : images.slice(offset, Math.min(3, offset + 2)), total: empty ? 0 : 3, offset, hasMore: !empty && offset === 0 } });
  });
  await page.reload();
  await page.getByRole('button', { name: 'Documents', exact: true }).click();
  await expect(view.locator('.picture')).toHaveCount(2);
  await expect(page.getByRole('button', { name: 'Documents', exact: true })).toHaveAttribute('aria-current', 'page');
  await view.getByRole('button', { name: 'Load more documents', exact: true }).click();
  await expect(view.locator('.picture')).toHaveCount(3);
  await expect(view.getByRole('button', { name: 'Load more documents' })).toHaveCount(0);
  await view.getByRole('button', { name: /^Open / }).first().click();
  const viewer = page.getByRole('dialog', { name: 'Image viewer' });
  await expect(viewer).toBeVisible();
  await expect(viewer.getByRole('button', { name: 'Next image', exact: true })).toBeEnabled();
  await viewer.getByRole('button', { name: 'Next image', exact: true }).click();
  await expect(viewer.locator('.viewer-filename')).toHaveText(images[1].path.split('/').at(-1)!);
  await viewer.getByRole('button', { name: 'Previous image', exact: true }).click();
  await expect(viewer.locator('.viewer-filename')).toHaveText(images[0].path.split('/').at(-1)!);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await expect(view).toHaveCount(0);
  fail = true;
  await page.getByRole('button', { name: 'Documents', exact: true }).click();
  await expect(view.getByRole('alert')).toContainText('Document test unavailable');
  fail = false; empty = true;
  await view.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(view.getByText('No paperwork identified in these photos.')).toBeVisible();
  await page.screenshot({ path: 'test-results/documents-empty.png' });
  await page.unrouteAll({ behavior: 'wait' });
  await page.getByRole('button', { name: /^All photos/ }).click();
  await expect(view).toHaveCount(0);
}
