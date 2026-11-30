import { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';

import { goalsApi } from '@/api/goals';
import { contentItemsApi } from '@/api/courses';
import { componentsApi } from '@/api/gradebook';
import { useToast } from '@/hooks/useToast';
import type { CourseModule } from '@/types/models';

interface CourseGoalsTabProps {
  /** The course's modules, already loaded by CourseDetail, used to list items. */
  modules?: CourseModule[];
  /** Course whose goal coverage/performance are reported (`/goals/*?course_id=`). */
  courseId: number;
  /** Offering used to list the assessment components that can be aligned. */
  offeringId?: number;
  /** Instructors only: reveals the Align controls. */
  canEdit: boolean;
}

type GoalsSubTab = 'align' | 'coverage' | 'performance';

const SUB_TABS: Array<{ key: GoalsSubTab; label: string }> = [
  { key: 'align', label: 'Align' },
  { key: 'coverage', label: 'Coverage' },
  { key: 'performance', label: 'Performance' },
];

/**
 * Course Goals tab (T-BB-03) — outcome-based programs.
 *
 * Align:   pick a goal from a goal set, then align a course content item or an
 *          assessment component to it (POST /goal-alignments/*).
 * Coverage: GET /goals/coverage/?course_id= — aligned items per goal.
 * Performance: GET /goals/performance/?course_id= — aligned component scores
 *          against the goal's target score.
 */
export function CourseGoalsTab({ courseId, offeringId = 0, canEdit, modules = [] }: CourseGoalsTabProps) {
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<GoalsSubTab>('align');
  const [activeSetId, setActiveSetId] = useState(0);
  const [goalId, setGoalId] = useState(0);
  const [contentItemId, setContentItemId] = useState(0);
  const [componentId, setComponentId] = useState(0);

  // Goal-set / goal authoring (instructors)
  const [showNewSet, setShowNewSet] = useState(false);
  const [newSetName, setNewSetName] = useState('');
  const [newSetDescription, setNewSetDescription] = useState('');
  const [showNewGoal, setShowNewGoal] = useState(false);
  const [newGoalCode, setNewGoalCode] = useState('');
  const [newGoalStatement, setNewGoalStatement] = useState('');
  const [newGoalArea, setNewGoalArea] = useState('');
  const [newGoalTarget, setNewGoalTarget] = useState('70');

  // ── Goal sets (catalogue) ────────────────────────────────────────
  const setsQuery = useQuery({
    queryKey: ['goal-sets'],
    queryFn: async () => (await goalsApi.listSets()).data,
  });
  const sets = setsQuery.data ?? [];

  useEffect(() => {
    if (activeSetId === 0 && sets.length > 0) setActiveSetId(sets[0].id);
  }, [sets, activeSetId]);

  // ── Goals of the selected set ────────────────────────────────────
  const goalsQuery = useQuery({
    queryKey: ['goals-of-set', activeSetId],
    queryFn: async () => (await goalsApi.goalsOfSet(activeSetId)).data,
    enabled: activeSetId > 0,
  });
  const goals = goalsQuery.data ?? [];

  // ── Coverage / performance for this course ───────────────────────
  const coverageQuery = useQuery({
    queryKey: ['goals-coverage', courseId],
    queryFn: async () => (await goalsApi.coverage(courseId)).data,
    enabled: courseId > 0,
  });
  const coverage = coverageQuery.data?.goals ?? [];

  const performanceQuery = useQuery({
    queryKey: ['goals-performance', courseId],
    queryFn: async () => (await goalsApi.performance(courseId)).data,
    enabled: courseId > 0,
  });
  const performance = performanceQuery.data?.goals ?? [];

  // ── Align targets: this course's content items and components ────
  // Only fetched once the Align sub-tab is open and a goal is chosen, so
  // opening the tab costs nothing and the per-module item requests wait for
  // an actual alignment target.
  const alignTargetsEnabled = activeTab === 'align' && goalId > 0;

  const moduleIds = modules.map((m) => m.id).join(',');

  const contentItemsQuery = useQuery({
    queryKey: ['goals-course-content-items', moduleIds],
    queryFn: async () => {
      const pages = await Promise.all(
        modules.map(async (m) => {
          const res = await contentItemsApi.list({ module_id: String(m.id) });
          return res.data.results ?? [];
        }),
      );
      return pages.flat();
    },
    enabled: alignTargetsEnabled && modules.length > 0,
  });
  const contentItems = contentItemsQuery.data ?? [];

  const componentsQuery = useQuery({
    queryKey: ['goals-offering-components', offeringId],
    queryFn: async () => (await componentsApi.list({ offering_id: String(offeringId) })).data,
    enabled: alignTargetsEnabled && offeringId > 0,
  });
  const components = componentsQuery.data?.results ?? [];

  const alignContent = useMutation({
    mutationFn: () => goalsApi.alignContent(goalId, contentItemId),
    onSuccess: () => {
      toast('Content item aligned to goal.', 'success');
      queryClient.invalidateQueries({ queryKey: ['goals-coverage', courseId] });
      setContentItemId(0);
    },
    onError: () => toast('Could not align the content item.', 'error'),
  });

  const alignAssessment = useMutation({
    mutationFn: () => goalsApi.alignAssessment(goalId, componentId),
    onSuccess: () => {
      toast('Assessment component aligned to goal.', 'success');
      queryClient.invalidateQueries({ queryKey: ['goals-performance', courseId] });
      setComponentId(0);
    },
    onError: () => toast('Could not align the assessment component.', 'error'),
  });

  const createSet = useMutation({
    mutationFn: () => goalsApi.createSet(newSetName.trim(), newSetDescription.trim()),
    onSuccess: (res) => {
      toast('Goal set created.', 'success');
      queryClient.invalidateQueries({ queryKey: ['goal-sets'] });
      const createdId = (res.data as { id?: number } | undefined)?.id;
      if (createdId) setActiveSetId(createdId);
      setNewSetName('');
      setNewSetDescription('');
      setShowNewSet(false);
      setGoalId(0);
    },
    onError: () => toast('Could not create the goal set.', 'error'),
  });

  const addGoal = useMutation({
    mutationFn: () =>
      goalsApi.addGoal(activeSetId, {
        code: newGoalCode.trim(),
        statement: newGoalStatement.trim(),
        area: newGoalArea.trim(),
        target_score: Number(newGoalTarget) || 70,
      }),
    onSuccess: () => {
      toast('Goal added.', 'success');
      queryClient.invalidateQueries({ queryKey: ['goals-of-set', activeSetId] });
      setNewGoalCode('');
      setNewGoalStatement('');
      setNewGoalArea('');
      setNewGoalTarget('70');
      setShowNewGoal(false);
    },
    onError: () => toast('Could not add the goal.', 'error'),
  });

  const selectClass =
    'mt-1 block w-full rounded border border-neutral-300 px-3 py-1.5 text-sm text-neutral-800 bg-white';
  const buttonClass =
    'mt-2 inline-flex items-center rounded bg-primary-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-700 disabled:opacity-50';
  const secondaryButtonClass =
    'inline-flex items-center rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-700 hover:bg-neutral-50 disabled:opacity-50';

  return (
    <section className="space-y-4">
      {/* Sub-tab navigation */}
      <div className="flex border-b border-neutral-200" role="tablist" aria-label="Goals views">
        {SUB_TABS.map(({ key, label }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={activeTab === key}
            onClick={() => setActiveTab(key)}
            className={`px-4 py-2 text-sm font-medium transition-colors border-b-2 ${
              activeTab === key
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* ── Align ──────────────────────────────────────────────── */}
      {activeTab === 'align' && (
        <div className="rounded-lg border border-neutral-200 bg-white p-4 space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="block text-xs font-medium text-neutral-600">
              Goal set
              <select
                className={`${selectClass} min-w-[220px]`}
                value={activeSetId}
                onChange={(e) => {
                  setActiveSetId(Number(e.target.value));
                  setGoalId(0);
                }}
                disabled={setsQuery.isLoading || sets.length === 0}
              >
                {sets.length === 0 && <option value={0}>No goal sets</option>}
                {sets.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs font-medium text-neutral-600">
              Goal
              <select
                className={`${selectClass} min-w-[320px]`}
                value={goalId}
                onChange={(e) => setGoalId(Number(e.target.value))}
                disabled={goals.length === 0}
              >
                <option value={0}>Select a goal…</option>
                {goals.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.code ? `${g.code} — ` : ''}
                    {g.statement}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {/* Instructors author the catalogue here: a goal set, then its goals. */}
          {canEdit && (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setShowNewSet((v) => !v)}
                aria-expanded={showNewSet}
                className={secondaryButtonClass}
              >
                {showNewSet ? 'Cancel' : '+ New goal set'}
              </button>
              <button
                type="button"
                onClick={() => setShowNewGoal((v) => !v)}
                aria-expanded={showNewGoal}
                disabled={activeSetId === 0}
                className={secondaryButtonClass}
              >
                {showNewGoal ? 'Cancel' : '+ Add goal'}
              </button>
            </div>
          )}

          {canEdit && showNewSet && (
            <form
              className="rounded border border-neutral-200 p-3 space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (newSetName.trim()) createSet.mutate();
              }}
            >
              <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-600">
                New goal set
              </h4>
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                <label className="block text-xs font-medium text-neutral-600">
                  Name
                  <input
                    className={selectClass}
                    value={newSetName}
                    onChange={(e) => setNewSetName(e.target.value)}
                    placeholder="e.g. Programme outcomes 2026"
                    required
                  />
                </label>
                <label className="block text-xs font-medium text-neutral-600">
                  Description
                  <input
                    className={selectClass}
                    value={newSetDescription}
                    onChange={(e) => setNewSetDescription(e.target.value)}
                    placeholder="Optional"
                  />
                </label>
              </div>
              <button
                type="submit"
                className={buttonClass}
                disabled={createSet.isPending || newSetName.trim() === ''}
              >
                {createSet.isPending ? 'Creating…' : 'Create goal set'}
              </button>
            </form>
          )}

          {canEdit && showNewGoal && activeSetId > 0 && (
            <form
              className="rounded border border-neutral-200 p-3 space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (newGoalStatement.trim()) addGoal.mutate();
              }}
            >
              <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-600">
                Add goal to “{sets.find((s) => s.id === activeSetId)?.name ?? 'goal set'}”
              </h4>
              <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                <label className="block text-xs font-medium text-neutral-600">
                  Code
                  <input
                    className={selectClass}
                    value={newGoalCode}
                    onChange={(e) => setNewGoalCode(e.target.value)}
                    placeholder="G1"
                  />
                </label>
                <label className="col-span-2 block text-xs font-medium text-neutral-600">
                  Statement
                  <input
                    className={selectClass}
                    value={newGoalStatement}
                    onChange={(e) => setNewGoalStatement(e.target.value)}
                    placeholder="What the learner should achieve"
                    required
                  />
                </label>
                <label className="block text-xs font-medium text-neutral-600">
                  Area
                  <input
                    className={selectClass}
                    value={newGoalArea}
                    onChange={(e) => setNewGoalArea(e.target.value)}
                    placeholder="Knowledge"
                  />
                </label>
                <label className="block text-xs font-medium text-neutral-600">
                  Target score
                  <input
                    type="number"
                    min={0}
                    max={100}
                    className={selectClass}
                    value={newGoalTarget}
                    onChange={(e) => setNewGoalTarget(e.target.value)}
                  />
                </label>
              </div>
              <button
                type="submit"
                className={buttonClass}
                disabled={addGoal.isPending || newGoalStatement.trim() === ''}
              >
                {addGoal.isPending ? 'Adding…' : 'Add goal'}
              </button>
            </form>
          )}

          {setsQuery.isLoading && <p className="text-xs text-neutral-500">Loading goal sets…</p>}
          {setsQuery.isError && <p className="text-xs text-red-600">Could not load goal sets.</p>}
          {!setsQuery.isLoading && sets.length === 0 && (
            <p className="text-xs text-neutral-500">
              No goal sets have been created yet.
              {canEdit
                ? ' Use “+ New goal set” to define the outcome framework, then add its goals.'
                : ' An instructor creates them for the course’s outcome framework.'}
            </p>
          )}
          {goalsQuery.isLoading && <p className="text-xs text-neutral-500">Loading goals…</p>}
          {!goalsQuery.isLoading && activeSetId > 0 && goals.length === 0 && (
            <p className="text-xs text-neutral-500">This goal set has no goals yet.</p>
          )}

          {canEdit && goalId > 0 && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="rounded border border-neutral-200 p-3">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-600">
                  Align content item
                </h4>
                <select
                  className={selectClass}
                  value={contentItemId}
                  onChange={(e) => setContentItemId(Number(e.target.value))}
                  disabled={contentItems.length === 0}
                >
                  <option value={0}>
                    {contentItemsQuery.isLoading
                      ? 'Loading content items…'
                      : contentItems.length === 0
                        ? 'No content items in this course'
                        : 'Select a content item…'}
                  </option>
                  {contentItems.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.title}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className={buttonClass}
                  disabled={contentItemId === 0 || alignContent.isPending}
                  onClick={() => alignContent.mutate()}
                >
                  {alignContent.isPending ? 'Aligning…' : 'Align content'}
                </button>
              </div>

              <div className="rounded border border-neutral-200 p-3">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-neutral-600">
                  Align assessment component
                </h4>
                <select
                  className={selectClass}
                  value={componentId}
                  onChange={(e) => setComponentId(Number(e.target.value))}
                  disabled={components.length === 0}
                >
                  <option value={0}>
                    {componentsQuery.isLoading
                      ? 'Loading assessment components…'
                      : components.length === 0
                        ? 'No assessment components for this offering'
                        : 'Select an assessment component…'}
                  </option>
                  {components.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className={buttonClass}
                  disabled={componentId === 0 || alignAssessment.isPending}
                  onClick={() => alignAssessment.mutate()}
                >
                  {alignAssessment.isPending ? 'Aligning…' : 'Align assessment'}
                </button>
              </div>
            </div>
          )}

          {!canEdit && (
            <p className="text-xs text-neutral-500">
              Only course staff can create goal alignments.
            </p>
          )}
        </div>
      )}

      {/* ── Coverage ───────────────────────────────────────────── */}
      {activeTab === 'coverage' && (
        <div className="rounded-lg border border-neutral-200 bg-white p-4">
          <h3 className="text-sm font-semibold text-neutral-800">Goal coverage</h3>
          <p className="mt-1 text-xs text-neutral-500">
            Share of the course&apos;s published content aligned to each goal.
          </p>

          {coverageQuery.isLoading && <p className="mt-3 text-xs text-neutral-500">Loading coverage…</p>}
          {coverageQuery.isError && <p className="mt-3 text-xs text-red-600">Could not load coverage.</p>}
          {!coverageQuery.isLoading && !coverageQuery.isError && coverage.length === 0 && (
            <p className="mt-3 text-xs text-neutral-500">
              No goals are aligned to content in this course yet.
            </p>
          )}

          {coverage.length > 0 && (
            <ul className="mt-3 divide-y divide-neutral-100">
              {coverage.map((item) => (
                <li key={item.goal_id} className="flex items-center justify-between gap-4 py-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm text-neutral-800">
                      {item.code ? `${item.code} — ` : ''}
                      {item.statement}
                    </p>
                    {item.area && <p className="text-xs text-neutral-500">{item.area}</p>}
                  </div>
                  <div className="shrink-0 text-right">
                    <p
                      className={`text-xs font-medium ${
                        item.aligned_count > 0 ? 'text-green-700' : 'text-neutral-400'
                      }`}
                    >
                      {item.aligned_count} item{item.aligned_count === 1 ? '' : 's'}
                    </p>
                    <p className="text-xs text-neutral-500">
                      {Math.round(item.coverage_proportion * 100)}% of content
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* ── Performance ────────────────────────────────────────── */}
      {activeTab === 'performance' && (
        <div className="rounded-lg border border-neutral-200 bg-white p-4">
          <h3 className="text-sm font-semibold text-neutral-800">Goal performance</h3>
          <p className="mt-1 text-xs text-neutral-500">
            Average score on aligned assessment components against each goal&apos;s target.
          </p>

          {performanceQuery.isLoading && (
            <p className="mt-3 text-xs text-neutral-500">Loading performance…</p>
          )}
          {performanceQuery.isError && (
            <p className="mt-3 text-xs text-red-600">Could not load performance.</p>
          )}
          {!performanceQuery.isLoading && !performanceQuery.isError && performance.length === 0 && (
            <p className="mt-3 text-xs text-neutral-500">
              No goals are aligned to assessment in this course yet.
            </p>
          )}

          {performance.length > 0 && (
            <ul className="mt-3 divide-y divide-neutral-100">
              {performance.map((item) => (
                <li key={item.goal_id} className="flex items-center justify-between gap-4 py-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm text-neutral-800">
                      {item.code ? `${item.code} — ` : ''}
                      {item.statement}
                    </p>
                    {item.area && <p className="text-xs text-neutral-500">{item.area}</p>}
                  </div>
                  <div className="shrink-0 text-right">
                    <p
                      className={`text-xs font-medium ${
                        item.met ? 'text-green-700' : 'text-neutral-500'
                      }`}
                    >
                      {item.average_score === null ? 'No scores' : item.average_score} / {item.target_score}
                    </p>
                    <p className="text-xs text-neutral-500">
                      {item.met ? 'Target met' : 'Below target'}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
