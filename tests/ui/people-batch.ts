import { expect, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { PYTHON } from './server';

/** Identical portraits across two real suggestion pages must not look like a failed merge. */
export async function checkPeopleBatch(page: Page) {
  const original = process.env.ORCHARD_UI_PHOTOS!;
  const folder = join(dirname(original), 'batch-photos');
  execFileSync(PYTHON, ['-c', `
from pathlib import Path
from PIL import Image
import sys
folder = Path(sys.argv[1])
folder.mkdir()
for index in range(26):
    Image.new('RGB', (48, 48), (index, 60, 100)).save(folder / f'photo-{index}.png')
`, folder]);
  const opened = await page.request.post('/api/folder', { data: { path: folder } });
  expect(opened.ok()).toBe(true);
  const status = await opened.json();
  await expect.poll(async () => (await (await page.request.get('/api/images')).json()).total).toBe(26);
  const directory = join(dirname(original), 'data', 'libraries', status.folder.id);
  execFileSync(PYTHON, ['-c', `
from array import array
from pathlib import Path
import sqlite3, sys
with sqlite3.connect(Path(sys.argv[1]) / 'library.sqlite') as db:
    ids = [row[0] for row in db.execute('SELECT id FROM images ORDER BY id')]
    vector = array('f', [1] + [0] * 127).tobytes()
    for index, image in enumerate(ids):
        person = f'{index + 1:016x}'
        db.execute('INSERT INTO people VALUES (?,?)', (person, 'Amy' if index == 0 else ''))
        db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', (f'{index + 1:024x}', image, person, '[0,0,1,1]', vector, b'crop'))
        db.execute('INSERT INTO face_decisions VALUES (?,?)', (f'{index + 1:024x}', 'confirmed'))
        db.execute('INSERT INTO faces_processed VALUES (?)', (image,))
`, directory]);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112"><rect width="112" height="112" fill="#dce8fb"/><circle cx="56" cy="42" r="22" fill="#8094b3"/></svg>';
  await page.route('**/api/people/face/*', route => route.fulfill({ body: portrait, contentType: 'image/svg+xml' }));
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  const view = page.getByRole('region', { name: 'People', exact: true });
  await view.getByRole('checkbox').check();
  await view.getByRole('button', { name: 'Enable People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Amy' }).click();
  const possible = page.getByRole('region', { name: 'Possible matches', exact: true });
  await expect(possible.getByRole('checkbox')).toHaveCount(24);
  const before = await (await page.request.get('/api/people/suggestions?person=0000000000000001')).json();
  const accepted = new Set(before.items.map((item: { id: string }) => item.id));
  const corrections = view.locator('details.face-corrections');
  await expect(corrections).not.toHaveAttribute('open');
  await possible.getByRole('checkbox').first().check();
  await possible.getByRole('button', { name: 'Add selected to Amy (1)', exact: true }).click();
  await expect(view.getByText('Added 1 match to Amy. Now 2 photos.', { exact: true })).toBeVisible();
  await expect(possible.getByRole('checkbox')).toHaveCount(23);
  await expect(corrections).not.toHaveAttribute('open');
  await expect(page.locator('.picture')).toHaveCount(2);
  await possible.getByRole('button', { name: 'Select all', exact: true }).click();
  await expect(possible.getByRole('checkbox', { checked: true })).toHaveCount(23);
  await possible.getByRole('button', { name: 'Deselect all', exact: true }).click();
  await expect(possible.getByRole('checkbox', { checked: true })).toHaveCount(0);
  await expect(possible.getByRole('button', { name: 'Add selected to Amy', exact: true })).toBeDisabled();
  await possible.getByRole('button', { name: 'Select all', exact: true }).click();
  await possible.getByRole('button', { name: 'Add selected to Amy (23)', exact: true }).click();
  await expect(view.getByText('Added 23 matches to Amy. Now 25 photos.', { exact: true })).toBeVisible();
  await expect(page.locator('.picture')).toHaveCount(25);
  await expect(possible.locator('.possible-match')).toHaveCount(0);
  await expect(possible.getByText('This batch has been reviewed.')).toBeVisible();
  const saved = await (await page.request.get('/api/people')).json();
  expect(saved.people).toHaveLength(2);
  expect(saved.people.find((item: { name: string }) => item.name === 'Amy').photos).toBe(25);
  const remaining = await (await page.request.get('/api/people/suggestions?person=0000000000000001')).json();
  expect(remaining.total).toBe(1);
  expect(accepted.has(remaining.items[0].id)).toBe(false);
  await possible.getByRole('button', { name: 'Show more possible matches', exact: true }).click();
  await expect(possible.getByRole('checkbox')).toHaveCount(1);
  await possible.getByRole('checkbox').check();
  await possible.getByRole('button', { name: 'Add selected to Amy (1)', exact: true }).click();
  await expect(view.getByText('Added 1 match to Amy. Now 26 photos.', { exact: true })).toBeVisible();
  await expect(page.locator('.picture')).toHaveCount(26);
  await expect(possible.locator('.possible-match')).toHaveCount(0);
  await expect(possible.getByText('This batch has been reviewed.')).toBeVisible();
  await possible.getByRole('button', { name: 'Show more possible matches', exact: true }).click();
  await expect(possible.getByText('No additional groups to suggest right now.')).toBeVisible();
  const assigned = await (await page.request.get('/api/images?person=0000000000000001&limit=80')).json();
  const searched = await (await page.request.get('/api/images?q=Amy&limit=80')).json();
  expect(searched.total).toBe(26);
  expect(searched.items.map((item: { id: string }) => item.id).sort())
    .toEqual(assigned.items.map((item: { id: string }) => item.id).sort());
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Amy' }).click();
  await expect(page.locator('.picture')).toHaveCount(26);
  await expect(possible.getByText('No additional groups to suggest right now.')).toBeVisible();
  await expect(corrections).not.toHaveAttribute('open');
  await page.screenshot({ path: 'test-results/people-batch-added.png' });
  // The latest persisted correction can be undone after reopening the page.
  await view.getByRole('button', { name: 'Undo last correction', exact: true }).click();
  await expect(page.locator('.picture')).toHaveCount(25);
  await expect(possible.getByRole('checkbox')).toHaveCount(1);
  expect((await (await page.request.get('/api/images?q=Amy&limit=80')).json()).total).toBe(25);
  await possible.getByRole('button', { name: 'Not sure', exact: true }).click();
  await expect(possible.locator('.possible-match')).toHaveCount(0);
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Amy' }).click();
  await expect(possible.getByText('No additional groups to suggest right now.')).toBeVisible();
  await view.getByRole('button', { name: 'Undo last correction', exact: true }).click();
  await expect(possible.getByRole('checkbox')).toHaveCount(1);
  await possible.getByRole('checkbox').check();
  await possible.getByRole('button', { name: 'Add selected to Amy (1)', exact: true }).click();
  await expect(page.locator('.picture')).toHaveCount(26);

  const restored = await page.request.post('/api/folder', { data: { path: original } });
  expect(restored.ok()).toBe(true);
  await page.unrouteAll({ behavior: 'wait' });
  await page.reload();
  await expect(page.locator('.picture')).toHaveCount(6);
}
