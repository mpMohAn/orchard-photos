import { expect, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { PYTHON } from './server';

export async function checkAutomaticPeople(page: Page) {
  const original = process.env.ORCHARD_UI_PHOTOS!;
  const folder = join(dirname(original), 'automatic-people');
  execFileSync(PYTHON, ['-c', `
from pathlib import Path
from PIL import Image
import sys
folder=Path(sys.argv[1]);folder.mkdir()
for index in range(4):Image.new('RGB',(32,32),(index*40,80,100)).save(folder/f'{index}.png')
`, folder]);
  const opened = await page.request.post('/api/folder', { data: { path: folder } });
  expect(opened.ok()).toBe(true);
  const status = await opened.json();
  await expect.poll(async () => (await (await page.request.get('/api/images')).json()).total).toBe(4);
  const directory = join(dirname(original), 'data', 'libraries', status.folder.id);
  execFileSync(PYTHON, ['-c', `
from array import array
from pathlib import Path
import math,sqlite3,sys
with sqlite3.connect(Path(sys.argv[1])/'library.sqlite') as db:
 ids=[r[0] for r in db.execute('SELECT id FROM images ORDER BY id')]
 # The 50-degree sample has enough competition from Pat to require review.
 for index,degrees in enumerate((0,5,50,105)):
  person=f'{index+1:016x}';face=f'{index+1:024x}'
  vector=array('f',[math.cos(math.radians(degrees)),math.sin(math.radians(degrees))]+[0]*126).tobytes()
  db.execute('INSERT INTO people VALUES (?,?)',(person,'Alex' if index==0 else 'Pat' if index==3 else ''))
  db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)',(face,ids[index],person,'[0,0,1,1]',vector,b'crop'))
  if index in (0,3):db.execute('INSERT INTO face_decisions VALUES (?,?)',(face,'confirmed'))
  db.execute('INSERT INTO faces_processed VALUES (?)',(ids[index],))
`, directory]);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112"><rect width="112" height="112" fill="#dce8fb"/></svg>';
  await page.route('**/api/people/face/*', route => route.fulfill({ body: portrait, contentType: 'image/svg+xml' }));
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  const view = page.getByRole('region', { name: 'People', exact: true });
  await view.getByRole('checkbox').check();
  await view.getByRole('button', { name: 'Enable People', exact: true }).click();
  await expect.poll(async () => {
    const state = await (await page.request.get('/api/people')).json();
    return state.state === 'ready' && state.people.find((person: { name: string }) => person.name === 'Alex')?.photos;
  }).toBe(2);
  await page.locator('.people-grid .person-card').filter({ hasText: 'Alex' }).click();
  await expect(page.locator('.picture')).toHaveCount(2);
  const possible = view.getByRole('region', { name: 'Possible matches', exact: true });
  await expect(possible.getByRole('checkbox')).toHaveCount(1);
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  await view.getByText('Correct face matches', { exact: true }).click();
  await expect(view.getByText('Confirmed by you', { exact: true })).toHaveCount(1);
  await expect(view.getByText('Automatic match', { exact: true })).toHaveCount(1);
  const gallery = await (await page.request.get('/api/images?person=0000000000000001')).json();
  const searched = await (await page.request.get('/api/images?q=Alex')).json();
  expect(searched.items.map((item: { id: string }) => item.id).sort()).toEqual(gallery.items.map((item: { id: string }) => item.id).sort());
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Alex' }).click();
  await expect(page.locator('.picture')).toHaveCount(2);
  await expect(possible.getByRole('checkbox')).toHaveCount(1);
  await view.getByRole('button', { name: 'Undo last automatic grouping', exact: true }).click();
  await expect(page.locator('.picture')).toHaveCount(1);
  await expect.poll(async () => (await (await page.request.get('/api/images?q=Alex')).json()).total).toBe(1);
  await page.request.post('/api/folder', { data: { path: original } });
  await page.unrouteAll({ behavior: 'wait' });
  await page.reload();
  await expect(page.locator('.picture')).toHaveCount(6);
}
