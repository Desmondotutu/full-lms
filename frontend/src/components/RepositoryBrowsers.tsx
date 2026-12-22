import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal } from '@/components/Modal';
import {
  contentCollectionApi,
  learningObjectsApi,
  type LearningObject,
} from '@/api/documents';
import { unpackList } from '@/api/pagination';

export interface ModuleOption {
  id: number;
  title: string;
  depth?: number;
  container_type?: string;
}

function ModuleSelect({
  modules,
  value,
  onChange,
}: {
  modules: ModuleOption[];
  value: number | '';
  onChange: (id: number) => void;
}) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">Insert into</span>
      <select
        className="input mt-1"
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      >
        <option value="">— Select module / folder —</option>
        {modules.map((m) => (
          <option key={m.id} value={m.id}>
            {'— '.repeat(m.depth ?? 0)}
            {m.container_type === 'folder' ? '📁 ' : ''}
            {m.title}
          </option>
        ))}
      </select>
    </label>
  );
}

function useInvalidateContent() {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: ['content-items'] });
    queryClient.invalidateQueries({ queryKey: ['modules'] });
  };
}

/** Learning Object Repository browser (B14): search, create, insert copy/link. */
export function LearningObjectBrowser({
  open,
  onClose,
  modules,
}: {
  open: boolean;
  onClose: () => void;
  modules: ModuleOption[];
}) {
  const [search, setSearch] = useState('');
  const [moduleId, setModuleId] = useState<number | ''>('');
  const [showCreate, setShowCreate] = useState(false);
  const [draft, setDraft] = useState({
    title: '',
    description: '',
    body: '',
    tags: '',
    visibility: 'institution' as LearningObject['visibility'],
  });
  const queryClient = useQueryClient();
  const invalidateContent = useInvalidateContent();

  const { data, isLoading } = useQuery({
    queryKey: ['learning-objects', search],
    queryFn: async () =>
      (await learningObjectsApi.list(search ? { search } : undefined)).data,
    enabled: open,
  });
  const objects = unpackList(data) as LearningObject[];

  const insert = useMutation({
    mutationFn: ({ id, mode }: { id: number; mode: 'copy' | 'link' }) =>
      learningObjectsApi.insert(id, moduleId as number, mode),
    onSuccess: () => {
      invalidateContent();
      onClose();
    },
    meta: { toast: { success: 'Learning object inserted.' } },
  });

  const create = useMutation({
    mutationFn: () =>
      learningObjectsApi.create({
        title: draft.title,
        description: draft.description,
        body: draft.body ? `<p>${draft.body}</p>` : '',
        tags: draft.tags.split(',').map((t) => t.trim()).filter(Boolean),
        visibility: draft.visibility,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['learning-objects'] });
      setShowCreate(false);
      setDraft({ title: '', description: '', body: '', tags: '', visibility: 'institution' });
    },
    meta: { toast: { success: 'Learning object created.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Learning Object Repository" wide>
      <div className="space-y-4 max-h-[75vh] overflow-y-auto pr-1">
        <div className="flex flex-wrap gap-2 items-end">
          <label className="flex-1 min-w-48">
            <span className="text-sm font-medium text-neutral-700">Search</span>
            <input
              className="input mt-1"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search title or description…"
            />
          </label>
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50"
          >
            + New learning object
          </button>
        </div>

        {showCreate && (
          <div className="border border-neutral-200 rounded-lg p-3 space-y-2">
            <input className="input" placeholder="Title *"
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            <input className="input" placeholder="Description"
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
            <textarea className="input" rows={3} placeholder="Content (text)"
              value={draft.body}
              onChange={(e) => setDraft({ ...draft, body: e.target.value })} />
            <div className="grid grid-cols-2 gap-2">
              <input className="input" placeholder="Tags (comma separated)"
                value={draft.tags}
                onChange={(e) => setDraft({ ...draft, tags: e.target.value })} />
              <select className="input" value={draft.visibility}
                aria-label="Visibility"
                onChange={(e) => setDraft({
                  ...draft,
                  visibility: e.target.value as LearningObject['visibility'],
                })}>
                <option value="private">Private</option>
                <option value="institution">Institution</option>
                <option value="public">Public</option>
              </select>
            </div>
            <button
              type="button"
              disabled={!draft.title.trim() || create.isPending}
              onClick={() => create.mutate()}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
            >
              Create object
            </button>
          </div>
        )}

        <ModuleSelect modules={modules} value={moduleId} onChange={setModuleId} />

        {isLoading ? (
          <p className="text-sm text-neutral-500">Loading…</p>
        ) : objects.length === 0 ? (
          <p className="text-sm text-neutral-500">
            No learning objects found. Create one above.
          </p>
        ) : (
          <ul className="divide-y divide-neutral-100 border border-neutral-200 rounded-lg">
            {objects.map((obj) => (
              <li key={obj.id} className="px-3 py-2.5 flex items-center gap-3">
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-neutral-900 truncate">
                    {obj.title}{' '}
                    <span className="text-xs text-neutral-400">v{obj.version}</span>
                  </p>
                  <p className="text-xs text-neutral-500 truncate">
                    {obj.description || obj.owner_name}
                    {obj.tags?.length ? ` · ${obj.tags.join(', ')}` : ''}
                    {` · ${obj.visibility}`}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={!moduleId || insert.isPending}
                  onClick={() => insert.mutate({ id: obj.id, mode: 'copy' })}
                  className="text-xs px-2.5 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-50"
                  title="Insert an independent copy"
                >
                  Insert copy
                </button>
                <button
                  type="button"
                  disabled={!moduleId || insert.isPending}
                  onClick={() => insert.mutate({ id: obj.id, mode: 'link' })}
                  className="text-xs px-2.5 py-1.5 text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
                  title="Insert a link that reflects repository updates"
                >
                  Insert link
                </button>
              </li>
            ))}
          </ul>
        )}
        {!moduleId && objects.length > 0 && (
          <p className="text-xs text-neutral-500">
            Choose a module or folder above to enable insertion.
          </p>
        )}
        {insert.isError && (
          <p className="text-sm text-red-600" role="alert">Insert failed.</p>
        )}
      </div>
    </Modal>
  );
}

/** Content Collection browser (B13): per-course file library. */
export function ContentCollectionBrowser({
  open,
  onClose,
  courseId,
  modules,
}: {
  open: boolean;
  onClose: () => void;
  courseId: number;
  modules: ModuleOption[];
}) {
  const [search, setSearch] = useState('');
  const [moduleId, setModuleId] = useState<number | ''>('');
  const [folder, setFolder] = useState('');
  const [tags, setTags] = useState('');
  const queryClient = useQueryClient();
  const invalidateContent = useInvalidateContent();

  const { data, isLoading } = useQuery({
    queryKey: ['content-collection', courseId, search],
    queryFn: async () =>
      (await contentCollectionApi.list(courseId, search ? { search } : undefined)).data,
    enabled: open,
  });
  const files = unpackList(data);
  const { data: foldersData } = useQuery({
    queryKey: ['content-collection-folders', courseId],
    queryFn: async () => (await contentCollectionApi.folders(courseId)).data,
    enabled: open,
  });

  const upload = useMutation({
    mutationFn: (file: File) =>
      contentCollectionApi.upload(courseId, file, folder, tags),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-collection'] });
      queryClient.invalidateQueries({ queryKey: ['content-collection-folders'] });
    },
    meta: { toast: { success: 'File added to the collection.' } },
  });
  const insert = useMutation({
    mutationFn: (id: number) => contentCollectionApi.insert(id, moduleId as number),
    onSuccess: () => {
      invalidateContent();
      onClose();
    },
    meta: { toast: { success: 'File inserted into content.' } },
  });
  const remove = useMutation({
    mutationFn: (id: number) => contentCollectionApi.delete(id),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['content-collection'] }),
  });

  return (
    <Modal open={open} onClose={onClose} title="Content Collection" wide>
      <div className="space-y-4 max-h-[75vh] overflow-y-auto pr-1">
        <div className="border border-neutral-200 rounded-lg p-3 space-y-2">
          <p className="text-sm font-medium text-neutral-700">Upload to collection</p>
          <div className="grid grid-cols-2 gap-2">
            <input
              className="input"
              placeholder="Folder (e.g. Week 1/Slides)"
              value={folder}
              list="collection-folders"
              onChange={(e) => setFolder(e.target.value)}
            />
            <datalist id="collection-folders">
              {(foldersData?.folders ?? []).map((f) => (
                <option key={f} value={f} />
              ))}
            </datalist>
            <input
              className="input"
              placeholder="Tags (comma separated)"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
            />
          </div>
          <input
            type="file"
            aria-label="Upload file to collection"
            className="text-sm text-neutral-600"
            onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])}
          />
          {upload.isPending && <p className="text-xs text-neutral-500">Uploading…</p>}
          {upload.isError && (
            <p className="text-sm text-red-600" role="alert">Upload failed.</p>
          )}
        </div>

        <div className="flex flex-wrap gap-2 items-end">
          <label className="flex-1 min-w-48">
            <span className="text-sm font-medium text-neutral-700">Search files</span>
            <input
              className="input mt-1"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by name…"
            />
          </label>
        </div>
        <ModuleSelect modules={modules} value={moduleId} onChange={setModuleId} />

        {isLoading ? (
          <p className="text-sm text-neutral-500">Loading…</p>
        ) : files.length === 0 ? (
          <p className="text-sm text-neutral-500">
            The collection is empty — upload a file above.
          </p>
        ) : (
          <ul className="divide-y divide-neutral-100 border border-neutral-200 rounded-lg">
            {files.map((file: any) => (
              <li key={file.id} className="px-3 py-2.5 flex items-center gap-3">
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-neutral-900 truncate">
                    📎 {file.original_name}
                  </p>
                  <p className="text-xs text-neutral-500 truncate">
                    {file.folder ? `${file.folder} · ` : ''}
                    {(file.size_bytes / 1024).toFixed(1)} KB
                    {file.tags?.length ? ` · ${file.tags.join(', ')}` : ''}
                  </p>
                </div>
                <a
                  href={file.file_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-xs text-primary-600 hover:text-primary-700"
                >
                  Open
                </a>
                <button
                  type="button"
                  disabled={!moduleId || insert.isPending}
                  onClick={() => insert.mutate(file.id)}
                  className="text-xs px-2.5 py-1.5 text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
                >
                  Insert into content
                </button>
                <button
                  type="button"
                  onClick={() => remove.mutate(file.id)}
                  className="text-xs text-red-500 hover:text-red-700"
                  aria-label={`Delete ${file.original_name} from collection`}
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
        )}
        {!moduleId && files.length > 0 && (
          <p className="text-xs text-neutral-500">
            Choose a module or folder above to enable insertion.
          </p>
        )}
        {insert.isError && (
          <p className="text-sm text-red-600" role="alert">Insert failed.</p>
        )}
      </div>
    </Modal>
  );
}
