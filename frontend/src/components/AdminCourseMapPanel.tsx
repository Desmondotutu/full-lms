import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface StudentRow {
  student_id: number;
  email: string;
  first_name: string;
  last_name: string;
  modules_covered: number;
  modules_total: number;
  completion_rate: number;
  status: 'completed' | 'in_progress' | 'not_started';
}

interface InstructorRow {
  instructor_id: number;
  email: string;
  first_name: string;
  last_name: string;
  student_count: number;
  avg_completion_rate: number;
}

interface CourseRow {
  course_id: number;
  code: string;
  title: string;
  total_modules: number;
  total_students: number;
  total_instructors: number;
  overall_completion_rate: number;
  students: StudentRow[];
  instructors: InstructorRow[];
}

/**
 * Admin Course Map panel — institutional admin dashboard view.
 *
 * Shows all active courses with per-student and per-instructor completion
 * rates and status (Blackboard parity: course map at admin level).
 */
export function AdminCourseMapPanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-course-map'],
    queryFn: async () => {
      const res = await apiClient.get('/course-map/admin/');
      return res.data as { courses: CourseRow[]; covered_rule: string };
    },
  });

  if (isLoading) {
    return <div className="text-sm text-neutral-500">Loading course map…</div>;
  }
  if (isError || !data) {
    return <div className="text-sm text-neutral-500">Course map unavailable.</div>;
  }

  const courses = data.courses ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-neutral-900">Course Map — All Active Courses</h2>
        <p className="text-xs text-neutral-500 mt-1">
          Completion rate and status per student and instructor across every active course.
        </p>
      </div>

      {courses.length === 0 && (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200 text-sm text-neutral-500">
          No active courses found.
        </div>
      )}

      {courses.map((course) => (
        <div key={course.course_id} className="bg-white border border-neutral-200 rounded-lg p-4">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h3 className="text-sm font-semibold text-neutral-900">
                {course.code} — {course.title}
              </h3>
              <p className="text-xs text-neutral-500">
                {course.total_modules} modules · {course.total_students} students · {course.total_instructors} instructors
              </p>
            </div>
            <div className="text-right">
              <p className="text-xs text-neutral-500">Overall completion</p>
              <p className="text-lg font-semibold text-primary-700 tabular-nums">
                {Math.round(course.overall_completion_rate * 100)}%
              </p>
            </div>
          </div>

          {/* Instructors */}
          {course.instructors.length > 0 && (
            <div className="mb-3">
              <h4 className="text-xs font-semibold text-neutral-700 mb-1">Instructors</h4>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-neutral-200">
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Instructor</th>
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Students</th>
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Avg. completion</th>
                    </tr>
                  </thead>
                  <tbody>
                    {course.instructors.map((inst) => (
                      <tr key={inst.instructor_id} className="border-b border-neutral-100">
                        <td className="py-1 px-2 text-neutral-800">
                          {inst.first_name} {inst.last_name}
                          <span className="ml-1 text-neutral-400">({inst.email})</span>
                        </td>
                        <td className="py-1 px-2 tabular-nums">{inst.student_count}</td>
                        <td className="py-1 px-2 tabular-nums">{Math.round(inst.avg_completion_rate * 100)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Students */}
          {course.students.length > 0 && (
            <div>
              <h4 className="text-xs font-semibold text-neutral-700 mb-1">Students</h4>
              <div className="overflow-x-auto max-h-48 overflow-y-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-neutral-200">
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Student</th>
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Modules</th>
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Completion</th>
                      <th className="text-start py-1 px-2 font-medium text-neutral-500">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {course.students.map((s) => (
                      <tr key={s.student_id} className="border-b border-neutral-100">
                        <td className="py-1 px-2 text-neutral-800">
                          {s.first_name} {s.last_name}
                          <span className="ml-1 text-neutral-400">({s.email})</span>
                        </td>
                        <td className="py-1 px-2 tabular-nums">{s.modules_covered}/{s.modules_total}</td>
                        <td className="py-1 px-2 tabular-nums">{Math.round(s.completion_rate * 100)}%</td>
                        <td className="py-1 px-2">
                          <span
                            className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium ${
                              s.status === 'completed'
                                ? 'bg-green-50 text-green-700'
                                : s.status === 'in_progress'
                                  ? 'bg-amber-50 text-amber-700'
                                  : 'bg-neutral-100 text-neutral-500'
                            }`}
                          >
                            {s.status.replace('_', ' ')}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {course.students.length === 0 && (
            <p className="text-xs text-neutral-500 italic">No enrolled students.</p>
          )}
        </div>
      ))}
    </div>
  );
}
