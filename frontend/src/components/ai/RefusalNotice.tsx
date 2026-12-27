/**
 * Human rendering of an AI refusal, shared by the AI Operations page and
 * the in-context "Generate with AI" drawer so the two surfaces can never
 * drift: plain-language detail, a next step keyed by the backend code
 * (the code itself is never rendered), a setup link for the
 * not-configured codes, and the model's rejected reply verbatim under a
 * collapsible — "the model got this wrong" is only actionable if you can
 * see what it said.
 */
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import type { Refusal } from '@/api/aiOperations';
import { AI_INFRASTRUCTURE_PATH, refusalGuidanceKey } from './aiRefusal';

const SETUP_CODES = ['no_route', 'no_backend', 'backend_misconfigured'];

export function RefusalNotice({ refusal }: { refusal: Refusal }) {
  const { t } = useTranslation();
  const guidanceKey = refusalGuidanceKey(refusal.code);
  return (
    <div role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-4">
      <p className="text-sm text-amber-900">{refusal.detail}</p>
      {guidanceKey && (
        <p className="mt-1 text-sm text-amber-800">
          {t(guidanceKey)}{' '}
          {SETUP_CODES.includes(refusal.code) && (
            <Link to={AI_INFRASTRUCTURE_PATH} className="font-medium underline">
              {t('aiOps.routes.configureLink')}
            </Link>
          )}
        </p>
      )}
      {refusal.rawResponse && (
        <details
          className="mt-3"
          open={[
            'not_json',
            'truncated_json',
            'empty_reply',
            'missing_keys',
            'wrong_count',
          ].includes(refusal.code)}
        >
          <summary className="cursor-pointer text-xs font-medium text-amber-800">
            {t('aiOps.refusal.modelSaid')}
          </summary>
          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-amber-100 p-3 text-xs text-amber-900">
            {refusal.rawResponse}
          </pre>
        </details>
      )}
    </div>
  );
}
