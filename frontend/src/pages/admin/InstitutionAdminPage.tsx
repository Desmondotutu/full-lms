import { AdminToolsPage } from './adminModules';

/**
 * InstitutionAdminPage — ADMIN-TAB-UI-SPEC §2 "Administrator Tools" inside the
 * institution shell. The module catalog (adminModules) reconciles every entry
 * against real capabilities; the role privilege map hides entries the user
 * cannot use.
 */
export function InstitutionAdminPage() {
  return <AdminToolsPage variant="institution" />;
}
