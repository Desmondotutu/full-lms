/**
 * Flight documents API (Sprint 30 — AI pre-flight briefings and post-flight
 * debriefs, read side).
 *
 * This is the pilot-facing read path only. Generation (briefings/debriefs)
 * answers with a *draft* that lives on the review desk until a second staff
 * member approves and publishes it — see `api/aiOperations.ts` for the desk
 * transitions and the three refusal shapes (403 about the actor, 409 about
 * the request or the state, 503 for an outage).
 *
 * The list endpoints are per-pilot by construction: the backend filters on
 * the draft's `target`, so one pilot's list never contains another's, and
 * only *published*, current-version documents ever come back.
 */
import apiClient from './client';

export type FlightDocumentKind = 'briefings' | 'debriefs';

export interface FlightDocument {
  id: number;
  kind: string;
  title: string;
  text: string;
  model_name: string;
  provider_name: string;
  is_ai_generated: boolean;
  approved_by: string;
  published_at: string | null;
}

export const flightDocumentsApi = {
  /**
   * Published briefings or debriefs for the named pilot (default "me").
   * A staff member reading for a student passes that student's id; the API
   * re-checks the training-record permission, so this is convenience, not
   * the gate.
   */
  documents: (kind: FlightDocumentKind, student: string | number = 'me') =>
    apiClient.get<{ items: FlightDocument[] }>(`/ai/flight/${kind}/`, {
      params: { student },
    }),

  briefings: (student: string | number = 'me') => flightDocumentsApi.documents('briefings', student),
  debriefs: (student: string | number = 'me') => flightDocumentsApi.documents('debriefs', student),
};
