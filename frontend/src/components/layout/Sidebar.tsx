import { NavLink } from 'react-router-dom';

interface NavItem {
  to: string;
  label: string;
  icon: string;
  external?: boolean;
}

const NAV_ITEMS_BY_ROLE: Record<string, NavItem[]> = {
  platform_admin: [
    { to: '/', label: 'Dashboard', icon: '📊' },
    { to: '/super-admin', label: 'Super Admin', icon: '⚙️' },
  ],
  tenant_admin: [
    { to: '/', label: 'Dashboard', icon: '📊' },
    { to: '/courses', label: 'Courses', icon: '📚' },
    { to: '/enrollments', label: 'Enrollments', icon: '📝' },
    { to: '/gradebook', label: 'Gradebook', icon: '📈' },
    { to: '/srs', label: 'SRS Practice', icon: '🃏' },
    { to: '/diagnostics', label: 'Diagnostics', icon: '🔬' },
    { to: '/analytics', label: 'Analytics', icon: '📊' },
    { to: '/ai', label: 'AI', icon: '🤖' },
    { to: '/announcements', label: 'Announcements', icon: '📢' },
    { to: '/reference', label: 'Reference Data', icon: '🗂️' },
    { to: '/bulk-import', label: 'Bulk Import', icon: '📤' },
    { to: '/admin', label: 'Admin Panel', icon: '⚙️' },
  ],
  instructor: [
    { to: '/', label: 'Dashboard', icon: '📊' },
    { to: '/courses', label: 'Courses', icon: '📚' },
    { to: '/gradebook', label: 'Gradebook', icon: '📈' },
    { to: '/srs', label: 'SRS Practice', icon: '🃏' },
    { to: '/diagnostics', label: 'Diagnostics', icon: '🔬' },
    { to: '/analytics', label: 'Analytics', icon: '📊' },
    { to: '/announcements', label: 'Announcements', icon: '📢' },
    { to: '/admin', label: 'Admin Panel', icon: '⚙️' },
  ],
  registrar: [
    { to: '/', label: 'Dashboard', icon: '📊' },
    { to: '/courses', label: 'Courses', icon: '📚' },
    { to: '/enrollments', label: 'Enrollments', icon: '📝' },
    { to: '/gradebook', label: 'Gradebook', icon: '📈' },
    { to: '/announcements', label: 'Announcements', icon: '📢' },
    { to: '/admin', label: 'Admin Panel', icon: '⚙️' },
  ],
  student: [
    { to: '/', label: 'Dashboard', icon: '📊' },
    { to: '/learning', label: 'My Courses', icon: '🎓' },
    { to: '/catalog', label: 'Catalog', icon: '📚' },
    { to: '/srs', label: 'SRS Practice', icon: '🃏' },
    { to: '/diagnostics', label: 'Diagnostics', icon: '🔬' },
    { to: '/analytics', label: 'Analytics', icon: '📊' },
    { to: '/announcements', label: 'Announcements', icon: '📢' },
    { to: '/gradebook', label: 'Grades', icon: '📈' },
  ],
};

const DEFAULT_NAV = NAV_ITEMS_BY_ROLE.student;

interface SidebarProps {
  role?: string;
}

export function Sidebar({ role = 'student' }: SidebarProps) {
  const items = NAV_ITEMS_BY_ROLE[role] || DEFAULT_NAV;

  return (
    <aside className="fixed left-0 top-14 h-[calc(100vh-3.5rem)] w-64 bg-white border-r border-neutral-200 flex flex-col z-30">
      <nav className="flex-1 px-3 py-4 space-y-1">
        {items.map((item) =>
          item.external ? (
            <a
              key={item.to}
              href={item.to}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-3 px-3 py-2 rounded-md text-sm font-medium text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900 transition-colors"
            >
              <span className="w-5 text-center">{item.icon}</span>
              {item.label} ↗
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
              <span className="w-5 text-center">{item.icon}</span>
              {item.label}
            </NavLink>
          ),
        )}
      </nav>
    </aside>
  );
}
