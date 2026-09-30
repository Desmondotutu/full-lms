/**
 * Theme — UI spec §4: light/dark/system, driven entirely by design tokens.
 *
 * `document.documentElement.dataset.theme` is the single source of truth
 * ("light" | "dark"; absent = light). "System" clears the stored value and
 * follows the OS, live-updating when the OS preference changes. Also keeps
 * <meta name="theme-color"> in sync with the active --bg (spec §4.3).
 */

export type ThemeChoice = 'light' | 'dark' | 'system';

const THEME_STORAGE_KEY = 'app-theme';

let mediaListener: ((e: MediaQueryListEvent) => void) | null = null;

function activeBg(): string {
  return getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
}

function syncMetaThemeColor(): void {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = activeBg() || '#F6F8FB';
}

/** Apply a theme choice ('system' follows the OS, per spec §4.3). */
export function applyTheme(choice: ThemeChoice): void {
  if (mediaListener) {
    window.matchMedia('(prefers-color-scheme: dark)').removeEventListener('change', mediaListener);
    mediaListener = null;
  }

  if (choice === 'system') {
    localStorage.removeItem(THEME_STORAGE_KEY);
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const follow = () => {
      if (mq.matches) document.documentElement.dataset.theme = 'dark';
      else delete document.documentElement.dataset.theme;
      syncMetaThemeColor();
    };
    follow();
    mediaListener = follow;
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', mediaListener);
  } else {
    localStorage.setItem(THEME_STORAGE_KEY, choice);
    document.documentElement.dataset.theme = choice;
    syncMetaThemeColor();
  }
}

/** Read the persisted preference ('system' when absent). */
export function getStoredTheme(): ThemeChoice {
  const v = localStorage.getItem(THEME_STORAGE_KEY);
  return v === 'light' || v === 'dark' ? v : 'system';
}

/** The theme actually rendering right now (system resolved). */
export function resolvedTheme(): 'light' | 'dark' {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

/** Sync the meta tag on first load (anti-flash script already set the attr). */
export function initThemeMeta(): void {
  syncMetaThemeColor();
}
