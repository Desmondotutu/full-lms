import { Navigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rolesOf } from '@/hooks/useRoles';

interface RoleGuardProps {
  /**
   * Roles allowed to view this route (e.g. ['institution_admin', 'instructor']).
   * Readonly so a shared constant like ADMIN_ROLES can be passed directly.
   */
  roles: readonly string[];
  children: React.ReactNode;
}

export function RoleGuard({ roles, children }: RoleGuardProps) {
  const { user, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-[50vh] flex items-center justify-center">
        <div className="text-neutral-500 animate-pulse">Checking access...</div>
      </div>
    );
  }

  // Union Rule: the route unlocks if ANY held role is allowed, not only the
  // primary one — a Student who is also a Compliance Officer can reach
  // /admin, and the backend still 403s anything they cannot do.
  if (!user || !rolesOf(user).some((held) => roles.includes(held))) {
    return <Navigate to="/" replace />;
  }

  return <>{children}</>;
}
