import { expect, type Page, type Route } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { PYTHON } from './server';
import { checkPeopleBatch } from './people-batch';

/** Exercise real People actions using synthetic faces in the generated test catalog. */
export async function checkPeople(page: Page) {
  const status = await (await page.request.get('/api/status')).json();
  const pictures = (await (await page.request.get('/api/images')).json()).items;
  const directory = join(dirname(process.env.ORCHARD_UI_PHOTOS!), 'data', 'libraries', status.folder.id);
  execFileSync(PYTHON, ['-c', `
import json, sqlite3, sys
from pathlib import Path
ids = json.loads(sys.argv[2])
db = sqlite3.connect(Path(sys.argv[1]) / 'library.sqlite')
with db:
    for table in ('faces', 'people', 'faces_processed'):
        db.execute('DELETE FROM ' + table)
    for person, name in [('a', ''), ('b', 'Zoe'), ('c', 'Amy'), ('d', '')]:
        db.execute('INSERT INTO people(id,name) VALUES (?,?)', (person * 16, name))
    for index, person in enumerate(['a', 'a', 'b', 'c', 'd']):
        db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', (str(index + 1) * 24, ids[index], person * 16, '[0,0,1,1]', bytes(512), b'crop'))
    db.executemany('INSERT INTO faces_processed VALUES (?)', [(value,) for value in ids])
    db.executemany('INSERT OR REPLACE INTO image_groups(image_id,group_id,score) VALUES (?,?,?)', [(value, ids[0], 1) for value in ids[:2]])
db.close()
`, directory, JSON.stringify(pictures.map((picture: { id: string }) => picture.id))]);
  const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112"><rect width="112" height="112" fill="#dce8fb"/><circle cx="56" cy="42" r="22" fill="#8094b3"/><ellipse cx="56" cy="102" rx="40" ry="35" fill="#8094b3"/></svg>';
  await page.route('**/api/people/face/*', route => route.fulfill({ body: portrait, contentType: 'image/svg+xml' }));
  await page.getByRole('button', { name: 'People', exact: true }).click();
  const view = page.getByRole('region', { name: 'People', exact: true });
  await expect(view.getByRole('button', { name: 'Enable People', exact: true })).toBeDisabled();
  await view.getByRole('checkbox').check();
  await view.getByRole('button', { name: 'Enable People', exact: true }).click();
  await expect(page.locator('.people-grid .person-card strong')).toHaveText(['Amy', 'Zoe', 'Add a name', 'Add a name']);
  await page.screenshot({ path: 'test-results/people-grid.png' });
  await view.getByRole('button', { name: 'Pause', exact: true }).click();
  await view.getByRole('button', { name: 'Resume', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Add a name' }).first().click();
  await page.locator('.face-corrections summary').click();
  await view.getByRole('button', { name: 'Name or match person', exact: true }).first().click();
  const picker = page.getByRole('dialog', { name: 'Name or match person', exact: true });
  await expect(picker.locator('.person-card strong')).toHaveText(['Amy', 'Zoe', 'Unnamed person', 'Unnamed person']);
  await expect(picker.locator('.person-card').nth(2)).toHaveAttribute('aria-pressed', 'true');
  await expect(picker.getByLabel('Apply to all 2 photos in this group')).toBeChecked();
  const staleStatus = await (await page.request.get('/api/people')).json();
  let releasePoll!: () => void;
  let pollDelivered!: () => void;
  const deliveredPoll = new Promise<void>(resolve => { pollDelivered = resolve; });
  let pollHeld = false;
  const pendingPoll = new Promise<void>(resolve => { releasePoll = resolve; });
  const holdPoll = async (route: Route) => {
    if (route.request().method() === 'GET' && !pollHeld) {
      pollHeld = true;
      await pendingPoll;
      await route.fulfill({ json: staleStatus });
      pollDelivered();
    } else await route.continue();
  };
  await page.route('**/api/people', holdPoll);
  await expect.poll(() => pollHeld).toBe(true);
  await picker.getByLabel('Or create a person').fill('Mom');
  await picker.getByRole('button', { name: 'Save person', exact: true }).click();
  await expect(picker).not.toBeVisible();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Mom');
  await expect(page.locator('.picture')).toHaveCount(2);
  await expect(view.getByText('2 photos', { exact: true })).toBeVisible();
  await expect(page.locator('.face-corrections')).toHaveAttribute('open', '');
  await expect(view.getByText('Review detected faces', { exact: true })).toHaveCount(0);
  await expect(view.getByText('Correct face matches', { exact: true })).toBeVisible();
  await expect(page.locator('.face-assignment')).toHaveText(['Mom', 'Mom']);
  releasePoll();
  await deliveredPoll;
  await page.unroute('**/api/people', holdPoll);
  await page.waitForTimeout(100);
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Mom');
  await view.getByRole('button', { name: 'Change person', exact: true }).first().click();
  await expect(picker.locator('.person-card strong')).toHaveText(['Amy', 'Mom', 'Zoe', 'Unnamed person']);
  await expect(picker.getByRole('button', { name: /Mom/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(picker.getByText('Current person', { exact: true })).toBeVisible();
  await expect(picker.getByLabel('Apply to all 2 photos in this group')).not.toBeChecked();
  await page.screenshot({ path: 'test-results/people-person-picker.png' });
  await picker.getByRole('button', { name: /Amy/ }).click();
  await expect(picker).not.toBeVisible();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Amy');
  await expect(page.locator('.face-assignment')).toHaveText(['Amy', 'Amy']);
  await view.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Zoe' }).click();
  await view.getByLabel('Name', { exact: true }).fill(' mom ');
  await view.getByRole('button', { name: 'Save name', exact: true }).click();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Mom');
  await expect(page.locator('.picture')).toHaveCount(2);
  await expect(page.locator('.face-corrections')).toHaveAttribute('open', '');
  await expect(page.locator('.face-assignment')).toHaveText(['Mom', 'Mom']);
  await view.getByRole('button', { name: 'Same person? Merge groups', exact: true }).click();
  const merge = page.getByRole('dialog', { name: 'Merge person groups' });
  await expect(merge.locator('.person-card strong')).toHaveText(['Amy']);
  await merge.getByRole('button', { name: /Amy/ }).click();
  await expect(merge).not.toBeVisible();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Amy');
  await expect(page.locator('.picture')).toHaveCount(4);
  await expect(page.locator('.face-corrections')).toHaveAttribute('open', '');
  await expect(page.locator('.face-assignment')).toHaveText(['Amy', 'Amy', 'Amy', 'Amy']);
  await view.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Add a name' }).click();
  await view.getByRole('button', { name: 'Same person? Merge groups', exact: true }).click();
  await expect(merge.locator('.person-card strong')).toHaveText(['Amy']);
  await merge.getByRole('button', { name: /Amy/ }).click();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Amy');
  await expect(page.locator('.picture')).toHaveCount(5);
  await expect(page.locator('.face-corrections')).toHaveAttribute('open', '');
  await expect(page.locator('.face-assignment')).toHaveText(['Amy', 'Amy', 'Amy', 'Amy', 'Amy']);
  const search = page.getByRole('textbox', { name: 'Search images', exact: true });
  await page.getByRole('button', { name: 'Visual search', exact: true }).click();
  await search.fill('Amy');
  const searched = page.waitForResponse(response => response.url().includes('/api/images?') && new URL(response.url()).searchParams.get('q') === 'Amy');
  await search.press('Enter');
  await searched;
  await expect(page.getByRole('heading', { name: 'Search results', exact: true })).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Search options', exact: true })).not.toBeVisible();
  await expect(page.locator('.picture')).toHaveCount(5);
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Amy' }).click();
  await page.screenshot({ path: 'test-results/people-detail.png' });
  for (const width of [320, 375, 414, 768]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width === 375) await page.screenshot({ path: 'test-results/people-mobile.png' });
  }
  await page.setViewportSize({ width: 1280, height: 720 });
  const peopleState = await (await page.request.get('/api/people')).json();
  const amy = peopleState.people.find((person: { name: string }) => person.name === 'Amy');
  execFileSync(PYTHON, ['-c', `
import sqlite3, sys
from pathlib import Path
vector = __import__('array').array('f', [1] + [0] * 127).tobytes()
with sqlite3.connect(Path(sys.argv[1]) / 'library.sqlite') as db:
    db.execute('UPDATE faces SET vector=?', (vector,))
    db.execute('INSERT INTO people VALUES (?,?)', ('e' * 16, ''))
    db.execute('INSERT INTO people VALUES (?,?)', ('f' * 16, ''))
    face = db.execute('SELECT id FROM faces WHERE person=? LIMIT 1', (sys.argv[2],)).fetchone()[0]
    db.execute('UPDATE faces SET person=? WHERE id=?', ('e' * 16, face))
    db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', ('9' * 24, sys.argv[3], 'f' * 16, '[0,0,1,1]', vector, b'crop'))
    # This scenario tests explicit review decisions, rather than automatic grouping.
    db.execute("INSERT INTO face_decisions SELECT id,'confirmed' FROM faces WHERE 1 ON CONFLICT(id) DO UPDATE SET state='confirmed'")
`, directory, amy.id, pictures[5].id]);
  await view.getByRole('button', { name: 'Check again', exact: true }).click();
  await expect(page.locator('.possible-match')).toHaveCount(2);
  await expect(view.getByText('4 photos', { exact: true })).toBeVisible();
  for (const width of [320, 768]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.screenshot({ path: 'test-results/people-possible-matches.png' });
  const possible = page.getByRole('region', { name: 'Possible matches', exact: true });
  await expect(possible.getByRole('button', { name: 'Add selected to Amy', exact: true })).toBeDisabled();
  await page.locator('.possible-match').first().getByRole('button', { name: 'Different person', exact: true }).click();
  await expect(page.locator('.possible-match')).toHaveCount(1);
  await view.getByRole('button', { name: 'Check again', exact: true }).click();
  await expect(page.locator('.possible-match')).toHaveCount(1);
  await possible.getByRole('checkbox').check();
  await possible.getByRole('button', { name: 'Add selected to Amy (1)', exact: true }).click();
  await expect(page.locator('.picture')).toHaveCount(5);
  await expect(possible.getByText('This batch has been reviewed.')).toBeVisible();
  await possible.getByRole('button', { name: 'Show more possible matches', exact: true }).click();
  await expect(possible.getByText('No additional groups to suggest right now.')).toBeVisible();
  await page.screenshot({ path: 'test-results/people-confirmed-matches.png' });
  await view.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Add a name' }).click();
  await view.getByRole('button', { name: 'Same person? Merge groups', exact: true }).click();
  await merge.getByRole('button', { name: /Amy/ }).click();
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('Amy');
  await expect(page.locator('.picture')).toHaveCount(6);
  await page.reload();
  await page.getByRole('button', { name: 'People', exact: true }).click();
  await page.locator('.people-grid .person-card').filter({ hasText: 'Amy' }).click();
  await expect(page.locator('.picture')).toHaveCount(6);
  await page.locator('.people-settings summary').click();
  await view.getByLabel('Clear this library’s face data.').check();
  await view.getByRole('button', { name: 'Clear face data', exact: true }).click();
  await expect(view.getByRole('button', { name: 'Enable People', exact: true })).toBeVisible();
  execFileSync(PYTHON, ['-c', `
import sqlite3, sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]) / 'library.sqlite') as db:
    db.execute('DELETE FROM image_groups WHERE group_id=?', (sys.argv[2],))
`, directory, pictures[0].id]);
  await page.getByRole('button', { name: /^All photos/ }).click();
  await page.unrouteAll({ behavior: 'wait' });
  await expect(page.locator('.picture')).toHaveCount(6);
  await checkPeopleBatch(page);
}
