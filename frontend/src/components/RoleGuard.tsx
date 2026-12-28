import { Navigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { permissionsOf, rolesOf } from '@/hooks/useRoles';

interface RoleGuardProps {
  /**
   * Roles allowed to view this route (e.g. ['institution_admin', 'instructor']).
   * Readonly so a shared constant like ADMIN_ROLES can be passed directly.
   */
  roles: readonly string[];
  /**
   * Explicit-grant alternative (ROUTE_PERMISSIONS): holding any one of
   * these permissions opens the route even when no held role is listed
   * — e.g. an instructor an admin granted hospitality.manage.
   */
  permissions?: readonly string[];
  children: React.ReactNode;
}

export function RoleGuard({ roles, permissions, children }: RoleGuardProps) {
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
  // /admin, and the backend still 403s anything they cannot do. An
  // explicit permission grant unlocks it the same way.
  const roleAllowed = !!user && rolesOf(user).some((held) => roles.includes(held));
  const permissionAllowed =
    !!user && !!permissions?.some((perm) => permissionsOf(user).includes(perm));
  if (!roleAllowed && !permissionAllowed) {
    return <Navigate to="/" replace />;
  }

  return <>{children}</>;
}
