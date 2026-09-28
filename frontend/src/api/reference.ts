import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type { Institution, Department, Program, AcademicSession, Term } from '@/types/models';

export const institutionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Institution>>('/institutions/', { params });
  },
  get(id: number) {
    return apiClient.get<Institution>(`/institutions/${id}/`);
  },
  create(data: Partial<Institution>) {
    return apiClient.post<Institution>('/institutions/', data);
  },
  update(id: number, data: Partial<Institution>) {
    return apiClient.patch<Institution>(`/institutions/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/institutions/${id}/`);
  },
};

export const departmentsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Department>>('/departments/', { params });
  },
  get(id: number) {
    return apiClient.get<Department>(`/departments/${id}/`);
  },
  create(data: Partial<Department>) {
    return apiClient.post<Department>('/departments/', data);
  },
  update(id: number, data: Partial<Department>) {
    return apiClient.patch<Department>(`/departments/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/departments/${id}/`);
  },
};

export const programsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Program>>('/programs/', { params });
  },
  get(id: number) {
    return apiClient.get<Program>(`/programs/${id}/`);
  },
  create(data: Partial<Program>) {
    return apiClient.post<Program>('/programs/', data);
  },
  update(id: number, data: Partial<Program>) {
    return apiClient.patch<Program>(`/programs/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/programs/${id}/`);
  },
};

export const sessionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AcademicSession>>('/sessions/', { params });
  },
  get(id: number) {
    return apiClient.get<AcademicSession>(`/sessions/${id}/`);
  },
  create(data: Partial<AcademicSession>) {
    return apiClient.post<AcademicSession>('/sessions/', data);
  },
  update(id: number, data: Partial<AcademicSession>) {
    return apiClient.patch<AcademicSession>(`/sessions/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/sessions/${id}/`);
  },
};

export const termsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Term>>('/terms/', { params });
  },
  get(id: number) {
    return apiClient.get<Term>(`/terms/${id}/`);
  },
  create(data: Partial<Term>) {
    return apiClient.post<Term>('/terms/', data);
  },
  update(id: number, data: Partial<Term>) {
    return apiClient.patch<Term>(`/terms/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/terms/${id}/`);
  },
};
