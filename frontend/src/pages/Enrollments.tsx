import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { enrollmentsApi, addDropRequestsApi } from '@/api/enrollments';
import { offeringsApi } from '@/api/courses';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';
import { TableSkeleton } from '@/components/Skeletons';
import { Modal } from '@/components/Modal';
import { useAuth } from '@/hooks/useAuth';
import { useRoles } from '@/hooks/useRoles';
import type { Enrollment, AddDropRequest } from '@/types/models';

type Tab = 'enrollments' | 'requests';

export function Enrollments() {
  const { user } = useAuth();
  const [tab, setTab] = useState<Tab>('enrollments');
  const [offeringFilter, setOfferingFilter] = useState<string>('');
  const [showEnrollForm, setShowEnrollForm] = useState(false);
  const queryClient = useQueryClient();

  const { hasPermission } = useRoles();
  // Managing enrolments is enrollment.manage (the API enforces it);
  // instructors no longer reach this desk (28 Dec 2026).
  const canManage = hasPermission('enrollment.manage');

  const { data: enrollmentsResp, isLoading } = useQuery({
    queryKey: ['enrollments', offeringFilter, user?.role],
    queryFn: async () => {
      const params: Record<string, string> = {};
      if (offeringFilter) params.offering_id = offeringFilter;
      if (user?.role === 'instructor') params.instructor_id = String(user.id);
      const res = await enrollmentsApi.list(params);
      return res.data;
    },
  });
  const enrollments = unpackList(enrollmentsResp);

  const { data: requestsResp } = useQuery({
    queryKey: ['add-drop-requests', user?.role],
    queryFn: async () => {
      const params: Record<string, string> = {};
      if (user?.role === 'instructor') params.instructor_id = String(user.id);
      const res = await addDropRequestsApi.list(params);
      return res.data;
    },
    enabled: tab === 'requests' && canManage,
  });
  const requests = unpackList(requestsResp);

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings', user?.role],
    queryFn: async () => {
      const params: Record<string, string> = {};
      if (user?.role === 'instructor') params.instructor_id = String(user.id);
      const res = await offeringsApi.list(params);
      return res.data;
    },
    staleTime: 60_000,
  });
  const offerings = unpackList(offeringsResp);

  const dropMutation = useMutation({
    mutationFn: ({ id, reason }: { id: number; reason: string }) =>
      enrollmentsApi.drop(id, reason),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['enrollments'] }),
    meta: { toast: { success: 'Student dropped.' } },
  });

  const approveMutation = useMutation({
    mutationFn: (id: number) => addDropRequestsApi.approve(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['add-drop-requests'] }),
    meta: { toast: { success: 'Request approved.' } },
  });

  const denyMutation = useMutation({
    mutationFn: ({ id, notes }: { id: number; notes: string }) =>
      addDropRequestsApi.deny(id, notes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['add-drop-requests'] }),
    meta: { toast: { success: 'Request denied.' } },
  });

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Enrollments</h1>
        {canManage && (
          <button
            onClick={() => setShowEnrollForm(true)}
            className="bg-primary-600 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-primary-700 transition-colors"
          >
            + Enroll Student
          </button>
        )}
      </div>

      {/* Tabs */}
      <div className="flex gap-0 border-b border-neutral-200 mb-6">
        {(['enrollments', 'requests'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors capitalize ${
              tab === t
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {t === 'requests' ? `Add/Drop Requests${requests?.length ? ` (${requests.length})` : ''}` : t}
          </button>
        ))}
      </div>

      {/* Filter */}
      <div className="mb-4 flex items-center gap-3">
        <label className="text-sm text-neutral-600">Filter by offering:</label>
        <select
          className="input max-w-xs"
          value={offeringFilter}
          onChange={(e) => setOfferingFilter(e.target.value)}
        >
          <option value="">All Offerings</option>
          {offerings?.map((off) => (
            <option key={off.id} value={off.id}>
              {off.course_code} — Section {off.section} ({off.term_name})
            </option>
          ))}
        </select>
      </div>

      {/* Enrollment Table */}
      {tab === 'enrollments' && (
        <EnrollmentTable
          enrollments={enrollments ?? []}
          isLoading={isLoading}
          canManage={canManage}
          onDrop={(id, reason) => dropMutation.mutate({ id, reason })}
        />
      )}

      {/* Add/Drop Requests */}
      {tab === 'requests' && (
        <RequestsTable
          requests={requests ?? []}
          canManage={canManage}
          onApprove={(id) => approveMutation.mutate(id)}
          onDeny={(id, notes) => denyMutation.mutate({ id, notes })}
        />
      )}

      <EnrollForm open={showEnrollForm} onClose={() => setShowEnrollForm(false)} />
    </div>
  );
}

// ── Enrollment Table ─────────────────────────────────────────────

function EnrollmentTable({
  enrollments,
  isLoading,
  canManage,
  onDrop,
}: {
  enrollments: Enrollment[];
  isLoading: boolean;
  canManage: boolean;
  onDrop: (id: number, reason: string) => void;
}) {
  const [dropTarget, setDropTarget] = useState<Enrollment | null>(null);
  const [dropReason, setDropReason] = useState('');

  if (isLoading) return <TableSkeleton rows={4} cols={5} />;

  return (
    <>
      <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
        <table className="w-full">
          <thead className="bg-neutral-50 border-b border-neutral-200">
            <tr>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Student</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Course</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Status</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Enrolled</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {enrollments.map((enr) => (
              <tr key={enr.id} className="hover:bg-neutral-50 transition-colors">
                <td className="px-4 py-3 text-sm text-neutral-900">{enr.student_name}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{enr.course_code} — {enr.course_title}</td>
                <td className="px-4 py-3 text-sm">
                  <StatusBadge status={enr.status} />
                </td>
                <td className="px-4 py-3 text-sm text-neutral-500">
                  {new Date(enr.enrolled_at).toLocaleDateString()}
                </td>
                <td className="px-4 py-3 text-sm">
                  {canManage && enr.status === 'active' && (
                    <button
                      onClick={() => setDropTarget(enr)}
                      className="text-xs text-red-600 hover:text-red-700 font-medium"
                    >
                      Drop
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {enrollments.length === 0 && (
          <div className="p-8 text-center text-neutral-500">No enrollments found.</div>
        )}
      </div>

      {/* Drop Confirmation Modal */}
      <Modal
        open={!!dropTarget}
        onClose={() => { setDropTarget(null); setDropReason(''); }}
        title="Drop Student"
      >
        <div className="space-y-4">
          <p className="text-sm text-neutral-700">
            Drop <strong>{dropTarget?.student_name}</strong> from{' '}
            <strong>{dropTarget?.course_code}</strong>?
          </p>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Reason (optional)</span>
            <input
              className="input mt-1"
              value={dropReason}
              onChange={(e) => setDropReason(e.target.value)}
              placeholder="e.g. Non-attendance"
            />
          </label>
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => { setDropTarget(null); setDropReason(''); }}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                if (dropTarget) {
                  onDrop(dropTarget.id, dropReason);
                  setDropTarget(null);
                  setDropReason('');
                }
              }}
              className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-md transition-colors"
            >
              Confirm Drop
            </button>
          </div>
        </div>
      </Modal>
    </>
  );
}

// ── Requests Table ───────────────────────────────────────────────

function RequestsTable({
  requests,
  canManage,
  onApprove,
  onDeny,
}: {
  requests: AddDropRequest[];
  canManage: boolean;
  onApprove: (id: number) => void;
  onDeny: (id: number, notes: string) => void;
}) {
  const [denyTarget, setDenyTarget] = useState<AddDropRequest | null>(null);
  const [denyNotes, setDenyNotes] = useState('');

  return (
    <>
      <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
        <table className="w-full">
          <thead className="bg-neutral-50 border-b border-neutral-200">
            <tr>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Student</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Course</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Type</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Status</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Reason</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Date</th>
              {canManage && <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {requests.map((req) => (
              <tr key={req.id} className="hover:bg-neutral-50 transition-colors">
                <td className="px-4 py-3 text-sm text-neutral-900">{req.student_name}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{req.course_code}</td>
                <td className="px-4 py-3 text-sm">
                  <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                    req.request_type === 'add'
                      ? 'bg-green-50 text-green-700'
                      : 'bg-red-50 text-red-700'
                  }`}>
                    {req.request_type}
                  </span>
                </td>
                <td className="px-4 py-3 text-sm"><StatusBadge status={req.status} /></td>
                <td className="px-4 py-3 text-sm text-neutral-500 max-w-[200px] truncate">{req.reason || '—'}</td>
                <td className="px-4 py-3 text-sm text-neutral-500">{req.created_at?.slice(0, 10)}</td>
                {canManage && (
                  <td className="px-4 py-3 text-sm">
                    {req.status === 'pending' && (
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => onApprove(req.id)}
                          className="text-xs text-green-600 hover:text-green-700 font-medium"
                        >
                          Approve
                        </button>
                        <button
                          onClick={() => setDenyTarget(req)}
                          className="text-xs text-red-600 hover:text-red-700 font-medium"
                        >
                          Deny
                        </button>
                      </div>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {requests.length === 0 && (
          <div className="p-8 text-center text-neutral-500">No add/drop requests.</div>
        )}
      </div>

      {/* Deny Modal */}
      <Modal
        open={!!denyTarget}
        onClose={() => { setDenyTarget(null); setDenyNotes(''); }}
        title="Deny Request"
      >
        <div className="space-y-4">
          <p className="text-sm text-neutral-700">
            Deny {denyTarget?.request_type} request from <strong>{denyTarget?.student_name}</strong>?
          </p>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Notes</span>
            <input
              className="input mt-1"
              value={denyNotes}
              onChange={(e) => setDenyNotes(e.target.value)}
              placeholder="Reason for denial..."
            />
          </label>
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => { setDenyTarget(null); setDenyNotes(''); }}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                if (denyTarget) {
                  onDeny(denyTarget.id, denyNotes);
                  setDenyTarget(null);
                  setDenyNotes('');
                }
              }}
              className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-md transition-colors"
            >
              Confirm Deny
            </button>
          </div>
        </div>
      </Modal>
    </>
  );
}

// ── Enroll Form Modal ────────────────────────────────────────────

function EnrollForm({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [offeringId, setOfferingId] = useState('');
  const [search, setSearch] = useState('');
  const [selectedStudent, setSelectedStudent] = useState<{ id: number; first_name: string; last_name: string; email: string } | null>(null);
  const queryClient = useQueryClient();

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings'],
    queryFn: async () => { const res = await offeringsApi.list(); return unpackList(res.data); },
    staleTime: 60_000,
  });
  const offerings = unpackList(offeringsResp);

  const { data: searchResults, isLoading: searchLoading } = useQuery({
    queryKey: ['user-search', search],
    queryFn: async () => {
      const res = await apiClient.get<Array<{ id: number; first_name: string; last_name: string; email: string; role: string }>>(
        '/users/search/', { params: { q: search, role: 'student' } }
      );
      return res.data;
    },
    enabled: search.length >= 2,
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!selectedStudent) throw new Error('No student selected');
      const res = await enrollmentsApi.create({
        student: selectedStudent.id,
        course_offering: Number(offeringId),
      });
      return res;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['enrollments'] });
      onClose();
      setOfferingId('');
      setSearch('');
      setSelectedStudent(null);
    },
  });

  return (
    <Modal open={open} onClose={onClose} title="Enroll Student">
      <div className="space-y-4">
        <div>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Offering *</span>
            <select
              className="input mt-1"
              value={offeringId}
              onChange={(e) => setOfferingId(e.target.value)}
            >
              <option value="">— Select offering —</option>
              {offerings?.map((off) => (
                <option key={off.id} value={off.id}>
                  {off.course_code} — Section {off.section} ({off.term_name})
                </option>
              ))}
            </select>
          </label>
        </div>
        <div>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Student *</span>
            {selectedStudent ? (
              <div className="mt-1 flex items-center gap-2 p-2 border border-neutral-200 rounded-md">
                <span className="text-sm font-medium text-neutral-900">
                  {selectedStudent.first_name} {selectedStudent.last_name}
                </span>
                <span className="text-xs text-neutral-500">{selectedStudent.email}</span>
                <button
                  onClick={() => setSelectedStudent(null)}
                  className="ml-auto text-xs text-neutral-500 hover:text-red-600"
                >
                  ✕
                </button>
              </div>
            ) : (
              <div className="mt-1 relative">
                <input
                  className="input"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search by name or email..."
                />
                {search.length >= 2 && searchResults && searchResults.length > 0 && !selectedStudent && (
                  <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-neutral-200 rounded-md shadow-lg z-10 max-h-48 overflow-y-auto">
                    {searchResults.map((s) => (
                      <button
                        key={s.id}
                        onClick={() => { setSelectedStudent(s); setSearch(''); }}
                        className="w-full text-left px-3 py-2 text-sm hover:bg-neutral-50 transition-colors border-b border-neutral-100 last:border-0"
                      >
                        <span className="font-medium text-neutral-900">{s.first_name} {s.last_name}</span>
                        <span className="text-neutral-500 ml-2">{s.email}</span>
                      </button>
                    ))}
                  </div>
                )}
                {search.length >= 2 && searchResults?.length === 0 && !searchLoading && (
                  <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-neutral-200 rounded-md shadow-lg z-10 p-3 text-sm text-neutral-500 text-center">
                    No students found matching "{search}"
                  </div>
                )}
              </div>
            )}
          </label>
        </div>
        {createMutation.isError && (
          <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
            {(createMutation.error as any)?.response?.data?.detail || 'Failed to enroll student.'}
          </div>
        )}
        <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={() => createMutation.mutate()}
            disabled={!offeringId || !selectedStudent || createMutation.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {createMutation.isPending ? 'Enrolling...' : 'Enroll'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// ── Shared ───────────────────────────────────────────────────────

function StatusBadge({ status }: { status: string }) {
  const classes: Record<string, string> = {
    active: 'bg-green-50 text-green-700',
    dropped: 'bg-red-50 text-red-700',
    completed: 'bg-blue-50 text-blue-700',
    incomplete: 'bg-yellow-50 text-yellow-700',
    waitlisted: 'bg-purple-50 text-purple-700',
    pending: 'bg-yellow-50 text-yellow-700',
    approved: 'bg-green-50 text-green-700',
    denied: 'bg-red-50 text-red-700',
    cancelled: 'bg-neutral-100 text-neutral-600',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${classes[status] || 'bg-neutral-100 text-neutral-600'}`}>
      {status}
    </span>
  );
}
