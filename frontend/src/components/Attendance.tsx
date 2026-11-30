import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  attendanceApi,
  type AttendanceGrade,
  type AttendanceGrid,
  type AttendanceMeeting,
  type AttendanceOverview,
} from '@/api/attendance';
import { unpackList } from '@/api/pagination';
import { Avatar } from '@/components/Avatar';
import { AttendanceSettingsPanel } from '@/components/AttendanceSettingsPanel';

const STATUSES = ['present', 'late', 'absent', 'excused'] as const;
type Status = (typeof STATUSES)[number];

const activeStatusClass: Record<string, string> = {
  present: 'bg-green-500 border-green-500 text-white',
  late: 'bg-amber-400 border-amber-400 text-white',
  absent: 'bg-red-400 border-red-400 text-white',
  excused: 'bg-blue-300 border-blue-300 text-white',
};

/**
 * §5.2.3 — how a marked session reads in the overall grid: an icon and the
 * status in words, coloured so a term can be scanned column by column. The
 * labels are the ones the settings panel already uses for the same statuses.
 */
const STATUS_META: Record<Status, { glyph: string; pill: string; labelKey: string }> = {
  present: {
    glyph: '✓',
    pill: 'bg-green-100 text-green-800',
    labelKey: 'attendance.settings.present',
  },
  late: {
    glyph: '◷',
    pill: 'bg-amber-100 text-amber-800',
    labelKey: 'attendance.settings.late',
  },
  absent: {
    glyph: '✕',
    pill: 'bg-red-100 text-red-800',
    labelKey: 'attendance.settings.absent',
  },
  excused: {
    glyph: '⊘',
    pill: 'bg-blue-100 text-blue-800',
    labelKey: 'attendance.settings.excused',
  },
};

/** Today in the same shape the API dates sessions with (YYYY-MM-DD). */
function todayIso() {
  const now = new Date();
  return [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, '0'),
    String(now.getDate()).padStart(2, '0'),
  ].join('-');
}

/** Session column header: `3/19/25`, in the reader's own locale. */
function shortDate(iso: string) {
  const parsed = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString(undefined, {
    month: 'numeric',
    day: 'numeric',
    year: '2-digit',
  });
}

/**
 * Instructor attendance panel per offering (Blackboard parity row #66):
 * create meetings, mark present/late/absent/excused per student, lock
 * meetings, and push attendance into the gradebook as a weighted column.
 *
 * §5.1.1's segmented toggle sits at the top: **Overall** is the §5.2 view
 * (stats bar + a session grid for the whole term), **Meeting** is the marking
 * view. The eye icon that opens the settings panel (§5.3) sits beside it.
 */
export function Attendance({
  offeringId,
  canManage,
}: {
  offeringId: number;
  canManage: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<'overall' | 'meeting'>('meeting');
  // Which session's marking grid is open — lifted so a Mark link in the
  // overall grid can jump straight into it.
  const [expandedMeetingId, setExpandedMeetingId] = useState<number | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const queryClient = useQueryClient();

  const { data } = useQuery({
    queryKey: ['attendance-meetings', offeringId],
    queryFn: async () => {
      const res = await attendanceApi.list(offeringId);
      return res.data;
    },
    enabled: open && canManage,
  });

  const { data: overview, isLoading: overviewLoading } = useQuery({
    queryKey: ['attendance-overview', offeringId],
    queryFn: async () => {
      const res = await attendanceApi.overall(offeringId);
      return res.data;
    },
    enabled: open && canManage,
  });

  const createMeeting = useMutation({
    mutationFn: (meeting_date: string) =>
      attendanceApi.create({ offering: offeringId, meeting_date }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({
        queryKey: ['attendance-meetings', offeringId],
      });
      queryClient.invalidateQueries({
        queryKey: ['attendance-overview', offeringId],
      });
      // The session was created to be marked: land on it.
      setView('meeting');
      setExpandedMeetingId(res.data.id);
    },
  });

  const syncGradebook = useMutation({
    // No weight: the settings panel owns that number, so a plain resync
    // keeps whatever the instructor saved there.
    mutationFn: () => attendanceApi.syncGradebook(offeringId),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['attendance-meetings', offeringId],
      }),
  });

  if (!canManage) return null;

  // The meetings endpoint paginates: unwrap `{count, results}` before map().
  const meetings = unpackList(data);

  return (
    <div>
      <button
        onClick={() => setOpen(!open)}
        className="text-xs text-neutral-500 hover:text-primary-600 font-medium inline-flex items-center gap-1"
        aria-expanded={open}
      >
        <span aria-hidden="true">🗓️</span>
        {open ? 'Hide attendance' : 'Attendance'}
      </button>

      {open && (
        <div className="mt-2 space-y-3">
          {/* §5.1.1 — `Overall | Meeting` + the §5.3 settings gear. */}
          <div className="flex items-center justify-between gap-2">
            <div
              role="tablist"
              aria-label={t('attendance.overview.tabs')}
              className="inline-flex items-center rounded-md border border-neutral-200 p-0.5"
            >
              <button
                type="button"
                role="tab"
                aria-selected={view === 'overall'}
                onClick={() => setView('overall')}
                className={`px-3 py-1 text-xs font-medium rounded transition-colors ${
                  view === 'overall'
                    ? 'bg-primary-600 text-white'
                    : 'text-neutral-600 hover:bg-neutral-50'
                }`}
              >
                {t('attendance.overview.title')}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={view === 'meeting'}
                onClick={() => setView('meeting')}
                className={`px-3 py-1 text-xs font-medium rounded transition-colors ${
                  view === 'meeting'
                    ? 'bg-primary-600 text-white'
                    : 'text-neutral-600 hover:bg-neutral-50'
                }`}
              >
                {t('attendance.overview.meetingTab')}
              </button>
            </div>

            {/* §5.3 — the gear opens the attendance settings panel. */}
            <button
              onClick={() => setSettingsOpen(true)}
              aria-label={t('attendance.settings.openSettings')}
              title={t('attendance.settings.openSettings')}
              className="text-neutral-400 hover:text-neutral-700"
            >
              <svg
                className="w-4 h-4"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={1.7}
                  d="M10.343 3.94c.09-.542.56-.94 1.11-.94h1.093c.55 0 1.02.398 1.11.94l.149.894c.07.424.384.764.78.93.398.164.855.142 1.205-.108l.737-.527a1.125 1.125 0 011.45.12l.773.774c.39.389.44 1.002.12 1.45l-.527.737c-.25.35-.272.806-.107 1.204.165.397.505.71.93.78l.893.15c.543.09.94.56.94 1.109v1.094c0 .55-.397 1.02-.94 1.11l-.893.149c-.425.07-.765.383-.93.78-.165.398-.143.854.107 1.204l.527.738c.32.447.269 1.06-.12 1.45l-.774.773a1.125 1.125 0 01-1.449.12l-.738-.527c-.35-.25-.806-.272-1.203-.107-.397.165-.71.505-.781.929l-.149.894c-.09.542-.56.94-1.11.94h-1.094c-.55 0-1.019-.398-1.11-.94l-.148-.894c-.071-.424-.384-.764-.781-.93-.398-.164-.854-.142-1.204.108l-.738.527c-.447.32-1.06.269-1.45-.12l-.773-.774a1.125 1.125 0 01-.12-1.45l.527-.737c.25-.35.273-.806.108-1.204-.165-.397-.505-.71-.93-.78l-.894-.15c-.542-.09-.94-.56-.94-1.109v-1.094c0-.55.398-1.02.94-1.11l.894-.149c.424-.07.765-.383.93-.78.165-.398.143-.854-.107-1.204l-.527-.738a1.125 1.125 0 01.12-1.45l.773-.773a1.125 1.125 0 011.45-.12l.737.527c.35.25.807.272 1.204.107.397-.165.71-.505.78-.929l.15-.894z"
                />
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={1.7}
                  d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
                />
              </svg>
            </button>
          </div>

          {view === 'meeting' && (
            <div className="flex items-center gap-2">
              <input
                type="date"
                aria-label="New meeting date"
                className="text-xs border border-neutral-200 rounded px-2 py-1"
                onChange={(e) => {
                  if (e.target.value) createMeeting.mutate(e.target.value);
                  e.target.value = '';
                }}
                disabled={createMeeting.isPending}
              />
              <button
                onClick={() => syncGradebook.mutate()}
                disabled={syncGradebook.isPending}
                className="text-xs text-primary-600 hover:text-primary-700 font-medium"
              >
                {syncGradebook.isPending
                  ? 'Syncing…'
                  : t('attendance.settings.syncGradebook')}
              </button>
            </div>
          )}

          {view === 'meeting' ? (
            <>
              {meetings.length === 0 && (
                <p className="text-xs text-neutral-400">
                  {t('attendance.overview.empty')}
                </p>
              )}

              {meetings.map((meeting) => (
                <MeetingCard
                  key={meeting.id}
                  meeting={meeting}
                  offeringId={offeringId}
                  expanded={expandedMeetingId === meeting.id}
                  onToggle={() =>
                    setExpandedMeetingId(
                      expandedMeetingId === meeting.id ? null : meeting.id,
                    )
                  }
                />
              ))}
            </>
          ) : (
            <OverallView
              loading={overviewLoading}
              overview={overview}
              onAddToday={() => createMeeting.mutate(todayIso())}
              addingToday={createMeeting.isPending}
              onMark={(meetingId) => {
                setView('meeting');
                setExpandedMeetingId(meetingId);
              }}
            />
          )}
        </div>
      )}

      <AttendanceSettingsPanel
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        offeringId={offeringId}
      />
    </div>
  );
}

/** Anything with an overall figure: a meeting-grid row or an overview row. */
interface ScoredRow {
  attendance_ratio: number;
  attendance_grade?: AttendanceGrade;
}

/**
 * §5.2 overall view: the stats bar over the session matrix.
 *
 * Percentages (and the letter, grade point or completion the offering's
 * grading scale turns them into) come from the §5.3 attendance settings — the
 * same figures the marking view shows, so the two cannot disagree.
 */
function OverallView({
  overview,
  loading,
  onMark,
  onAddToday,
  addingToday,
}: {
  overview: AttendanceOverview | undefined;
  loading: boolean;
  onMark: (meetingId: number) => void;
  onAddToday: () => void;
  addingToday: boolean;
}) {
  const { t } = useTranslation();
  const [fullScreen, setFullScreen] = useState(false);

  if (loading || !overview) {
    return <p className="text-xs text-neutral-400">{t('attendance.overview.loading')}</p>;
  }

  const { stats, meetings, students } = overview;
  const todaysMeeting = meetings.find((m) => m.date === todayIso()) ?? null;

  const statsBar = (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      <span className="inline-flex items-baseline gap-2">
        <span className="px-2.5 py-1 rounded-full bg-green-100 text-green-800 text-sm font-semibold">
          {stats.has_sessions
            ? `${(stats.average_ratio * 100).toFixed(1)}%`
            : '—'}
        </span>
        <span className="text-xs text-neutral-500">
          {t('attendance.overview.average')}
        </span>
      </span>
      <StatCount
        count={stats.perfect}
        share={stats.perfect_share}
        label={t('attendance.overview.perfect')}
      />
      <StatCount
        count={stats.at_or_above}
        share={stats.at_or_above_share}
        label={t('attendance.overview.atOrAbove')}
      />
      <StatCount
        count={stats.below}
        share={stats.below_share}
        label={t('attendance.overview.below')}
      />
      {!fullScreen && (
        <button
          type="button"
          onClick={() => setFullScreen(true)}
          aria-label={t('attendance.overview.expand')}
          title={t('attendance.overview.expand')}
          className="ms-auto text-neutral-400 hover:text-neutral-700"
        >
          <svg
            className="w-4 h-4"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={1.7}
              d="M4 9V5a1 1 0 011-1h4M15 4h4a1 1 0 011 1v4M20 15v4a1 1 0 01-1 1h-4M9 20H5a1 1 0 01-1-1v-4"
            />
          </svg>
        </button>
      )}
    </div>
  );

  const grid = (
    <div className="overflow-x-auto border border-neutral-200 rounded-md">
      <table className="text-xs border-collapse">
        <thead>
          <tr className="bg-neutral-50">
            <th
              scope="col"
              className="sticky left-0 z-10 bg-neutral-50 text-left px-3 py-2 font-medium text-neutral-500 whitespace-nowrap"
            >
              {t('attendance.overview.student')}
            </th>
            <th
              scope="col"
              className="text-left px-3 py-2 font-medium text-neutral-500 whitespace-nowrap"
            >
              {t('attendance.overview.overallScore')}
            </th>
            {meetings.map((meeting) => (
              <th
                key={meeting.id}
                scope="col"
                title={meeting.topic || undefined}
                className="text-left px-3 py-2 font-medium text-neutral-500 whitespace-nowrap"
              >
                {shortDate(meeting.date)}
              </th>
            ))}
            {/* Today is pinned last so the current session is always in view. */}
            <th
              scope="col"
              className="text-left px-3 py-2 font-medium whitespace-nowrap border-s border-neutral-200"
            >
              <span className={todaysMeeting ? 'text-primary-700' : 'text-neutral-500'}>
                {t('attendance.overview.today')}
              </span>
              {!todaysMeeting && (
                <button
                  type="button"
                  onClick={onAddToday}
                  disabled={addingToday}
                  className="ms-2 text-[11px] font-medium text-primary-600 hover:text-primary-700 disabled:opacity-50"
                >
                  {t('attendance.overview.addToday')}
                </button>
              )}
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-neutral-100">
          {students.map((row) => (
            <tr key={row.enrollment_id}>
              <th
                scope="row"
                className="sticky left-0 z-10 bg-white text-left px-3 py-1.5 font-normal text-neutral-800 whitespace-nowrap"
              >
                {row.student_name}
              </th>
              <td className="px-3 py-1.5 whitespace-nowrap">
                <OverallScore row={row} />
              </td>
              {meetings.map((meeting) => (
                <td key={meeting.id} className="px-3 py-1.5 whitespace-nowrap">
                  <SessionCell
                    status={row.cells[String(meeting.id)]}
                    onMark={() => onMark(meeting.id)}
                  />
                </td>
              ))}
              <td className="px-3 py-1.5 whitespace-nowrap border-s border-neutral-100">
                {todaysMeeting ? (
                  <SessionCell
                    status={row.cells[String(todaysMeeting.id)]}
                    onMark={() => onMark(todaysMeeting.id)}
                  />
                ) : (
                  <span className="text-neutral-300">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  if (fullScreen) {
    return (
      <div className="fixed inset-0 z-[80] bg-white overflow-auto p-6">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-semibold text-neutral-900">
            {overview.course_code} · Section {overview.section} · {overview.term}
          </h3>
          <button
            type="button"
            onClick={() => setFullScreen(false)}
            aria-label={t('attendance.overview.collapse')}
            className="text-neutral-500 hover:text-neutral-700 p-1 rounded-md hover:bg-neutral-100"
          >
            <svg
              className="w-5 h-5"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M6 18L18 6M6 6l12 12"
              />
            </svg>
          </button>
        </div>
        {statsBar}
        <div className="mt-3">{grid}</div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {statsBar}
      {grid}
    </div>
  );
}

/**
 * One stat of the §5.2 stats bar: the label, then its count and share.
 *
 * The label leads so the figure is not welded to a noun it would have to
 * agree with — "1 students" is not a sentence any locale should print, and
 * this codebase's translations are single-form (no plural machinery).
 */
function StatCount({
  count,
  share,
  label,
}: {
  count: number;
  share: number;
  label: string;
}) {
  const { t } = useTranslation();
  return (
    <span className="text-xs text-neutral-600">
      {label}{': '}
      <strong className="text-neutral-900">{count}</strong>{' '}
      <span className="text-neutral-400">
        ({t('attendance.overview.classShare', { count: share })})
      </span>
    </span>
  );
}

/**
 * One cell of the session matrix: the mark, or a Mark link into that
 * session's marking grid when the instructor has not marked it yet.
 */
function SessionCell({
  status,
  onMark,
}: {
  status: Status | '' | undefined;
  onMark: () => void;
}) {
  const { t } = useTranslation();

  if (!status) {
    return (
      <button
        type="button"
        onClick={onMark}
        className="text-[11px] font-medium text-primary-600 hover:text-primary-700 underline decoration-dotted"
      >
        {t('attendance.overview.mark')}
      </button>
    );
  }

  const meta = STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full ${meta.pill}`}
    >
      <span aria-hidden="true">{meta.glyph}</span>
      <span>{t(meta.labelKey)}</span>
    </span>
  );
}

/**
 * A student's overall attendance figure, read against the offering's chosen
 * grading scale (§5.3.4).
 *
 * A percentage scale — or a scale whose bands do not cover the figure — reads
 * as the plain percentage, exactly as before the picker existed. Anything
 * else shows the converted grade with the percentage it came from beside it,
 * so a converted figure never hides its own number.
 */
function OverallScore({ row }: { row: ScoredRow }) {
  const { t } = useTranslation();
  const grade = row.attendance_grade;
  const percentage = `${Math.round(row.attendance_ratio * 100)}%`;
  // Bands always carry a label; a figure no band covers has none.
  if (!grade || !grade.letter_grade) {
    return <span className="text-neutral-500">{percentage}</span>;
  }
  const exact = Number.isInteger(grade.percentage)
    ? `${grade.percentage}`
    : grade.percentage.toFixed(1);
  // Completion is a verdict, not a label: read it in the reader's language
  // rather than echoing the API's wording. Both keys are spelled out so the
  // i18n gate can see they are used.
  let display = grade.display;
  if (grade.scale_type === 'pass_fail' && grade.is_passing != null) {
    display = grade.is_passing
      ? t('attendance.grade.complete')
      : t('attendance.grade.incomplete');
  }
  return (
    <span
      className="inline-flex items-baseline gap-1"
      title={grade.scale_name ?? undefined}
    >
      <span className="font-medium text-neutral-700">{display}</span>
      <span className="text-neutral-400">{`(${exact}%)`}</span>
    </span>
  );
}

function MeetingCard({
  meeting,
  offeringId,
  expanded,
  onToggle,
}: {
  meeting: AttendanceMeeting;
  offeringId: number;
  expanded: boolean;
  onToggle: () => void;
}) {
  const queryClient = useQueryClient();
  const invalidate = () => {
    queryClient.invalidateQueries({
      queryKey: ['attendance-grid', meeting.id],
    });
    queryClient.invalidateQueries({
      queryKey: ['attendance-meetings', offeringId],
    });
    // §5.2 — the overall grid shows the same marks, column by column.
    queryClient.invalidateQueries({
      queryKey: ['attendance-overview', offeringId],
    });
  };

  const { data: grid } = useQuery({
    queryKey: ['attendance-grid', meeting.id],
    queryFn: async () => {
      const res = await attendanceApi.grid(meeting.id);
      return res.data;
    },
    enabled: expanded,
  });

  const toggleLock = useMutation({
    mutationFn: () =>
      meeting.records_locked
        ? attendanceApi.unlock(meeting.id)
        : attendanceApi.lock(meeting.id),
    onSuccess: invalidate,
  });

  const mark = useMutation({
    mutationFn: (payload: { enrollment_id: number; status: string }) =>
      attendanceApi.mark(meeting.id, [payload]),
    onSuccess: invalidate,
  });

  const gridData = (grid ?? null) as AttendanceGrid | null;

  return (
    <div className="border border-neutral-200 rounded-md bg-white">
      <div className="px-3 py-2 flex items-center justify-between">
        <button
          onClick={onToggle}
          className="text-xs text-neutral-700 font-medium text-left"
          aria-expanded={expanded}
        >
          {meeting.meeting_date}
          {meeting.topic && (
            <span className="text-neutral-400 font-normal">
              {' '}— {meeting.topic}
            </span>
          )}
          <span className="text-neutral-400 font-normal">
            {' '}· {meeting.marked_count} marked
          </span>
        </button>
        <button
          onClick={() => toggleLock.mutate()}
          disabled={toggleLock.isPending}
          className="text-[11px] text-neutral-400 hover:text-neutral-600"
        >
          {meeting.records_locked ? 'Unlock' : 'Lock'}
        </button>
      </div>

      {expanded && gridData && (
        <table className="w-full text-xs border-t border-neutral-100">
          <tbody>
            {gridData.rows.map((row) => (
              <tr key={row.enrollment_id} className="border-b border-neutral-50">
                <td className="px-3 py-1.5 text-neutral-700">
                  <span className="flex items-center gap-2">
                    <Avatar
                      src={row.avatar_url}
                      firstName={row.student_name}
                      lastName=""
                      userId={row.student_id}
                      size="xs"
                    />
                    {row.student_name}
                  </span>
                </td>
                {STATUSES.map((status) => (
                  <td key={status} className="px-1 py-1.5">
                    <button
                      disabled={gridData.locked || mark.isPending}
                      onClick={() =>
                        mark.mutate({
                          enrollment_id: row.enrollment_id,
                          status,
                        })
                      }
                      aria-label={`${row.student_name}: ${status}`}
                      className={`w-5 h-5 rounded-full border text-[9px] font-semibold ${
                        row.status === status
                          ? activeStatusClass[status]
                          : 'border-neutral-200 text-transparent hover:border-neutral-400'
                      }`}
                    >
                      {status[0].toUpperCase()}
                    </button>
                  </td>
                ))}
                <td className="px-3 py-1.5 text-neutral-400 whitespace-nowrap">
                  <OverallScore row={row} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
