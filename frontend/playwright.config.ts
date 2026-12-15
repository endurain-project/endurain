import { defineConfig, devices } from '@playwright/test'

/**
 * End-to-end suite against the real Docker image. `e2e/global-setup.ts` starts
 * the stack on a free port and completes first-run onboarding; the base URL it
 * chooses reaches the specs through `E2E_BASE_URL` (see `e2e/support/test.ts`).
 */
export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  globalSetup: './e2e/global-setup.ts',
  // The suite shares one server, and every spec creates its own users and data.
  fullyParallel: true,
  workers: process.env.CI ? 2 : undefined,
  retries: process.env.CI ? 1 : 0,
  forbidOnly: !!process.env.CI,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : [['list']],
  use: {
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
