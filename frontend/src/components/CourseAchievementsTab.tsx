import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  achievementsApi,
  type Achievement,
  type AchievementAward,
  type AchievementDraft,
} from '@/api/courseTabs';
import { useToast } from '@/hooks/useToast';

/**
 * The Achievements tab.
 *
 * Two audiences on one screen, because they are reading the same catalogue
 * from two sides: a learner sees the badges they hold and how far the rest
 * are, and staff see the criteria they authored plus who has met them. Both
 * read the *same* criteria rows, so a learner can never be shown a goal the
 * awards engine does not evaluate — the progress figures come from the same
 * function that grants the badge.
 *
 * The recompute button is explicit rather than automatic on read: a
 * recalculation can take a badge away (a "perfect attendance" award after a
 * missed session), and a badge disappearing because somebody loaded a page is
 * not an event anybody can explain afterwards.
 */

const ICONS: Record<string, string> = {
  star: '★',
  medal: '🏅',
  trophy: '🏆',
  check: '✓',
  clock: '⏱',
  chart: '📈',
  award: '🎖',
};

const CRITERIA = [
  'attendance_rate',
  'perfect_attendance',
  'content_completion',
  'course_completed',
  'grade_average',
  'grade_published',
] as const;

/** Criteria that read a percentage — the ones the form asks a threshold for. */
const THRESHOLD_CRITERIA = ['attendance_rate', 'content_completion', 'grade_average'];

function criterionLabel(
  criterion: string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const labels: Record<string, string> = {
    attendance_rate: t('courseAchievements.criterionAttendanceRate'),
    perfect_attendance: t('courseAchievements.criterionPerfectAttendance'),
    content_completion: t('courseAchievements.criterionContentCompletion'),
    course_completed: t('courseAchievements.criterionCourseCompleted'),
    grade_average: t('courseAchievements.criterionGradeAverage'),
    grade_published: t('courseAchievements.criterionGradePublished'),
  };
  return labels[criterion] ?? criterion;
}

export function CourseAchievementsTab({
  offeringId,
  offerings = [],
  canManage,
}: {
  offeringId: number;
  offerings?: { id: number; section: string; term_name?: string }[];
  /** Staff in this offering: may author criteria and recompute awards. */
  canManage: boolean;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [sectionId, setSectionId] = useState(offeringId);
  const activeOfferingId = offerings.some((row) => row.id === sectionId) ? sectionId : offeringId;
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Achievement | null>(null);

  const catalogueQuery = useQuery({
    queryKey: ['achievements', activeOfferingId, canManage],
    queryFn: async () =>
      (await achievementsApi.catalogue(activeOfferingId, canManage)).data,
    enabled: !!activeOfferingId,
  });

  // The learner's own view is always fetched: staff are learners elsewhere,
  // and "what do I hold" is a different question from "who holds what".
  const mineQuery = useQuery({
    queryKey: ['achievements-mine', activeOfferingId],
    queryFn: async () => (await achievementsApi.mine(activeOfferingId)).data,
    enabled: !!activeOfferingId,
  });

  const awardsQuery = useQuery({
    queryKey: ['achievement-awards', activeOfferingId],
    queryFn: async () => (await achievementsApi.awards(activeOfferingId)).data.results,
    enabled: !!activeOfferingId && canManage,
  });

  const evaluate = useMutation({
    mutationFn: () => achievementsApi.evaluate(activeOfferingId),
    onSuccess: (response) => {
      queryClient.invalidateQueries({ queryKey: ['achievements', activeOfferingId] });
      queryClient.invalidateQueries({ queryKey: ['achievement-awards', activeOfferingId] });
      queryClient.invalidateQueries({ queryKey: ['achievements-mine', activeOfferingId] });
      toast(
        t('courseAchievements.evaluated', {
          granted: response.data.granted,
          revoked: response.data.revoked,
        }),
        'success',
      );
    },
    onError: () => toast(t('common.error'), 'error'),
  });

  const save = useMutation({
    mutationFn: (input: { id?: number; data: AchievementDraft }) =>
      input.id
        ? achievementsApi.update(input.id, input.data)
        : achievementsApi.create(activeOfferingId, input.data),
    onSuccess: () => {
      setShowForm(false);
      setEditing(null);
      queryClient.invalidateQueries({ queryKey: ['achievements', activeOfferingId] });
      queryClient.invalidateQueries({ queryKey: ['achievements-mine', activeOfferingId] });
      toast(t('courseAchievements.saved'), 'success');
    },
    onError: (error: unknown) => {
      const data = (error as { response?: { data?: Record<string, unknown> } })?.response?.data;
      const detail = data?.detail ?? data?.threshold ?? data?.name;
      toast(
        typeof detail === 'string' ? detail : t('courseAchievements.saveFailed'),
        'error',
      );
    },
  });

  const remove = useMutation({
    mutationFn: (id: number) => achievementsApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['achievements', activeOfferingId] });
      queryClient.invalidateQueries({ queryKey: ['achievements-mine', activeOfferingId] });
      queryClient.invalidateQueries({ queryKey: ['achievement-awards', activeOfferingId] });
      toast(t('courseAchievements.deleted'), 'success');
    },
    onError: () => toast(t('common.error'), 'error'),
  });

  if (!activeOfferingId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">{t('courseAchievements.noOffering')}</p>
      </div>
    );
  }

  const catalogue = catalogueQuery.data?.results ?? [];
  const held = mineQuery.data?.held ?? [];
  const inProgress = mineQuery.data?.in_progress ?? [];
  const awards = awardsQuery.data ?? [];

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-neutral-800">
            {t('courseAchievements.title')}
          </h3>
          <p className="text-xs text-neutral-500">{t('courseAchievements.subtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          {offerings.length > 1 ? (
            <label className="text-xs text-neutral-600">
              {t('common.section')}
              <select
                value={activeOfferingId}
                onChange={(event) => setSectionId(Number(event.target.value))}
                className="ml-1 rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                {offerings.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.section}
                    {row.term_name ? ` · ${row.term_name}` : ''}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {canManage ? (
            <>
              <button
                type="button"
                onClick={() => evaluate.mutate()}
                disabled={evaluate.isPending}
                className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-50 disabled:opacity-50"
              >
                {evaluate.isPending
                  ? t('courseAchievements.evaluating')
                  : t('courseAchievements.recompute')}
              </button>
              <button
                type="button"
                onClick={() => {
                  setEditing(null);
                  setShowForm(true);
                }}
                className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
              >
                {t('courseAchievements.newAchievement')}
              </button>
            </>
          ) : null}
        </div>
      </header>

      {showForm && canManage ? (
        <AchievementForm
          achievement={editing}
          pending={save.isPending}
          onCancel={() => {
            setShowForm(false);
            setEditing(null);
          }}
          onSubmit={(draft) => save.mutate({ id: editing?.id, data: draft })}
        />
      ) : null}

      {/* ── The learner's own badges ───────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAchievements.myAchievements')}
        </h4>
        {mineQuery.isLoading ? (
          <p className="mt-1 text-xs text-neutral-500">{t('common.loading')}</p>
        ) : mineQuery.data?.enrolled === false ? (
          <p className="mt-1 text-xs text-neutral-500">
            {t('courseAchievements.notEnrolled')}
          </p>
        ) : held.length === 0 && inProgress.length === 0 ? (
          <p className="mt-1 text-xs text-neutral-500">
            {t('courseAchievements.noCriteria')}
          </p>
        ) : (
          <>
            {held.length > 0 ? (
              <ul className="mt-2 flex flex-wrap gap-2">
                {held.map((achievement) => (
                  <li
                    key={achievement.id}
                    className="flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs text-emerald-900"
                    title={achievement.description}
                  >
                    <span aria-hidden="true">{ICONS[achievement.icon] ?? '★'}</span>
                    <span className="font-medium">{achievement.name}</span>
                    <span className="text-emerald-700">
                      {t('courseAchievements.points', { count: achievement.points })}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-xs text-neutral-500">
                {t('courseAchievements.noneHeldYet')}
              </p>
            )}

            {inProgress.length > 0 ? (
              <div className="mt-3">
                <p className="text-xs font-medium text-neutral-600">
                  {t('courseAchievements.inProgress')}
                </p>
                <ul className="mt-1 space-y-2">
                  {inProgress.map((achievement) => (
                    <li key={achievement.id}>
                      <div className="flex items-center justify-between gap-2 text-xs text-neutral-700">
                        <span className="flex items-center gap-1">
                          <span aria-hidden="true">{ICONS[achievement.icon] ?? '★'}</span>
                          {achievement.name}
                        </span>
                        <span className="shrink-0 tabular-nums text-neutral-500">
                          {progressLabel(achievement, t)}
                        </span>
                      </div>
                      {typeof achievement.progress?.value === 'number' &&
                      typeof achievement.progress.target === 'number' ? (
                        <div className="mt-1 h-1.5 w-full rounded bg-neutral-100">
                          <div
                            className="h-1.5 rounded bg-primary-500"
                            style={{
                              width: `${Math.min(
                                100,
                                (achievement.progress.value /
                                  (achievement.progress.target || 1)) *
                                  100,
                              )}%`,
                            }}
                          />
                        </div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </>
        )}
      </section>

      {/* ── The catalogue ─────────────────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAchievements.catalogue')}
        </h4>
        {catalogueQuery.isLoading ? (
          <p className="mt-1 text-xs text-neutral-500">{t('common.loading')}</p>
        ) : catalogueQuery.isError ? (
          <p className="mt-1 text-xs text-danger-700">{t('common.error')}</p>
        ) : catalogue.length === 0 ? (
          <p className="mt-1 text-xs text-neutral-500">
            {canManage
              ? t('courseAchievements.emptyCatalogueStaff')
              : t('courseAchievements.emptyCatalogue')}
          </p>
        ) : (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="text-neutral-500">
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('common.name')}
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAchievements.criterion')}
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAchievements.pointsLabel')}
                  </th>
                  {canManage ? (
                    <th scope="col" className="py-1 pr-2 font-medium">
                      {t('courseAchievements.awarded')}
                    </th>
                  ) : null}
                  {canManage ? (
                    <th scope="col" className="py-1 font-medium">
                      {t('common.actions')}
                    </th>
                  ) : null}
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100 text-neutral-800">
                {catalogue.map((achievement) => (
                  <tr key={achievement.id}>
                    <td className="py-1 pr-2">
                      <span className="mr-1" aria-hidden="true">
                        {ICONS[achievement.icon] ?? '★'}
                      </span>
                      {achievement.name}
                      {!achievement.is_active ? (
                        <span className="ml-2 rounded bg-neutral-200 px-1.5 text-[10px] text-neutral-700">
                          {t('courseAchievements.inactive')}
                        </span>
                      ) : null}
                      {achievement.description ? (
                        <span className="block text-[11px] text-neutral-500">
                          {achievement.description}
                        </span>
                      ) : null}
                    </td>
                    <td className="py-1 pr-2">
                      {criterionLabel(achievement.criterion, t)}
                      {achievement.threshold !== null
                        ? ` ≥ ${achievement.threshold}%`
                        : ''}
                    </td>
                    <td className="py-1 pr-2 tabular-nums">{achievement.points}</td>
                    {canManage ? (
                      <td className="py-1 pr-2 tabular-nums">{achievement.award_count ?? 0}</td>
                    ) : null}
                    {canManage ? (
                      <td className="py-1">
                        <button
                          type="button"
                          onClick={() => {
                            setEditing(achievement);
                            setShowForm(true);
                          }}
                          className="mr-3 text-neutral-600 hover:text-neutral-900"
                        >
                          {t('common.edit')}
                        </button>
                        <button
                          type="button"
                          onClick={() => remove.mutate(achievement.id)}
                          className="text-danger-700 hover:underline"
                        >
                          {t('common.delete')}
                        </button>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* ── Recipients (staff) ────────────────────────────────────────── */}
      {canManage ? (
        <section className="rounded border border-neutral-200 bg-white p-3">
          <h4 className="text-sm font-semibold text-neutral-800">
            {t('courseAchievements.recipients')}
          </h4>
          {awards.length === 0 ? (
            <p className="mt-1 text-xs text-neutral-500">
              {t('courseAchievements.noAwards')}
            </p>
          ) : (
            <ul className="mt-2 divide-y divide-neutral-100">
              {awards.map((award: AchievementAward) => (
                <li key={award.id} className="flex items-center justify-between gap-2 py-1 text-xs">
                  <span className="truncate text-neutral-800">
                    <span className="mr-1" aria-hidden="true">
                      {ICONS[award.icon] ?? '★'}
                    </span>
                    {award.student_name} · {award.achievement_name}
                  </span>
                  <span className="shrink-0 text-neutral-500">
                    {award.is_automatic
                      ? t('courseAchievements.automatic')
                      : t('courseAchievements.awardedBy', { name: award.awarded_by_name ?? '' })}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
    </section>
  );
}

/** "72% of 90%" for a rate, or held/not for a state. */
function progressLabel(
  achievement: Achievement,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const { value, target } = achievement.progress ?? { value: null, target: null };
  if (value === null || value === undefined) {
    return t('courseAchievements.notMeasurable');
  }
  if (typeof value === 'boolean') {
    return value ? t('courseAchievements.met') : t('courseAchievements.notMet');
  }
  const asPercent = Math.round(value * 100);
  if (target === null || target === undefined || typeof target !== 'number') {
    return `${asPercent}%`;
  }
  return t('courseAchievements.progressValue', {
    value: asPercent,
    target: Math.round(target * 100),
  });
}

function AchievementForm({
  achievement,
  pending,
  onCancel,
  onSubmit,
}: {
  achievement: Achievement | null;
  pending: boolean;
  onCancel: () => void;
  onSubmit: (draft: AchievementDraft) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(achievement?.name ?? '');
  const [code, setCode] = useState(achievement?.code ?? '');
  const [description, setDescription] = useState(achievement?.description ?? '');
  const [criterion, setCriterion] = useState<string>(achievement?.criterion ?? 'attendance_rate');
  const [threshold, setThreshold] = useState<string>(
    achievement?.threshold !== null && achievement?.threshold !== undefined
      ? String(achievement.threshold)
      : '80',
  );
  const [points, setPoints] = useState<string>(String(achievement?.points ?? 0));
  const [icon, setIcon] = useState(achievement?.icon ?? 'star');
  const [isActive, setIsActive] = useState(achievement?.is_active ?? true);

  const needsThreshold = THRESHOLD_CRITERIA.includes(criterion);

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!name.trim()) return;
        onSubmit({
          name: name.trim(),
          code: code.trim() || undefined,
          description: description.trim(),
          criterion,
          threshold: needsThreshold ? Number(threshold) : null,
          points: Number(points) || 0,
          icon,
          is_active: isActive,
        });
      }}
    >
      <h4 className="text-sm font-semibold text-neutral-800">
        {achievement ? t('courseAchievements.editAchievement') : t('courseAchievements.newAchievement')}
      </h4>
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="text-xs text-neutral-600 sm:col-span-2">
          {t('common.name')}
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
            maxLength={120}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseAchievements.formCode')}
          <input
            value={code}
            onChange={(event) => setCode(event.target.value)}
            placeholder={t('courseAchievements.formCodeHint')}
            maxLength={64}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600 sm:col-span-3">
          {t('common.description')}
          <input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseAchievements.formCriterion')}
          <select
            value={criterion}
            onChange={(event) => setCriterion(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          >
            {CRITERIA.map((value) => (
              <option key={value} value={value}>
                {criterionLabel(value, t)}
              </option>
            ))}
          </select>
        </label>
        {needsThreshold ? (
          <label className="text-xs text-neutral-600">
            {t('courseAchievements.formThreshold')}
            <input
              type="number"
              min={0}
              max={100}
              step="0.01"
              value={threshold}
              onChange={(event) => setThreshold(event.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
        ) : null}
        <label className="text-xs text-neutral-600">
          {t('courseAchievements.formPoints')}
          <input
            type="number"
            min={0}
            max={1000}
            value={points}
            onChange={(event) => setPoints(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseAchievements.formIcon')}
          <select
            value={icon}
            onChange={(event) => setIcon(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          >
            {Object.keys(ICONS).map((value) => (
              <option key={value} value={value}>
                {ICONS[value]} {value}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-xs text-neutral-600">
          <input
            type="checkbox"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />
          {t('courseAchievements.formActive')}
        </label>
      </div>
      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !name.trim()}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending ? t('common.saving') : t('common.save')}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('common.cancel')}
        </button>
      </div>
    </form>
  );
}
