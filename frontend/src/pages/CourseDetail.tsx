import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useParams, useNavigate } from 'react-router-dom';
import { useState } from 'react';
import { coursesApi, modulesApi, contentItemsApi, offeringsApi } from '@/api/courses';
import { termsApi } from '@/api/reference';
import { CourseForm } from '@/components/CourseForm';
import { Modal } from '@/components/Modal';
import { LtiLaunchButtons } from '@/components/LtiLaunch';
import { CourseChat } from '@/components/CourseChat';
import { TeachingStaff } from '@/components/TeachingStaff';
import { ProgressReport } from '@/components/ProgressReport';
import { Attendance } from '@/components/Attendance';
import { Groups } from '@/components/Groups';
import { ActivityReport } from '@/components/ActivityReport';
import { AvailabilityRulesEditor } from '@/components/AvailabilityRulesEditor';
import { ExceptionsPanel } from '@/components/ExceptionsPanel';
import { ScormManager } from '@/components/ScormManager';
import { useAuth } from '@/hooks/useAuth';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';
import { DetailSkeleton } from '@/components/Skeletons';
import { teachingApi } from '@/api/teaching';
import type { CourseOffering } from '@/types/models';

type Tab = 'modules' | 'offerings' | 'chat' | 'authoring' | 'details';

export function CourseDetail() {
  const { id } = useParams<{ id: string }>();
  const courseId = Number(id);
  const navigate = useNavigate();
  const { user } = useAuth();
  const [tab, setTab] = useState<Tab>('modules');
  const [showEditForm, setShowEditForm] = useState(false);
  const [showModuleForm, setShowModuleForm] = useState(false);
  const [showOfferingForm, setShowOfferingForm] = useState(false);
  const [selectedOfferingId, setSelectedOfferingId] = useState<number | null>(null);

  const queryClient = useQueryClient();

  const { data: course, isLoading: courseLoading } = useQuery({
    queryKey: ['course', courseId],
    queryFn: async () => {
      const res = await coursesApi.get(courseId);
      return res.data;
    },
    enabled: !!courseId,
  });

  const { data: modulesResp, isLoading: modulesLoading } = useQuery({
    queryKey: ['modules', courseId],
    queryFn: async () => {
      const res = await modulesApi.list({ course_id: String(courseId) });
      return res.data;
    },
    enabled: !!courseId,
  });
  const modules = unpackList(modulesResp);

  const { data: offeringsResp, isLoading: offeringsLoading } = useQuery({
    queryKey: ['offerings', courseId],
    queryFn: async () => {
      const res = await offeringsApi.list({ course_id: String(courseId) });
      return res.data;
    },
    enabled: !!courseId,
  });
  const offerings = unpackList(offeringsResp);

  const canEdit = user?.role === 'tenant_admin' || user?.role === 'instructor';

  const deleteModule = useMutation({
    mutationFn: (moduleId: number) => modulesApi.delete(moduleId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['modules', courseId] }),
    meta: { toast: { success: 'Module deleted.' } },
  });

  if (courseLoading) {
    return <DetailSkeleton />;
  }
  if (!course) {
    return <div className="text-red-600">Course not found.</div>;
  }

  return (
    <div>
      {/* Header */}
      <div className="flex items-start justify-between mb-6">
        <div>
          <button
            onClick={() => navigate('/courses')}
            className="text-sm text-neutral-500 hover:text-neutral-700 mb-2 inline-flex items-center gap-1"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
            </svg>
            Back to Courses
          </button>
          <h1 className="text-2xl font-bold text-neutral-900">{course.code} — {course.title}</h1>
          <div className="flex items-center gap-3 mt-1">
            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${
              course.is_active ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'
            }`}>
              {course.is_active ? 'Active' : 'Inactive'}
            </span>
            <span className="text-sm text-neutral-500">{course.credits} credits · {course.level}</span>
          </div>
        </div>
        {canEdit && (
          <button
            onClick={() => setShowEditForm(true)}
            className="px-4 py-2 text-sm font-medium border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
          >
            Edit Course
          </button>
        )}
      </div>

      {/* Tabs */}
      <div className="flex gap-0 border-b border-neutral-200 mb-6">
        {(['modules', 'offerings', 'chat', 'authoring', 'details'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors capitalize ${
              tab === t
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {/* Tab: Modules */}
      {tab === 'modules' && (
        <ModulesTab
          courseId={courseId}
          modules={modules ?? []}
          isLoading={modulesLoading}
          canEdit={canEdit}
          onAdd={() => setShowModuleForm(true)}
          onDelete={(mid) => deleteModule.mutate(mid)}
          selectedOfferingId={selectedOfferingId}
        />
      )}

      {/* Tab: Offerings */}
      {tab === 'offerings' && (
        <OfferingsTab
          courseId={courseId}
          offerings={offerings ?? []}
          isLoading={offeringsLoading}
          canEdit={canEdit}
          onAdd={() => setShowOfferingForm(true)}
          onSelectOffering={setSelectedOfferingId}
        />
      )}

      {/* Tab: Chat */}
      {tab === 'chat' && (
        <CourseChat
          offeringIds={(offerings ?? []).map((o) => o.id)}
          isStaff={canEdit}
          currentUserId={user?.id ?? 0}
        />
      )}

      {/* Tab: Authoring (availability rules / exceptions / SCORM) */}
      {tab === 'authoring' && (
        <div className="space-y-6">
          <section>
            <ScormManager courseId={courseId} offeringId={offerings[0]?.id} />
          </section>
          <section>
            {offerings.map((off) => (
              <div key={off.id} className="mb-4">
                <p className="text-xs text-neutral-500 mb-1">
                  Offering — Section {off.section} · {off.term_name}
                </p>
                <ExceptionsPanel offeringId={off.id} />
              </div>
            ))}
          </section>
        </div>
      )}

      {/* Tab: Details */}
      {tab === 'details' && (
        <div className="bg-white border border-neutral-200 rounded-lg p-6">
          <dl className="space-y-4">
            <DetailRow label="Description" value={course.description} />
            <DetailRow label="Learning Objectives" value={course.learning_objectives} />
            <DetailRow label="Institution ID" value={String(course.institution)} />
            <DetailRow label="Credits" value={String(course.credits)} />
            <DetailRow label="Level" value={course.level} />
          </dl>
        </div>
      )}

      {/* Modals */}
      <CourseForm open={showEditForm} onClose={() => setShowEditForm(false)} course={course} />
      <ModuleForm
        open={showModuleForm}
        onClose={() => setShowModuleForm(false)}
        courseId={courseId}
      />
      <OfferingForm
        open={showOfferingForm}
        onClose={() => setShowOfferingForm(false)}
        courseId={courseId}
      />
    </div>
  );
}

// ── Modules Tab ──────────────────────────────────────────────────

function ModulesTab({
  modules,
  isLoading,
  canEdit,
  onAdd,
  courseId: _courseId,
  onDelete: _onDelete,
  selectedOfferingId: _selectedOfferingId,
}: {
  courseId: number;
  modules: any[];
  isLoading: boolean;
  canEdit: boolean;
  onAdd: () => void;
  onDelete: (moduleId: number) => void;
  selectedOfferingId: number | null;
}) {
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [showContentForm, setShowContentForm] = useState(false);
  const [contentModuleId, setContentModuleId] = useState<number | null>(null);
  const [rulesItemId, setRulesItemId] = useState<number | null>(null);

  const { data: contentItemsResp } = useQuery({
    queryKey: ['content-items', expandedId],
    queryFn: async () => {
      const res = await contentItemsApi.list({ module_id: String(expandedId) });
      return res.data;
    },
    enabled: !!expandedId,
  });
  const contentItems = unpackList(contentItemsResp);

  if (isLoading) return <div className="text-neutral-500">Loading modules...</div>;

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">Modules ({modules.length})</h2>
        {canEdit && (
          <button
            onClick={onAdd}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
          >
            + Add Module
          </button>
        )}
      </div>

      {modules.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No modules yet. Add modules to structure your course content.
        </div>
      ) : (
        <div className="space-y-2">
          {modules.map((mod) => (
            <div key={mod.id} className="bg-white border border-neutral-200 rounded-lg">
              <div
                role="button"
                tabIndex={0}
                aria-expanded={expandedId === mod.id}
                onClick={() => setExpandedId(expandedId === mod.id ? null : mod.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setExpandedId(expandedId === mod.id ? null : mod.id);
                  }
                }}
                className="w-full flex items-center justify-between px-4 py-3 text-left hover:bg-neutral-50 transition-colors cursor-pointer"
              >
                <div>
                  <span className="text-sm font-medium text-neutral-900">
                    Module {mod.order}: {mod.title}
                  </span>
                  <span className="text-xs text-neutral-500 ml-3">
                    {mod.content_count ?? 0} items
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  {canEdit && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        setContentModuleId(mod.id);
                        setShowContentForm(true);
                      }}
                      className="text-xs px-2 py-1 text-primary-600 hover:bg-primary-50 rounded transition-colors"
                    >
                      + Content
                    </button>
                  )}
                  <svg
                    className={`w-4 h-4 text-neutral-500 transition-transform ${expandedId === mod.id ? 'rotate-180' : ''}`}
                    fill="none" stroke="currentColor" viewBox="0 0 24 24"
                  >
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                  </svg>
                </div>
              </div>

              {expandedId === mod.id && (
                <div className="border-t border-neutral-100 px-4 py-3">
                  {mod.description && (
                    <p className="text-sm text-neutral-500 mb-3">{mod.description}</p>
                  )}
                  <ContentItemList
                    items={contentItems ?? []}
                    canEdit={canEdit}
                    onEditRules={(itemId) => setRulesItemId(itemId)}
                    onDelete={(_itemId) => {
                      // handled inline
                    }}
                  />
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <ContentItemForm
        open={showContentForm}
        onClose={() => { setShowContentForm(false); setContentModuleId(null); }}
        moduleId={contentModuleId!}
      />
      {rulesItemId !== null && (
        <AvailabilityRulesEditor
          open
          itemId={rulesItemId}
          itemTitle={
            (contentItems ?? []).find((i) => i.id === rulesItemId)?.title ??
            `Item #${rulesItemId}`
          }
          onClose={() => setRulesItemId(null)}
        />
      )}
    </div>
  );
}

function ContentItemList({
  items,
  canEdit,
  onEditRules,
  onDelete: _onDelete,
}: {
  items: any[];
  canEdit: boolean;
  onEditRules: (itemId: number) => void;
  onDelete: (id: number) => void;
}) {
  const queryClient = useQueryClient();

  const deleteItem = useMutation({
    mutationFn: (itemId: number) => contentItemsApi.delete(itemId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['content-items'] }),
    meta: { toast: { success: 'Content item deleted.' } },
  });

  if (items.length === 0) {
    return <p className="text-xs text-neutral-500 py-2">No content items yet.</p>;
  }

  return (
    <div className="space-y-1">
      {items.map((item) => (
        <div key={item.id} className="flex items-center justify-between py-1.5">
          <div className="flex items-center gap-2">
            <span className="text-xs text-neutral-500 w-6">{item.order}.</span>
            <span className="text-sm text-neutral-700">{item.title}</span>
            <span className="text-xs px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500">
              {item.content_type}
            </span>
          </div>
          {canEdit && (
            <div className="flex items-center gap-2">
              <button
                onClick={() => onEditRules(item.id)}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors"
                aria-label={`Availability rules for ${item.title}`}
              >
                Rules
              </button>
              <button
                onClick={() => deleteItem.mutate(item.id)}
                className="text-xs text-red-500 hover:text-red-700 transition-colors"
              >
                Delete
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

// ── Offerings Tab ────────────────────────────────────────────────

function OfferingsTab({
  offerings,
  isLoading,
  canEdit,
  onAdd,
  onSelectOffering,
}: {
  courseId: number;
  offerings: CourseOffering[];
  isLoading: boolean;
  canEdit: boolean;
  onAdd: () => void;
  onSelectOffering: (id: number) => void;
}) {
  if (isLoading) return <div className="text-neutral-500">Loading offerings...</div>;

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">Offerings ({offerings.length})</h2>
        {canEdit && (
          <button
            onClick={onAdd}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
          >
            + Add Offering
          </button>
        )}
      </div>

      {offerings.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No offerings yet. Create an offering to run this course in a term.
        </div>
      ) : (
        <div className="space-y-2">
          {offerings.map((off) => (
            <div key={off.id} className="bg-white border border-neutral-200 rounded-lg overflow-hidden hover:border-primary-300 transition-colors">
              <div className="px-4 py-3 flex items-center justify-between">
                <div>
                  <span className="text-sm font-medium text-neutral-900">
                    Section {off.section}
                  </span>
                  <span className="text-sm text-neutral-500 ml-3">{off.term_name}</span>
                  <span className={`text-xs ml-3 px-2 py-0.5 rounded-full ${
                    off.status === 'open' ? 'bg-green-50 text-green-700' :
                    off.status === 'draft' ? 'bg-yellow-50 text-yellow-700' :
                    'bg-neutral-100 text-neutral-600'
                  }`}>{off.status}</span>
                </div>
                <div className="flex items-center gap-4">
                  <CapacityBar count={off.enrollment_count} capacity={off.capacity} />
                  {canEdit && <CopyOfferingButton offering={off} />}
                  <button
                    onClick={() => onSelectOffering(off.id)}
                    className="text-xs text-primary-600 hover:text-primary-700 font-medium"
                  >
                    View →
                  </button>
                </div>
              </div>
              <div className="border-t border-neutral-100 px-4 py-2 bg-neutral-50/50 space-y-2">
                <LtiLaunchButtons offeringId={off.id} canEdit={canEdit} />
                <TeachingStaff offeringId={off.id} canManage={canEdit} />
                <ProgressReport offeringId={off.id} canView={canEdit} />
                <Attendance offeringId={off.id} canManage={canEdit} />
                <Groups offeringId={off.id} isStaff={canEdit} isStudent={false} />
                <ActivityReport offeringId={off.id} canView={canEdit} />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Forms ────────────────────────────────────────────────────────

function ModuleForm({
  open,
  onClose,
  courseId,
}: {
  open: boolean;
  onClose: () => void;
  courseId: number;
}) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [order, setOrder] = useState(1);
  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: () => modulesApi.create({ course: courseId, title, description, order }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['modules', courseId] });
      onClose();
    },
    meta: { toast: { success: 'Module created.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Module">
      <div className="space-y-4">
        <Field label="Title *">
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Module title" />
        </Field>
        <Field label="Description">
          <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Order">
          <input className="input" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
        </Field>
        {createMutation.isError && <ErrorBanner message="Failed to create module." />}
        <Actions onCancel={onClose} onSave={() => createMutation.mutate()} disabled={!title} pending={createMutation.isPending} />
      </div>
    </Modal>
  );
}

function ContentItemForm({
  open,
  onClose,
  moduleId,
}: {
  open: boolean;
  onClose: () => void;
  moduleId: number;
}) {
  const [title, setTitle] = useState('');
  const [contentType, setContentType] = useState('rich_text');
  const [body, setBody] = useState('');
  const [videoUrl, setVideoUrl] = useState('');
  const [externalUrl, setExternalUrl] = useState('');
  const [order, setOrder] = useState(1);
  const [documentFile, setDocumentFile] = useState<File | null>(null);
  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: () => {
      // For document type, use multipart to upload the file
      if (contentType === 'document' && documentFile) {
        const formData = new FormData();
        formData.append('module', String(moduleId));
        formData.append('title', title);
        formData.append('content_type', contentType);
        formData.append('body', body);
        formData.append('order', String(order));
        formData.append('document', documentFile);
        return apiClient.post('/content-items/', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
        });
      }
      // Standard JSON for all other types
      return contentItemsApi.create({
        module: moduleId,
        title,
        content_type: contentType,
        content_text: body,
        content_url: contentType === 'video_embed' || contentType === 'video_link' ? videoUrl : externalUrl || '',
        order,
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      onClose();
      setTitle(''); setContentType('rich_text'); setBody(''); setVideoUrl('');
      setExternalUrl(''); setOrder(1); setDocumentFile(null);
    },
    meta: { toast: { success: 'Content item added.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Content Item">
      <div className="space-y-4">
        <Field label="Title *">
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Introduction Video" />
        </Field>
        <Field label="Type">
          <select className="input" value={contentType} onChange={(e) => setContentType(e.target.value)}>
            <option value="rich_text">Rich Text</option>
            <option value="video_embed">Video Embed</option>
            <option value="video_link">Video Link</option>
            <option value="document">Document</option>
            <option value="link">External Link</option>
            <option value="activity">Embedded Activity</option>
          </select>
        </Field>
        {(contentType === 'rich_text' || contentType === 'document' || contentType === 'activity') && (
          <Field label={contentType === 'document' ? 'Description / Notes' : 'Body / Description'}>
            <textarea className="input" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
          </Field>
        )}
        {contentType === 'document' && (
          <Field label="Document File">
            <input
              type="file"
              className="mt-1 text-sm text-neutral-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-md file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100"
              onChange={(e) => setDocumentFile(e.target.files?.[0] ?? null)}
              accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.zip"
            />
            {documentFile && (
              <p className="text-xs text-neutral-500 mt-1">
                {documentFile.name} ({(documentFile.size / 1024).toFixed(1)} KB)
              </p>
            )}
          </Field>
        )}
        {(contentType === 'video_embed' || contentType === 'video_link') && (
          <Field label="Video URL">
            <input className="input" value={videoUrl} onChange={(e) => setVideoUrl(e.target.value)} placeholder="https://..." />
          </Field>
        )}
        {contentType === 'link' && (
          <Field label="External URL">
            <input className="input" value={externalUrl} onChange={(e) => setExternalUrl(e.target.value)} placeholder="https://..." />
          </Field>
        )}
        <Field label="Order">
          <input className="input" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
        </Field>
        {createMutation.isError && <ErrorBanner message="Failed to create content item." />}
        <Actions onCancel={onClose} onSave={() => createMutation.mutate()} disabled={!title || (contentType === 'document' && !documentFile)} pending={createMutation.isPending} />
      </div>
    </Modal>
  );
}

function OfferingForm({
  open,
  onClose,
  courseId,
}: {
  open: boolean;
  onClose: () => void;
  courseId: number;
}) {
  const [termId, setTermId] = useState('');
  const [section, setSection] = useState('01');
  const [capacity, setCapacity] = useState(30);
  const [instructorSearch, setInstructorSearch] = useState('');
  const [selectedInstructor, setSelectedInstructor] = useState<{ id: number; first_name: string; last_name: string } | null>(null);
  const [scheduleDays, setScheduleDays] = useState('');
  const [startTime, setStartTime] = useState('');
  const [endTime, setEndTime] = useState('');
  const [location, setLocation] = useState('');
  const queryClient = useQueryClient();

  const { data: terms } = useQuery({
    queryKey: ['terms'],
    queryFn: async () => {
      const res = await termsApi.list();
      return unpackList(res.data);
    },
    staleTime: 5 * 60_000,
  });

  const { data: instructorResults } = useQuery({
    queryKey: ['instructor-search', instructorSearch],
    queryFn: async () => {
      const res = await apiClient.get<Array<{ id: number; first_name: string; last_name: string; email: string }>>(
        '/users/search/', { params: { q: instructorSearch, role: 'instructor' } }
      );
      return res.data;
    },
    enabled: instructorSearch.length >= 2,
  });

  const createMutation = useMutation({
    mutationFn: () => offeringsApi.create({
      course: courseId,
      term: Number(termId),
      section,
      capacity,
      instructor: selectedInstructor?.id ?? undefined,
      schedule_days: scheduleDays || undefined,
      schedule_start_time: startTime || undefined,
      schedule_end_time: endTime || undefined,
      location: location || undefined,
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['offerings', courseId] });
      onClose();
      setTermId(''); setSection('01'); setCapacity(30); setInstructorSearch('');
      setSelectedInstructor(null); setScheduleDays(''); setStartTime(''); setEndTime(''); setLocation('');
    },
    meta: { toast: { success: 'Offering created.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Offering">
      <div className="space-y-4">
        <Field label="Term *">
          <select className="input" value={termId} onChange={(e) => setTermId(e.target.value)}>
            <option value="">— Select term —</option>
            {terms?.map((t) => (
              <option key={t.id} value={t.id}>{t.name} ({t.code})</option>
            ))}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Section">
            <input className="input" value={section} onChange={(e) => setSection(e.target.value)} />
          </Field>
          <Field label="Capacity">
            <input className="input" type="number" min={1} value={capacity} onChange={(e) => setCapacity(Number(e.target.value))} />
          </Field>
        </div>
        <Field label="Instructor">
          {selectedInstructor ? (
            <div className="mt-1 flex items-center gap-2 p-2 border border-neutral-200 rounded-md">
              <span className="text-sm font-medium text-neutral-900">
                {selectedInstructor.first_name} {selectedInstructor.last_name}
              </span>
              <button
                onClick={() => setSelectedInstructor(null)}
                className="ml-auto text-xs text-neutral-500 hover:text-red-600"
              >
                ✕
              </button>
            </div>
          ) : (
            <div className="relative">
              <input
                className="input"
                value={instructorSearch}
                onChange={(e) => setInstructorSearch(e.target.value)}
                placeholder="Search instructor by name..."
              />
              {instructorSearch.length >= 2 && instructorResults && instructorResults.length > 0 && (
                <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-neutral-200 rounded-md shadow-lg z-10 max-h-36 overflow-y-auto">
                  {instructorResults.map((inst) => (
                    <button
                      key={inst.id}
                      onClick={() => { setSelectedInstructor(inst); setInstructorSearch(''); }}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-neutral-50 transition-colors border-b border-neutral-100 last:border-0"
                    >
                      <span className="font-medium text-neutral-900">{inst.first_name} {inst.last_name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Days">
            <input className="input" value={scheduleDays} onChange={(e) => setScheduleDays(e.target.value)} placeholder="MWF" />
          </Field>
          <Field label="Start">
            <input className="input" type="time" value={startTime} onChange={(e) => setStartTime(e.target.value)} />
          </Field>
          <Field label="End">
            <input className="input" type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} />
          </Field>
        </div>
        <Field label="Location">
          <input className="input" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Room 101" />
        </Field>
        {createMutation.isError && <ErrorBanner message="Failed to create offering." />}
        <Actions onCancel={onClose} onSave={() => createMutation.mutate()} disabled={!termId} pending={createMutation.isPending} />
      </div>
    </Modal>
  );
}

// ── Shared Helpers ───────────────────────────────────────────────

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">{message}</div>
  );
}

function Actions({
  onCancel,
  onSave,
  disabled,
  pending,
  saveLabel = 'Create',
}: {
  onCancel: () => void;
  onSave: () => void;
  disabled?: boolean;
  pending?: boolean;
  saveLabel?: string;
}) {
  return (
    <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
      <button onClick={onCancel} className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors">
        Cancel
      </button>
      <button
        onClick={onSave}
        disabled={disabled || pending}
        className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {pending ? 'Saving...' : saveLabel}
      </button>
    </div>
  );
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium text-neutral-500 uppercase tracking-wide">{label}</dt>
      <dd className="mt-1 text-sm text-neutral-900">{value || '—'}</dd>
    </div>
  );
}

function CapacityBar({ count, capacity }: { count: number; capacity: number }) {
  const pct = capacity > 0 ? count / capacity : 0;
  const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';

  return (
    <div className="flex items-center gap-2 min-w-[120px]">
      <div className="flex-1 h-2 bg-neutral-100 rounded-full overflow-hidden">
        <div
          className={`h-full rounded-full transition-all ${color}`}
          style={{ width: `${Math.min(pct * 100, 100)}%` }}
        />
      </div>
      <span className="text-xs text-neutral-500 tabular-nums">
        {count}/{capacity}
      </span>
    </div>
  );
}

// ── Copy Offering ─────────────────────────────────────────────────

function CopyOfferingButton({ offering }: { offering: CourseOffering }) {
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState('');
  const [termId, setTermId] = useState<number | ''>('');
  const queryClient = useQueryClient();

  const { data: termsResp } = useQuery({
    queryKey: ['terms'],
    queryFn: async () => {
      const res = await termsApi.list();
      return res.data;
    },
    enabled: open,
  });
  const terms = unpackList(termsResp);

  const copyMutation = useMutation({
    mutationFn: () =>
      teachingApi.copyCourse({
        source_offering: offering.id,
        target_term: Number(termId),
        section: section.trim() || undefined,
      }),
    onSuccess: () => {
      setOpen(false);
      setSection('');
      queryClient.invalidateQueries({ queryKey: ['offerings', offering.course] });
    },
    meta: { toast: { success: 'Offering copied.' } },
  });

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="text-xs text-neutral-500 hover:text-primary-700 font-medium"
        aria-label={`Copy offering ${offering.id} to a new term`}
      >
        Copy →
      </button>
      {open && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" role="dialog" aria-modal="true" aria-label="Copy offering">
          <div className="bg-white rounded-lg p-4 w-80" role="document">
            <h3 className="text-sm font-semibold mb-3">
              Copy Section {offering.section} to a new term
            </h3>
            <label className="block text-xs text-neutral-600 mb-1" htmlFor="copy-term">Target term</label>
            <select
              id="copy-term"
              value={termId}
              onChange={(e) => setTermId(e.target.value ? Number(e.target.value) : '')}
              className="w-full border border-neutral-300 rounded px-2 py-1.5 text-sm mb-3"
            >
              <option value="">Select term…</option>
              {terms.map((t) => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
            <label className="block text-xs text-neutral-600 mb-1" htmlFor="copy-section">Section code (optional)</label>
            <input
              id="copy-section"
              value={section}
              onChange={(e) => setSection(e.target.value)}
              placeholder={offering.section}
              className="w-full border border-neutral-300 rounded px-2 py-1.5 text-sm mb-4"
              maxLength={10}
            />
            {copyMutation.error && (
              <p className="text-xs text-red-600 mb-2" role="alert">
                {String(
                  (copyMutation.error as { response?: { data?: { detail?: string } } })
                    ?.response?.data?.detail ?? 'Copy failed.',
                )}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button onClick={() => setOpen(false)} className="text-sm px-3 py-1.5 text-neutral-600 hover:text-neutral-800">
                Cancel
              </button>
              <button
                onClick={() => termId && copyMutation.mutate()}
                disabled={!termId || copyMutation.isPending}
                className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50"
              >
                Copy
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
