import { AdminToolsPage } from './adminModules';

/**
 * TenantAdminPage — ADMIN-TAB-UI-SPEC §2 "Administrator Tools" inside the
 * tenant shell. The module catalog (adminModules) reconciles every entry
 * against real capabilities; the role privilege map hides entries the user
 * cannot use.
 */
export function TenantAdminPage() {
  return <AdminToolsPage variant="tenant" />;
}
