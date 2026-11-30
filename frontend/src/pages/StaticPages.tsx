/**
 * Static policy pages — GLOBAL-VIEWS-SPEC §1.5 footer links must resolve
 * to real content (§4.1 no dead ends). Institution-branded copy arrives with
 * the Customize-Login-Page/branding work; these render the platform defaults.
 */
import { useTranslation } from 'react-i18next';

function PolicyShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="max-w-3xl">
      <h1 className="text-2xl font-bold text-neutral-900 mb-4">{title}</h1>
      <div className="bg-white border border-neutral-200 rounded-lg p-6 space-y-4 text-sm text-neutral-700 [&_h2]:text-base [&_h2]:font-semibold [&_h2]:text-neutral-900 [&_h2]:mt-2">
        {children}
      </div>
    </div>
  );
}

export function PrivacyPolicyPage() {
  const { t } = useTranslation();
  return (
    <PolicyShell title={t('footer.privacy')}>
      <p>
        AviatoLMS processes personal data on behalf of your institution under
        GDPR and FERPA. Your profile information, activity, and academic records
        are stored inside your institution's dedicated database schema.
      </p>
      <h2>Your rights</h2>
      <p>
        You can review consent choices, request a data export, or request
        erasure from Profile → Privacy &amp; your data. Requests are reviewed by
        your institution's administrators and recorded in the audit log.
      </p>
      <h2>Contact</h2>
      <p>
        Privacy questions go to your institution's data protection contact, or
        to <a className="text-primary-600 hover:underline" href="mailto:privacy@aviatolms.com">privacy@aviatolms.com</a>.
      </p>
    </PolicyShell>
  );
}

export function TermsPage() {
  const { t } = useTranslation();
  return (
    <PolicyShell title={t('footer.terms')}>
      <p>
        Use of AviatoLMS is provided by your institution. Course content,
        grades, and user content belong to their authors; platform software is
        licensed to the institution.
      </p>
      <h2>Acceptable use</h2>
      <p>
        Do not share credentials, attempt to access other users' records, or
        disrupt the service. Administrative actions are audit-logged and
        tamper-evident.
      </p>
    </PolicyShell>
  );
}

export function AccessibilityPage() {
  const { t } = useTranslation();
  return (
    <PolicyShell title={t('footer.accessibility')}>
      <p>
        AviatoLMS targets WCAG 2.1 AA: keyboard operability, visible focus,
        contrast-gated theming, semantic landmarks, and localized interfaces
        (EN/FR/ES/PT/AR, including RTL).
      </p>
      <h2>Feedback</h2>
      <p>
        If any part of the platform blocks you, open the <strong>?</strong>{' '}
        help bubble and contact support — accessibility reports are prioritized.
      </p>
    </PolicyShell>
  );
}
