/**
 * LanguageSwitcher — spec §6.19: lists languages in their native names,
 * persists to profile + localStorage, updates `lang`/`dir` on <html> at
 * runtime, announces the change via a live region (spec §5.3).
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { changeLanguage, SUPPORTED_LANGUAGES } from '@/i18n';

const RTL_LANGUAGES = new Set(['ar', 'he', 'fa', 'ur']);

export function LanguageSwitcher({ variant = 'select' }: { variant?: 'select' | 'buttons' }) {
  const { i18n, t } = useTranslation();
  const [announcement, setAnnouncement] = useState('');

  // Spec §5.9: keep <html lang> AND <html dir> in sync with the UI language
  useEffect(() => {
    const lang = i18n.language.split('-')[0];
    document.documentElement.lang = lang;
    document.documentElement.dir = RTL_LANGUAGES.has(lang) ? 'rtl' : 'ltr';
  }, [i18n.language]);

  const pick = async (code: string) => {
    if (code === i18n.language) return;
    await changeLanguage(code);
    const name = SUPPORTED_LANGUAGES.find((l) => l.code === code)?.name ?? code;
    setAnnouncement(t('language.changed') + ' — ' + name);
  };

  if (variant === 'buttons') {
    return (
      <div
        className="flex items-center justify-center gap-1 mt-6"
        role="group"
        aria-label={t('language.label')}
      >
        {SUPPORTED_LANGUAGES.map((l) => (
          <button
            key={l.code}
            type="button"
            onClick={() => pick(l.code)}
            aria-pressed={i18n.language === l.code}
            className={`px-3 py-1 text-xs rounded-md border transition-colors ${
              i18n.language === l.code
                ? 'bg-primary-50 text-primary-700 border-primary-200 font-medium'
                : 'text-neutral-500 border-neutral-200 hover:bg-neutral-50'
            }`}
          >
            {l.name}
          </button>
        ))}
        <div aria-live="polite" className="sr-only">
          {announcement}
        </div>
      </div>
    );
  }

  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="sr-only">{t('language.label')}</span>
      <svg aria-hidden="true" className="w-4 h-4 text-neutral-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <circle cx="12" cy="12" r="10" />
        <path d="M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
      </svg>
      <select
        value={i18n.language.split('-')[0]}
        onChange={(e) => pick(e.target.value)}
        aria-label={t('language.label')}
        className="text-sm border border-neutral-200 rounded-md px-2 py-1 bg-white text-neutral-700 hover:bg-neutral-50"
      >
        {SUPPORTED_LANGUAGES.map((l) => (
          <option key={l.code} value={l.code}>{l.name}</option>
        ))}
      </select>
      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </label>
  );
}
