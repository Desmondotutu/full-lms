import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Modal } from '@/components/Modal';
import { availabilityRulesApi } from '@/api/contentDelivery';
import { unpackList } from '@/api/pagination';
import type { AvailabilityRule } from '@/types/models';

const RULE_TYPE_LABELS: Record<AvailabilityRule['rule_type'], string> = {
  date: 'Date / time window',
  performance: 'Performance (score on an assessment)',
  sequence: 'Sequence (complete another item first)',
  user: 'Specific users',
  group: 'Course groups',
};

function describeParams(rule: AvailabilityRule): string {
  const p = rule.params ?? {};
  switch (rule.rule_type) {
    case 'date':
      return `from ${p.release_at ?? '—'} until ${p.hide_at ?? '—'}`;
    case 'performance':
      return `min ${p.min_score ?? '—'} / max ${p.max_score ?? '—'} on ${p.component ?? p.activity_reference ?? '—'}`;
    case 'sequence':
      return `requires item #${p.prerequisite_item_id ?? '—'} completed`;
    case 'user':
      return `${Array.isArray(p.user_ids) ? p.user_ids.length : 0} user(s)`;
    case 'group':
      return `${Array.isArray(p.group_ids) ? p.group_ids.length : 0} group(s)`;
    default:
      return '';
  }
}

/**
 * Instructor UI for conditional availability rules (gap-analysis row #21).
 * Rules are all-must-pass gates evaluated by the content delivery service.
 */
export function AvailabilityRulesEditor({
  itemId,
  itemTitle,
  open,
  onClose,
}: {
  itemId: number;
  itemTitle: string;
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [ruleType, setRuleType] = useState<AvailabilityRule['rule_type']>('date');
  const [description, setDescription] = useState('');
  const [releaseAt, setReleaseAt] = useState('');
  const [hideAt, setHideAt] = useState('');
  const [component, setComponent] = useState('');
  const [minScore, setMinScore] = useState('');
  const [maxScore, setMaxScore] = useState('');
  const [prereqId, setPrereqId] = useState('');
  const [userIds, setUserIds] = useState('');
  const [groupIds, setGroupIds] = useState('');

  const { data: rulesResp, isLoading } = useQuery({
    queryKey: ['availability-rules', itemId],
    queryFn: async () => {
      const res = await availabilityRulesApi.list({
        content_item: String(itemId),
      });
      return res.data;
    },
    enabled: open,
  });
  const rules = unpackList(rulesResp) as AvailabilityRule[];

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['availability-rules', itemId] });

  const createRule = useMutation({
    mutationFn: availabilityRulesApi.create,
    onSuccess: () => {
      invalidate();
      setDescription('');
      setReleaseAt('');
      setHideAt('');
      setComponent('');
      setMinScore('');
      setMaxScore('');
      setPrereqId('');
      setUserIds('');
      setGroupIds('');
    },
    meta: { toast: { success: 'Availability rule added.' } },
  });

  const deleteRule = useMutation({
    mutationFn: availabilityRulesApi.remove,
    onSuccess: invalidate,
    meta: { toast: { success: 'Availability rule removed.' } },
  });

  const submit = () => {
    const params: Record<string, unknown> = {};
    if (ruleType === 'date') {
      if (releaseAt) params.release_at = releaseAt;
      if (hideAt) params.hide_at = hideAt;
    } else if (ruleType === 'performance') {
      if (component) params.component = component;
      if (minScore) params.min_score = minScore;
      if (maxScore) params.max_score = maxScore;
    } else if (ruleType === 'sequence') {
      params.prerequisite_item_id = Number(prereqId);
    } else if (ruleType === 'user') {
      params.user_ids = userIds
        .split(',')
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n));
    } else if (ruleType === 'group') {
      params.group_ids = groupIds
        .split(',')
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n));
    }
    createRule.mutate({
      content_item: itemId,
      rule_type: ruleType,
      params,
      description,
    });
  };

  const inputCls =
    'w-full border border-neutral-300 rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-500';

  return (
    <Modal open={open} onClose={onClose} title={`Availability rules — ${itemTitle}`}>
      <div className="space-y-4">
        {isLoading ? (
          <p className="text-sm text-neutral-500">Loading rules…</p>
        ) : rules.length === 0 ? (
          <p className="text-sm text-neutral-500">
            No conditional rules. The item follows its own release/hide dates.
          </p>
        ) : (
          <ul className="space-y-2" aria-label="Existing availability rules">
            {rules.map((rule) => (
              <li
                key={rule.id}
                className="flex items-start justify-between gap-3 border border-neutral-200 rounded-md px-3 py-2"
              >
                <div>
                  <p className="text-sm font-medium text-neutral-800">
                    {RULE_TYPE_LABELS[rule.rule_type] ?? rule.rule_type}
                  </p>
                  <p className="text-xs text-neutral-500">
                    {describeParams(rule)}
                    {rule.description ? ` — ${rule.description}` : ''}
                  </p>
                </div>
                <button
                  onClick={() => deleteRule.mutate(rule.id)}
                  className="text-xs text-red-500 hover:text-red-700"
                  aria-label={`Delete rule ${rule.id}`}
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
        )}

        <div className="border-t border-neutral-200 pt-4 space-y-3">
          <h4 className="text-sm font-semibold text-neutral-900">Add a rule</h4>
          <div className="grid grid-cols-2 gap-3">
            <label className="text-xs text-neutral-600">
              Rule type
              <select
                value={ruleType}
                onChange={(e) => setRuleType(e.target.value as AvailabilityRule['rule_type'])}
                className={inputCls}
              >
                {Object.entries(RULE_TYPE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs text-neutral-600">
              Student-facing note (optional)
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="e.g. Opens after Unit 2 quiz"
                className={inputCls}
              />
            </label>
          </div>

          {ruleType === 'date' && (
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-neutral-600">
                Release at
                <input
                  type="datetime-local"
                  value={releaseAt}
                  onChange={(e) => setReleaseAt(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Hide at
                <input
                  type="datetime-local"
                  value={hideAt}
                  onChange={(e) => setHideAt(e.target.value)}
                  className={inputCls}
                />
              </label>
            </div>
          )}

          {ruleType === 'performance' && (
            <div className="grid grid-cols-3 gap-3">
              <label className="text-xs text-neutral-600 col-span-3">
                Assessment component (name or activity reference)
                <input
                  value={component}
                  onChange={(e) => setComponent(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Min score
                <input
                  value={minScore}
                  onChange={(e) => setMinScore(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Max score
                <input
                  value={maxScore}
                  onChange={(e) => setMaxScore(e.target.value)}
                  className={inputCls}
                />
              </label>
            </div>
          )}

          {ruleType === 'sequence' && (
            <label className="text-xs text-neutral-600 block">
              Prerequisite content item ID
              <input
                value={prereqId}
                onChange={(e) => setPrereqId(e.target.value)}
                className={inputCls}
              />
            </label>
          )}

          {ruleType === 'user' && (
            <label className="text-xs text-neutral-600 block">
              User IDs (comma-separated)
              <input
                value={userIds}
                onChange={(e) => setUserIds(e.target.value)}
                className={inputCls}
              />
            </label>
          )}

          {ruleType === 'group' && (
            <label className="text-xs text-neutral-600 block">
              Group IDs (comma-separated)
              <input
                value={groupIds}
                onChange={(e) => setGroupIds(e.target.value)}
                className={inputCls}
              />
            </label>
          )}

          <div className="flex justify-end gap-2">
            <button
              onClick={submit}
              disabled={createRule.isPending}
              className="px-3 py-1.5 text-sm bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50"
            >
              {createRule.isPending ? 'Adding…' : 'Add rule'}
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
