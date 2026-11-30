import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { groupsApi } from '@/api/groups';
import { unpackList } from '@/api/pagination';
import { Avatar } from '@/components/Avatar';
import type { GroupSet } from '@/types/models';

/**
 * Course groups panel (Blackboard parity rows #43–47).
 *
 * Instructors: create sets, add groups, random-distribute, copy (reuse).
 * Students: see their group and join/leave in self-enrollment sets.
 */
export function Groups({
  offeringId,
  isStaff,
  isStudent,
}: {
  offeringId: number;
  isStaff: boolean;
  isStudent: boolean;
}) {
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();

  const { data } = useQuery({
    queryKey: ['group-sets', offeringId],
    queryFn: async () => {
      const res = await groupsApi.list(offeringId);
      return res.data;
    },
    enabled: open,
  });

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['group-sets', offeringId] });

  const createSet = useMutation({
    mutationFn: (name: string) =>
      groupsApi.create({ offering: offeringId, name }),
    onSuccess: invalidate,
  });

  // The group-sets endpoint is paginated — unpackList handles both the
  // bare-array and {results} envelope shapes.
  const sets = unpackList(data);

  return (
    <div>
      <button
        onClick={() => setOpen(!open)}
        className="text-xs text-neutral-500 hover:text-primary-600 font-medium inline-flex items-center gap-1"
        aria-expanded={open}
      >
        <span aria-hidden="true">👥</span>
        {open ? 'Hide groups' : 'Groups'}
      </button>

      {open && (
        <div className="mt-2 space-y-2">
          {isStaff && (
            <button
              onClick={() => {
                const name = window.prompt('Group set name?');
                if (name) createSet.mutate(name);
              }}
              disabled={createSet.isPending}
              className="text-xs text-primary-600 hover:text-primary-700 font-medium"
            >
              + New group set
            </button>
          )}

          {sets.length === 0 && (
            <p className="text-xs text-neutral-400">No group sets yet.</p>
          )}

          {sets.map((set) => (
            <GroupSetCard
              key={set.id}
              groupSet={set}
              isStaff={isStaff}
              isStudent={isStudent}
              onChanged={invalidate}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function GroupSetCard({
  groupSet,
  isStaff,
  isStudent,
  onChanged,
}: {
  groupSet: GroupSet;
  isStaff: boolean;
  isStudent: boolean;
  onChanged: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [message, setMessage] = useState('');

  const distribute = useMutation({
    mutationFn: () => groupsApi.distribute(groupSet.id, 2),
    onSuccess: onChanged,
    onError: () => setMessage('Distribution failed.'),
  });

  const copySet = useMutation({
    mutationFn: () => {
      const name = window.prompt('Name for the copied set?', `${groupSet.name} (copy)`);
      if (!name) return Promise.reject(new Error('cancelled'));
      return groupsApi.copy(groupSet.id, name);
    },
    onSuccess: onChanged,
  });

  return (
    <div className="border border-neutral-200 rounded-md bg-white">
      <div className="px-3 py-2 flex items-center justify-between">
        <button
          onClick={() => setExpanded(!expanded)}
          className="text-xs font-medium text-neutral-700"
          aria-expanded={expanded}
        >
          {groupSet.name}
          <span className="ml-2 text-neutral-400 font-normal">
            {groupSet.enroll_type.replace('_', '-')} · {groupSet.groups.length} group
            {groupSet.groups.length === 1 ? '' : 's'}
          </span>
        </button>
        {isStaff && (
          <span className="flex items-center gap-2">
            <button
              onClick={() => distribute.mutate()}
              disabled={distribute.isPending}
              className="text-[11px] text-neutral-400 hover:text-primary-600"
              title="Random-enroll ungrouped students into 2 groups"
            >
              Distribute ×2
            </button>
            <button
              onClick={() => copySet.mutate()}
              className="text-[11px] text-neutral-400 hover:text-primary-600"
            >
              Reuse
            </button>
          </span>
        )}
      </div>
      {message && (
        <p className="px-3 pb-2 text-[11px] text-red-500">{message}</p>
      )}

      {expanded && (
        <div className="border-t border-neutral-100 px-3 py-2 space-y-1.5">
          {groupSet.groups.map((group) => (
            <GroupRow
              key={group.id}
              groupSet={groupSet}
              groupId={group.id}
              name={group.name}
              members={group.memberships}
              isStudent={isStudent}
              onChanged={onChanged}
            />
          ))}
          {groupSet.groups.length === 0 && (
            <p className="text-xs text-neutral-400">No groups in this set.</p>
          )}
        </div>
      )}
    </div>
  );
}

function GroupRow({
  groupSet,
  groupId,
  name,
  members,
  isStudent,
  onChanged,
}: {
  groupSet: GroupSet;
  groupId: number;
  name: string;
  members: GroupSet['groups'][number]['memberships'];
  isStudent: boolean;
  onChanged: () => void;
}) {
  const join = useMutation({
    mutationFn: () => groupsApi.join(groupSet.id, groupId),
    onSuccess: () => {
      window.alert(`Joined ${name}`);
      onChanged();
    },
    onError: (err: any) =>
      window.alert(err?.response?.data?.detail?.[0] || 'Could not join.'),
  });

  const canSelfJoin =
    isStudent && groupSet.enroll_type === 'self_enrollment';

  return (
    <div className="flex items-center justify-between text-xs">
      <span className="text-neutral-700">
        {name}
        <span className="ml-2 text-neutral-400">
          {members.length > 0
            ? members.map((m) => m.student_name).join(', ')
            : 'empty'}
        </span>
      </span>
      {members.length > 0 && (
        <span className="flex -space-x-1.5" aria-hidden="true">
          {members.slice(0, 5).map((m) => (
            <Avatar
              key={m.id}
              src={m.avatar_url}
              firstName={m.student_name}
              lastName=""
              userId={m.student_id}
              size="xs"
              className="ring-2 ring-white"
            />
          ))}
        </span>
      )}
      {canSelfJoin && (
        <button
          onClick={() => join.mutate()}
          disabled={join.isPending}
          className="text-[11px] text-primary-600 hover:text-primary-700 font-medium"
        >
          Join
        </button>
      )}
    </div>
  );
}
