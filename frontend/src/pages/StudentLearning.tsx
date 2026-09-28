import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import DOMPurify from 'dompurify';
import { studentApi } from '@/api/student';
import { contentItemsApi } from '@/api/courses';
import type { StudentCourse } from '@/types/models';

export function StudentLearning() {

  const { data: response, isLoading } = useQuery({
    queryKey: ['student-my-courses'],
    queryFn: async () => {
      const res = await studentApi.myCourses();
      return res.data;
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

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">My Courses</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Continue where you left off. {enrolledCourses.length} active course(s).
        </p>
      </div>

      {enrolledCourses.length === 0 ? (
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

function CourseCard({ course }: { course: StudentCourse }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      {/* Course Header */}
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full text-left px-6 py-4 hover:bg-neutral-50 transition-colors flex items-start justify-between"
      >
        <div>
          <div className="flex items-center gap-3 mb-1">
            <span className="text-sm font-bold text-primary-700">{course.course_code}</span>
            <span className="text-sm text-neutral-900 font-medium">{course.course_title}</span>
          </div>
          <div className="flex items-center gap-4 text-xs text-neutral-500">
            <span>Section {course.section}</span>
            {course.instructor_name && <span>Instructor: {course.instructor_name}</span>}
            {course.schedule && <span>{course.schedule}</span>}
          </div>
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
            <div className="space-y-3">
              {course.modules.map((mod) => (
                <div key={mod.id}>
                  <h4 className="text-sm font-semibold text-neutral-800 mb-2">
                    Module {mod.order}: {mod.title}
                  </h4>
                  {mod.description && (
                    <p className="text-xs text-neutral-500 mb-2">{mod.description}</p>
                  )}
                  <ul className="space-y-1">
                    {mod.content_items.map((item) => (
                      <ContentItemRow key={item.id} item={item} />
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ContentItemRow({
  item,
}: {
  item: { id: number; title: string; content_type: string; order: number };
}) {
  const [open, setOpen] = useState(false);

  const typeIcons: Record<string, string> = {
    rich_text: '📄',
    video_embed: '🎬',
    video_link: '🔗',
    document: '📎',
    link: '🔗',
    activity: '✏️',
  };

  return (
    <li>
      <button
        onClick={() => setOpen(!open)}
        className="w-full text-left flex items-center gap-2 px-3 py-2 rounded-md hover:bg-white transition-colors"
      >
        <span className="text-sm">{typeIcons[item.content_type] || '📄'}</span>
        <span className="text-sm text-neutral-700 flex-1">{item.title}</span>
        <span className="text-xs text-neutral-500 capitalize">{item.content_type.replace('_', ' ')}</span>
        <svg
          className={`w-4 h-4 text-neutral-300 transition-transform ${open ? 'rotate-90' : ''}`}
          fill="none" stroke="currentColor" viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
      </button>

      {open && <ContentViewer item={item} />}
    </li>
  );
}

function ContentViewer({
  item,
}: {
  item: { id: number; title: string; content_type: string };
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
          {(content as any).content_text && (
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
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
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
          {!(content as any).content_text && !(content as any).content_url && (
            <p className="text-sm text-neutral-500 italic">No content available for preview.</p>
          )}
        </>
      )}
    </div>
  );
}
