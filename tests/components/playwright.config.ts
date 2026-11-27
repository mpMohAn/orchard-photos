import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: '.', outputDir: '../../test-results/components', workers: 1, timeout: 30_000, forbidOnly: !!process.env.CI,
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:6006', locale: 'en-US', timezoneId: 'UTC', trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: { command: 'npm run storybook -- --ci --no-open', url: 'http://127.0.0.1:6006', timeout: 120_000, reuseExistingServer: !process.env.CI },
});
