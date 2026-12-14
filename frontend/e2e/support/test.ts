import { test as base, expect } from '@playwright/test'

/**
 * Playwright `test` whose base URL is the stack started by global setup. The
 * stack listens on a port chosen at run time, so the URL reaches the specs
 * through `E2E_BASE_URL` rather than the config file.
 */
export const test = base.extend({
  baseURL: async ({ baseURL }, use) => {
    await use(process.env.E2E_BASE_URL ?? baseURL)
  },
})

export { expect }
