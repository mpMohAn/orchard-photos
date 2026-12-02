import { defineConfig, devices } from '@playwright/test';
import { PORT } from '../ui/playwright.config';

export default defineConfig({
  testDir: '.', outputDir: '../../test-results/workflows', globalSetup: '../ui/server.ts', workers: 1,
  timeout: 60_000, expect: { timeout: 10_000 }, forbidOnly: !!process.env.CI,
  use: { ...devices['Desktop Chrome'], baseURL: `http://127.0.0.1:${PORT}`, trace: 'retain-on-failure', screenshot: 'only-on-failure' },
});
