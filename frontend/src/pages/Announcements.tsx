import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { announcementsApi } from '@/api/announcements';
import { offeringsApi } from '@/api/courses';
import { Modal } from '@/components/Modal';
import { useRoles } from '@/hooks/useRoles';
import { unpackList } from '@/api/pagination';
import { CardsSkeleton } from '@/components/Skeletons';
import type { Announcement } from '@/types/models';

export function Announcements() {
  const { hasAnyRole } = useRoles();
  const [scope, setScope] = useState<'all' | 'institution' | 'course'>('all');
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Announcement | null>(null);
  const queryClient = useQueryClient();

  // platform_admin holds every permission (core_platform.rbac super role);
  // omitting it hid create/edit from the superadmin. Union Rule via useRoles.
  const canCreate = hasAnyRole(['institution_admin', 'platform_admin', 'instructor']);
  const canEdit = canCreate;

  const { data: announcementsResp, isLoading } = useQuery({
    queryKey: ['announcements', scope],
    queryFn: async () => {
      const res = await announcementsApi.list({ scope });
      return res.data;
    },
  });
  const announcements = unpackList(announcementsResp);

  const deleteMutation = useMutation({
    mutationFn: (id: number) => announcementsApi.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['announcements'] }),
    meta: { toast: { success: 'Announcement deleted.' } },
  });

  const publishMutation = useMutation({
    mutationFn: (id: number) => announcementsApi.publish(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['announcements'] }),
    meta: { toast: { success: 'Announcement published.' } },
  });

  const unpublishMutation = useMutation({
    mutationFn: (id: number) => announcementsApi.unpublish(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['announcements'] }),
    meta: { toast: { success: 'Announcement unpublished.' } },
  });

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Announcements</h1>
        {canCreate && (
          <button
            onClick={() => { setEditing(null); setShowForm(true); }}
            className="bg-primary-600 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-primary-700 transition-colors"
          >
            + New Announcement
          </button>
        )}
      </div>

      {/* Scope Filter */}
      <div className="mb-6 flex items-center gap-2">
        <span className="text-sm text-neutral-500 mr-2">Show:</span>
        {(['all', 'institution', 'course'] as const).map((s) => (
          <button
            key={s}
            onClick={() => setScope(s)}
            className={`px-3 py-1.5 text-sm rounded-md font-medium transition-colors capitalize ${
              scope === s
                ? 'bg-primary-100 text-primary-700'
                : 'text-neutral-500 hover:bg-neutral-100'
            }`}
          >
            {s === 'all' ? 'All' : s === 'institution' ? 'Institution' : 'Course'}
          </button>
        ))}
      </div>

      {isLoading ? (
        <CardsSkeleton count={4} />
      ) : (
        <div className="space-y-3">
          {announcements?.map((ann) => (
            <div
              key={ann.id}
              className={`bg-white border rounded-lg px-5 py-4 transition-colors ${
                ann.is_pinned ? 'border-primary-200 bg-primary-50/30' : 'border-neutral-200'
              }`}
            >
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    {ann.is_pinned && (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-primary-100 text-primary-700 font-medium">
                        📌 Pinned
                      </span>
                    )}
                    {ann.tenant_wide ? (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-purple-50 text-purple-700">
                        Institution-wide
                      </span>
                    ) : (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                        {ann.course_code || 'Course'}
                      </span>
                    )}
                    {!ann.is_published && (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-yellow-50 text-yellow-700">
                        Draft
                      </span>
                    )}
                    {ann.is_published && ann.publish_at && new Date(ann.publish_at) > new Date() && (
                      <span className="text-xs px-1.5 py-0.5 rounded bg-blue-50 text-blue-700">
                        Scheduled: {new Date(ann.publish_at).toLocaleString()}
                      </span>
                    )}
                  </div>
                  <h3 className="text-sm font-semibold text-neutral-900">{ann.title}</h3>
                  <p className="text-sm text-neutral-600 mt-1 line-clamp-2">{ann.body}</p>
                  <div className="flex items-center gap-3 mt-2 text-xs text-neutral-500">
                    <span>By {ann.author_name}</span>
                    <span>{new Date(ann.created_at).toLocaleDateString()}</span>
                    {ann.published_at && (
                      <span>Published: {new Date(ann.published_at).toLocaleDateString()}</span>
                    )}
                  </div>
                </div>

                {canEdit && (
                  <div className="flex items-center gap-1 flex-shrink-0">
                    <button
                      onClick={() => { setEditing(ann); setShowForm(true); }}
                      className="text-xs px-2 py-1 text-neutral-500 hover:text-neutral-700 hover:bg-neutral-100 rounded transition-colors"
                    >
                      Edit
                    </button>
                    {!ann.is_published ? (
                      <button
                        onClick={() => publishMutation.mutate(ann.id)}
                        className="text-xs px-2 py-1 text-green-600 hover:text-green-700 hover:bg-green-50 rounded transition-colors"
                      >
                        Publish
                      </button>
                    ) : (
                      <button
                        onClick={() => unpublishMutation.mutate(ann.id)}
                        className="text-xs px-2 py-1 text-yellow-600 hover:text-yellow-700 hover:bg-yellow-50 rounded transition-colors"
                      >
                        Unpublish
                      </button>
                    )}
                    <button
                      onClick={() => {
                        if (confirm('Delete this announcement?')) {
                          deleteMutation.mutate(ann.id);
                        }
                      }}
                      className="text-xs px-2 py-1 text-red-500 hover:text-red-700 hover:bg-red-50 rounded transition-colors"
                    >
                      Delete
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))}

          {announcements?.length === 0 && (
            <div className="p-12 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
              No announcements yet.
            </div>
          )}
        </div>
      )}

      <AnnouncementForm
        key={`${editing?.id ?? 'new'}-${showForm}`}
        open={showForm}
        onClose={() => { setShowForm(false); setEditing(null); }}
        announcement={editing}
      />
    </div>
  );
}

// ── Announcement Form Modal ──────────────────────────────────────

function AnnouncementForm({
  open,
  onClose,
  announcement,
}: {
  open: boolean;
  onClose: () => void;
  announcement: Announcement | null;
}) {
  const isEdit = !!announcement;
  const [title, setTitle] = useState(announcement?.title ?? '');
  const [body, setBody] = useState(announcement?.body ?? '');
  const [institutionWide, setInstitutionWide] = useState(announcement?.tenant_wide ?? true);
  const [offeringId, setOfferingId] = useState(announcement?.course_offering ?? '');
  const [isPinned, setIsPinned] = useState(announcement?.is_pinned ?? false);
  const [sendEmailCopy, setSendEmailCopy] = useState(announcement?.send_email_copy ?? false);
  const [publishNow, setPublishNow] = useState(announcement?.is_published ?? true);
  // datetime-local value (local time); empty = publish immediately/draft.
  const [publishAt, setPublishAt] = useState(
    announcement?.publish_at && new Date(announcement.publish_at) > new Date()
      ? toLocalInputValue(new Date(announcement.publish_at))
      : '',
  );
  const queryClient = useQueryClient();

  const resetForm = () => {
    setTitle(announcement?.title ?? '');
    setBody(announcement?.body ?? '');
    setInstitutionWide(announcement?.tenant_wide ?? true);
    setOfferingId(announcement?.course_offering ?? '');
    setIsPinned(announcement?.is_pinned ?? false);
    setSendEmailCopy(announcement?.send_email_copy ?? false);
    setPublishNow(announcement?.is_published ?? true);
    setPublishAt('');
  };

  const { data: offerings } = useQuery({
    queryKey: ['offerings'],
    queryFn: async () => {
      const res = await offeringsApi.list();
      return unpackList(res.data);
    },
    staleTime: 60_000,
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const scheduled = publishAt ? new Date(publishAt) : null;
      const payload = {
        title,
        body,
        tenant_wide: institutionWide,
        course_offering: !institutionWide && offeringId ? Number(offeringId) : null,
        is_pinned: isPinned,
        send_email_copy: sendEmailCopy,
        // A future schedule implies published-but-scheduled; students see
        // it only from publish_at. Clearing the schedule on an edit keeps
        // the current publish state.
        ...(scheduled
          ? { is_published: true, publish_at: scheduled.toISOString() }
          : { is_published: publishNow, publish_at: null }),
      };
      if (isEdit) {
        await announcementsApi.update(announcement!.id, payload);
      } else {
        await announcementsApi.create(payload);
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['announcements'] });
      onClose();
    },
    meta: { toast: { success: isEdit ? 'Announcement updated.' : 'Announcement created.' } },
  });

  return (
    <Modal open={open} onClose={() => { onClose(); resetForm(); }} title={isEdit ? 'Edit Announcement' : 'New Announcement'}>
      <div className="space-y-4">
        <label className="block">
          <span className="text-sm font-medium text-neutral-700">Title *</span>
          <input className="input mt-1" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Announcement title" />
        </label>

        <label className="block">
          <span className="text-sm font-medium text-neutral-700">Body *</span>
          <textarea
            className="input min-h-[120px] mt-1"
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder="Write your announcement..."
            rows={5}
          />
        </label>

        <div className="flex items-center gap-6">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="rounded border-neutral-300"
              checked={institutionWide}
              onChange={(e) => setInstitutionWide(e.target.checked)}
            />
            <span className="text-sm text-neutral-700">Institution-wide</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="rounded border-neutral-300"
              checked={isPinned}
              onChange={(e) => setIsPinned(e.target.checked)}
            />
            <span className="text-sm text-neutral-700">Pin to top</span>
          </label>
        </div>

        <div className="flex flex-wrap items-end gap-6">
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Schedule publish (optional)</span>
            <input
              type="datetime-local"
              className="input mt-1"
              value={publishAt}
              onChange={(e) => setPublishAt(e.target.value)}
            />
            <span className="block text-xs text-neutral-500 mt-1">
              Students see it from this time; leave empty to publish now (or save as draft below).
            </span>
          </label>
          <label className="flex items-center gap-2 pb-1">
            <input
              type="checkbox"
              className="rounded border-neutral-300"
              checked={sendEmailCopy}
              onChange={(e) => setSendEmailCopy(e.target.checked)}
            />
            <span className="text-sm text-neutral-700">Email a copy to students on publish</span>
          </label>
          <label className="flex items-center gap-2 pb-1">
            <input
              type="checkbox"
              className="rounded border-neutral-300"
              checked={publishNow}
              onChange={(e) => setPublishNow(e.target.checked)}
            />
            <span className="text-sm text-neutral-700">Publish now (uncheck to save as draft)</span>
          </label>
        </div>

        {!institutionWide && (
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Course Offering</span>
            <select className="input mt-1" value={offeringId as string} onChange={(e) => setOfferingId(e.target.value)}>
              <option value="">— Select offering —</option>
              {offerings?.map((off) => (
                <option key={off.id} value={off.id}>
                  {off.course_code} — Section {off.section}
                </option>
              ))}
            </select>
          </label>
        )}

        {saveMutation.isError && (
          <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
            {(saveMutation.error as any)?.response?.data?.detail || 'Failed to save announcement.'}
          </div>
        )}

        <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
          <button
            onClick={() => { onClose(); resetForm(); }}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={() => saveMutation.mutate()}
            disabled={!title || !body || saveMutation.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {saveMutation.isPending ? 'Saving...' : isEdit ? 'Save Changes' : publishNow || publishAt ? 'Publish' : 'Save Draft'}
          </button>
        </div>
      </div>
    </Modal>
  );
}


function toLocalInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
