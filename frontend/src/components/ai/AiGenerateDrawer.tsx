/**
 * "Generate with AI" in context (Blackboard-style entry points):
 *
 * - `mode="course"` from the course Content tab — generates a whole-course
 *   structure draft (modules + an overview each) for this course. It is
 *   deliberately not per-module content generation; the copy says so.
 * - `mode="assessment"` from the question bank / Tests tab — generates
 *   draft questions into a chosen bank category (`category_id` is always
 *   sent, because without it publish is status-only and creates nothing).
 *
 * Governance is the existing AI draft approval gate, stated in the
 * drawer: generating only creates a draft, the requester reviews/edits
 * it, submits it for review, approves it (self-approval allowed —
 * Desmondo's ruling, 27 Dec 2026; a colleague may also approve from the
 * AI Operations desk), and only then publishes, which is what creates
 * the modules / draft questions. Nothing reaches students before
 * publish. The approval desk in AI Operations remains linked at all
 * times.
 *
 * Availability is prechecked with model-options: an empty option list
 * means the feature is not routed, so generation is disabled up front
 * with a setup message instead of a generate-then-refuse round trip.
 * Refusals still render humanely via the shared RefusalNotice.
 *
 * Staff-only by construction: callers render the entry button only where
 * editing is already gated (canEdit / isStaff); the drawer assumes staff.
 * Mount it only while open so each opening starts from fresh state.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  aiOperationsApi,
  asRefusal,
  type Draft,
  type GenerationResult,
  type Refusal,
} from '@/api/aiOperations';
import { questionCategoriesApi } from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { OfferingPicker } from '@/components/OfferingPicker';
import { useToast } from '@/hooks/useToast';
import type { QuestionCategory } from '@/types/assessment';
import { RefusalNotice } from './RefusalNotice';
import { AI_INFRASTRUCTURE_PATH, AI_OPERATIONS_PATH } from './aiRefusal';

export type AiGenerateMode = 'course' | 'assessment';

export interface AiGenerateDrawerProps {
  open: boolean;
  onClose: () => void;
  mode: AiGenerateMode;
  /** Preselected offering; when absent the drawer shows the picker. */
  initialOfferingId?: number | null;
  /**
   * Course mode: this course's offerings, labelled. When given, the
   * offering choice is limited to them so "into this course" stays true.
   */
  courseOfferings?: Array<{ id: number; label: string }>;
  courseId?: number;
  /** Assessment mode: preselected target bank (category). */
  initialCategoryId?: number | null;
  initialCategoryName?: string;
  /** Reopen an existing draft (e.g. already approved → Publish enabled). */
  initialDraft?: Draft | null;
  onPublished?: (draft: Draft) => void;
}

const FEATURES: Record<AiGenerateMode, string> = {
  course: 'course_design',
  assessment: 'assessment_generation',
};

const BLOOM_LEVELS = ['remember', 'understand', 'apply', 'analyse', 'evaluate', 'create'];
const DIFFICULTIES = ['introductory', 'intermediate', 'advanced'];
const KINDS = ['multiple_choice', 'short_answer', 'long_answer', 'problem'];

// ── Draft-body reading (body is a free-form record from the model) ──────

type BodyRecord = Record<string, unknown>;

function asRecord(value: unknown): BodyRecord {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as BodyRecord)
    : {};
}

function asRecords(value: unknown): BodyRecord[] {
  return Array.isArray(value) ? value.map(asRecord) : [];
}

function asText(value: unknown): string {
  return typeof value === 'string' ? value : value == null ? '' : String(value);
}

function money(value: string | number): string {
  const n = Number(value ?? 0);
  return `$${(Number.isNaN(n) ? 0 : n).toFixed(2)}`;
}

const inputClass = 'input mt-1 w-full text-sm';
const labelClass = 'block text-xs font-medium text-neutral-700';
const primaryBtn =
  'rounded bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-800 disabled:opacity-50';
const secondaryBtn =
  'rounded border border-neutral-300 bg-white px-3 py-1.5 text-sm font-medium text-neutral-700 hover:bg-neutral-100 disabled:opacity-50';

export function AiGenerateDrawer({
  open,
  onClose,
  mode,
  initialOfferingId,
  courseOfferings,
  courseId,
  initialCategoryId,
  initialCategoryName,
  initialDraft,
  onPublished,
}: AiGenerateDrawerProps) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const isCourse = mode === 'course';

  const [offeringId, setOfferingId] = useState<number | null>(
    initialOfferingId ?? courseOfferings?.[0]?.id ?? null,
  );
  const [brief, setBrief] = useState('');
  const [weeks, setWeeks] = useState(6);
  const [title, setTitle] = useState('');
  const [outcomesText, setOutcomesText] = useState('');
  const [count, setCount] = useState(5);
  const [difficulty, setDifficulty] = useState('intermediate');
  const [bloom, setBloom] = useState<string[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [categoryId, setCategoryId] = useState<number | null>(
    initialCategoryId ?? null,
  );

  const [draft, setDraft] = useState<Draft | null>(initialDraft ?? null);
  const [meta, setMeta] = useState<Omit<GenerationResult, 'draft'> | null>(null);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Editable copy of the assessment questions; edits/deletes land here and
  // are saved through reviseDraft (a new draft version), never in place.
  const [editedQuestions, setEditedQuestions] = useState<BodyRecord[]>(
    () => asRecords(asRecord(initialDraft?.body).questions),
  );
  const [editsDirty, setEditsDirty] = useState(false);
  const [editingIndex, setEditingIndex] = useState<number | null>(null);

  const feature = FEATURES[mode];
  const models = useQuery({
    queryKey: ['ai-model-options', feature],
    queryFn: async () =>
      (await aiOperationsApi.modelOptions(feature, 2000)).data.options,
    enabled: open,
  });
  const modelOptions = models.data ?? [];
  const recommended =
    modelOptions.find((option) => option.recommended) ?? modelOptions[0];
  // Only a loaded, empty answer means "not set up" (Part A rule): while
  // loading generation waits; if the precheck itself failed, the button
  // stays usable and the server's humanised refusal is the authority.
  const notConfigured = models.isSuccess && modelOptions.length === 0;

  const banks = useQuery({
    queryKey: ['question-banks', 'ai-generate'],
    queryFn: async () =>
      unpackList(
        (
          await questionCategoriesApi.list({
            ordering: 'name',
            page_size: '100',
          })
        ).data,
      ) as QuestionCategory[],
    enabled: open && !isCourse,
  });
  const bankOptions = banks.data ?? [];

  // With exactly one bank there is nothing to choose — preselect it
  // instead of making the instructor open the dropdown (whose mouse
  // selection also proved flaky in the drawer).
  const onlyBankId = bankOptions.length === 1 ? bankOptions[0].id : null;
  useEffect(() => {
    if (categoryId === null && onlyBankId !== null) {
      setCategoryId(onlyBankId);
    }
  }, [categoryId, onlyBankId]);

  const outcomes = outcomesText
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

  const missingHint = notConfigured
    ? null
    : offeringId === null
      ? t('aiGenerate.needOffering')
      : isCourse && !brief.trim()
        ? t('aiGenerate.needBrief')
        : !isCourse && outcomes.length === 0
          ? t('aiGenerate.needOutcomes')
          : !isCourse && categoryId === null
            ? t('aiGenerate.needBank')
            : null;

  const canGenerate =
    !notConfigured &&
    !models.isLoading &&
    offeringId !== null &&
    (isCourse
      ? brief.trim().length > 0 && weeks >= 1 && weeks <= 20
      : outcomes.length > 0 &&
        categoryId !== null &&
        count >= 1 &&
        count <= 50);

  const fail = (error: unknown) => {
    const parsed = asRefusal(error);
    setRefusal(parsed);
    toast(parsed.detail, 'error');
  };

  const adoptDraft = (next: Draft) => {
    setDraft(next);
    setEditedQuestions(asRecords(asRecord(next.body).questions));
    setEditsDirty(false);
    setEditingIndex(null);
  };

  const generate = useMutation({
    mutationFn: async (): Promise<GenerationResult> => {
      if (offeringId === null) throw new Error('No course selected.');
      if (isCourse) {
        return (
          await aiOperationsApi.designCourse(offeringId, brief.trim(), weeks, title)
        ).data;
      }
      return (
        await aiOperationsApi.generateAssessment({
          course_offering: offeringId,
          outcomes,
          count,
          difficulty,
          bloom_levels: bloom.length ? bloom : undefined,
          kinds: kinds.length ? kinds : undefined,
          // Always sent: without it publish creates nothing.
          category_id: categoryId ?? undefined,
        })
      ).data;
    },
    onSuccess: (result) => {
      setRefusal(null);
      setNotice(null);
      setMeta({
        model_name: result.model_name,
        provider: result.provider,
        degraded: result.degraded,
        estimated_cost_usd: result.estimated_cost_usd,
      });
      adoptDraft(result.draft);
      queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
      if (result.degraded) toast(t('aiGenerate.degraded'), 'info');
    },
    onError: fail,
  });

  /** Save question edits/deletes as a new draft version via revise. */
  const reviseWithEdits = async (current: Draft): Promise<Draft> => {
    const body = { ...asRecord(current.body), questions: editedQuestions };
    return (await aiOperationsApi.reviseDraft(current.id, body)).data;
  };

  const saveEdits = useMutation({
    mutationFn: async () => {
      if (!draft) throw new Error('No draft.');
      return reviseWithEdits(draft);
    },
    onSuccess: (next) => {
      setRefusal(null);
      adoptDraft(next);
      setNotice(t('aiGenerate.editsSaved'));
      queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
    },
    onError: fail,
  });

  const submit = useMutation({
    mutationFn: async () => {
      if (!draft) throw new Error('No draft.');
      // Unsaved edits are saved (revise) first so review sees them.
      const current = editsDirty ? await reviseWithEdits(draft) : draft;
      return (await aiOperationsApi.submitDraft(current.id)).data;
    },
    onSuccess: (next) => {
      setRefusal(null);
      adoptDraft(next);
      setNotice(t('aiGenerate.submitted'));
      toast(t('aiGenerate.submitted'), 'success');
      queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
    },
    onError: fail,
  });

  const approve = useMutation({
    mutationFn: async () => {
      if (!draft) throw new Error('No draft.');
      return (await aiOperationsApi.approveDraft(draft.id)).data;
    },
    onSuccess: (next) => {
      setRefusal(null);
      adoptDraft(next);
      setNotice(t('aiGenerate.approvedNotice'));
      toast(t('aiGenerate.approvedNotice'), 'success');
      queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
    },
    onError: fail,
  });

  const refresh = useMutation({
    mutationFn: async () => {
      if (!draft) throw new Error('No draft.');
      return (await aiOperationsApi.draft(draft.id)).data;
    },
    onSuccess: (next) => {
      setRefusal(null);
      if (!editsDirty) adoptDraft(next);
      else setDraft(next);
      if (next.status === 'approved') setNotice(t('aiGenerate.approvedReady'));
    },
    onError: fail,
  });

  const publish = useMutation({
    mutationFn: async () => {
      if (!draft) throw new Error('No draft.');
      return (await aiOperationsApi.publishDraft(draft.id)).data;
    },
    onSuccess: (next) => {
      setRefusal(null);
      adoptDraft(next);
      setNotice(publishedMessage(next));
      toast(publishedMessage(next), 'success');
      queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
      if (isCourse) {
        queryClient.invalidateQueries({ queryKey: ['modules'] });
        if (courseId) {
          queryClient.invalidateQueries({ queryKey: ['modules', courseId] });
        }
        queryClient.invalidateQueries({ queryKey: ['content-items'] });
      } else {
        queryClient.invalidateQueries({ queryKey: ['questions'] });
        queryClient.invalidateQueries({ queryKey: ['question-banks'] });
      }
      onPublished?.(next);
    },
    onError: fail,
  });

  const busy =
    generate.isPending ||
    saveEdits.isPending ||
    submit.isPending ||
    approve.isPending ||
    refresh.isPending ||
    publish.isPending;

  function publishedMessage(published: Draft): string {
    const materialised = asRecord(asRecord(published.target).materialised);
    if (isCourse) {
      const moduleIds = materialised.module_ids;
      return Array.isArray(moduleIds)
        ? t('aiGenerate.publishedCourse', { count: moduleIds.length })
        : t('aiGenerate.publishedGeneric');
    }
    const questionIds = materialised.question_ids;
    return Array.isArray(questionIds)
      ? t('aiGenerate.publishedQuestions', { count: questionIds.length })
      : t('aiGenerate.publishedGeneric');
  }

  const statusLabel = (status: Draft['status']): string => {
    switch (status) {
      case 'in_review':
        return t('aiGenerate.status.inReview');
      case 'approved':
        return t('aiGenerate.status.approved');
      case 'published':
        return t('aiGenerate.status.published');
      case 'rejected':
        return t('aiGenerate.status.rejected');
      default:
        return t('aiGenerate.status.draft');
    }
  };

  const difficultyLabel = (value: string): string => {
    switch (value) {
      case 'introductory':
        return t('aiGenerate.difficulty.introductory');
      case 'advanced':
        return t('aiGenerate.difficulty.advanced');
      default:
        return t('aiGenerate.difficulty.intermediate');
    }
  };

  const bloomLabel = (value: string): string => {
    switch (value) {
      case 'remember':
        return t('aiGenerate.bloom.remember');
      case 'understand':
        return t('aiGenerate.bloom.understand');
      case 'apply':
        return t('aiGenerate.bloom.apply');
      case 'analyse':
        return t('aiGenerate.bloom.analyse');
      case 'evaluate':
        return t('aiGenerate.bloom.evaluate');
      case 'create':
        return t('aiGenerate.bloom.create');
      default:
        return value;
    }
  };

  const kindLabel = (value: string): string => {
    switch (value) {
      case 'multiple_choice':
        return t('aiGenerate.kind.multipleChoice');
      case 'short_answer':
        return t('aiGenerate.kind.shortAnswer');
      case 'long_answer':
        return t('aiGenerate.kind.longAnswer');
      case 'problem':
        return t('aiGenerate.kind.problem');
      default:
        return value;
    }
  };

  const toggleIn = (
    list: string[],
    setList: (next: string[]) => void,
    value: string,
  ) =>
    setList(
      list.includes(value)
        ? list.filter((item) => item !== value)
        : [...list, value],
    );

  const chipRow = (
    values: string[],
    selected: string[],
    setSelected: (next: string[]) => void,
    label: (value: string) => string,
  ) => (
    <div className="mt-1 flex flex-wrap gap-2">
      {values.map((value) => {
        const on = selected.includes(value);
        return (
          <label
            key={value}
            className={`cursor-pointer rounded border px-2 py-1 text-xs ${
              on
                ? 'border-indigo-500 bg-indigo-50 text-indigo-800'
                : 'border-neutral-300 text-neutral-700'
            }`}
          >
            <input
              type="checkbox"
              className="sr-only"
              checked={on}
              onChange={() => toggleIn(selected, setSelected, value)}
            />
            {label(value)}
          </label>
        );
      })}
    </div>
  );

  const updateQuestion = (index: number, patch: BodyRecord) => {
    setEditedQuestions((current) =>
      current.map((question, i) =>
        i === index ? { ...question, ...patch } : question,
      ),
    );
    setEditsDirty(true);
  };

  const body = asRecord(draft?.body);
  const courseOutcomes = asRecords(body.outcomes);
  const courseModules = asRecords(body.modules);
  const rubricCriteria = asRecords(asRecord(body.rubric).criteria);
  const editable = draft?.status === 'draft';

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title={isCourse ? t('aiGenerate.courseTitle') : t('aiGenerate.assessmentTitle')}
    >
      <div className="space-y-4">
        <div className="space-y-2">
          <p className="text-sm text-neutral-700">
            {isCourse ? t('aiGenerate.courseIntro') : t('aiGenerate.assessmentIntro')}
          </p>
          <p className="rounded-lg border border-indigo-200 bg-indigo-50 p-3 text-sm text-indigo-900">
            {t('aiGenerate.governance')}{' '}
            {isCourse
              ? t('aiGenerate.governancePublishCourse')
              : t('aiGenerate.governancePublishAssessment')}
          </p>
        </div>

        {/* ── Availability precheck ── */}
        {models.isLoading ? (
          <p className="text-sm text-neutral-500">{t('aiGenerate.modelLoading')}</p>
        ) : notConfigured ? (
          <div className="rounded-lg border border-dashed border-neutral-300 bg-neutral-50 p-4">
            <p className="text-sm font-medium text-neutral-800">
              {t('aiGenerate.setupTitle')}
            </p>
            <p className="mt-1 text-sm text-neutral-600">{t('aiGenerate.setupBody')}</p>
            <Link
              to={AI_INFRASTRUCTURE_PATH}
              className="mt-2 inline-block text-sm font-medium text-indigo-700 underline"
            >
              {t('aiOps.routes.configureLink')}
            </Link>
          </div>
        ) : models.isError ? (
          <p className="text-sm text-red-700">
            {t('aiGenerate.modelError')}{' '}
            <button
              type="button"
              className="font-medium underline"
              onClick={() => models.refetch()}
            >
              {t('common.retry')}
            </button>
          </p>
        ) : recommended ? (
          <p className="text-xs text-neutral-500">
            {t('aiGenerate.modelRecommended', {
              model: recommended.display_name,
              provider: recommended.provider,
              cost: money(recommended.estimated_cost_usd),
            })}
          </p>
        ) : null}

        {/* ── Form ── */}
        <div className="space-y-3">
          {isCourse && courseOfferings && courseOfferings.length > 0 ? (
            <label className={labelClass}>
              {t('aiOps.picker.label')}
              <select
                value={offeringId ?? ''}
                onChange={(e) =>
                  setOfferingId(e.target.value ? Number(e.target.value) : null)
                }
                className={inputClass}
              >
                <option value="">{t('aiOps.picker.placeholder')}</option>
                {courseOfferings.map((offering) => (
                  <option key={offering.id} value={offering.id}>
                    {offering.label}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <>
              {isCourse && (
                <p className="text-xs text-neutral-500">
                  {t('aiGenerate.courseNoOffering')}
                </p>
              )}
              <OfferingPicker
                value={offeringId}
                onChange={setOfferingId}
                scope="teach"
              />
            </>
          )}

          {isCourse ? (
            <>
              <label className={labelClass}>
                {t('aiGenerate.titleOptional')}
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className={inputClass}
                />
              </label>
              <label className={labelClass}>
                {t('aiGenerate.brief')}
                <textarea
                  value={brief}
                  onChange={(e) => setBrief(e.target.value)}
                  rows={4}
                  placeholder={t('aiGenerate.briefPlaceholder')}
                  className={inputClass}
                />
              </label>
              <label className={`${labelClass} max-w-[12rem]`}>
                {t('aiGenerate.weeks')}
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={weeks}
                  onChange={(e) => setWeeks(Number(e.target.value))}
                  className={inputClass}
                />
              </label>
            </>
          ) : (
            <>
              <label className={labelClass}>
                {t('aiGenerate.targetBank')}
                <select
                  value={categoryId ?? ''}
                  disabled={banks.isLoading || bankOptions.length === 0}
                  onChange={(e) =>
                    setCategoryId(e.target.value ? Number(e.target.value) : null)
                  }
                  className={`${inputClass} disabled:opacity-50`}
                >
                  <option value="">
                    {banks.isLoading
                      ? t('aiGenerate.banksLoading')
                      : (initialCategoryName ??
                        t('aiGenerate.targetBankPlaceholder'))}
                  </option>
                  {bankOptions.map((bank) => (
                    <option key={bank.id} value={bank.id}>
                      {bank.name}
                    </option>
                  ))}
                </select>
              </label>
              {banks.isError ? (
                <p className="text-sm text-red-700">
                  {t('aiGenerate.banksError')}{' '}
                  <button
                    type="button"
                    className="font-medium underline"
                    onClick={() => banks.refetch()}
                  >
                    {t('common.retry')}
                  </button>
                </p>
              ) : banks.isSuccess && bankOptions.length === 0 ? (
                <p className="text-sm text-neutral-500">{t('aiGenerate.noBanks')}</p>
              ) : null}

              <label className={labelClass}>
                {t('aiGenerate.outcomes')}
                <textarea
                  value={outcomesText}
                  onChange={(e) => setOutcomesText(e.target.value)}
                  rows={4}
                  placeholder={t('aiGenerate.outcomesPlaceholder')}
                  className={inputClass}
                />
              </label>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className={labelClass}>
                  {t('aiGenerate.count')}
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={count}
                    onChange={(e) => setCount(Number(e.target.value))}
                    className={inputClass}
                  />
                </label>
                <label className={labelClass}>
                  {t('aiGenerate.difficultyLabel')}
                  <select
                    value={difficulty}
                    onChange={(e) => setDifficulty(e.target.value)}
                    className={inputClass}
                  >
                    {DIFFICULTIES.map((value) => (
                      <option key={value} value={value}>
                        {difficultyLabel(value)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <fieldset>
                <legend className={labelClass}>{t('aiGenerate.bloomLabel')}</legend>
                <p className="text-xs text-neutral-500">{t('aiGenerate.bloomHint')}</p>
                {chipRow(BLOOM_LEVELS, bloom, setBloom, bloomLabel)}
              </fieldset>
              <fieldset>
                <legend className={labelClass}>{t('aiGenerate.kindsLabel')}</legend>
                <p className="text-xs text-neutral-500">{t('aiGenerate.kindsHint')}</p>
                {chipRow(KINDS, kinds, setKinds, kindLabel)}
              </fieldset>
            </>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!canGenerate || busy}
              onClick={() => generate.mutate()}
              className={primaryBtn}
            >
              {generate.isPending
                ? t('aiGenerate.generating')
                : draft
                  ? t('aiGenerate.generateAgain')
                  : t('aiGenerate.generate')}
            </button>
            {missingHint && (
              <span className="text-xs text-neutral-500">{missingHint}</span>
            )}
          </div>
        </div>

        {refusal && <RefusalNotice refusal={refusal} />}
        {notice && (
          <p
            role="status"
            className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-900"
          >
            {notice}
          </p>
        )}

        {/* ── Preview + approval-gate actions ── */}
        {draft && (
          <section className="space-y-3 border-t border-neutral-200 pt-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="text-sm font-semibold text-neutral-900">
                {isCourse
                  ? t('aiGenerate.previewCourse')
                  : t('aiGenerate.previewQuestions', {
                      count: editedQuestions.length,
                    })}
              </h3>
              <span className="text-xs text-neutral-500">
                {t('aiGenerate.draftMeta', {
                  version: draft.version,
                  status: statusLabel(draft.status),
                })}
              </span>
            </div>
            {meta && (
              <p className="text-xs text-neutral-500">
                {t('aiGenerate.generatedMeta', {
                  model: meta.model_name,
                  provider: meta.provider,
                  cost: money(meta.estimated_cost_usd),
                })}
                {meta.degraded ? ` ${t('aiGenerate.degraded')}` : ''}
              </p>
            )}
            {draft.title && (
              <p className="text-sm font-medium text-neutral-900">{draft.title}</p>
            )}

            {isCourse ? (
              <div className="space-y-3">
                {asText(body.summary) && (
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                      {t('aiGenerate.summary')}
                    </h4>
                    <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-700">
                      {asText(body.summary)}
                    </p>
                  </div>
                )}
                {courseOutcomes.length > 0 && (
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                      {t('aiGenerate.outcomesHeading')}
                    </h4>
                    <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-neutral-700">
                      {courseOutcomes.map((outcome, i) => (
                        <li key={i}>
                          {asText(outcome.text)}
                          {asText(outcome.bloom) && (
                            <span className="ml-2 rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-600">
                              {bloomLabel(asText(outcome.bloom))}
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {courseModules.length > 0 && (
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                      {t('aiGenerate.modulesHeading')}
                    </h4>
                    <ol className="mt-1 space-y-2">
                      {courseModules.map((module, i) => (
                        <li
                          key={i}
                          className="rounded border border-neutral-200 bg-white p-3"
                        >
                          <p className="text-sm font-medium text-neutral-900">
                            {asText(module.week) &&
                              `${t('aiGenerate.week', { week: asText(module.week) })} · `}
                            {asText(module.title)}
                          </p>
                          {asText(module.summary) && (
                            <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-600">
                              {asText(module.summary)}
                            </p>
                          )}
                          {Array.isArray(module.outcomes) &&
                            module.outcomes.length > 0 && (
                              <ul className="mt-1 list-disc pl-5 text-xs text-neutral-500">
                                {module.outcomes.map((outcome, j) => (
                                  <li key={j}>{asText(outcome)}</li>
                                ))}
                              </ul>
                            )}
                        </li>
                      ))}
                    </ol>
                  </div>
                )}
              </div>
            ) : (
              <div className="space-y-3">
                {editedQuestions.length === 0 ? (
                  <p className="text-sm text-neutral-500">
                    {t('aiGenerate.noQuestionsLeft')}
                  </p>
                ) : (
                  <ol className="space-y-2">
                    {editedQuestions.map((question, index) => {
                      const options = asRecords(question.options);
                      const correctId = asText(question.correct_option_id);
                      const editing = editingIndex === index;
                      return (
                        <li
                          key={index}
                          className="rounded border border-neutral-200 bg-white p-3"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-neutral-500">
                              <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-medium text-neutral-700">
                                {kindLabel(asText(question.kind))}
                              </span>
                              {asText(question.marks) && (
                                <span>
                                  {t('aiGenerate.marks', {
                                    marks: asText(question.marks),
                                  })}
                                </span>
                              )}
                              {asText(question.bloom) && (
                                <span>{bloomLabel(asText(question.bloom))}</span>
                              )}
                              {asText(question.difficulty) && (
                                <span>
                                  {difficultyLabel(asText(question.difficulty))}
                                </span>
                              )}
                            </p>
                            {editable && (
                              <span className="flex gap-1.5">
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() =>
                                    setEditingIndex(editing ? null : index)
                                  }
                                  className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                                >
                                  {editing
                                    ? t('aiGenerate.doneEditing')
                                    : t('aiGenerate.editQuestion')}
                                </button>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => {
                                    setEditedQuestions((current) =>
                                      current.filter((_, i) => i !== index),
                                    );
                                    setEditsDirty(true);
                                    setEditingIndex(null);
                                  }}
                                  className="rounded border border-neutral-300 px-2 py-1 text-xs text-danger-700 hover:bg-neutral-100 disabled:opacity-50"
                                >
                                  {t('aiGenerate.deleteQuestion')}
                                </button>
                              </span>
                            )}
                          </div>

                          {editing ? (
                            <div className="mt-2 space-y-2">
                              <label className={labelClass}>
                                {t('aiGenerate.promptLabel')}
                                <textarea
                                  value={asText(question.prompt)}
                                  rows={3}
                                  onChange={(e) =>
                                    updateQuestion(index, {
                                      prompt: e.target.value,
                                    })
                                  }
                                  className={inputClass}
                                />
                              </label>
                              {options.map((option, optionIndex) => (
                                <label
                                  key={optionIndex}
                                  className="flex items-center gap-2 text-xs text-neutral-700"
                                >
                                  <input
                                    type="radio"
                                    name={`ai-correct-${index}`}
                                    checked={correctId === asText(option.id)}
                                    onChange={() =>
                                      updateQuestion(index, {
                                        correct_option_id: asText(option.id),
                                      })
                                    }
                                    aria-label={t('aiGenerate.correct')}
                                  />
                                  <span className="shrink-0">
                                    {t('aiGenerate.optionLabel', {
                                      id: asText(option.id),
                                    })}
                                  </span>
                                  <input
                                    value={asText(option.text)}
                                    onChange={(e) =>
                                      updateQuestion(index, {
                                        options: options.map((o, j) =>
                                          j === optionIndex
                                            ? { ...o, text: e.target.value }
                                            : o,
                                        ),
                                      })
                                    }
                                    className="input min-w-0 flex-1 text-sm"
                                  />
                                </label>
                              ))}
                            </div>
                          ) : (
                            <>
                              <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-800">
                                {asText(question.prompt)}
                              </p>
                              {options.length > 0 && (
                                <ul className="mt-1 space-y-0.5 text-sm text-neutral-700">
                                  {options.map((option, optionIndex) => (
                                    <li key={optionIndex}>
                                      {asText(option.id)}. {asText(option.text)}
                                      {correctId === asText(option.id) && (
                                        <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800">
                                          {t('aiGenerate.correct')}
                                        </span>
                                      )}
                                    </li>
                                  ))}
                                </ul>
                              )}
                            </>
                          )}

                          {asText(question.outcome) && (
                            <p className="mt-1 text-xs text-neutral-500">
                              {t('aiGenerate.outcomeLabel')}:{' '}
                              {asText(question.outcome)}
                            </p>
                          )}
                          {asText(question.mark_scheme) && (
                            <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-500">
                              {t('aiGenerate.markScheme')}:{' '}
                              {asText(question.mark_scheme)}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                )}

                {rubricCriteria.length > 0 && (
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                      {t('aiGenerate.rubric')}
                    </h4>
                    <ul className="mt-1 space-y-1 text-sm text-neutral-700">
                      {rubricCriteria.map((criterion, i) => (
                        <li key={i}>
                          <span className="font-medium">
                            {asText(criterion.name)}
                          </span>
                          {asText(criterion.weight) && (
                            <span className="ml-2 text-xs text-neutral-500">
                              {t('aiGenerate.rubricWeight', {
                                weight: asText(criterion.weight),
                              })}
                            </span>
                          )}
                          {asText(criterion.descriptor) && (
                            <span className="block text-xs text-neutral-500">
                              {asText(criterion.descriptor)}
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {editsDirty && editable && (
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={busy || editedQuestions.length === 0}
                      onClick={() => saveEdits.mutate()}
                      className={secondaryBtn}
                    >
                      {saveEdits.isPending
                        ? t('aiGenerate.savingEdits')
                        : t('aiGenerate.saveEdits')}
                    </button>
                    <span className="text-xs text-neutral-500">
                      {t('aiGenerate.editsUnsaved')}
                    </span>
                  </div>
                )}
              </div>
            )}

            {/* ── Approval-gate actions (self-approval allowed) ── */}
            <div className="space-y-2 border-t border-neutral-200 pt-3">
              {draft.status === 'in_review' && (
                <p className="text-sm text-neutral-700">{t('aiGenerate.inReview')}</p>
              )}
              {draft.status === 'approved' && (
                <p className="text-sm text-neutral-700">
                  {draft.approved_by_name
                    ? `${t('aiGenerate.approvedBy', { name: draft.approved_by_name })} `
                    : ''}
                  {t('aiGenerate.approvedReady')}
                </p>
              )}
              {draft.status === 'rejected' && (
                <p className="text-sm text-neutral-700">{t('aiGenerate.rejected')}</p>
              )}
              <div className="flex flex-wrap items-center gap-2">
                {draft.status === 'draft' && (
                  <button
                    type="button"
                    disabled={
                      busy || (!isCourse && editedQuestions.length === 0)
                    }
                    onClick={() => submit.mutate()}
                    className={primaryBtn}
                  >
                    {submit.isPending
                      ? t('aiGenerate.submitting')
                      : t('aiGenerate.submitReview')}
                  </button>
                )}
                {draft.status === 'in_review' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => approve.mutate()}
                    className={primaryBtn}
                  >
                    {approve.isPending
                      ? t('aiGenerate.approving')
                      : t('aiGenerate.approve')}
                  </button>
                )}
                {(draft.status === 'in_review' || draft.status === 'draft') && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => refresh.mutate()}
                    className={secondaryBtn}
                  >
                    {refresh.isPending
                      ? t('aiGenerate.refreshing')
                      : t('aiGenerate.refreshStatus')}
                  </button>
                )}
                {draft.status === 'approved' && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => publish.mutate()}
                    className={primaryBtn}
                  >
                    {publish.isPending
                      ? t('aiGenerate.publishing')
                      : t('aiGenerate.publish')}
                  </button>
                )}
                <Link
                  to={AI_OPERATIONS_PATH}
                  className="text-sm font-medium text-indigo-700 underline"
                >
                  {t('aiGenerate.openDesk')}
                </Link>
                <button type="button" onClick={onClose} className={secondaryBtn}>
                  {t('common.close')}
                </button>
              </div>
            </div>
          </section>
        )}

        {!draft && (
          <p>
            <Link
              to={AI_OPERATIONS_PATH}
              className="text-sm font-medium text-indigo-700 underline"
            >
              {t('aiGenerate.openDesk')}
            </Link>
          </p>
        )}
      </div>
    </Modal>
  );
}
