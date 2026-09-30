/**
 * ThemeToggle — spec §4.3 segmented control (radiogroup, arrow-key roving
 * tabindex). Persists to localStorage('app-theme'); System follows the OS
 * live. Announces changes via an aria-live region (spec §4.3, §5.3).
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { applyTheme, getStoredTheme, resolvedTheme, type ThemeChoice } from '@/lib/theme';

const CHOICES: ThemeChoice[] = ['system', 'light', 'dark'];

export function ThemeToggle() {
  const { t } = useTranslation();
  const [choice, setChoice] = useState<ThemeChoice>(() => getStoredTheme());
  const [announcement, setAnnouncement] = useState('');
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  const select = (next: ThemeChoice) => {
    setChoice(next);
    applyTheme(next);
    const resolved = resolvedTheme();
    setAnnouncement(
      t('theme.announce.' + (next === 'system' ? 'system' : resolved), {
        defaultValue:
          next === 'system'
            ? 'Theme set to follow system'
            : resolved === 'dark'
              ? 'Dark theme enabled'
              : 'Light theme enabled',
      }),
    );
  };

  const onKeyDown = (e: React.KeyboardEvent, idx: number) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const dir = e.key === 'ArrowRight' ? 1 : -1;
    const nextIdx = (idx + dir + CHOICES.length) % CHOICES.length;
    const next = CHOICES[nextIdx];
    select(next);
    refs.current[nextIdx]?.focus();
  };

  // Keep the segmented control in sync if the theme is changed elsewhere.
  useEffect(() => {
    const id = window.setInterval(() => setChoice(getStoredTheme()), 800);
    return () => window.clearInterval(id);
  }, []);

  const labels: Record<ThemeChoice, { label: string; icon: string }> = {
    system: { label: t('theme.system', { defaultValue: 'System' }), icon: '🖥' },
    light: { label: t('theme.light', { defaultValue: 'Light' }), icon: '☀' },
    dark: { label: t('theme.dark', { defaultValue: 'Dark' }), icon: '🌙' },
  };

  return (
    <>
      <div
        role="radiogroup"
        aria-label={t('theme.label', { defaultValue: 'Theme' })}
        className="inline-flex rounded-lg border border-neutral-200 overflow-hidden"
      >
        {CHOICES.map((c, idx) => {
          const active = choice === c;
          return (
            <button
              key={c}
              ref={(el) => {
                refs.current[idx] = el;
              }}
              type="button"
              role="radio"
              aria-checked={active}
              tabIndex={active ? 0 : -1}
              onClick={() => select(c)}
              onKeyDown={(e) => onKeyDown(e, idx)}
              className={`px-2.5 py-1.5 text-xs font-medium flex items-center gap-1 transition-colors ${
                active
                  ? 'bg-primary-600 text-white'
                  : 'text-neutral-600 hover:bg-neutral-100'
              }`}
            >
              <span aria-hidden="true">{labels[c].icon}</span>
              <span className="hidden lg:inline">{labels[c].label}</span>
            </button>
          );
        })}
      </div>
      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </>
  );
}
