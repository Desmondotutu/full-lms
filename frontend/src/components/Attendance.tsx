import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  attendanceApi,
  type AttendanceGrid,
  type AttendanceMeeting,
} from '@/api/attendance';
import { Avatar } from '@/components/Avatar';

const STATUSES = ['present', 'late', 'absent', 'excused'] as const;

const activeStatusClass: Record<string, string> = {
  present: 'bg-green-500 border-green-500 text-white',
  late: 'bg-amber-400 border-amber-400 text-white',
  absent: 'bg-red-400 border-red-400 text-white',
  excused: 'bg-blue-300 border-blue-300 text-white',
};

/**
 * Instructor attendance panel per offering (Blackboard parity row #66):
 * create meetings, mark present/late/absent/excused per student, lock
 * meetings, and push attendance into the gradebook as a weighted column.
 */
export function Attendance({
  offeringId,
  canManage,
}: {
  offeringId: number;
  canManage: boolean;
}) {
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();

  const { data } = useQuery({
    queryKey: ['attendance-meetings', offeringId],
    queryFn: async () => {
      const res = await attendanceApi.list(offeringId);
      return res.data;
    },
    enabled: open && canManage,
  });

  const createMeeting = useMutation({
    mutationFn: (meeting_date: string) =>
      attendanceApi.create({ offering: offeringId, meeting_date }),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['attendance-meetings', offeringId],
      }),
  });

  const syncGradebook = useMutation({
    mutationFn: () => attendanceApi.syncGradebook(offeringId),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['attendance-meetings', offeringId],
      }),
  });

  if (!canManage) return null;

  const meetings = data ?? [];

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
        <div className="mt-2 space-y-2">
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
                : 'Sync to gradebook (10%)'}
            </button>
          </div>

          {meetings.length === 0 && (
            <p className="text-xs text-neutral-400">
              No meetings yet — add a date above to start taking attendance.
            </p>
          )}

          {meetings.map((meeting) => (
            <MeetingCard
              key={meeting.id}
              meeting={meeting}
              offeringId={offeringId}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function MeetingCard({
  meeting,
  offeringId,
}: {
  meeting: AttendanceMeeting;
  offeringId: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const queryClient = useQueryClient();
  const invalidate = () => {
    queryClient.invalidateQueries({
      queryKey: ['attendance-grid', meeting.id],
    });
    queryClient.invalidateQueries({
      queryKey: ['attendance-meetings', offeringId],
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
          onClick={() => setExpanded(!expanded)}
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
                  {Math.round(row.attendance_ratio * 100)}%
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
