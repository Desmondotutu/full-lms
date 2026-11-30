/**
 * Flight documents page (Sprint 30 — the pilot's read side).
 *
 * The pilot's list of *published* AI pre-flight briefings and post-flight
 * debriefs, grounded in their own training record. Everything here is
 * read-only on purpose: a briefing the pilot sees has already been approved
 * by a second staff member and published on the review desk (see
 * FlightReviewDesk), so this page offers no lifecycle buttons to get wrong.
 *
 * The backend (`GET /api/ai/flight/briefings|debriefs/?student=me`) scopes
 * every row to the requesting pilot's `target`, so the list is private even
 * though the route itself is open to everyone — instructors pass a student
 * id and the server re-checks they may view that training record.
 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  flightDocumentsApi,
  type FlightDocument,
  type FlightDocumentKind,
} from '@/api/flightDocuments';

const KINDS: { key: FlightDocumentKind; label: string; empty: string }[] = [
  { key: 'briefings', label: 'Pre-flight briefings', empty: 'No published briefings yet. One appears here once your instructor has generated and published one.' },
  { key: 'debriefs', label: 'Post-flight debriefs', empty: 'No published debriefs yet — one is written after a logged flight session has been reviewed.' },
];

function when(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

export default function FlightDocuments() {
  const [tab, setTab] = useState<FlightDocumentKind>('briefings');
  const [selected, setSelected] = useState<FlightDocument | null>(null);

  const documents = useQuery({
    queryKey: ['flight-documents', tab],
    queryFn: async () => (await flightDocumentsApi.documents(tab)).data.items,
  });

  const active = KINDS.find((k) => k.key === tab)!;

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold">Flight briefings &amp; debriefs</h1>
        <p className="mt-1 text-sm text-neutral-600">
          AI-written documents grounded in your training record. Nothing appears here
          until a second staff member has approved and published it, and every document
          is labelled as AI-assisted.
        </p>
      </header>

      <div role="tablist" aria-label="Document type" className="flex gap-2">
        {KINDS.map((kind) => (
          <button
            key={kind.key}
            type="button"
            aria-selected={tab === kind.key}
            role="tab"
            onClick={() => {
              setTab(kind.key);
              setSelected(null);
            }}
            className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
              tab === kind.key
                ? 'bg-primary-50 text-primary-700'
                : 'text-neutral-600 hover:bg-neutral-100'
            }`}
          >
            {kind.label}
          </button>
        ))}
      </div>

      {documents.isLoading ? (
        <p className="text-sm text-neutral-500 animate-pulse">Loading…</p>
      ) : (documents.data ?? []).length === 0 ? (
        <p className="text-sm text-neutral-500">{active.label} — {active.empty}</p>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[2fr_3fr]">
          <table className="h-fit w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs uppercase text-neutral-500">
                <th className="py-2">Document</th>
                <th>Published</th>
              </tr>
            </thead>
            <tbody>
              {(documents.data ?? []).map((doc) => (
                <tr
                  key={doc.id}
                  onClick={() => setSelected(doc)}
                  aria-current={selected?.id === doc.id}
                  className={`cursor-pointer border-b border-neutral-100 hover:bg-neutral-50 ${
                    selected?.id === doc.id ? 'bg-primary-50' : ''
                  }`}
                >
                  <td className="py-2 font-medium">{doc.title}</td>
                  <td className="py-2 text-neutral-500">
                    {when(doc.published_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {selected && (
            <article
              aria-label={selected.title}
              className="rounded-lg border border-neutral-200 bg-white p-5"
            >
              <h2 className="text-lg font-semibold">{selected.title}</h2>
              <dl className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-xs text-neutral-500">
                <div>
                  <dt className="inline font-medium text-neutral-600">Approved by: </dt>
                  <dd className="inline">{selected.approved_by || '—'}</dd>
                </div>
                <div>
                  <dt className="inline font-medium text-neutral-600">Published: </dt>
                  <dd className="inline">{when(selected.published_at)}</dd>
                </div>
                <div>
                  <dt className="inline font-medium text-neutral-600">Model: </dt>
                  <dd className="inline">
                    {selected.model_name || '—'}
                    {selected.provider_name ? ` (${selected.provider_name})` : ''}
                  </dd>
                </div>
              </dl>
              {selected.is_ai_generated && (
                <p className="mt-3 w-fit rounded bg-blue-100 px-2 py-0.5 text-xs text-blue-800">
                  AI-assisted
                </p>
              )}
              <div className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-neutral-800">
                {selected.text}
              </div>
            </article>
          )}
        </div>
      )}
    </div>
  );
}
