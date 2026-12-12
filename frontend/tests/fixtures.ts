import { test as base, expect } from '@playwright/test';

/**
 * Shared fixtures inherited by every spec.
 *
 * - Pins the UI language to English so labels match assertions regardless of
 *   the signed-in user's saved preference.
 * - Marks the onboarding tour as already seen for every user id, so the modal
 *   never intercepts pointer events in tests.
 *
 * Both run as automatic fixtures, so specs get them by importing `test` from
 * this module instead of `@playwright/test`.
 */
export const test = base.extend({
  page: async ({ page }, use) => {
    await page.addInitScript(() => {
      try {
        window.localStorage.setItem('aviato-lang', 'en');
      } catch {
        // ignore
      }
      // Pretend the onboarding tour has already been seen for any user id.
      const origGet = Storage.prototype.getItem;
      Storage.prototype.getItem = function (key: string) {
        if (typeof key === 'string' && key.startsWith('aviato.onboarding.seen.')) {
          return '1';
        }
        return origGet.call(this, key);
      };
    });
    await use(page);
  },
});

export { expect };
