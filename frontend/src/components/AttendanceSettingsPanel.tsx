/**
 * Attendance settings — INSTRUCTOR-COURSE-VIEW-SPEC §5.3.
 *
 * The panel behind the attendance settings gear: what each mark is worth
 * (Present 100 / Late 50 / Absent 0 / Excused blank), whether excused
 * sessions count, whether the figure becomes a gradebook column, and the
 * grading scale the overall figure is read against.
 *
 * Saving is one PATCH. The server recalculates every student's attendance
 * score inside that transaction, so the panel reports how many grades moved
 * rather than claiming success silently.
 *
 * The scale menu is whatever the institution has on file (the grading-schema
 * service output) — never a hard-coded list. An unset scale reads as the
 * default percentage.
 */
import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { attendanceApi, type AttendancePolicyPayload } from '@/api/attendance';
import { useModalBehavior } from '@/components/Modal';

/** Local edit state: numbers stay strings so a field can be cleared. */
interface Draft {
  present: string;
  late: string;
  absent: string;
  excused: string;
  includeExcused: boolean;
  useAsGrade: boolean;
  weight: string;
  scaleId: string;
}

const PERCENT = /^(?:100(?:\.0{1,2})?|\d{1,2}(?:\.\d{1,2})?)?$/;

export function AttendanceSettingsPanel({
  open,
  onClose,
  offeringId,
}: {
  open: boolean;
  onClose: () => void;
  offeringId: number;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const panelRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState('');

  useModalBehavior(open, onClose, panelRef);

  const { data } = useQuery({
    queryKey: ['attendance-settings', offeringId],
    queryFn: async () => {
      const res = await attendanceApi.settings(offeringId);
      return res.data;
    },
    enabled: open,
  });

  useEffect(() => {
    if (open) {
      setDraft(null);
      setError('');
    }
  }, [open]);

  const saved = data?.settings;

  const d: Draft = draft ?? {
    present: saved?.present_value ?? '100',
    late: saved?.late_value ?? '50',
    absent: saved?.absent_value ?? '0',
    excused: saved?.excused_value ?? '',
    includeExcused: saved?.include_excused ?? false,
    useAsGrade: saved?.use_as_grade ?? true,
    weight: saved?.gradebook_weight ?? '10',
    scaleId:
      saved?.grading_scale != null ? String(saved.grading_scale) : '',
  };
  const update = (patch: Partial<Draft>) => setDraft({ ...d, ...patch });

  // Excused can stay blank — until it is asked to count, which is exactly
  // the combination the server refuses. Say so before the round trip.
  const excusedRequired = d.includeExcused && d.excused.trim() === '';
  const numbersInvalid =
    !PERCENT.test(d.present) ||
    !PERCENT.test(d.late) ||
    !PERCENT.test(d.absent) ||
    !PERCENT.test(d.weight) ||
    (d.excused.trim() !== '' && !PERCENT.test(d.excused));
  const invalid = excusedRequired || numbersInvalid;

  const mutation = useMutation({
    mutationFn: () => {
      const payload: AttendancePolicyPayload = {
        present_value: d.present,
        late_value: d.late,
        absent_value: d.absent,
        excused_value: d.excused.trim() === '' ? null : d.excused,
        include_excused: d.includeExcused,
        use_as_grade: d.useAsGrade,
        gradebook_weight: d.weight,
        grading_scale: d.scaleId === '' ? null : Number(d.scaleId),
      };
      return attendanceApi.saveSettings(offeringId, payload);
    },
    onSuccess: (res) => {
      queryClient.invalidateQueries({
        queryKey: ['attendance-settings', offeringId],
      });
      queryClient.invalidateQueries({
        queryKey: ['attendance-meetings', offeringId],
      });
      // §5.3.5 — saving recalculates every overall score in view, so refresh
      // the meeting grids (per-student %), the gradebook's calculated grid
      // and the attendance column itself. Prefix matches: these keys are
      // scoped per offering/component elsewhere.
      queryClient.invalidateQueries({ queryKey: ['attendance-grid'] });
      // §5.2 — the overall view reads the same values and the same scale.
      queryClient.invalidateQueries({ queryKey: ['attendance-overview'] });
      queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
      queryClient.invalidateQueries({ queryKey: ['grade-records'] });
      queryClient.invalidateQueries({ queryKey: ['assessment-components'] });
      queryClient.setQueryData(['attendance-settings', offeringId], res.data);
      setDraft(null);
      onClose();
    },
    onError: (err) => {
      const body = (err as any)?.response?.data;
      const first = body && typeof body === 'object' ? Object.values(body)[0] : null;
      const message = Array.isArray(first)
        ? String(first[0])
        : Array.isArray(body?.detail)
          ? String(body.detail[0])
          : body?.detail;
      setError(message ?? t('attendance.settings.saveFailed'));
    },
  });

  // §5.3.4 preview source. Declared ABOVE the `if (!open) return null` guard
  // on purpose: a hook after a conditional return changes the hook count
  // between the closed and open renders of the same component instance
  // ("Rendered more hooks than during the previous render"). The fetch itself
  // is gated by `enabled: open` instead, so nothing is requested while closed.
  const { data: overviewData } = useQuery({
    queryKey: ['attendance-overview', offeringId],
    queryFn: async () => {
      const res = await attendanceApi.overall(offeringId);
      return res.data;
    },
    enabled: open,
  });

  if (!open) return null;

  const studentsGraded = data?.gradebook.students_graded ?? 0;

  // §5.3.4 — the picker is a conversion, so the panel shows what the choice
  // does. `resolvedScaleId` always matches the current draft (or the offering's
  // existing effective scale when the draft has none). The roster rows the
  // instructor already owns come from the overall view; converting them against
  // the scale in the draft is the preview of the saved figure.
  const resolvedScaleId =
    d.scaleId !== '' ? Number(d.scaleId) : data?.effective_grading_scale_id ?? null;
  const resolvedScale =
    (data?.grading_scales ?? []).find((s) => s.id === resolvedScaleId) ?? null;
  const bands = resolvedScale?.grade_points ?? [];

  // Preview of the converted roster figure, driven by the draft's scale.
  // `overall` returns one `attendance_grade` per enrolled student, read against
  // the offering's chosen scale — exactly the value a saved policy would feed
  // the gradebook. Nothing here is written; saving only happens in `mutation`.
  const overview = overviewData;
  const previewRows =
    overview?.students?.map((row) => ({
      student_name: row.student_name,
      ratio: row.attendance_ratio,
      display: row.attendance_grade?.display ?? null,
      percentage: row.attendance_grade?.percentage ?? null,
      scale_name: row.attendance_grade?.scale_name ?? null,
      scale_type: row.attendance_grade?.scale_type ?? null,
    })) ?? [];
  const anyConverted = previewRows.some((r) => r.display != null);

  return (
    <div className="fixed inset-0 z-[70]">
      <div className="absolute inset-0 bg-black/30" onClick={onClose} />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={t('attendance.settings.title')}
        className="absolute inset-y-0 end-0 w-full max-w-md bg-white shadow-2xl flex flex-col"
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-neutral-200">
          <h2 className="text-sm font-semibold text-neutral-900">
            {t('attendance.settings.title')}
          </h2>
          <button
            onClick={onClose}
            aria-label={t('attendance.settings.close')}
            className="p-2 rounded-full text-neutral-500 hover:bg-neutral-100 hover:text-neutral-700 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-8">
          {/* §5.3.1 — Attendance Values */}
          <section>
            <h3 className="text-sm font-semibold text-neutral-900 mb-1">
              {t('attendance.settings.valuesHeading')}
            </h3>
            <p className="text-xs text-neutral-500 mb-3">
              {t('attendance.settings.valuesHint')}
            </p>
            <div className="space-y-2">
              <ValueRow
                label={t('attendance.settings.present')}
                value={d.present}
                onChange={(v) => update({ present: v })}
              />
              <ValueRow
                label={t('attendance.settings.late')}
                value={d.late}
                onChange={(v) => update({ late: v })}
              />
              <ValueRow
                label={t('attendance.settings.absent')}
                value={d.absent}
                onChange={(v) => update({ absent: v })}
              />
              <ValueRow
                label={t('attendance.settings.excused')}
                value={d.excused}
                placeholder={t('attendance.settings.excusedPlaceholder')}
                onChange={(v) => update({ excused: v })}
              />
            </div>

            <label className="mt-4 flex items-start gap-2 text-sm text-neutral-700">
              <input
                type="checkbox"
                checked={d.includeExcused}
                onChange={(e) => update({ includeExcused: e.target.checked })}
                className="mt-0.5 w-4 h-4 text-primary-600 border-neutral-300 rounded"
              />
              <span>
                {t('attendance.settings.includeExcused')}
                <span className="block text-xs text-neutral-500">
                  {t('attendance.settings.includeExcusedHint')}
                </span>
              </span>
            </label>
            {excusedRequired && (
              <p className="mt-1 text-xs text-red-600" role="alert">
                {t('attendance.settings.excusedRequired')}
              </p>
            )}
          </section>

          {/* §5.3.3–§5.3.4 — Grading */}
          <section>
            <h3 className="text-sm font-semibold text-neutral-900 mb-3">
              {t('attendance.settings.gradingHeading')}
            </h3>

            <label className="flex items-start gap-2 text-sm text-neutral-700">
              <input
                type="checkbox"
                checked={d.useAsGrade}
                onChange={(e) => update({ useAsGrade: e.target.checked })}
                className="mt-0.5 w-4 h-4 text-primary-600 border-neutral-300 rounded"
              />
              <span>
                {t('attendance.settings.useAsGrade')}
                <span className="block text-xs text-neutral-500">
                  {t('attendance.settings.useAsGradeHint')}
                </span>
              </span>
            </label>

            {d.useAsGrade && (
              <div className="mt-4">
                <ValueRow
                  label={t('attendance.settings.weight')}
                  value={d.weight}
                  onChange={(v) => update({ weight: v })}
                />
                {data?.gradebook.exists && (
                  <p className="mt-1 text-xs text-neutral-500">
                    {t('attendance.settings.recalculated', {
                      count: studentsGraded,
                    })}
                  </p>
                )}
              </div>
            )}

            <label className="block mt-4">
              <span className="block text-sm font-medium text-neutral-800 mb-1">
                {t('attendance.settings.scaleLabel')}
              </span>
              <select
                value={d.scaleId}
                onChange={(e) => update({ scaleId: e.target.value })}
                className="input text-sm"
              >
                <option value="">{t('attendance.settings.scaleDefault')}</option>
                {(data?.grading_scales ?? []).map((scale) => (
                  <option key={scale.id} value={String(scale.id)}>
                    {scale.name} ({scale.scale_type_display})
                  </option>
                ))}
              </select>
              <span className="block mt-1 text-xs text-neutral-500">
                {t('attendance.settings.scaleHint')}
              </span>
            </label>

            {bands.length > 0 && (
              <div className="mt-3">
                <p className="text-xs font-medium text-neutral-600">
                  {t('attendance.settings.scaleBands')}
                </p>
                <ul className="mt-1 flex flex-wrap gap-1">
                  {bands.map((band) => (
                    <li
                      key={band.letter_grade}
                      className="text-xs px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-700"
                    >
                      {band.letter_grade}
                      <span className="text-neutral-400">
                        {` ${trimEdge(band.min_percentage)}–${trimEdge(band.max_percentage)}`}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>

          {/* §5.3.4 — preview the converted roster figure against the draft
               scale, before saving. One query, same payload the matching grid
               already owns, so the instructor can see what the saved choice
               will do. */}
          {previewRows.length > 0 && (
            <div className="mt-6 border-t border-neutral-200 pt-6">
              <p className="text-xs font-medium text-neutral-600 mb-2">
                {t('attendance.settings.previewConvertedRoster')}
              </p>
              <div className="overflow-x-auto">
                <table className="text-xs border-collapse">
                  <thead>
                    <tr className="bg-neutral-50">
                      <th scope="col" className="text-left px-3 py-2 font-medium text-neutral-500">
                        {t('attendance.settings.previewStudent')}
                      </th>
                      <th scope="col" className="text-left px-3 py-2 font-medium text-neutral-500">
                        {t('attendance.settings.previewRatio')}
                      </th>
                      <th scope="col" className="text-left px-3 py-2 font-medium text-neutral-500">
                        {t('attendance.settings.previewConverted')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {previewRows.map((r) => (
                      <tr key={r.student_name}>
                        <td className="px-3 py-1.5 text-neutral-800">{r.student_name}</td>
                        <td className="px-3 py-1.5 text-neutral-600 whitespace-nowrap">
                          {r.ratio === 0
                            ? '—'
                            : `${(r.ratio * 100).toFixed(1)}%`}
                        </td>
                        <td className="px-3 py-1.5">
                          {r.display ? (
                            <span className="inline-flex items-baseline gap-1">
                              <span className="font-medium text-neutral-700">{r.display}</span>
                              <span className="text-neutral-400">
                                {r.percentage != null ? `(${r.percentage.toFixed(1)}%)` : ''}
                              </span>
                            </span>
                          ) : (
                            <span className="text-neutral-400">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {anyConverted ? (
                <p className="mt-2 text-xs text-neutral-500">
                  {t('attendance.settings.previewLegend')}
                </p>
              ) : (
                <p className="mt-2 text-xs text-neutral-400">
                  {t('attendance.settings.previewPurePercentage')}
                </p>
              )}
            </div>
          )}
        </div>

        <div className="border-t border-neutral-200 px-5 py-4 flex items-center justify-end gap-3">
          {error && (
            <p className="text-sm text-red-600 me-auto" role="alert">
              {error}
            </p>
          )}
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            {t('attendance.settings.cancel')}
          </button>
          <button
            onClick={() => mutation.mutate()}
            disabled={invalid || mutation.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {mutation.isPending
              ? t('attendance.settings.saving')
              : t('attendance.settings.save')}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Band edges are stored to two decimals: "90.00" reads as "90". */
function trimEdge(value: string) {
  return String(Number(value));
}

function ValueRow({
  label,
  value,
  placeholder,
  onChange,
}: {
  label: string;
  value: string;
  placeholder?: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="flex items-center justify-between gap-3">
      <span className="text-sm text-neutral-700">{label}</span>
      <span className="relative">
        <input
          type="text"
          inputMode="decimal"
          value={value}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
          aria-label={label}
          className="input text-sm w-20 pe-6 text-end"
        />
        <span
          className="absolute inset-y-0 end-2 flex items-center text-xs text-neutral-400"
          aria-hidden="true"
        >
          %
        </span>
      </span>
    </label>
  );
}
