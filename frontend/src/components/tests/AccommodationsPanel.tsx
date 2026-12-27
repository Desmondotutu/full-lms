import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ACCOMMODATION_TYPES,
  AVIATION_TYPES,
  CREDENTIAL_KINDS_FOR,
  accommodationEffectLabel,
  accommodationTypeLabel,
  accommodationsApi,
} from '@/api/accommodations';
import type {
  AccommodationDraft,
  AccommodationType,
  AssessmentAccommodation,
  CredentialKind,
} from '@/api/accommodations';
import { enrollmentsApi } from '@/api/enrollments';
import { unpackList } from '@/api/pagination';
import { apiErrorMessage } from '@/lib/apiError';

/**
 * Per-student accommodations for one assessment (extra time, separate
 * room, screen reader, aviation medical/currency, …).
 *
 * Staff get the full table plus add/edit/delete; the student picker is
 * the offering roster (enrollmentsApi, as in CourseDetail's roster
 * dialog). Students get a read-only list of their own accommodations —
 * the backend scopes /api/accommodations/ to the requester for
 * non-staff, so this never shows a classmate's rows. A student with
 * no accommodations sees nothing (the panel renders null).
 */
export function AccommodationsPanel({
  assessmentId,
  offeringId,
  isStaff,
}: {
  assessmentId: number;
  offeringId: number;
  isStaff: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [editingId, setEditingId] = useState<number | null>(null);
  const [studentId, setStudentId] = useState('');
  const [type, setType] = useState<AccommodationType>('extra_time_pct');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [credentialKind, setCredentialKind] = useState<CredentialKind | ''>('');
  const [credentialId, setCredentialId] = useState('');
  const [formError, setFormError] = useState('');
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  const { data: accommodationsResp, isLoading, isError } = useQuery({
    queryKey: ['accommodations', assessmentId],
    queryFn: async () =>
      (await accommodationsApi.list({ assessmentId })).data,
  });
  const accommodations = unpackList(accommodationsResp);

  // Roster for the student picker (staff only — students have no need
  // of, and may not have access to, the class list).
  const { data: rosterResp } = useQuery({
    queryKey: ['roster', offeringId],
    queryFn: async () =>
      (await enrollmentsApi.list({ offering_id: String(offeringId) })).data,
    enabled: isStaff && !!offeringId,
  });
  const roster = useMemo(() => {
    const seen = new Map<number, string>();
    for (const enrollment of unpackList(rosterResp)) {
      if (enrollment.status === 'dropped') continue;
      if (!seen.has(enrollment.student)) {
        seen.set(enrollment.student, enrollment.student_name);
      }
    }
    return [...seen.entries()]
      .map(([id, name]) => ({ id, name }))
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [rosterResp]);

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['accommodations', assessmentId] });

  const resetForm = () => {
    setEditingId(null);
    setStudentId('');
    setType('extra_time_pct');
    setValue('');
    setReason('');
    setCredentialKind('');
    setCredentialId('');
    setFormError('');
  };

  const upsert = useMutation({
    mutationFn: (payload: AccommodationDraft) =>
      editingId
        ? accommodationsApi.update(editingId, payload)
        : accommodationsApi.create(payload),
    onSuccess: () => {
      invalidate();
      resetForm();
    },
    // Aviation credential validation (and the one-row-per-type rule)
    // comes back as a DRF 400; show it inline by the form, not just
    // as the global toast.
    onError: (error) =>
      setFormError(
        apiErrorMessage(
          error,
          t('accommodations.saveFailed', {
            defaultValue: 'The accommodation could not be saved.',
          }),
        ),
      ),
    meta: {
      toast: {
        success: t('accommodations.saved', {
          defaultValue: 'Accommodation saved.',
        }),
      },
    },
  });

  const remove = useMutation({
    mutationFn: accommodationsApi.remove,
    onSuccess: () => {
      setConfirmDeleteId(null);
      invalidate();
    },
    meta: {
      toast: {
        success: t('accommodations.removed', {
          defaultValue: 'Accommodation removed.',
        }),
      },
    },
  });

  const typeMeta = ACCOMMODATION_TYPES.find((entry) => entry.value === type);
  const isAviation = AVIATION_TYPES.includes(type);
  const credentialKinds = CREDENTIAL_KINDS_FOR[type] ?? [];

  const changeType = (next: AccommodationType) => {
    setType(next);
    setFormError('');
    // Keep the credential kind inside what the backend accepts for
    // the new type (medical → medical; currency → licence/type rating).
    const kinds = CREDENTIAL_KINDS_FOR[next] ?? [];
    setCredentialKind(
      kinds.some((kind) => kind.value === credentialKind)
        ? credentialKind
        : (kinds[0]?.value ?? ''),
    );
    if (!AVIATION_TYPES.includes(next)) setCredentialId('');
  };

  const submit = () => {
    setFormError('');
    if (!studentId) {
      setFormError(
        t('accommodations.studentRequired', {
          defaultValue: 'Choose a student.',
        }),
      );
      return;
    }
    if (
      (typeMeta?.valueKind === 'percent' || typeMeta?.valueKind === 'minutes') &&
      !(Number(value) > 0)
    ) {
      setFormError(
        typeMeta.valueKind === 'percent'
          ? t('accommodations.percentRequired', {
              defaultValue: 'Enter the extra time as a percentage, e.g. 50.',
            })
          : t('accommodations.minutesRequired', {
              defaultValue: 'Enter the extra time in minutes, e.g. 30.',
            }),
      );
      return;
    }
    if (isAviation && (!credentialKind || !(Number(credentialId) > 0))) {
      setFormError(
        t('accommodations.credentialRequired', {
          defaultValue:
            'A medical or currency accommodation must reference the credential that justifies it.',
        }),
      );
      return;
    }
    const payload: AccommodationDraft = {
      assessment: assessmentId,
      student: Number(studentId),
      accommodation_type: type,
      value: typeMeta?.valueKind === 'none' ? '' : value.trim(),
      reason: reason.trim(),
      credential_kind: isAviation ? credentialKind : '',
      credential_id: isAviation ? Number(credentialId) : null,
    };
    upsert.mutate(payload);
  };

  const startEdit = (row: AssessmentAccommodation) => {
    setEditingId(row.id);
    setStudentId(String(row.student));
    setType(row.accommodation_type);
    setValue(row.value);
    setReason(row.reason);
    setCredentialKind(row.credential_kind);
    setCredentialId(row.credential_id ? String(row.credential_id) : '');
    setFormError('');
  };

  const inputCls =
    'w-full border border-neutral-300 rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-500';

  // ── Student: read-only, own rows only, hidden when there are none ──
  if (!isStaff) {
    if (isLoading || isError || accommodations.length === 0) return null;
    return (
      <div className="border border-neutral-200 rounded-lg bg-white">
        <div className="px-4 py-3 border-b border-neutral-100">
          <h3 className="text-sm font-semibold text-neutral-900">
            {t('accommodations.yoursTitle', {
              defaultValue: 'Your accommodations',
            })}
          </h3>
          <p className="text-xs text-neutral-500">
            {t('accommodations.yoursHint', {
              defaultValue:
                'These adjustments apply to you on this assessment and are already included in your time limit.',
            })}
          </p>
        </div>
        <ul className="px-4 py-3 space-y-2" aria-label="Your accommodations">
          {accommodations.map((row) => (
            <li
              key={row.id}
              className="border border-neutral-200 rounded-md px-3 py-2 text-sm text-neutral-800"
            >
              {accommodationEffectLabel(row)}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  // ── Staff: table + add/edit form ────────────────────────────────────
  return (
    <div className="border border-neutral-200 rounded-lg bg-white">
      <div className="px-4 py-3 border-b border-neutral-100">
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('accommodations.title', { defaultValue: 'Accommodations' })}
        </h3>
        <p className="text-xs text-neutral-500">
          {t('accommodations.hint', {
            defaultValue:
              'Per-student adjustments for this assessment. Extra time is applied by the server when the attempt starts.',
          })}
        </p>
      </div>

      <div className="px-4 py-3 space-y-3">
        {isLoading ? (
          <p className="text-xs text-neutral-500">
            {t('accommodations.loading', {
              defaultValue: 'Loading accommodations…',
            })}
          </p>
        ) : isError ? (
          <p className="text-xs text-red-600">
            {t('accommodations.loadFailed', {
              defaultValue: 'Accommodations could not be loaded.',
            })}
          </p>
        ) : accommodations.length === 0 ? (
          <p className="text-xs text-neutral-500">
            {t('accommodations.none', {
              defaultValue: 'No accommodations granted for this assessment.',
            })}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-wide text-neutral-500">
                  <th className="py-1 pr-3 font-medium">
                    {t('accommodations.student', { defaultValue: 'Student' })}
                  </th>
                  <th className="py-1 pr-3 font-medium">
                    {t('accommodations.type', { defaultValue: 'Type' })}
                  </th>
                  <th className="py-1 pr-3 font-medium">
                    {t('accommodations.value', { defaultValue: 'Value' })}
                  </th>
                  <th className="py-1 pr-3 font-medium">
                    {t('accommodations.reason', { defaultValue: 'Reason' })}
                  </th>
                  <th className="py-1 font-medium">
                    <span className="sr-only">
                      {t('accommodations.actions', { defaultValue: 'Actions' })}
                    </span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {accommodations.map((row) => (
                  <tr key={row.id} className="border-t border-neutral-100 align-top">
                    <td className="py-2 pr-3 font-medium text-neutral-800">
                      {row.student_name}
                    </td>
                    <td className="py-2 pr-3 text-neutral-700">
                      {accommodationTypeLabel(row.accommodation_type)}
                      {row.credential_reference && (
                        <span className="block text-xs text-neutral-500">
                          {row.credential_reference}
                        </span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-neutral-700">
                      {accommodationEffectLabel(row)}
                    </td>
                    <td className="py-2 pr-3 text-neutral-500">
                      {row.reason || '—'}
                      {row.approved_by_name && (
                        <span className="block text-xs">
                          {t('accommodations.approvedBy', {
                            defaultValue: 'Approved by {{name}}',
                            name: row.approved_by_name,
                          })}
                        </span>
                      )}
                    </td>
                    <td className="py-2 whitespace-nowrap">
                      <button
                        onClick={() => startEdit(row)}
                        className="text-xs text-primary-600 hover:text-primary-700 mr-3"
                      >
                        {t('accommodations.edit', { defaultValue: 'Edit' })}
                      </button>
                      {confirmDeleteId === row.id ? (
                        <>
                          <span className="text-xs text-neutral-600 mr-2">
                            {t('accommodations.deleteConfirm', {
                              defaultValue: 'Remove for {{name}}?',
                              name: row.student_name,
                            })}
                          </span>
                          <button
                            onClick={() => {
                              remove.mutate(row.id);
                              if (editingId === row.id) resetForm();
                            }}
                            disabled={remove.isPending}
                            className="text-xs font-semibold text-red-600 hover:text-red-700 mr-2 disabled:opacity-50"
                          >
                            {remove.isPending ? 'Removing…' : 'Confirm'}
                          </button>
                          <button
                            onClick={() => setConfirmDeleteId(null)}
                            disabled={remove.isPending}
                            className="text-xs text-neutral-500 hover:text-neutral-700 disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          onClick={() => setConfirmDeleteId(row.id)}
                          className="text-xs text-red-500 hover:text-red-700"
                        >
                          {t('accommodations.delete', { defaultValue: 'Delete' })}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 border-t border-neutral-100 pt-3">
          <label className="text-xs text-neutral-600">
            {t('accommodations.student', { defaultValue: 'Student' })}
            {roster.length > 0 ? (
              <select
                value={studentId}
                onChange={(e) => setStudentId(e.target.value)}
                className={inputCls}
              >
                <option value="">
                  {t('accommodations.chooseStudent', {
                    defaultValue: 'Choose a student…',
                  })}
                </option>
                {/* Keep an edited row's student selectable even if they
                    have since left the roster. */}
                {studentId &&
                  !roster.some((entry) => String(entry.id) === studentId) && (
                    <option value={studentId}>#{studentId}</option>
                  )}
                {roster.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.name}
                  </option>
                ))}
              </select>
            ) : (
              <input
                value={studentId}
                onChange={(e) => setStudentId(e.target.value)}
                placeholder={t('accommodations.studentIdPlaceholder', {
                  defaultValue: 'Student ID, e.g. 1042',
                })}
                inputMode="numeric"
                className={inputCls}
              />
            )}
          </label>
          <label className="text-xs text-neutral-600">
            {t('accommodations.type', { defaultValue: 'Type' })}
            <select
              value={type}
              onChange={(e) => changeType(e.target.value as AccommodationType)}
              className={inputCls}
            >
              {ACCOMMODATION_TYPES.map((entry) => (
                <option key={entry.value} value={entry.value}>
                  {entry.label}
                </option>
              ))}
            </select>
          </label>

          {typeMeta?.valueKind === 'percent' && (
            <label className="text-xs text-neutral-600">
              {t('accommodations.percent', {
                defaultValue: 'Extra time (%)',
              })}
              <input
                type="number"
                min={1}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder="50"
                className={inputCls}
              />
            </label>
          )}
          {typeMeta?.valueKind === 'minutes' && (
            <label className="text-xs text-neutral-600">
              {t('accommodations.minutes', {
                defaultValue: 'Extra time (minutes)',
              })}
              <input
                type="number"
                min={1}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder="30"
                className={inputCls}
              />
            </label>
          )}
          {typeMeta?.valueKind === 'text' && (
            <label className="text-xs text-neutral-600">
              {t('accommodations.detail', { defaultValue: 'Detail' })}
              <input
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder={t('accommodations.detailPlaceholder', {
                  defaultValue: 'What adjustment applies?',
                })}
                className={inputCls}
              />
            </label>
          )}

          {isAviation && (
            <>
              <label className="text-xs text-neutral-600">
                {t('accommodations.credentialKind', {
                  defaultValue: 'Justifying credential',
                })}
                <select
                  value={credentialKind}
                  onChange={(e) =>
                    setCredentialKind(e.target.value as CredentialKind)
                  }
                  className={inputCls}
                >
                  {credentialKinds.map((kind) => (
                    <option key={kind.value} value={kind.value}>
                      {kind.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-neutral-600">
                {t('accommodations.credentialId', {
                  defaultValue: 'Credential record ID',
                })}
                <input
                  type="number"
                  min={1}
                  value={credentialId}
                  onChange={(e) => setCredentialId(e.target.value)}
                  className={inputCls}
                />
                <span className="mt-1 block text-neutral-500">
                  {t('accommodations.credentialHint', {
                    defaultValue:
                      'Verified against the credential record; its reference is stored for the audit trail.',
                  })}
                </span>
              </label>
            </>
          )}

          <label className="text-xs text-neutral-600 col-span-2">
            {t('accommodations.reason', { defaultValue: 'Reason' })}
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={t('accommodations.reasonPlaceholder', {
                defaultValue: 'Internal note (not shown to the student)',
              })}
              className={inputCls}
            />
          </label>
        </div>

        {formError && (
          <p role="alert" className="text-xs text-red-600">
            {formError}
          </p>
        )}

        <div className="flex gap-2">
          <button
            onClick={submit}
            disabled={upsert.isPending || !studentId}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50"
          >
            {editingId
              ? t('accommodations.update', {
                  defaultValue: 'Update accommodation',
                })
              : t('accommodations.grant', {
                  defaultValue: 'Grant accommodation',
                })}
          </button>
          {editingId && (
            <button
              onClick={resetForm}
              className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md text-neutral-700 hover:bg-neutral-50"
            >
              {t('accommodations.cancel', { defaultValue: 'Cancel' })}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
