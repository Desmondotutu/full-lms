import { AdminToolsPage } from './adminModules';

/**
 * SuperAdminPage — platform variant of the ADMIN-TAB-UI-SPEC §2 landing:
 * tenants + platform-scoped tools, same entry/privilege pattern.
 */
export function SuperAdminPage() {
  return <AdminToolsPage variant="platform" />;
}
