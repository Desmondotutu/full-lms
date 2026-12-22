/** Hospitality & Property API (Phase 6). */
import client from './client';
import type { PaginatedResponse } from './pagination';

export type BookingStage =
  | 'pending'
  | 'confirmed'
  | 'checked_in'
  | 'checked_out'
  | 'no_show'
  | 'cancelled';

export interface HospitalityContact {
  id: number;
  full_name: string;
  guest_segment: string;
  phone: string;
  email: string;
  organization: string;
  nationality: string;
  identity_doc_type: string;
  identity_doc_number: string;
  identity_verified: boolean;
  identity_verified_at: string | null;
  notes: string;
  created_at: string;
}

export interface HospitalityInquiry {
  id: number;
  channel: string;
  subject: string;
  notes: string;
  received_at: string;
  contact: number;
  contact_name: string;
  stage: string;
  action_required: boolean;
  closed_reason: string;
  created_at: string;
}

export interface HospitalityAsset {
  id: number;
  name: string;
  category: string;
  status: 'available' | 'reserved' | 'occupied' | 'maintenance';
  rate: string;
  location: string;
  capacity: number;
  is_active: boolean;
  notes: string;
  created_at: string;
}

export interface HospitalityBooking {
  id: number;
  booking_no: string;
  contact: number;
  contact_name: string;
  asset: number;
  asset_name: string;
  asset_category: string;
  checkin_window_start: string;
  checkin_window_end: string;
  arrival_status: string;
  stage: BookingStage;
  training_session_ref: string;
  trainee: number | null;
  identity_verified: boolean;
  confirmed_at: string | null;
  checked_in_at: string | null;
  checked_out_at: string | null;
  cancelled_at: string | null;
  damage_found: boolean;
  audit_notes: string;
  notes: string;
  created_at: string;
}

export interface HousekeepingTask {
  id: number;
  asset: number;
  asset_name: string;
  booking: number | null;
  task_type: 'turnover' | 'maintenance';
  status: 'open' | 'in_progress' | 'done';
  notes: string;
  completed_at: string | null;
  created_at: string;
}

export interface FrontDeskBoard {
  date: string;
  arrivals: HospitalityBooking[];
  in_house: HospitalityBooking[];
  departures: HospitalityBooking[];
  open_tasks: HousekeepingTask[];
}

export interface HospitalitySummary {
  assets_total: number;
  assets_available: number;
  assets_reserved: number;
  assets_occupied: number;
  assets_maintenance: number;
  occupancy_percent: number;
  open_inquiries: number;
  bookings_pending: number;
  bookings_confirmed: number;
  in_house: number;
  open_tasks: number;
}

type List<T> = PaginatedResponse<T> | T[];

export const hospitalityApi = {
  summary() {
    return client.get<HospitalitySummary>('/hospitality/summary/');
  },
  frontdesk() {
    return client.get<FrontDeskBoard>('/hospitality/frontdesk/');
  },
  contacts(params?: Record<string, string>) {
    return client.get<List<HospitalityContact>>('/hospitality/contacts/', { params });
  },
  createContact(data: Partial<HospitalityContact> & { full_name: string }) {
    return client.post<HospitalityContact>('/hospitality/contacts/', data);
  },
  verifyContact(id: number, docType: string, docNumber: string) {
    return client.post<HospitalityContact>(`/hospitality/contacts/${id}/verify/`, {
      doc_type: docType,
      doc_number: docNumber,
    });
  },
  inquiries(params?: Record<string, string>) {
    return client.get<List<HospitalityInquiry>>('/hospitality/inquiries/', { params });
  },
  createInquiry(data: { contact: number; subject: string; channel?: string; notes?: string }) {
    return client.post<HospitalityInquiry>('/hospitality/inquiries/', data);
  },
  triageInquiry(id: number, stage: string, closedReason = '') {
    return client.post<HospitalityInquiry>(`/hospitality/inquiries/${id}/triage/`, {
      stage,
      closed_reason: closedReason,
    });
  },
  assets(params?: Record<string, string>) {
    return client.get<List<HospitalityAsset>>('/hospitality/assets/', { params });
  },
  createAsset(data: Partial<HospitalityAsset> & { name: string }) {
    return client.post<HospitalityAsset>('/hospitality/assets/', data);
  },
  reserveAsset(id: number) {
    return client.post<HospitalityAsset>(`/hospitality/assets/${id}/reserve/`, {});
  },
  releaseAsset(id: number) {
    return client.post<HospitalityAsset>(`/hospitality/assets/${id}/release/`, {});
  },
  bookings(params?: Record<string, string>) {
    return client.get<List<HospitalityBooking>>('/hospitality/bookings/', { params });
  },
  createBooking(data: {
    contact: number;
    asset: number;
    checkin_window_start: string;
    checkin_window_end: string;
    training_session_ref?: string;
    notes?: string;
  }) {
    return client.post<HospitalityBooking>('/hospitality/bookings/', data);
  },
  bookingAction(id: number, action: 'confirm' | 'checkin' | 'no-show' | 'cancel', body: Record<string, unknown> = {}) {
    return client.post<HospitalityBooking>(`/hospitality/bookings/${id}/${action}/`, body);
  },
  checkout(id: number, damageFound: boolean, auditNotes: string) {
    return client.post<HospitalityBooking>(`/hospitality/bookings/${id}/checkout/`, {
      damage_found: damageFound,
      audit_notes: auditNotes,
    });
  },
  tasks(params?: Record<string, string>) {
    return client.get<List<HousekeepingTask>>('/hospitality/housekeeping-tasks/', { params });
  },
  completeTask(id: number) {
    return client.post<HousekeepingTask>(`/hospitality/housekeeping-tasks/${id}/complete/`, {});
  },
};
