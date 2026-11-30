/**
 * i18n scaffold — i18next + react-i18next.
 *
 * Language resolution order:
 *   1. ?lang= URL param (shareable localized links, tests)
 *   2. localStorage ('aviato-lang') — the switcher persists here
 *   3. The backend's resolved language from GET /api/i18n/
 *      (user preference → institution default → en), so first paint already
 *      matches what the server will use for emails/API messages.
 *   4. Browser language, then 'en'.
 */
import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import LanguageDetector from 'i18next-browser-languagedetector';

import en from './locales/en/translation.json';
import es from './locales/es/translation.json';
import fr from './locales/fr/translation.json';
import pt from './locales/pt/translation.json';
import ar from './locales/ar/translation.json';

export const SUPPORTED_LANGUAGES = [
  { code: 'en', name: 'English', dir: 'ltr' },
  { code: 'es', name: 'Español', dir: 'ltr' },
  { code: 'fr', name: 'Français', dir: 'ltr' },
  { code: 'pt', name: 'Português', dir: 'ltr' },
  { code: 'ar', name: 'العربية', dir: 'rtl' },
] as const;

const RTL_LANGUAGES = new Set(['ar', 'he', 'fa', 'ur']);

export function languageDir(code: string): 'ltr' | 'rtl' {
  return RTL_LANGUAGES.has(code.split('-')[0]) ? 'rtl' : 'ltr';
}

const LANG_STORAGE_KEY = 'aviato-lang';

export async function resolveInitialLanguage(): Promise<string> {
  const url = new URL(window.location.href);
  const fromUrl = url.searchParams.get('lang');
  if (fromUrl && SUPPORTED_LANGUAGES.some((l) => l.code === fromUrl)) {
    return fromUrl;
  }
  const stored = window.localStorage.getItem(LANG_STORAGE_KEY);
  if (stored && SUPPORTED_LANGUAGES.some((l) => l.code === stored)) {
    return stored;
  }
  try {
    const res = await fetch('/api/i18n/', { credentials: 'same-origin' });
    if (res.ok) {
      const data = await res.json();
      if (data?.language && SUPPORTED_LANGUAGES.some((l) => l.code === data.language)) {
        return data.language;
      }
    }
  } catch {
    // API unavailable — fall through to browser detection
  }
  return 'en';
}

export async function initI18n(): Promise<void> {
  const initial = await resolveInitialLanguage();

  await i18n
    .use(LanguageDetector)
    .use(initReactI18next)
    .init({
      resources: {
        en: { translation: en },
        es: { translation: es },
        fr: { translation: fr },
        pt: { translation: pt },
        ar: { translation: ar },
      },
      lng: initial,
      fallbackLng: 'en',
      interpolation: { escapeValue: false }, // React escapes already
      detection: { order: ['localStorage', 'navigator'], caches: [] },
    });

  // Spec §5.9: the initial document lang/dir must match the resolved locale
  document.documentElement.lang = initial.split('-')[0];
  document.documentElement.dir = languageDir(initial);
}

export async function changeLanguage(code: string): Promise<void> {
  await i18n.changeLanguage(code);
  window.localStorage.setItem(LANG_STORAGE_KEY, code);
  // Persist server-side when signed in; ignore failures (anonymous users)
  try {
    await fetch('/api/auth/language/', {
      method: 'PATCH',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)?.[1] ?? '',
      },
      body: JSON.stringify({ language: code }),
    });
  } catch {
    /* anonymous or offline — localStorage already updated */
  }
}

export default i18n;
