import { AdminDashboard } from './AdminDashboard';
import { TENANT_ADMIN_MODELS } from './AdminConfig';

export function TenantAdminPage() {
  return (
    <AdminDashboard
      models={TENANT_ADMIN_MODELS}
      title="Admin Panel"
      subtitle="Manage users, courses, enrollments, and academic data"
    />
  );
}
