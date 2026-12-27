import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import DOMPurify from 'dompurify';
import { studentApi } from '@/api/student';
import { contentItemsApi } from '@/api/courses';
import { contentProgressApi } from '@/api/contentDelivery';
import { studentPreviewApi } from '@/api/preview';
import { BlockRenderer } from '@/components/BlockRenderer';
import { useRoles } from '@/hooks/useRoles';
import { useNavigate } from 'react-router-dom';
import type { StudentCourse, StudentPreviewCourse } from '@/types/models';

export function StudentLearning() {
  const { hasAnyRole } = useRoles();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const isStaff = hasAnyRole(['institution_admin', 'platform_admin', 'instructor']);

  const { data: response, isLoading } = useQuery({
    queryKey: ['student-my-courses'],
    queryFn: async () => {
      const res = await studentApi.myCourses();
      return res.data;
    },
  });

  const exitPreview = useMutation({
    mutationFn: () => studentPreviewApi.exit(),
    onSuccess: () => {
      const courseId = response?.student_preview?.course_id;
      queryClient.setQueryData(['student-preview-state'], { active: false });
      queryClient.invalidateQueries({ queryKey: ['student-my-courses'] });
      if (courseId) navigate(`/courses/${courseId}`);
    },
  });

  if (isLoading) {
    return (
      <div className="animate-pulse space-y-4">
        <div className="h-8 w-48 bg-neutral-200 rounded" />
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-24 bg-neutral-100 rounded-lg" />
        ))}
      </div>
    );
  }

  const enrolledCourses = response?.enrolled_courses ?? [];
  const previewCourse = response?.student_preview ?? null;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">My Courses</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Continue where you left off. {enrolledCourses.length} active course(s).
        </p>
      </div>

      {previewCourse && (
        <div className="mb-6 border border-amber-300 rounded-lg overflow-hidden" data-testid="student-preview-course">
          <div className="bg-amber-50 border-b border-amber-200 px-6 py-2.5 flex items-center justify-between gap-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-amber-800">
              Student Preview — {previewCourse.course_code} · Section {previewCourse.section}
            </p>
            {isStaff && (
              <button
                onClick={() => exitPreview.mutate()}
                disabled={exitPreview.isPending}
                className="text-xs font-semibold text-amber-950 bg-amber-200 hover:bg-amber-300 rounded-full px-3 py-1 transition-colors"
              >
                Exit preview
              </button>
            )}
          </div>
          <PreviewCourseCard course={previewCourse} />
        </div>
      )}

      {enrolledCourses.length === 0 && !previewCourse ? (
        <div className="p-12 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          You are not enrolled in any courses yet.
        </div>
      ) : (
        <div className="space-y-4">
          {enrolledCourses.map((course) => (
            <CourseCard key={course.enrollment_id} course={course} />
          ))}
        </div>
      )}
    </div>
  );
}

/** The staff member's previewed course, rendered exactly like a student card. */
function PreviewCourseCard({ course }: { course: StudentPreviewCourse }) {
  const asStudentCourse = course as unknown as StudentCourse;
  const allItems = asStudentCourse.modules.flatMap((m) => m.content_items);

  return (
    <div className="bg-white">
      <div className="px-6 py-4">
        <div className="flex items-center gap-3 mb-1">
          <span className="text-sm font-bold text-primary-700">{course.course_code}</span>
          <span className="text-sm text-neutral-900 font-medium">{course.course_title}</span>
        </div>
        <div className="flex items-center gap-4 text-xs text-neutral-500">
          {course.section && <span>Section {course.section}</span>}
          {course.instructor_name && <span>Instructor: {course.instructor_name}</span>}
          {course.schedule && <span>{course.schedule}</span>}
        </div>
      </div>
      <div className="border-t border-neutral-100 bg-neutral-50/50 px-6 py-4">
        {allItems.length === 0 ? (
          <p className="text-sm text-neutral-500">No content available yet.</p>
        ) : (
          <div className="space-y-3">
            {asStudentCourse.modules.map((mod) => (
              <div key={mod.id}>
                <h4 className="text-sm font-semibold text-neutral-800 mb-2">
                  Module {mod.order}: {mod.title}
                </h4>
                {mod.description && (
                  <p className="text-xs text-neutral-500 mb-2">{mod.description}</p>
                )}
                <ul className="space-y-1">
                  {mod.content_items.map((item) => (
                    <PreviewItemRow key={item.id} item={item} />
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/** Read-only content row for preview mode — no check-off buttons. */
function PreviewItemRow({
  item,
}: {
  item: StudentCourse['modules'][number]['content_items'][number];
}) {
  const typeIcons: Record<string, string> = {
    rich_text: '📄',
    video_embed: '🎬',
    video_link: '🔗',
    document: '📎',
    link: '🔗',
    activity: '✏️',
  };

  if (item.locked) {
    return (
      <li
        className="flex items-center gap-2 px-3 py-2 rounded-md bg-neutral-100/60"
        title={item.lock_reason || 'Locked'}
      >
        <span className="text-sm" aria-hidden="true">🔒</span>
        <span className="text-sm text-neutral-400 flex-1">{item.title}</span>
        <span className="text-xs text-neutral-400 italic truncate max-w-[16rem]">
          {item.lock_reason || 'Unavailable'}
        </span>
      </li>
    );
  }

  return (
    <li className="flex items-center gap-2 px-3 py-2 rounded-md hover:bg-white transition-colors">
      <span className="text-sm" aria-hidden="true">{typeIcons[item.content_type] || '📄'}</span>
      <span className="text-sm text-neutral-700 flex-1 truncate">{item.title}</span>
      {item.is_formative && (
        <span className="text-[10px] uppercase tracking-wide text-neutral-400 border border-neutral-200 rounded px-1">formative</span>
      )}
    </li>
  );
}

type StudentModule = StudentCourse['modules'][number];

function NestedModules({
  modules,
  parentId,
  progressEnabled,
}: {
  modules: StudentModule[];
  parentId: number | null;
  progressEnabled: boolean;
}) {
  const level = modules
    .filter((m) => (m.parent ?? null) === parentId)
    .sort((a, b) => a.order - b.order);
  return (
    <div className="space-y-3">
      {level.map((mod) => (
        <div key={mod.id} className={parentId ? 'ml-5' : undefined}>
          <h4 className="text-sm font-semibold text-neutral-800 mb-2">
            {mod.container_type === 'folder'
              ? `📁 ${mod.title}`
              : `Module ${mod.order}: ${mod.title}`}
            {mod.forced_sequence && (
              <span className="ml-2 text-[11px] font-normal px-1.5 py-0.5 rounded bg-amber-50 text-amber-700">
                Complete in order
              </span>
            )}
          </h4>
          {mod.description && (
            <p className="text-xs text-neutral-500 mb-2">{mod.description}</p>
          )}
          <ul className="space-y-1">
            {mod.content_items.map((item) => (
              <ContentItemRow
                key={item.id}
                item={item}
                progressEnabled={progressEnabled}
              />
            ))}
          </ul>
          <div className="mt-2">
            <NestedModules
              modules={modules}
              parentId={mod.id}
              progressEnabled={progressEnabled}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

function CourseCard({ course }: { course: StudentCourse }) {
  const [expanded, setExpanded] = useState(false);
  // B12 — course-level switch off hides all progress UI in the course.
  const progressEnabled = course.progress_tracking_enabled !== false;

  const allItems = course.modules.flatMap((m) => m.content_items);
  const completedCount = allItems.filter(
    (i) => i.progress_status === 'completed',
  ).length;
  const pct =
    allItems.length > 0
      ? Math.round((completedCount / allItems.length) * 100)
      : 0;

  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      {/* Course Header */}
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full text-left px-6 py-4 hover:bg-neutral-50 transition-colors flex items-start justify-between"
      >
        <div className="flex-1">
          <div className="flex items-center gap-3 mb-1">
            <span className="text-sm font-bold text-primary-700">{course.course_code}</span>
            <span className="text-sm text-neutral-900 font-medium">{course.course_title}</span>
          </div>
          <div className="flex items-center gap-4 text-xs text-neutral-500">
            <span>Section {course.section}</span>
            {course.instructor_name && <span>Instructor: {course.instructor_name}</span>}
            {course.schedule && <span>{course.schedule}</span>}
          </div>
          {progressEnabled && allItems.length > 0 && (
            <div className="mt-2 flex items-center gap-2 max-w-md">
              <div className="flex-1 h-1.5 bg-neutral-100 rounded-full overflow-hidden">
                <div
                  className="h-full bg-primary-500 rounded-full transition-all"
                  style={{ width: `${pct}%` }}
                />
              </div>
              <span className="text-xs text-neutral-500 whitespace-nowrap">
                {completedCount}/{allItems.length} done
              </span>
            </div>
          )}
        </div>
        <svg
          className={`w-5 h-5 text-neutral-500 flex-shrink-0 mt-1 transition-transform ${expanded ? 'rotate-180' : ''}`}
          fill="none" stroke="currentColor" viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {/* Modules & Content */}
      {expanded && (
        <div className="border-t border-neutral-100 bg-neutral-50/50 px-6 py-4">
          {course.modules.length === 0 ? (
            <p className="text-sm text-neutral-500">No content available yet.</p>
          ) : (
            <NestedModules
              modules={course.modules}
              parentId={null}
              progressEnabled={progressEnabled}
            />
          )}
        </div>
      )}
    </div>
  );
}

function ContentItemRow({
  item,
  progressEnabled = true,
}: {
  progressEnabled?: boolean;
  item: {
    id: number;
    title: string;
    content_type: string;
    order: number;
    is_formative?: boolean;
    locked?: boolean;
    lock_reason?: string;
    progress_status?: 'not_started' | 'started' | 'completed';
  };
}) {
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();
  const locked = item.locked === true;

  const markCompleted = useMutation({
    mutationFn: () => contentProgressApi.markCompleted(item.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['student-my-courses'] });
    },
  });

  const typeIcons: Record<string, string> = {
    rich_text: '📄',
    ultra_document: '📄',
    video_embed: '🎬',
    video_link: '🔗',
    document: '📎',
    link: '🔗',
    activity: '✏️',
  };

  if (locked) {
    return (
      <li
        className="flex items-center gap-2 px-3 py-2 rounded-md bg-neutral-100/60"
        title={item.lock_reason || 'Locked'}
      >
        <span className="text-sm" aria-hidden="true">🔒</span>
        <span className="text-sm text-neutral-400 flex-1">{item.title}</span>
        <span className="text-xs text-neutral-400 italic truncate max-w-[16rem]">
          {item.lock_reason || 'Unavailable'}
        </span>
      </li>
    );
  }

  return (
    <li>
      <div className="flex items-center gap-1">
        <button
          onClick={() => setOpen(!open)}
          className="flex-1 text-left flex items-center gap-2 px-3 py-2 rounded-md hover:bg-white transition-colors min-w-0"
        >
          <span className="text-sm" aria-hidden="true">
            {typeIcons[item.content_type] || '📄'}
          </span>
          <span className="text-sm text-neutral-700 flex-1 truncate">{item.title}</span>
          {item.is_formative && (
            <span
              className="text-[10px] uppercase tracking-wide text-neutral-400 border border-neutral-200 rounded px-1"
              title="Formative (practice) item"
            >
              formative
            </span>
          )}
          <span className="text-xs text-neutral-500 capitalize hidden sm:inline">
            {item.content_type.replace('_', ' ')}
          </span>
          <svg
            className={`w-4 h-4 text-neutral-300 transition-transform ${open ? 'rotate-90' : ''}`}
            fill="none" stroke="currentColor" viewBox="0 0 24 24"
          >
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
          </svg>
        </button>
        {progressEnabled && (
        <button
          onClick={() => markCompleted.mutate()}
          disabled={item.progress_status === 'completed' || markCompleted.isPending}
          title={
            item.progress_status === 'completed'
              ? 'Completed'
              : 'Mark as complete'
          }
          aria-label={
            item.progress_status === 'completed'
              ? `${item.title}: completed`
              : `Mark ${item.title} as complete`
          }
          className={`flex-shrink-0 w-6 h-6 rounded-full border flex items-center justify-center transition-colors ${
            item.progress_status === 'completed'
              ? 'bg-green-500 border-green-500 text-white'
              : item.progress_status === 'started'
                ? 'border-primary-400 text-primary-500 hover:bg-primary-50'
                : 'border-neutral-300 text-neutral-300 hover:border-primary-400 hover:text-primary-400'
          }`}
        >
          {item.progress_status === 'completed' ? (
            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" />
            </svg>
          ) : item.progress_status === 'started' ? (
            <span className="w-2 h-2 rounded-full bg-primary-400" />
          ) : null}
        </button>
        )}
      </div>

      {open && <ContentViewer item={item} />}
    </li>
  );
}

function ContentViewer({
  item,
}: {
  item: {
    id: number;
    title: string;
    content_type: string;
  };
}) {
  const { data: detailed, isLoading } = useQuery({
    queryKey: ['content-item-detail', item.id],
    queryFn: async () => {
      const res = await contentItemsApi.get(item.id);
      return res.data;
    },
    staleTime: 5 * 60_000,
  });

  const content = detailed ?? (item as any);

  return (
    <div className="ml-8 mb-3 mt-1 p-4 bg-white border border-neutral-200 rounded-lg">
      {isLoading ? (
        <div className="text-sm text-neutral-500 animate-pulse">Loading content...</div>
      ) : (
        <>
          {(content as any).blocks?.length > 0 && (
            <BlockRenderer itemId={item.id} blocks={(content as any).blocks} />
          )}
          {(content as any).content_text && !(content as any).blocks?.length && (
            <div
              className="text-sm text-neutral-700 prose prose-sm max-w-none"
              dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize((content as any).content_text) }}
            />
          )}
          {(content as any).content_url && (
            <div className="mt-2">
              {(content as any).content_type === 'video_embed' || (content as any).content_type === 'video_link' ? (
                <a
                  href={(content as any).content_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-primary-600 hover:text-primary-700 underline inline-flex items-center gap-1"
                >
                  🎬 Watch Video
                  <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                  </svg>
                </a>
              ) : (content as any).content_type === 'link' ? (
                <a
                  href={(content as any).content_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-primary-600 hover:text-primary-700 underline inline-flex items-center gap-1"
                >
                  🔗 Open Link
                  <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2v-4M14 4h6m0 0v6m0-6L10 14" />
                  </svg>
                </a>
              ) : (
                <a
                  href={(content as any).content_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-primary-600 hover:text-primary-700 underline"
                >
                  📄 Download / View Document
                </a>
              )}
            </div>
          )}
          {!(content as any).content_text && !(content as any).content_url &&
            !(content as any).blocks?.length && (
            <p className="text-sm text-neutral-500 italic">No content available for preview.</p>
          )}
        </>
      )}
    </div>
  );
}
