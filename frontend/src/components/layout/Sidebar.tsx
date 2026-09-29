import { NavLink } from 'react-router-dom';
import { useTranslation } from 'react-i18next';

interface NavItem {
  to: string;
  labelKey: string;
  icon: string;
  external?: boolean;
}

const NAV_ITEMS_BY_ROLE: Record<string, NavItem[]> = {
  platform_admin: [
    { to: '/', labelKey: 'nav.dashboard', icon: '📊' },
    { to: '/super-admin', labelKey: 'nav.superAdmin', icon: '⚙️' },
  ],
  tenant_admin: [
    { to: '/', labelKey: 'nav.dashboard', icon: '📊' },
    { to: '/courses', labelKey: 'nav.courses', icon: '📚' },
    { to: '/enrollments', labelKey: 'nav.enrollments', icon: '📝' },
    { to: '/gradebook', labelKey: 'nav.gradebook', icon: '📈' },
    { to: '/srs', labelKey: 'nav.srsPractice', icon: '🃏' },
    { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: '🔬' },
    { to: '/analytics', labelKey: 'nav.analytics', icon: '📊' },
    { to: '/ai', labelKey: 'nav.ai', icon: '🤖' },
    { to: '/announcements', labelKey: 'nav.announcements', icon: '📢' },
    { to: '/reference', labelKey: 'nav.referenceData', icon: '🗂️' },
    { to: '/bulk-import', labelKey: 'nav.bulkImport', icon: '📤' },
    { to: '/admin', labelKey: 'nav.adminPanel', icon: '⚙️' },
  ],
  instructor: [
    { to: '/', labelKey: 'nav.dashboard', icon: '📊' },
    { to: '/courses', labelKey: 'nav.courses', icon: '📚' },
    { to: '/gradebook', labelKey: 'nav.gradebook', icon: '📈' },
    { to: '/srs', labelKey: 'nav.srsPractice', icon: '🃏' },
    { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: '🔬' },
    { to: '/analytics', labelKey: 'nav.analytics', icon: '📊' },
    { to: '/announcements', labelKey: 'nav.announcements', icon: '📢' },
    { to: '/admin', labelKey: 'nav.adminPanel', icon: '⚙️' },
  ],
  registrar: [
    { to: '/', labelKey: 'nav.dashboard', icon: '📊' },
    { to: '/courses', labelKey: 'nav.courses', icon: '📚' },
    { to: '/enrollments', labelKey: 'nav.enrollments', icon: '📝' },
    { to: '/gradebook', labelKey: 'nav.gradebook', icon: '📈' },
    { to: '/announcements', labelKey: 'nav.announcements', icon: '📢' },
    { to: '/admin', labelKey: 'nav.adminPanel', icon: '⚙️' },
  ],
  student: [
    { to: '/', labelKey: 'nav.dashboard', icon: '📊' },
    { to: '/learning', labelKey: 'nav.myCourses', icon: '🎓' },
    { to: '/catalog', labelKey: 'nav.catalog', icon: '📚' },
    { to: '/srs', labelKey: 'nav.srsPractice', icon: '🃏' },
    { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: '🔬' },
    { to: '/analytics', labelKey: 'nav.analytics', icon: '📊' },
    { to: '/announcements', labelKey: 'nav.announcements', icon: '📢' },
    { to: '/gradebook', labelKey: 'nav.grades', icon: '📈' },
  ],
};

const DEFAULT_NAV = NAV_ITEMS_BY_ROLE.student;

interface SidebarProps {
  role?: string;
}

export function Sidebar({ role = 'student' }: SidebarProps) {
  const { t } = useTranslation();
  const items = NAV_ITEMS_BY_ROLE[role] || DEFAULT_NAV;

  return (
    <aside className="fixed left-0 top-14 h-[calc(100vh-3.5rem)] w-64 bg-white border-r border-neutral-200 flex flex-col z-30">
      <nav aria-label="Main" className="flex-1 px-3 py-4 space-y-1">
        {items.map((item) =>
          item.external ? (
            <a
              key={item.to}
              href={item.to}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-3 px-3 py-2 rounded-md text-sm font-medium text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900 transition-colors"
            >
              <span className="w-5 text-center" aria-hidden="true">{item.icon}</span>
              {t(item.labelKey)} ↗
            </a>
          ) : (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2 rounded-md text-sm font-medium transition-colors ${
                  isActive
                    ? 'bg-primary-50 text-primary-700'
                    : 'text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900'
                }`
              }
            >
              <span className="w-5 text-center" aria-hidden="true">{item.icon}</span>
              {t(item.labelKey)}
            </NavLink>
          ),
        )}
      </nav>
    </aside>
  );
}
