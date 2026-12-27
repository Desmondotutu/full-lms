import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { groupsApi } from '@/api/groups';
import { unpackList } from '@/api/pagination';
import { Avatar } from '@/components/Avatar';
import type { GroupSet } from '@/types/models';

/**
 * Course groups panel (Blackboard parity rows #43–47).
 *
 * Rendered expanded inside the Groups tab: instructors create sets
 * (choosing how students get into groups), add groups, distribute and
 * reuse sets; students see their group and join/leave self-enrollment
 * sets. Previously this was a collapsed disclosure behind a 12px text
 * button, so the tab looked blank, and UI-created sets defaulted to
 * manual enrollment that students could never join.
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
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState('');
  const [enrollType, setEnrollType] =
    useState<GroupSet['enroll_type']>('self_enrollment');
  const [maxSize, setMaxSize] = useState('');

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['group-sets', offeringId],
    queryFn: async () => {
      const res = await groupsApi.list(offeringId);
      return res.data;
    },
  });

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['group-sets', offeringId] });

  const createSet = useMutation({
    mutationFn: () =>
      groupsApi.create({
        offering: offeringId,
        name: name.trim(),
        enroll_type: enrollType,
        max_group_size: maxSize ? Number(maxSize) : null,
      }),
    onSuccess: () => {
      setName('');
      setMaxSize('');
      setShowForm(false);
      invalidate();
    },
  });

  const sets = unpackList(data);

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-neutral-800">
          <span aria-hidden="true">👥 </span>
          {t('groups.title', { defaultValue: 'Groups' })}
        </h3>
        {isStaff && !showForm && (
          <button
            onClick={() => setShowForm(true)}
            className="rounded bg-primary-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-primary-800"
          >
            + {t('groups.newSet', { defaultValue: 'New group set' })}
          </button>
        )}
      </div>

      {isStaff && showForm && (
        <form
          className="space-y-2 rounded-md border border-neutral-200 bg-neutral-50 p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) createSet.mutate();
          }}
        >
          <label className="block text-xs font-medium text-neutral-700">
            {t('groups.setName', { defaultValue: 'Group set name' })}
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1.5 text-sm"
              placeholder={t('groups.setNamePlaceholder', {
                defaultValue: 'e.g. Project groups',
              })}
            />
          </label>
          <div className="flex flex-wrap gap-3">
            <label className="text-xs font-medium text-neutral-700">
              {t('groups.enrollType', { defaultValue: 'How students join' })}
              <select
                value={enrollType}
                onChange={(e) =>
                  setEnrollType(e.target.value as GroupSet['enroll_type'])
                }
                className="mt-1 block rounded border border-neutral-300 px-2 py-1.5 text-sm"
              >
                <option value="self_enrollment">
                  {t('groups.selfEnrollment', {
                    defaultValue: 'Students sign up themselves',
                  })}
                </option>
                <option value="random">
                  {t('groups.random', { defaultValue: 'Random distribution' })}
                </option>
                <option value="manual">
                  {t('groups.manual', { defaultValue: 'Instructor assigns' })}
                </option>
              </select>
            </label>
            <label className="text-xs font-medium text-neutral-700">
              {t('groups.maxSize', { defaultValue: 'Max group size' })}
              <input
                type="number"
                min={1}
                value={maxSize}
                onChange={(e) => setMaxSize(e.target.value)}
                className="mt-1 block w-24 rounded border border-neutral-300 px-2 py-1.5 text-sm"
                placeholder="—"
              />
            </label>
          </div>
          {createSet.isError && (
            <p className="text-xs text-red-600">
              {t('groups.createFailed', {
                defaultValue: 'Could not create the group set.',
              })}
            </p>
          )}
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={createSet.isPending || !name.trim()}
              className="rounded bg-primary-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {t('common.create', { defaultValue: 'Create' })}
            </button>
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded border border-neutral-300 px-2.5 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <p className="text-xs text-neutral-400">
          {t('common.loading', { defaultValue: 'Loading…' })}
        </p>
      ) : isError ? (
        <p className="text-xs text-red-600">
          {t('groups.loadFailed', {
            defaultValue: 'Groups could not be loaded.',
          })}{' '}
          <button onClick={() => refetch()} className="font-medium underline">
            {t('common.retry', { defaultValue: 'Retry' })}
          </button>
        </p>
      ) : sets.length === 0 ? (
        <p className="text-xs text-neutral-400">
          {t('groups.noneYet', { defaultValue: 'No group sets yet.' })}
        </p>
      ) : (
        sets.map((set) => (
          <GroupSetCard
            key={set.id}
            groupSet={set}
            isStaff={isStaff}
            isStudent={isStudent}
            onChanged={invalidate}
          />
        ))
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
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(true);
  const [message, setMessage] = useState('');
  const [newGroupName, setNewGroupName] = useState('');
  const [groupCount, setGroupCount] = useState(2);
  const [copyName, setCopyName] = useState('');
  const [showCopy, setShowCopy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const distribute = useMutation({
    mutationFn: () => groupsApi.distribute(groupSet.id, groupCount),
    onSuccess: onChanged,
    onError: () =>
      setMessage(
        t('groups.distributeFailed', { defaultValue: 'Distribution failed.' }),
      ),
  });

  const addGroup = useMutation({
    mutationFn: () => groupsApi.addGroup(groupSet.id, newGroupName.trim()),
    onSuccess: () => {
      setNewGroupName('');
      onChanged();
    },
    onError: () =>
      setMessage(
        t('groups.addFailed', { defaultValue: 'Could not add the group.' }),
      ),
  });

  const copySet = useMutation({
    mutationFn: () => groupsApi.copy(groupSet.id, copyName.trim()),
    onSuccess: () => {
      setShowCopy(false);
      setCopyName('');
      onChanged();
    },
  });

  const removeSet = useMutation({
    mutationFn: () => groupsApi.remove(groupSet.id),
    onSuccess: onChanged,
  });

  const leave = useMutation({
    mutationFn: () => groupsApi.leave(groupSet.id),
    onSuccess: onChanged,
  });

  const myGroupId = isStudent
    ? groupSet.groups.find((g) => g.memberships.some((m) => m.is_me))?.id
    : undefined;

  return (
    <div className="border border-neutral-200 rounded-md bg-white">
      <div className="px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <button
          onClick={() => setExpanded(!expanded)}
          className="text-xs font-medium text-neutral-700"
          aria-expanded={expanded}
        >
          {groupSet.name}
          <span className="ml-2 text-neutral-400 font-normal">
            {groupSet.enroll_type.replace('_', '-')} · {groupSet.groups.length}{' '}
            group{groupSet.groups.length === 1 ? '' : 's'}
          </span>
        </button>
        {isStaff && (
          <span className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1 text-[11px] text-neutral-500">
              {t('groups.distributeInto', { defaultValue: 'Distribute into' })}
              <input
                type="number"
                min={1}
                value={groupCount}
                onChange={(e) => setGroupCount(Number(e.target.value) || 1)}
                className="w-14 rounded border border-neutral-300 px-1 py-0.5 text-[11px]"
              />
              {t('groups.groupsCount', { defaultValue: 'groups' })}
            </label>
            <button
              onClick={() => distribute.mutate()}
              disabled={distribute.isPending}
              className="text-[11px] text-neutral-500 hover:text-primary-600"
            >
              {t('groups.distribute', { defaultValue: 'Distribute' })}
            </button>
            <button
              onClick={() => {
                setCopyName(`${groupSet.name} (copy)`);
                setShowCopy(!showCopy);
              }}
              className="text-[11px] text-neutral-500 hover:text-primary-600"
            >
              {t('groups.reuse', { defaultValue: 'Reuse' })}
            </button>
            {confirmDelete ? (
              <>
                <button
                  onClick={() => removeSet.mutate()}
                  disabled={removeSet.isPending}
                  className="text-[11px] font-medium text-red-600"
                >
                  {t('groups.confirmDelete', {
                    defaultValue: 'Confirm delete',
                  })}
                </button>
                <button
                  onClick={() => setConfirmDelete(false)}
                  className="text-[11px] text-neutral-500"
                >
                  {t('common.cancel', { defaultValue: 'Cancel' })}
                </button>
              </>
            ) : (
              <button
                onClick={() => setConfirmDelete(true)}
                className="text-[11px] text-neutral-500 hover:text-red-600"
              >
                {t('common.delete', { defaultValue: 'Delete' })}
              </button>
            )}
          </span>
        )}
        {isStudent && myGroupId !== undefined && (
          <button
            onClick={() => leave.mutate()}
            disabled={leave.isPending}
            className="text-[11px] text-neutral-500 hover:text-red-600"
          >
            {t('groups.leave', { defaultValue: 'Leave my group' })}
          </button>
        )}
      </div>
      {message && <p className="px-3 pb-2 text-[11px] text-red-500">{message}</p>}
      {showCopy && isStaff && (
        <form
          className="flex gap-2 px-3 pb-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (copyName.trim()) copySet.mutate();
          }}
        >
          <input
            value={copyName}
            onChange={(e) => setCopyName(e.target.value)}
            className="flex-1 rounded border border-neutral-300 px-2 py-1 text-xs"
            aria-label={t('groups.copyName', {
              defaultValue: 'Name for the copied set',
            })}
          />
          <button
            type="submit"
            disabled={copySet.isPending || !copyName.trim()}
            className="rounded bg-primary-700 px-2 py-1 text-xs font-medium text-white disabled:opacity-50"
          >
            {t('groups.copy', { defaultValue: 'Copy' })}
          </button>
        </form>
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
              isMine={group.id === myGroupId}
              onChanged={onChanged}
            />
          ))}
          {groupSet.groups.length === 0 && (
            <p className="text-xs text-neutral-400">
              {t('groups.noGroupsInSet', {
                defaultValue: 'No groups in this set.',
              })}
            </p>
          )}
          {isStaff && (
            <form
              className="flex gap-2 pt-1"
              onSubmit={(e) => {
                e.preventDefault();
                if (newGroupName.trim()) addGroup.mutate();
              }}
            >
              <input
                value={newGroupName}
                onChange={(e) => setNewGroupName(e.target.value)}
                placeholder={t('groups.newGroupPlaceholder', {
                  defaultValue: 'New group name',
                })}
                className="flex-1 rounded border border-neutral-300 px-2 py-1 text-xs"
              />
              <button
                type="submit"
                disabled={addGroup.isPending || !newGroupName.trim()}
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
              >
                + {t('groups.addGroup', { defaultValue: 'Add group' })}
              </button>
            </form>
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
  isMine,
  onChanged,
}: {
  groupSet: GroupSet;
  groupId: number;
  name: string;
  members: GroupSet['groups'][number]['memberships'];
  isStudent: boolean;
  isMine: boolean;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState('');
  const join = useMutation({
    mutationFn: () => groupsApi.join(groupSet.id, groupId),
    onSuccess: onChanged,
    onError: (err: any) =>
      setError(
        err?.response?.data?.detail?.[0] ||
          t('groups.joinFailed', { defaultValue: 'Could not join.' }),
      ),
  });

  const canSelfJoin = isStudent && groupSet.enroll_type === 'self_enrollment';

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
      <span className="text-neutral-700">
        {name}
        {isMine && (
          <span className="ml-2 rounded bg-success-50 px-1.5 py-0.5 text-[10px] font-medium text-success-700">
            {t('groups.myGroup', { defaultValue: 'My group' })}
          </span>
        )}
        <span className="ml-2 text-neutral-400">
          {members.length > 0
            ? members.map((m) => m.student_name).join(', ')
            : t('groups.empty', { defaultValue: 'empty' })}
        </span>
        {error && <span className="ml-2 text-red-500">{error}</span>}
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
      {canSelfJoin && !isMine && (
        <button
          onClick={() => join.mutate()}
          disabled={join.isPending}
          className="text-[11px] text-primary-600 hover:text-primary-700 font-medium"
        >
          {t('groups.join', { defaultValue: 'Join' })}
        </button>
      )}
    </div>
  );
}
