import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';

/**
 * GLOBAL-VIEWS-SPEC §1.5/§1.6 — footer links (Privacy · Terms ·
 * Accessibility) and the persistent `?` help bubble at the inline-end corner.
 */
export function Footer() {
  const { t } = useTranslation();
  const [helpOpen, setHelpOpen] = useState(false);

  return (
    <>
      <footer className="border-t border-neutral-200/70 py-4 px-8">
        <div className="flex flex-col sm:flex-row items-center justify-between gap-2">
          <p className="text-xs text-neutral-400">
            {t('footer.copyright', { year: new Date().getFullYear() })}
          </p>
          <nav aria-label={t('nav.mainNav')} className="flex items-center gap-4">
            <Link to="/privacy" className="text-xs text-neutral-500 hover:text-neutral-800 transition-colors">
              {t('footer.privacy')}
            </Link>
            <span aria-hidden="true" className="text-neutral-300">·</span>
            <Link to="/terms" className="text-xs text-neutral-500 hover:text-neutral-800 transition-colors">
              {t('footer.terms')}
            </Link>
            <span aria-hidden="true" className="text-neutral-300">·</span>
            <Link to="/accessibility" className="text-xs text-neutral-500 hover:text-neutral-800 transition-colors">
              {t('footer.accessibility')}
            </Link>
          </nav>
        </div>
      </footer>

      {/* Help bubble — persistent, bottom inline-end corner */}
      <div className="fixed bottom-4 end-4 z-40">
        {helpOpen && (
          <div
            role="dialog"
            aria-label={t('nav.help')}
            className="absolute bottom-12 end-0 w-72 bg-white border border-neutral-200 rounded-xl shadow-xl p-4"
          >
            <p className="text-sm font-semibold text-neutral-900 mb-1">{t('nav.help')}</p>
            <p className="text-xs text-neutral-500 mb-3">
              Find answers in your institution's help center, or contact the support desk.
            </p>
            <ul className="space-y-1.5 text-sm">
              <li>
                <a
                  href="mailto:support@aviatolms.com"
                  className="text-primary-600 hover:text-primary-700 hover:underline"
                >
                  Contact support
                </a>
              </li>
              <li>
                <a
                  href="https://docs.aviatolms.com/"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-primary-600 hover:text-primary-700 hover:underline"
                >
                  Documentation ↗
                </a>
              </li>
            </ul>
          </div>
        )}
        <button
          onClick={() => setHelpOpen((v) => !v)}
          aria-label={t('nav.help')}
          aria-expanded={helpOpen}
          className="w-11 h-11 rounded-full bg-primary-600 text-white shadow-lg flex items-center justify-center text-lg font-semibold hover:bg-primary-700 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 focus-visible:ring-offset-2"
        >
          {helpOpen ? '✕' : '?'}
        </button>
      </div>
    </>
  );
}
