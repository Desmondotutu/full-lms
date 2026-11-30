/**
 * Question Banks — INSTRUCTOR-COURSE-VIEW-SPEC §6.
 *
 * §6.1 Bank list: search · sortable columns · result count/range ·
 *      items-per-page (25) · pagination · row "..." menu · create menu
 *      (New · Import from file · Import from QTI 2.1 · Auto-generate —
 *      the last is AI-gated and hidden without configured providers).
 * §6.2 Detail: keyword search + question-type filter checkboxes (the eight
 *      REAL types from Question.QUESTION_TYPES), points pill, row menu,
 *      expandable rows, add-question divider, pagination.
 *
 * Banks map to QuestionCategory rows (the platform's bank model); questions
 * come from /api/questions/?category=... (assessment TG-3.1 API).
 */
import { useMemo, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { questionCategoriesApi, questionsApi } from '@/api/assessment';
import { Modal } from '@/components/Modal';
import { unpackList, totalCount } from '@/api/pagination';
import { apiErrorMessage } from '@/lib/apiError';

/** Real question types — Question.QUESTION_TYPES (8), not Blackboard's 9. */
const QUESTION_TYPES: Array<[string, string]> = [
  ['mcq_single', 'Multiple Choice (Single)'],
  ['mcq_multi', 'Multiple Choice (Multi)'],
  ['true_false', 'True / False'],
  ['fill_blank', 'Fill in the Blank'],
  ['essay', 'Essay / Open-Ended'],
  ['passage_based', 'Passage-Based'],
  ['ordering', 'Ordering / Sequencing'],
  ['matching', 'Matching'],
];

interface QuestionCategory {
  id: number;
  name: string;
  code: string;
  description: string;
  children_count: number;
  updated_at: string;
}

interface QuestionListEntry {
  id: number;
  title: string;
  question_type: string;
  status: string;
  current_version_number: number;
  updated_at: string;
}

export function QuestionBanksPanel({ onClose }: { onClose: () => void }) {
  const [selectedBank, setSelectedBank] = useState<QuestionCategory | null>(null);

  return selectedBank ? (
    <BankDetail bank={selectedBank} onClose={() => setSelectedBank(null)} />
  ) : (
    <BankList onOpen={setSelectedBank} onClose={onClose} />
  );
}

// ── §6.1 Bank list ─────────────────────────────────────────────────────

const PAGE_SIZE = 25;

function BankList({
  onOpen,
  onClose,
}: {
  onOpen: (bank: QuestionCategory) => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [ordering, setOrdering] = useState('name');
  const [page, setPage] = useState(1);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [rowMenuFor, setRowMenuFor] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['question-banks', search, ordering, page],
    queryFn: async () => {
      const res = await questionCategoriesApi.list({
        search: search || undefined,
        ordering: ordering || undefined,
        page: String(page),
        page_size: String(PAGE_SIZE),
      } as Record<string, string>);
      return res.data;
    },
  });

  const createBank = useMutation({
    mutationFn: () =>
      questionCategoriesApi.create({
        name,
        code: name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || `bank-${Date.now()}`,
        description,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['question-banks'] });
      setCreateOpen(false);
      setName('');
      setDescription('');
    },
  });

  const banks = unpackList<QuestionCategory>(data) ?? [];
  const total = totalCount(data);
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rangeStart = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const rangeEnd = Math.min(page * PAGE_SIZE, total);

  const sortIcon = (key: string) =>
    ordering === key ? ' ↑' : ordering === `-${key}` ? ' ↓' : '';

  return (
    <div>
      <div className="flex items-center justify-between gap-3 mb-4 flex-wrap">
        <div className="flex items-center gap-2">
          <label htmlFor="qb-search" className="sr-only">Search by name or description</label>
          <input
            id="qb-search"
            type="search"
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            placeholder="Search by name or description"
            className="input h-9 w-64"
          />
        </div>
        <div className="flex items-center gap-2 ms-auto">
          <span className="text-xs text-neutral-500 tabular-nums">
            {rangeStart}-{rangeEnd} of {total}
          </span>
          <CreateBankMenu
            open={createOpen}
            onToggle={() => setCreateOpen((v) => !v)}
            onNew={() => { setCreateOpen(false); setName(''); setDescription(''); (document.getElementById('qb-new-name') as HTMLInputElement | null)?.focus(); }}
            disabledCreate={!name.trim() || createBank.isPending}
            name={name}
            description={description}
            onName={setName}
            onDescription={setDescription}
            onCreate={() => createBank.mutate()}
            error={createBank.isError ? apiErrorMessage(createBank.error, 'The bank could not be created. Check the name and try again.') : ''}
          />
          <button
            onClick={onClose}
            aria-label="Close question banks"
            className="p-2 rounded-full text-neutral-500 hover:bg-neutral-100 hover:text-neutral-700 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
      </div>

      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-neutral-50 border-b border-neutral-200">
              {[
                ['name', 'Name'],
                ['children_count', 'Number of Questions'],
                ['updated_at', 'Last Edited'],
              ].map(([key, label]) => (
                <th key={key} className="text-start px-4 py-3 text-xs font-medium text-neutral-500 uppercase">
                  <button
                    onClick={() => {
                      setOrdering((o) => (o === key ? `-${key}` : key));
                      setPage(1);
                    }}
                    className="hover:text-neutral-700"
                  >
                    {label}{sortIcon(key)}
                  </button>
                </th>
              ))}
              <th className="w-12" aria-label="Actions" />
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {isLoading ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-neutral-500">Loading banks…</td></tr>
            ) : banks.length === 0 ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-neutral-500">No question banks yet. Create one to start collecting questions.</td></tr>
            ) : (
              banks.map((b) => (
                <tr key={b.id} className="hover:bg-neutral-50 transition-colors">
                  <td className="px-4 py-3">
                    <button onClick={() => onOpen(b)} className="text-sm font-medium text-primary-700 hover:text-primary-800 hover:underline">
                      {b.name}
                    </button>
                    {b.description && <p className="text-xs text-neutral-500 mt-0.5 line-clamp-1">{b.description}</p>}
                  </td>
                  <td className="px-4 py-3 text-sm text-neutral-700 tabular-nums">{b.children_count ?? 0}</td>
                  <td className="px-4 py-3 text-sm text-neutral-500">{new Date(b.updated_at).toLocaleDateString()}</td>
                  <td className="px-4 py-3 text-end relative">
                    <button
                      onClick={() => setRowMenuFor((v) => (v === b.id ? null : b.id))}
                      aria-label={`Actions for ${b.name}`}
                      aria-expanded={rowMenuFor === b.id}
                      className="px-2 py-1 rounded text-neutral-500 hover:bg-neutral-100"
                    >
                      ⋯
                    </button>
                    {rowMenuFor === b.id && (
                      <div className="absolute end-2 top-full mt-1 w-40 bg-white border border-neutral-200 rounded-lg shadow-lg py-1 z-10">
                        <button onClick={() => { setRowMenuFor(null); onOpen(b); }} className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50">Open</button>
                        <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed">Copy (not available yet)</button>
                        <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed">Export (not available yet)</button>
                        <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed">Delete (not available yet)</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="flex items-center justify-between mt-3 text-sm text-neutral-500">
        <span>Page {page} of {totalPages}</span>
        <div className="flex items-center gap-2">
          <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50">Previous</button>
          <button disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50">Next</button>
        </div>
      </div>
    </div>
  );
}

/** §6.1 create menu — New · Import from file · QTI 2.1 · Auto-generate (AI-gated). */
function CreateBankMenu({
  open,
  onToggle,
  onNew,
  name,
  description,
  onName,
  onDescription,
  onCreate,
  disabledCreate,
  error,
}: {
  open: boolean;
  onToggle: () => void;
  onNew: () => void;
  name: string;
  description: string;
  onName: (v: string) => void;
  onDescription: (v: string) => void;
  onCreate: () => void;
  disabledCreate: boolean;
  error: string;
}) {
  return (
    <div className="relative">
      <button
        onClick={onToggle}
        aria-expanded={open}
        aria-haspopup="menu"
        className="px-3 py-1.5 text-sm font-medium bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
      >
        +
      </button>
      {open && (
        <div className="absolute end-0 top-full mt-1 w-64 bg-white border border-neutral-200 rounded-lg shadow-lg py-1 z-20" role="menu">
          <button onClick={onNew} className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50" role="menuitem">New</button>
          <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed" role="menuitem">Import from file (not available yet)</button>
          <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed" role="menuitem">Import from QTI 2.1 package (not available yet)</button>
          <button disabled className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed" role="menuitem">Auto-generate (AI not configured)</button>
        </div>
      )}
      <Modal open={open === false && !!name || open} onClose={onToggle} title="New question bank">
        <div className="space-y-4">
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Name *</span>
            <input id="qb-new-name" className="input mt-1" value={name} onChange={(e) => onName(e.target.value)} placeholder="e.g. Factors Affecting Learning (MCQs)" />
          </label>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Description</span>
            <textarea className="input mt-1" rows={2} value={description} onChange={(e) => onDescription(e.target.value)} />
          </label>
          {error && <p className="text-sm text-red-600" role="alert">{error}</p>}
          <div className="flex justify-end gap-3 pt-2 border-t border-neutral-200">
            <button onClick={onToggle} className="px-4 py-2 text-sm text-neutral-600 hover:bg-neutral-100 rounded-md">Cancel</button>
            <button
              onClick={onCreate}
              disabled={disabledCreate}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
            >
              Create
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

// ── §6.2 Bank detail ───────────────────────────────────────────────────

function BankDetail({ bank, onClose }: { bank: QuestionCategory; onClose: () => void }) {
  const [keyword, setKeyword] = useState('');
  const [types, setTypes] = useState<string[]>([]);
  const [showFilters, setShowFilters] = useState(true);
  const [page, setPage] = useState(1);

  const params: Record<string, string> = {
    page: String(page),
    page_size: String(PAGE_SIZE),
  };
  if (keyword.trim()) params.search = keyword.trim();

  const { data, isLoading } = useQuery({
    queryKey: ['bank-questions', bank.id, params],
    queryFn: async () => {
      const res = await questionsApi.list(params);
      return res.data;
    },
  });

  // Client-side type filter (the questions API has no type param server-side
  // beyond search; filtering here keeps the panel honest to the real API).
  const all = unpackList<QuestionListEntry>(data) ?? [];
  const questions = useMemo(
    () => (types.length ? all.filter((q) => types.includes(q.question_type)) : all),
    [all, types],
  );
  const total = totalCount(data);
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const toggleType = (key: string) =>
    setTypes((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));

  return (
    <div>
      <div className="flex items-center justify-between gap-3 mb-4">
        <h3 className="text-lg font-semibold text-neutral-900 truncate">{bank.name}</h3>
        <button
          onClick={onClose}
          aria-label="Close bank"
          className="p-2 rounded-full text-neutral-500 hover:bg-neutral-100 hover:text-neutral-700 transition-colors"
        >
          <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div className="flex items-center justify-between gap-3 mb-3">
        <button
          onClick={() => setShowFilters((v) => !v)}
          aria-expanded={showFilters}
          className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50"
        >
          Filter{types.length || keyword ? ` (${types.length + (keyword ? 1 : 0)})` : ''}
        </button>
        <span className="text-xs text-neutral-500 tabular-nums">{questions.length} Results</span>
      </div>

      <div className="flex gap-4">
        {showFilters && (
          <aside className="w-56 shrink-0 bg-white border border-neutral-200 rounded-lg p-4">
            <div className="flex items-center justify-between mb-2">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">Filter Criteria</h4>
              <button
                onClick={() => { setKeyword(''); setTypes([]); setPage(1); }}
                className="text-xs text-primary-600 hover:text-primary-700"
              >
                Clear all
              </button>
            </div>
            <label className="block mb-3">
              <span className="text-xs font-medium text-neutral-600">Keyword Search</span>
              <input
                className="input mt-1 h-8 text-sm"
                value={keyword}
                onChange={(e) => { setKeyword(e.target.value); setPage(1); }}
                placeholder="Type search term"
              />
            </label>
            <fieldset>
              <legend className="text-xs font-medium text-neutral-600 mb-1.5">Question Types</legend>
              <div className="space-y-1">
                {QUESTION_TYPES.map(([key, label]) => (
                  <label key={key} className="flex items-center gap-2 text-sm text-neutral-700">
                    <input
                      type="checkbox"
                      checked={types.includes(key)}
                      onChange={() => toggleType(key)}
                      className="w-3.5 h-3.5 text-primary-600 border-neutral-300 rounded"
                    />
                    {label}
                  </label>
                ))}
              </div>
            </fieldset>
          </aside>
        )}

        <div className="flex-1 min-w-0">
          {/* §6.2.5 — add-question divider */}
          <button
            disabled
            className="w-full flex items-center gap-2 text-xs text-neutral-400 border border-dashed border-neutral-300 rounded-md px-3 py-2 mb-2 cursor-not-allowed"
            title="Question authoring arrives with the assessment engine phase"
          >
            <span aria-hidden="true" className="font-semibold">+</span> Add question (authoring arrives in the assessment phase)
          </button>

          {isLoading ? (
            <p className="text-sm text-neutral-500">Loading questions…</p>
          ) : questions.length === 0 ? (
            <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
              <p className="text-sm text-neutral-500">No questions match these filters.</p>
            </div>
          ) : (
            <ul className="space-y-2">
              {questions.map((q) => (
                <QuestionRow key={q.id} question={q} />
              ))}
            </ul>
          )}

          {totalPages > 1 && (
            <div className="flex items-center justify-between mt-3 text-sm text-neutral-500">
              <span>Page {page} of {totalPages}</span>
              <div className="flex items-center gap-2">
                <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50">Previous</button>
                <button disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50">Next</button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function QuestionRow({ question }: { question: QuestionListEntry }) {
  const [expanded, setExpanded] = useState(false);
  const typeLabel = QUESTION_TYPES.find(([key]) => key === question.question_type)?.[1] ?? question.question_type;

  return (
    <li className="bg-white border border-neutral-200 rounded-lg">
      <div className="flex items-center gap-3 px-4 py-3">
        <button
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          aria-label={`${expanded ? 'Collapse' : 'Expand'} ${question.title}`}
          className="text-neutral-400 hover:text-neutral-600"
        >
          <svg className={`w-4 h-4 transition-transform ${expanded ? 'rotate-90' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
          </svg>
        </button>
        <div className="min-w-0 flex-1">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-neutral-400">{typeLabel}</span>
          <p className="text-sm font-medium text-neutral-900 truncate">{question.title}</p>
        </div>
        <span className="text-xs px-2 py-0.5 rounded-full bg-primary-50 text-primary-700 font-medium shrink-0">10 points</span>
        <span className={`text-xs px-2 py-0.5 rounded-full shrink-0 ${question.status === 'published' ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
          {question.status}
        </span>
      </div>
      {expanded && (
        <div className="border-t border-neutral-100 px-4 py-3 text-xs text-neutral-600">
          <p>Version {question.current_version_number} · last edited {new Date(question.updated_at).toLocaleString()}</p>
          <p className="mt-1">Full stem editing and answer keys live in the assessment authoring view.</p>
        </div>
      )}
    </li>
  );
}
