import { test, expect } from '@playwright/test';
import { request } from '../../web/src/types';

for (const scenario of ['abort', 'unreadable', 'http-error', 'json-error'] as const) {
  test(`request handles ${scenario} response bodies`, async () => {
    const original = globalThis.fetch;
    const failure = scenario === 'abort' ? new DOMException('Canceled body', 'AbortError') : new SyntaxError('Invalid JSON');
    globalThis.fetch = async () => ({
      ok: scenario === 'abort' || scenario === 'unreadable',
      json: async () => { if (scenario === 'json-error') return { error: 'Generated service failure' }; throw failure; },
    }) as Response;
    try {
      if (scenario === 'abort') await expect(request('/api/timeline')).rejects.toBe(failure);
      else await expect(request('/api/timeline')).rejects.toThrow(scenario === 'unreadable' ? 'unreadable response' : scenario === 'json-error' ? 'Generated service failure' : 'could not be reached');
    } finally { globalThis.fetch = original; }
  });
}

test('aborted timeline body cannot blank the gallery', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(() => {
    const original = window.fetch;
    let intercepted = false;
    window.fetch = async (...args) => {
      const response = await original(...args);
      if (!intercepted && String(args[0]).startsWith('/api/timeline?')) {
        intercepted = true;
        response.json = async () => { Reflect.set(window, 'timelineBodyAborted', true); throw new DOMException('Canceled while reading timeline body', 'AbortError'); };
      }
      return response;
    };
  });
  await page.goto('/');
  await expect.poll(() => page.evaluate(() => Reflect.get(window, 'timelineBodyAborted'))).toBe(true);
  await expect(page.locator('.picture').first()).toBeVisible();
  await expect(page.locator('.library-meta > p')).toContainText('images');
  expect(errors).toEqual([]);
});
