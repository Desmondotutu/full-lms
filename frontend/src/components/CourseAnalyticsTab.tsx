import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { courseAnalyticsApi, type CourseAnalyticsPayload } from '@/api/courseTabs';
import { CourseReportsPanel } from '@/components/CourseReportsPanel';
import { RetentionCenterPanel } from '@/components/RetentionCenterPanel';
import { StudentActivityTable } from '@/components/StudentActivityTable';

/**
 * The Analytics tab: one course's numbers, for its staff.
 *
 * Five blocks from one request — roster, attendance, grades, content
 * completion and weekly activity — because the question the tab answers is
 * "how is this cohort doing", and five separate spinners answering it in five
 * different moments is how a reader ends up comparing numbers from two
 * different points in time.
 *
 * The aggregate blocks come first. Below them (P2 item 9) sit the
 * per-student surfaces Blackboard instructors expect on this tab —
 * Course Activity table, Retention Center and Course Reports. Those
 * name students, so each is its own instructor-only, FERPA-audited API
 * read; the aggregate payload above still names nobody.
 *
 * A figure with nothing behind it shows as "—", not 0 %: a course with no
 * sessions held has no attendance rate, and printing 0 % would say the class
 * is failing.
 */

function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`;
}

function decimalPercent(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? '—' : `${value.toFixed(digits)}%`;
}

function StatCard({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="rounded border border-neutral-200 bg-white p-3">
      <p className="text-xs text-neutral-500">{label}</p>
      <p className="mt-1 text-lg font-semibold text-neutral-900">{value}</p>
      {hint ? <p className="mt-0.5 text-xs text-neutral-500">{hint}</p> : null}
    </div>
  );
}

export function CourseAnalyticsTab({
  offeringId,
  offerings = [],
  canView,
}: {
  offeringId: number;
  offerings?: { id: number; section: string; term_name?: string }[];
  /** Instructor-only per the spec; the API refuses a learner's call as well. */
  canView: boolean;
}) {
  const { t } = useTranslation();
  const [sectionId, setSectionId] = useState(offeringId);
  const activeOfferingId = offerings.some((row) => row.id === sectionId) ? sectionId : offeringId;

  const query = useQuery({
    queryKey: ['course-analytics', activeOfferingId],
    queryFn: async () => (await courseAnalyticsApi.get(activeOfferingId)).data,
    enabled: canView && !!activeOfferingId,
  });

  if (!canView) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <h3 className="text-sm font-semibold text-neutral-800">
          {t('courseAnalytics.instructorOnlyTitle')}
        </h3>
        <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
          {t('courseAnalytics.instructorOnlyBody')}
        </p>
      </div>
    );
  }

  if (!activeOfferingId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">{t('courseAnalytics.noOffering')}</p>
      </div>
    );
  }

  if (query.isLoading) {
    return <p className="text-sm text-neutral-500">{t('common.loading')}</p>;
  }
  if (query.isError || !query.data) {
    return <p className="text-sm text-danger-700">{t('common.error')}</p>;
  }

  const data: CourseAnalyticsPayload = query.data;
  const { roster, attendance, grades, content, activity } = data;
  const maxWeek = Math.max(
    1,
    ...activity.weeks.map((week) => week.completions + week.submissions),
  );
  const maxLetters = Math.max(1, ...grades.letter_distribution.map((row) => row.count));

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-neutral-800">
            {t('courseAnalytics.title')}
          </h3>
          <p className="text-xs text-neutral-500">
            {t('courseAnalytics.subtitle', {
              code: data.offering.code,
              section: data.offering.section,
              term: data.offering.term_name,
            })}
          </p>
        </div>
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
      </header>

      {/* ── Roster & attendance ─────────────────────────────────────────── */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label={t('courseAnalytics.activeLearners')}
          value={String(roster.active)}
          hint={t('courseAnalytics.rosterHint', {
            completed: roster.completed,
            withdrawn: roster.withdrawn,
          })}
        />
        <StatCard
          label={t('courseAnalytics.attendanceRate')}
          value={attendance.has_sessions ? percent(attendance.average_rate) : '—'}
          hint={
            attendance.has_sessions
              ? t('courseAnalytics.attendanceHint', {
                  sessions: attendance.meetings,
                  recorded: attendance.marks_recorded,
                })
              : t('courseAnalytics.noSessionsYet')
          }
        />
        <StatCard
          label={t('courseAnalytics.averageGrade')}
          value={decimalPercent(grades.average_percent)}
          hint={t('courseAnalytics.gradeHint', {
            records: grades.records,
            published: grades.published,
          })}
        />
        <StatCard
          label={t('courseAnalytics.contentCompletion')}
          value={percent(content.completion_rate)}
          hint={t('courseAnalytics.contentHint', {
            items: content.items,
            modules: content.modules,
          })}
        />
      </div>

      {/* ── Attendance mix ─────────────────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAnalytics.attendanceMix')}
        </h4>
        {attendance.marks_recorded === 0 ? (
          <p className="mt-1 text-xs text-neutral-500">{t('courseAnalytics.noMarks')}</p>
        ) : (
          <>
            {/* The status names are the attendance panel's own keys, so the
                two screens cannot call the same mark two different things. */}
            <ul className="mt-2 flex flex-wrap gap-3 text-xs text-neutral-700">
              {([
                ['present', t('attendance.settings.present')],
                ['late', t('attendance.settings.late')],
                ['absent', t('attendance.settings.absent')],
                ['excused', t('attendance.settings.excused')],
              ] as const).map(([key, label]) => (
                <li key={key}>
                  {t('courseAnalytics.markLine', {
                    label,
                    count: attendance.marks[key],
                  })}
                </li>
              ))}
              <li className="text-neutral-500">
                {t('courseAnalytics.markLine', {
                  label: t('courseAnalytics.unmarked'),
                  count: attendance.marks.unmarked,
                })}
              </li>
            </ul>
            <div className="mt-2 flex h-2 overflow-hidden rounded">
              {[
                ['present', 'bg-emerald-500'],
                ['late', 'bg-amber-400'],
                ['absent', 'bg-rose-500'],
                ['excused', 'bg-slate-400'],
              ].map(([key, className]) => {
                const count = attendance.marks[key as keyof typeof attendance.marks] as number;
                if (!count) return null;
                return (
                  <span
                    key={key}
                    className={className}
                    style={{ width: `${(count / attendance.marks_recorded) * 100}%` }}
                    title={`${key}: ${count}`}
                  />
                );
              })}
            </div>
          </>
        )}
        {/* The same three buckets the attendance overview prints, under the
            same labels, so a disagreement between the two screens would be
            visible rather than hidden in two sets of wording. */}
        <ul className="mt-2 flex flex-wrap gap-3 text-xs text-neutral-600">
          <li>
            {t('attendance.overview.perfect')}: <strong>{attendance.perfect}</strong>
          </li>
          <li>
            {t('attendance.overview.atOrAbove')}: <strong>{attendance.at_or_above}</strong>
          </li>
          <li>
            {t('attendance.overview.below')}: <strong>{attendance.below}</strong>
          </li>
        </ul>
      </section>

      {/* ── Weekly activity ────────────────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAnalytics.activityTitle')}
        </h4>
        <p className="text-xs text-neutral-500">{t('courseAnalytics.activityHint')}</p>
        {activity.weeks.every((week) => week.completions + week.submissions === 0) ? (
          <p className="mt-2 text-xs text-neutral-500">{t('courseAnalytics.noActivity')}</p>
        ) : (
          <ul className="mt-3 flex items-end gap-2" aria-label={t('courseAnalytics.activityTitle')}>
            {activity.weeks.map((week) => {
              const total = week.completions + week.submissions;
              return (
                <li
                  key={week.week}
                  className="flex flex-1 flex-col items-center gap-1"
                  title={t('courseAnalytics.weekTooltip', {
                    week: week.week,
                    completions: week.completions,
                    submissions: week.submissions,
                  })}
                >
                  <span
                    className="w-full rounded-t bg-primary-500"
                    style={{ height: `${Math.max(2, (total / maxWeek) * 64)}px` }}
                  />
                  <span className="text-[10px] text-neutral-500">{week.week.slice(5)}</span>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* ── Grades ─────────────────────────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAnalytics.gradesTitle')}
        </h4>
        <p className="text-xs text-neutral-500">
          {t('courseAnalytics.gradesHint', {
            components: grades.components,
            weight: grades.weight_total,
          })}
        </p>
        {grades.by_component.length === 0 ? (
          <p className="mt-2 text-xs text-neutral-500">{t('courseAnalytics.noComponents')}</p>
        ) : (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="text-neutral-500">
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAnalytics.component')}
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAnalytics.weight')}
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAnalytics.graded')}
                  </th>
                  <th scope="col" className="py-1 pr-2 font-medium">
                    {t('courseAnalytics.missing')}
                  </th>
                  <th scope="col" className="py-1 font-medium">
                    {t('courseAnalytics.average')}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100 text-neutral-800">
                {grades.by_component.map((component) => (
                  <tr key={component.id}>
                    <td className="py-1 pr-2">{component.name}</td>
                    <td className="py-1 pr-2 tabular-nums">{component.weight}%</td>
                    <td className="py-1 pr-2 tabular-nums">{component.graded}</td>
                    <td className="py-1 pr-2 tabular-nums">{component.missing}</td>
                    <td className="py-1 tabular-nums">
                      {decimalPercent(component.average_percent)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {grades.letter_distribution.length > 0 ? (
          <ul className="mt-3 space-y-1">
            {grades.letter_distribution.map((row) => (
              <li key={row.letter} className="flex items-center gap-2 text-xs text-neutral-700">
                <span className="w-8 font-medium">{row.letter}</span>
                <span
                  className="h-2 rounded bg-primary-400"
                  style={{ width: `${(row.count / maxLetters) * 60}%`, minWidth: '4px' }}
                />
                <span className="tabular-nums">{row.count}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-xs text-neutral-500">{t('courseAnalytics.noGradeRecords')}</p>
        )}
      </section>

      {/* ── Content ────────────────────────────────────────────────────── */}
      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {t('courseAnalytics.contentTitle')}
        </h4>
        <p className="text-xs text-neutral-500">
          {t('courseAnalytics.contentSummary', {
            completed: content.completed_rows,
            possible: content.possible_rows,
            started: content.started_rows,
          })}
        </p>
        {content.least_completed.length === 0 ? (
          <p className="mt-2 text-xs text-neutral-500">{t('courseAnalytics.noItems')}</p>
        ) : (
          <>
            <p className="mt-2 text-xs font-medium text-neutral-600">
              {t('courseAnalytics.leastCompleted')}
            </p>
            <ul className="mt-1 space-y-1">
              {content.least_completed.map((item) => (
                <li
                  key={item.content_item_id}
                  className="flex items-center justify-between gap-3 text-xs text-neutral-700"
                >
                  <span className="truncate">{item.title}</span>
                  <span className="shrink-0 tabular-nums">{percent(item.completion_rate)}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
      {/* ── Per-student activity, retention, reports (P2 item 9) ────── */}
      <StudentActivityTable offeringId={activeOfferingId} />
      <RetentionCenterPanel offeringId={activeOfferingId} />
      <CourseReportsPanel offeringId={activeOfferingId} />
    </section>
  );
}
