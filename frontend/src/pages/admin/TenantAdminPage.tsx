import { AdminDashboard } from './AdminDashboard';
import { SsoSettings } from './SsoSettings';
import { PrivacyRequestsPanel } from './PrivacyRequestsPanel';
import { LtiToolsPanel } from './LtiToolsPanel';
import { TENANT_ADMIN_MODELS } from './AdminConfig';

export function TenantAdminPage() {
  return (
    <AdminDashboard
      models={TENANT_ADMIN_MODELS}
      title="Admin Panel"
      subtitle="Manage users, courses, enrollments, and academic data"
      panels={[
        {
          key: 'sso',
          label: 'Single Sign-On',
          group: 'Access Control',
          render: () => <SsoSettings />,
        },
        {
          key: 'privacy',
          label: 'Privacy Requests',
          group: 'Access Control',
          render: () => <PrivacyRequestsPanel />,
        },
        {
          key: 'lti',
          label: 'LTI Tools',
          group: 'Courses & Content',
          render: () => <LtiToolsPanel />,
        },
      ]}
    />
  );
}
