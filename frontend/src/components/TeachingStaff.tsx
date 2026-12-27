import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { teachingApi } from '@/api/teaching';
import { unpackList } from '@/api/pagination';
import { Avatar } from '@/components/Avatar';
import type { TeachingAssignment } from '@/types/models';

const ROLE_OPTIONS = [
  { value: 'ta', label: 'Teaching Assistant' },
  { value: 'course_builder', label: 'Course Builder' },
  { value: 'assistant', label: 'Assistant' },
  { value: 'examiner', label: 'Examiner' },
  { value: 'grader', label: 'Grader' },
  { value: 'guest', label: 'Observer (Guest)' },
];

interface TeachingStaffProps {
  offeringId: number;
  canManage: boolean;
}

interface UserSearchHit {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
}

export function TeachingStaff({ offeringId, canManage }: TeachingStaffProps) {
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState(false);
  const [role, setRole] = useState('ta');
  const [search, setSearch] = useState('');
  const [selectedUser, setSelectedUser] = useState<UserSearchHit | null>(null);

  const { data: assignmentsResp, isLoading } = useQuery({
    queryKey: ['teaching-assignments', offeringId],
    queryFn: async () => {
      const res = await teachingApi.listAssignments({ offering: String(offeringId) });
      return res.data;
    },
    enabled: expanded,
  });
  const assignments = unpackList<TeachingAssignment>(assignmentsResp);

  const formattedAssignments = assignments.map((a) => ({
    ...a,
    user_name: a.user_name ?? '',
    avatar_url: a.avatar_url ?? '',
    role_display: a.role_display ?? '',
  }));

  const { data: usersResp } = useQuery({
    queryKey: ['user-search', search],
    queryFn: async () => {
      const res = await apiClient.get('/users/search/', {
        params: { q: search },
      });
      return res.data;
    },
    enabled: expanded && canManage && search.length >= 2 && !selectedUser,
  });
  const userHits: UserSearchHit[] = Array.isArray(usersResp)
    ? usersResp
    : unpackList<UserSearchHit>(usersResp);

  const addAssignment = useMutation({
    mutationFn: () =>
      teachingApi.createAssignment({
        offering: offeringId,
        user: selectedUser!.id,
        role,
      }),
    onSuccess: () => {
      setSelectedUser(null);
      setSearch('');
      queryClient.invalidateQueries({ queryKey: ['teaching-assignments', offeringId] });
    },
    meta: { toast: { success: 'Role assigned.' } },
  });

  const removeAssignment = useMutation({
    mutationFn: (id: number) => teachingApi.deleteAssignment(id),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['teaching-assignments', offeringId] }),
    meta: { toast: { success: 'Role removed.' } },
  });

  return (
    <div className="text-sm">
      <button
        onClick={() => setExpanded(!expanded)}
        className="text-xs text-neutral-500 hover:text-primary-700 font-medium"
        aria-expanded={expanded}
      >
        Staff {expanded ? '▾' : '▸'}
      </button>

      {expanded && (
        <div className="mt-2 space-y-1">
          {isLoading ? (
            <p className="text-xs text-neutral-400">Loading…</p>
          ) : assignments.length === 0 ? (
            <p className="text-xs text-neutral-400">
              No additional teaching roles assigned.
            </p>
          ) : (
            assignments.map((a) => (
              <div key={a.id} className="flex items-center justify-between">
                <span className="text-xs text-neutral-700 flex items-center gap-1.5">
                  {(() => {
                    const fa = formattedAssignments.find((x) => x.id === a.id);
                    return (
                      <>
                        <Avatar
                          src={fa?.avatar_url}
                          firstName={fa?.user_name.split(' ')[0] ?? ''}
                          lastName=""
                          userId={a.user}
                          size="xs"
                        />
                        {fa?.user_name} — <span className="text-neutral-500">{fa?.role_display}</span>
                      </>
                    );
                  })()}
                </span>
                {canManage && (
                  <button
                    onClick={() => removeAssignment.mutate(a.id)}
                    className="text-xs text-red-500 hover:text-red-700"
                    aria-label={`Remove ${a.role_display} role from ${a.user_name}`}
                  >
                    ×
                  </button>
                )}
              </div>
            ))
          )}

          {canManage && (
            <div className="pt-2 border-t border-neutral-100">
              <div className="flex gap-2">
                <select
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  className="text-xs border border-neutral-300 rounded px-1.5 py-1"
                  aria-label="Role"
                >
                  {ROLE_OPTIONS.map((r) => (
                    <option key={r.value} value={r.value}>{r.label}</option>
                  ))}
                </select>
                <input
                  value={selectedUser ? `${selectedUser.first_name} ${selectedUser.last_name}` : search}
                  onChange={(e) => {
                    setSelectedUser(null);
                    setSearch(e.target.value);
                  }}
                  placeholder="Search by name or email…"
                  className="flex-1 text-xs border border-neutral-300 rounded px-1.5 py-1"
                  aria-label="Search user by name or email"
                />
                <button
                  onClick={() => selectedUser && addAssignment.mutate()}
                  disabled={!selectedUser || addAssignment.isPending}
                  className="text-xs px-2 py-1 bg-primary-600 text-white rounded hover:bg-primary-700 disabled:opacity-50"
                >
                  Assign
                </button>
              </div>
              {!selectedUser && userHits.length > 0 && (
                <ul className="mt-1 border border-neutral-200 rounded divide-y divide-neutral-100 max-h-32 overflow-y-auto">
                  {userHits.map((u) => (
                    <li key={u.id}>
                      <button
                        onClick={() => setSelectedUser(u)}
                        className="w-full text-left text-xs px-2 py-1 hover:bg-neutral-50 flex items-center gap-1.5"
                      >
                        <Avatar
                          src={(u as any).avatar_url}
                          firstName={u.first_name}
                          lastName={u.last_name}
                          userId={u.id}
                          size="xs"
                        />
                        {u.first_name} {u.last_name} · {u.email} · {u.role}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
