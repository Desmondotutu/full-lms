/**
 * AnnouncementsAdminPanel — ADMIN-TAB-UI-SPEC §3.9 Announcements (core).
 *
 * Manages institution-wide announcements over the real /api/announcements/ API:
 * list, publish/unpublish, delete (typed confirmation, §4.3). Course-scoped
 * authoring stays in the course views.
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { announcementsApi } from '@/api/announcements';
import { Modal } from '@/components/Modal';
import { unpackList } from '@/api/pagination';
import type { Announcement } from '@/types/models';

export function AnnouncementsAdminPanel() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<Announcement | null>(null);
  const [typeToDelete, setTypeToDelete] = useState('');

  const { data, isLoading } = useQuery({
    queryKey: ['admin-announcements'],
    queryFn: async () => {
      const res = await announcementsApi.list({ page_size: '100' });
      return res.data;
    },
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['admin-announcements'] });

  const publish = useMutation({
    mutationFn: ({ id, publish }: { id: number; publish: boolean }) =>
      (publish ? announcementsApi.publish(id) : announcementsApi.unpublish(id)),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (id: number) => announcementsApi.delete(id),
    onSuccess: () => {
      setConfirmDelete(null);
      setTypeToDelete('');
      invalidate();
    },
  });

  const announcements = (unpackList<Announcement>(data) ?? []).filter((a) =>
    !search.trim()
      ? a.tenant_wide
      : a.tenant_wide && (a.title.toLowerCase().includes(search.trim().toLowerCase()) || a.body.toLowerCase().includes(search.trim().toLowerCase())),
  );

  return (
    <div className="max-w-3xl">
      <div className="flex items-center gap-3 mb-4">
        <label htmlFor="ann-admin-search" className="sr-only">Search announcements</label>
        <input
          id="ann-admin-search"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search institution announcements…"
          className="input max-w-xs"
        />
        <span className="text-xs text-neutral-400">{announcements.length} announcement{announcements.length === 1 ? '' : 's'}</span>
      </div>

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading announcements…</p>
      ) : announcements.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">No institution-wide announcements yet. Instructors post course announcements from their course views.</p>
        </div>
      ) : (
        <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
          {announcements.map((a) => (
            <li key={a.id} className="px-4 py-3">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="text-sm font-medium text-neutral-900">{a.title}</p>
                    <span className={`text-xs px-2 py-0.5 rounded-full ${a.is_published ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                      {a.is_published && a.publish_at && new Date(a.publish_at) > new Date() ? `Scheduled ${new Date(a.publish_at).toLocaleString()}` : a.is_published ? 'Published' : 'Draft'}
                    </span>
                    {a.is_pinned && <span className="text-xs px-2 py-0.5 rounded-full bg-amber-50 text-amber-700">Pinned</span>}
                  </div>
                  <p className="text-xs text-neutral-500 mt-0.5 line-clamp-2">{a.body}</p>
                  <p className="text-xs text-neutral-400 mt-1">
                    {a.author_name} · {new Date(a.published_at ?? a.created_at).toLocaleDateString()}
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    onClick={() => publish.mutate({ id: a.id, publish: !a.is_published })}
                    disabled={publish.isPending}
                    className="text-xs px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
                  >
                    {a.is_published ? 'Unpublish' : 'Publish'}
                  </button>
                  <button
                    onClick={() => { setConfirmDelete(a); setTypeToDelete(''); }}
                    className="text-xs px-3 py-1.5 text-red-600 border border-red-200 rounded-md hover:bg-red-50 transition-colors"
                  >
                    Delete
                  </button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      {/* §4.3 — typed confirmation for the destructive action */}
      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} title="Delete announcement">
        <p className="text-sm text-neutral-700 mb-1">
          This permanently removes <span className="font-medium">“{confirmDelete?.title}”</span> for every viewer.
        </p>
        <p className="text-xs text-neutral-500 mb-3">
          Type <span className="font-mono font-semibold">DELETE</span> to confirm.
        </p>
        <input
          value={typeToDelete}
          onChange={(e) => setTypeToDelete(e.target.value)}
          className="input mb-4 font-mono"
          aria-label="Type DELETE to confirm"
          placeholder="DELETE"
        />
        <div className="flex justify-end gap-3">
          <button onClick={() => setConfirmDelete(null)} className="px-4 py-2 text-sm text-neutral-600 hover:bg-neutral-100 rounded-md">
            Cancel
          </button>
          <button
            onClick={() => confirmDelete && remove.mutate(confirmDelete.id)}
            disabled={typeToDelete !== 'DELETE' || remove.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-md disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {remove.isPending ? 'Deleting…' : 'Delete announcement'}
          </button>
        </div>
      </Modal>
    </div>
  );
}
