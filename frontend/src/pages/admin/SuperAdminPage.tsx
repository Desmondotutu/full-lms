import { AdminDashboard } from './AdminDashboard';
import { SUPER_ADMIN_MODELS } from './AdminConfig';

export function SuperAdminPage() {
  return (
    <AdminDashboard
      models={SUPER_ADMIN_MODELS}
      title="Super Admin"
      subtitle="Manage tenants, users, and platform settings"
    />
  );
}
