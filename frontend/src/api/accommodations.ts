/**
 * Per-student assessment accommodations API
 * (assessment/api/assessment_views.py AssessmentAccommodationViewSet,
 * routed at /api/accommodations/).
 *
 * Scoping (P0c): staff see every row and are the only writers; a
 * student listing this endpoint only ever receives their own rows, so
 * the same call serves the staff table and the student's read-only
 * "your accommodations" list. `assessment_id` / `student_id` narrow
 * the list — for a student they can never widen it past their own.
 *
 * Due-date extension is NOT an accommodation: for assessments it is
 * AssessmentOverride.close_at (/api/assessment-overrides/), and for
 * assignments AssignmentExtension.new_due_at
 * (/api/assignment-extensions/). Neither is surfaced here.
 */
import client from './client';
import type { PaginatedResponse } from './pagination';
import type { AssessmentAccommodation } from '@/types/assessment';

export type AccommodationType = AssessmentAccommodation['accommodation_type'];
export type CredentialKind = Exclude<
  AssessmentAccommodation['credential_kind'],
  ''
>;

export type { AssessmentAccommodation };

export interface AccommodationDraft {
  assessment: number;
  student: number;
  accommodation_type: AccommodationType;
  /** '50' for +50% time, '30' for +30 minutes, free text for custom. */
  value?: string;
  reason?: string;
  /** Aviation types only: the credential justifying the grant. The
   *  backend validates the pair and fills credential_reference from
   *  the credential record itself. */
  credential_kind?: CredentialKind | '';
  credential_id?: number | null;
}

export const ACCOMMODATION_TYPES: Array<{
  value: AccommodationType;
  label: string;
  /** How the value field is used for this type. */
  valueKind: 'percent' | 'minutes' | 'text' | 'none';
}> = [
  { value: 'extra_time_pct', label: 'Extra time (%)', valueKind: 'percent' },
  { value: 'extra_time_fixed', label: 'Extra time (fixed minutes)', valueKind: 'minutes' },
  { value: 'separate_room', label: 'Separate room', valueKind: 'none' },
  { value: 'screen_reader', label: 'Screen reader mode', valueKind: 'none' },
  { value: 'large_print', label: 'Large print', valueKind: 'none' },
  { value: 'color_blind', label: 'Colour-blind friendly palette', valueKind: 'none' },
  { value: 'custom', label: 'Custom', valueKind: 'text' },
  { value: 'medical_certificate', label: 'Medical certificate', valueKind: 'text' },
  { value: 'flight_currency', label: 'Flight currency', valueKind: 'text' },
];

export const AVIATION_TYPES: AccommodationType[] = [
  'medical_certificate',
  'flight_currency',
];

/** Credential kinds the backend accepts per aviation type. */
export const CREDENTIAL_KINDS_FOR: Partial<
  Record<AccommodationType, Array<{ value: CredentialKind; label: string }>>
> = {
  medical_certificate: [{ value: 'medical', label: 'Medical certificate' }],
  flight_currency: [
    { value: 'licence', label: 'Licence' },
    { value: 'type_rating', label: 'Type rating' },
  ],
};

export function accommodationTypeLabel(type: AccommodationType): string {
  return ACCOMMODATION_TYPES.find((t) => t.value === type)?.label ?? type;
}

/** Plain-language effect, e.g. "+50% time" — for student-facing copy. */
export function accommodationEffectLabel(
  row: Pick<AssessmentAccommodation, 'accommodation_type' | 'value'>,
): string {
  switch (row.accommodation_type) {
    case 'extra_time_pct':
      return row.value ? `+${row.value}% time` : 'Extra time';
    case 'extra_time_fixed':
      return row.value ? `+${row.value} minutes` : 'Extra time';
    case 'separate_room':
      return 'Separate room';
    case 'screen_reader':
      return 'Screen reader mode';
    case 'large_print':
      return 'Large print';
    case 'color_blind':
      return 'Colour-blind friendly palette';
    case 'medical_certificate':
      return row.value
        ? `Medical certificate accommodation (${row.value})`
        : 'Medical certificate accommodation';
    case 'flight_currency':
      return row.value
        ? `Flight currency accommodation (${row.value})`
        : 'Flight currency accommodation';
    case 'custom':
      return row.value || 'Custom accommodation';
    default:
      return accommodationTypeLabel(row.accommodation_type);
  }
}

export const accommodationsApi = {
  list(params?: { assessmentId?: number; studentId?: number }) {
    const query: Record<string, string> = {};
    if (params?.assessmentId) query.assessment_id = String(params.assessmentId);
    if (params?.studentId) query.student_id = String(params.studentId);
    return client.get<
      PaginatedResponse<AssessmentAccommodation> | AssessmentAccommodation[]
    >('/accommodations/', { params: query });
  },
  get(id: number) {
    return client.get<AssessmentAccommodation>(`/accommodations/${id}/`);
  },
  create(data: AccommodationDraft) {
    return client.post<AssessmentAccommodation>('/accommodations/', data);
  },
  update(id: number, data: Partial<AccommodationDraft>) {
    return client.patch<AssessmentAccommodation>(`/accommodations/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/accommodations/${id}/`);
  },
};
