import { test, expect, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { PYTHON } from '../ui/server';
import type { Picture } from '../../web/src/types';

const person = '0000000000000001';
async function prepare(page: Page, kind: string) {
  const folder = join(dirname(process.env.ORCHARD_UI_PHOTOS!), `browsing-${kind}`);
  execFileSync(PYTHON, ['-c', `
from pathlib import Path
from PIL import Image
import sys
folder = Path(sys.argv[1]); folder.mkdir()
for index in range(85):
    Image.new('RGB', (640,420), (index, 60, 130)).save(folder / f'photo-{index:03}.png')
`, folder]);
  const response = await page.request.post('/api/folder', { data: { path: folder } });
  expect(response.ok()).toBe(true);
  const status = await response.json();
  await expect.poll(async () => (await (await page.request.get('/api/status')).json()).library.counts.images).toBe(85);
  const directory = join(dirname(process.env.ORCHARD_UI_PHOTOS!), 'data', 'libraries', status.folder.id);
  const seed = (extra = false) => execFileSync(PYTHON, ['-c', `
from pathlib import Path
from array import array
import sqlite3,sys
with sqlite3.connect(Path(sys.argv[1]) / 'library.sqlite') as db:
    db.execute('INSERT OR IGNORE INTO people VALUES (?,?)', ('${person}', 'Amy'))
    ids = [row[0] for row in db.execute('SELECT id FROM images WHERE id NOT IN (SELECT image_id FROM faces)')]
    for image in ids:
        db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', (image[:24], image, '${person}', '[0,0,1,1]', array('f',[1]+[0]*127).tobytes(), b'crop'))
        db.execute('INSERT OR IGNORE INTO faces_processed VALUES (?)', (image,))
`, directory, String(extra)]);
  seed();
  await page.request.post('/api/people', { data: { action: 'enable', consent: true } });
  await page.request.post('/api/people', { data: { action: 'pause' } });
  await page.route('**/api/people/face/*', route => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112"><circle cx="56" cy="56" r="50" fill="gray"/></svg>' }));
  let revision = 0;
  if (kind === 'Documents') {
    await page.route('**/api/status', async route => {
      const response = await route.fetch(); const status = await response.json();
      await route.fulfill({ json: { ...status, library: { ...status.library, revision, search: { state: 'ready', indexed: 85 + revision, total: 85 + revision, downloaded: true } } } });
    });
    // UI uses real pagination/data, substituting seeded membership for classification (tested separately).
    await page.route('**/api/images?*category=documents*', async route => {
      const url = new URL(route.request().url()); url.searchParams.delete('category'); url.searchParams.set('person', person);
      const response = await route.fetch({ url: url.toString() }); await route.fulfill({ response });
    });
  }
  const images: Picture[] = (await (await page.request.get(`/api/images?person=${person}&limit=1000`)).json()).items;
  await page.goto('/');
  await page.getByRole('button', { name: kind, exact: true }).click();
  if (kind === 'People') await page.getByRole('button', { name: 'Amy 85 photos', exact: true }).click();
  return { images, async advance() {
    execFileSync(PYTHON, ['-c', "from PIL import Image; import sys; Image.new('RGB',(640,420),(250,80,20)).save(sys.argv[1])", join(folder, 'new-photo.png')]);
    await page.request.post('/api/scan', { data: {} });
    await expect.poll(async () => (await (await page.request.get('/api/status')).json()).library.counts.images).toBe(86);
    seed(true); revision = 1;
  } };
}

for (const kind of ['People', 'Documents']) {
  test(`${kind}: preview navigates across pages and indexing preserves the browsing snapshot`, async ({ page }) => {
    const { images, advance } = await prepare(page, kind);
    const view = page.getByRole('region', { name: kind, exact: true });
    await expect(view.getByRole('button', { name: kind === 'People' ? 'Load more photos' : 'Load more documents', exact: true })).toBeVisible();
    // Wait for ResizeObserver to lay out the virtual gallery before scrolling.
    await expect.poll(() => view.locator('.gallery').evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThan(1000);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    const last = images[79].path.split('/').at(-1)!;
    await view.locator(`.picture[data-image-id="${images[79].id}"]`).click();
    const viewer = page.getByRole('dialog', { name: 'Image viewer', exact: true });
    await expect(viewer.locator('.viewer-filename')).toHaveText(last);
    const tile = view.locator(`.picture[data-image-id="${images[79].id}"]`);
    const before = await tile.boundingBox();
    await advance();
    await expect(view.getByRole('button', { name: kind === 'People' ? 'Refresh photos' : 'Refresh documents', exact: true })).toBeAttached();
    await expect(viewer.locator('.viewer-filename')).toHaveText(last);
    const after = await tile.boundingBox();
    expect(Math.abs(after!.y - before!.y)).toBeLessThan(2);
    await viewer.getByRole('button', { name: 'Next image', exact: true }).click();
    await expect(viewer.locator('.viewer-filename')).toHaveText(images[80].path.split('/').at(-1)!);
    await expect(viewer.getByText('81 / 85', { exact: true })).toBeVisible();
    await viewer.getByRole('button', { name: 'Previous image', exact: true }).click();
    await expect(viewer.locator('.viewer-filename')).toHaveText(last);
    await expect(viewer.getByText('80 / 85', { exact: true })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(viewer).toBeHidden();
    await expect(view.getByRole('button', { name: kind === 'People' ? 'Load more photos' : 'Load more documents', exact: true })).toHaveCount(0);
    const position = await page.evaluate(() => window.scrollY);
    expect(position).toBeGreaterThan(0);
    await page.waitForTimeout(2800); // Exercise another People poll without changing or refreshing the view.
    expect(Math.abs(await page.evaluate(() => window.scrollY) - position)).toBeLessThan(2);
    await page.getByRole('button', { name: kind === 'People' ? 'Refresh photos' : 'Refresh documents', exact: true }).click();
    await expect(view.getByRole('button', { name: kind === 'People' ? 'Refresh photos' : 'Refresh documents', exact: true })).toHaveCount(0);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await view.getByRole('button', { name: /^Open / }).last().click();
    await expect(viewer.getByText(/\/ 86$/)).toBeVisible();
    await page.keyboard.press('/');
    await expect(viewer).toBeHidden();
    await expect(page.getByRole('textbox', { name: 'Search images', exact: true })).toBeFocused();
  });
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'wait' });
  await page.request.post('/api/folder', { data: { path: process.env.ORCHARD_UI_PHOTOS } });
});
