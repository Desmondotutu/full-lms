import { createBrowserRouter, Navigate, Outlet } from 'react-router-dom';
import { AppLayout } from '@/components/layout/AppLayout';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { Dashboard } from '@/pages/Dashboard';
import { Courses } from '@/pages/Courses';
import { CourseDetail } from '@/pages/CourseDetail';
import { Enrollments } from '@/pages/Enrollments';
import { Gradebook } from '@/pages/Gradebook';
import { Announcements } from '@/pages/Announcements';
import { Login } from '@/pages/Login';
import { ForgotPassword } from '@/pages/ForgotPassword';
import { ResetPassword } from '@/pages/ResetPassword';
import { AcceptInvite } from '@/pages/AcceptInvite';
import { SsoCallback } from '@/pages/SsoCallback';
import { StudentLearning } from '@/pages/StudentLearning';
import { ReferenceData } from '@/pages/ReferenceData';
import { BulkImport } from '@/pages/BulkImport';
import { Profile } from '@/pages/Profile';
import { Catalog } from '@/pages/Catalog';
import { SRSPractice } from '@/pages/SRSPractice';
import { Diagnostics } from '@/pages/Diagnostics';
import { Analytics } from '@/pages/Analytics';
import { AIInfrastructure } from '@/pages/AIInfrastructure';
import { SuperAdminPage } from '@/pages/admin/SuperAdminPage';
import { TenantAdminPage } from '@/pages/admin/TenantAdminPage';
import { useAuth } from '@/hooks/useAuth';
import { RoleGuard } from '@/components/RoleGuard';

/** Wraps protected routes — redirects to /login if not authenticated. */
function AuthGuard() {
  const { isAuthenticated, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-neutral-500 text-lg animate-pulse">Loading...</div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}

/** Friendly 404 page for unknown routes. */
function NotFound() {
  return (
    <div className="min-h-[50vh] flex items-center justify-center">
      <div className="text-center max-w-md mx-auto">
        <div className="text-5xl mb-4">404</div>
        <h2 className="text-lg font-semibold text-neutral-900 mb-2">Page Not Found</h2>
        <p className="text-sm text-neutral-500 mb-6">
          The page you're looking for doesn't exist or you may not have access.
        </p>
        <a href="/" className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors inline-block">
          Go to Dashboard
        </a>
      </div>
    </div>
  );
}

export const router = createBrowserRouter([
  {
    path: '/login',
    element: <Login />,
  },
  {
    path: '/forgot-password',
    element: <ForgotPassword />,
  },
  {
    path: '/reset-password',
    element: <ResetPassword />,
  },
  {
    path: '/accept-invite',
    element: <AcceptInvite />,
  },
  {
    path: '/sso/callback',
    element: <SsoCallback />,
  },
  {
    element: <AuthGuard />,
    errorElement: <ErrorBoundary><NotFound /></ErrorBoundary>,
    children: [
      {
        path: '/',
        element: <AppLayout />,
        children: [
          { index: true, element: <Dashboard /> },
          { path: 'courses', element: <Courses /> },
          { path: 'courses/:id', element: <CourseDetail /> },
          { path: 'enrollments', element: <Enrollments /> },
          { path: 'gradebook', element: <Gradebook /> },
          { path: 'announcements', element: <Announcements /> },
          { path: 'learning', element: <StudentLearning /> },
          { path: 'reference', element: <RoleGuard roles={['tenant_admin']}><ReferenceData /></RoleGuard> },
          { path: 'bulk-import', element: <RoleGuard roles={['tenant_admin']}><BulkImport /></RoleGuard> },
          { path: 'srs', element: <SRSPractice /> },
          { path: 'diagnostics', element: <Diagnostics /> },
          { path: 'analytics', element: <Analytics /> },
          { path: 'ai', element: <RoleGuard roles={['tenant_admin']}><AIInfrastructure /></RoleGuard> },
          { path: 'admin', element: <RoleGuard roles={['tenant_admin', 'instructor', 'registrar']}><TenantAdminPage /></RoleGuard> },
          { path: 'super-admin', element: <RoleGuard roles={['platform_admin']}><SuperAdminPage /></RoleGuard> },
          { path: 'profile', element: <Profile /> },
          { path: 'catalog', element: <Catalog /> },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
]);
