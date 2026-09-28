import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { coursesApi } from '@/api/courses';
import { tenantApi } from '@/api/tenant';
import { useAuth } from '@/hooks/useAuth';
import { CourseForm } from '@/components/CourseForm';
import { unpackList } from '@/api/pagination';
import { TableSkeleton } from '@/components/Skeletons';

export function Courses() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [showForm, setShowForm] = useState(false);

  const { data: coursesResp, isLoading } = useQuery({
    queryKey: ['courses'],
    queryFn: async () => {
      const res = await coursesApi.list();
      return res.data;
    },
  });

  const courses = unpackList(coursesResp);
  const { data: tenantInfo } = useQuery({
    queryKey: ['tenant-info'],
    queryFn: async () => {
      const res = await tenantApi.info();
      return res.data;
    },
    staleTime: 5 * 60 * 1000,
  });

  const canCreateCourse =
    user?.role === 'tenant_admin' ||
    (user?.role === 'instructor' && tenantInfo?.features?.allow_instructor_course_creation === true);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Course Catalog</h1>
        {canCreateCourse && (
          <button
            onClick={() => setShowForm(true)}
            className="bg-primary-600 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-primary-700 transition-colors"
          >
            + New Course
          </button>
        )}
      </div>

      {isLoading ? (
        <TableSkeleton rows={4} cols={5} />
      ) : (
        <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
          <table className="w-full">
            <thead className="bg-neutral-50 border-b border-neutral-200">
              <tr>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Code</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Title</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Department</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Credits</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Level</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {courses?.map((course) => (
                <tr
                  key={course.id}
                  onClick={() => navigate(`/courses/${course.id}`)}
                  className="hover:bg-neutral-50 transition-colors cursor-pointer"
                >
                  <td className="px-4 py-3 text-sm font-medium text-primary-700">{course.code}</td>
                  <td className="px-4 py-3 text-sm text-neutral-900">{course.title}</td>
                  <td className="px-4 py-3 text-sm text-neutral-500">{course.department_name || '—'}</td>
                  <td className="px-4 py-3 text-sm text-neutral-700">{course.credits}</td>
                  <td className="px-4 py-3 text-sm">
                    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-neutral-100 text-neutral-600">
                      {course.level}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {courses?.length === 0 && (
            <div className="p-8 text-center text-neutral-500">
              No courses found. Create your first course to get started.
            </div>
          )}
        </div>
      )}

      <CourseForm open={showForm} onClose={() => setShowForm(false)} />
    </div>
  );
}
