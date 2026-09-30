import { NavLink } from 'react-router-dom';
import type { ReactElement } from 'react';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { getAvatarColor, getInitials } from '@/lib/avatar';

interface NavItem {
  to: string;
  labelKey: string;
  icon: string; // key into ICONS below
  external?: boolean;
}

interface NavSection {
  headingKey?: string;
  items: NavItem[];
}

/* Crisp 20px line icons (heroicons outline paths) — replaces emoji for a
   consistent professional look across platforms. */
const ICONS: Record<string, ReactElement> = {
  home: <path strokeLinecap="round" strokeLinejoin="round" d="M2.25 12l8.954-8.955a1.126 1.126 0 011.591 0L21.75 12M4.5 9.75v10.125c0 .621.504 1.125 1.125 1.125H9.75v-4.875c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125V21h4.125c.621 0 1.125-.504 1.125-1.125V9.75" />,
  courses: <path strokeLinecap="round" strokeLinejoin="round" d="M12 6.042A8.967 8.967 0 006 3.75c-1.052 0-2.062.18-3 .512v14.25A8.987 8.987 0 016 18c2.305 0 4.408.867 6 2.292m0-14.25a8.966 8.966 0 016-2.292c1.052 0 2.062.18 3 .512v14.25A8.987 8.987 0 0018 18a8.967 8.967 0 00-6 2.292m0-14.25v14.25" />,
  enrollments: <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h3.75M9 15h3.75M9 18h3.75m3 .75H18a2.25 2.25 0 002.25-2.25V6.108c0-1.135-.845-2.098-1.976-2.192a48.424 48.424 0 00-1.123-.08m-5.801 0c-.065.21-.1.433-.1.664 0 .414.336.75.75.75h4.5a.75.75 0 00.75-.75 2.25 2.25 0 00-.1-.664m-5.8 0A2.251 2.251 0 0113.5 2.25H15c1.012 0 1.867.668 2.15 1.586m-5.8 0c-.376.023-.75.05-1.124.08C9.095 4.01 8.25 4.973 8.25 6.108V8.25m0 0H4.875c-.621 0-1.125.504-1.125 1.125v11.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125V9.375c0-.621-.504-1.125-1.125-1.125H8.25zM6.75 12h.008v.008H6.75V12zm0 3h.008v.008H6.75V15zm0 3h.008v.008H6.75V18z" />,
  gradebook: <path strokeLinecap="round" strokeLinejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 013 19.875v-6.75zM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V8.625zM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 01-1.125-1.125V4.125z" />,
  srs: <path strokeLinecap="round" strokeLinejoin="round" d="M16.5 18.75h-6m2.25-9.75V3.375c0-.621.504-1.125 1.125-1.125h5.25c.621 0 1.125.504 1.125 1.125v17.25c0 .621-.504 1.125-1.125 1.125h-5.25a1.125 1.125 0 01-1.125-1.125v-1.5m-6-3.75H3.375a1.125 1.125 0 01-1.125-1.125v-9.75c0-.621.504-1.125 1.125-1.125H9.75c.621 0 1.125.504 1.125 1.125v9.75c0 .621-.504 1.125-1.125 1.125h-.375m-.75-11.25h3.375c.621 0 1.125.504 1.125 1.125v9.75c0 .621-.504 1.125-1.125 1.125h-3.375" />,
  diagnostics: <path strokeLinecap="round" strokeLinejoin="round" d="M11.42 15.17L17.25 21A2.652 2.652 0 0021 17.25l-5.877-5.877M11.42 15.17l2.496-3.03c.317-.384.74-.626 1.208-.766M11.42 15.17l-4.655 5.653a2.548 2.548 0 11-3.586-3.586l6.837-5.63m5.108-.233c.55-.164 1.163-.188 1.743-.14a4.5 4.5 0 004.486-6.336l-3.276 3.277a3.004 3.004 0 01-2.25-2.25l3.276-3.276a4.5 4.5 0 00-6.336 4.486c.091 1.076-.071 2.264-.904 2.95l-.102.085" />,
  analytics: <path strokeLinecap="round" strokeLinejoin="round" d="M7.5 14.25v2.25m3-4.5v4.5m3-6.75v6.75m3-9v9M6 20.25h12A2.25 2.25 0 0020.25 18V6A2.25 2.25 0 0018 3.75H6A2.25 2.25 0 003.75 6v12A2.25 2.25 0 006 20.25z" />,
  ai: <path strokeLinecap="round" strokeLinejoin="round" d="M9.813 15.904L9.375 17.25a3.375 3.375 0 01-6.375 0 3.375 3.375 0 016.375 0l.438-1.346M9.813 15.904L12 9.75l2.188 6.154m-4.375 0h4.375m8.062 0l.438-1.346a3.375 3.375 0 016.375 0 3.375 3.375 0 01-6.375 0l-.437 1.346z" />,
  announcements: <path strokeLinecap="round" strokeLinejoin="round" d="M10.34 15.84c-.688-.06-1.386-.09-2.09-.09H7.5a4.5 4.5 0 110-9h.75c.704 0 1.402-.03 2.09-.09m0 9.18c.253.962.584 1.892.985 2.783.247.55.06 1.21-.463 1.511l-.657.38c-.551.318-1.26.117-1.527-.461a20.845 20.845 0 01-1.44-4.282m3.102.069a18.03 18.03 0 01-.59-4.59c0-1.586.205-3.124.59-4.59m0 9.18a23.848 23.848 0 018.835 2.535M10.34 6.66a23.847 23.847 0 008.835-2.535m0 0A23.74 23.74 0 0018.795 3m.38 1.125a23.91 23.91 0 011.014 5.395m-1.014 8.855c-.118.38-.245.754-.38 1.125m.38-1.125a23.91 23.91 0 001.014-5.395m0-3.46c.495.413.811 1.035.811 1.73 0 .695-.316 1.317-.811 1.73m0-3.46a24.347 24.347 0 010 3.46" />,
  reference: <path strokeLinecap="round" strokeLinejoin="round" d="M3.75 6A2.25 2.25 0 016 3.75h2.25A2.25 2.25 0 0110.5 6v2.25a2.25 2.25 0 01-2.25 2.25H6a2.25 2.25 0 01-2.25-2.25V6zM3.75 15.75A2.25 2.25 0 016 13.5h2.25a2.25 2.25 0 012.25 2.25V18a2.25 2.25 0 01-2.25 2.25H6A2.25 2.25 0 013.75 18v-2.25zM13.5 6a2.25 2.25 0 012.25-2.25H18A2.25 2.25 0 0120.25 6v2.25A2.25 2.25 0 0118 10.5h-2.25a2.25 2.25 0 01-2.25-2.25V6zM13.5 15.75a2.25 2.25 0 012.25-2.25H18a2.25 2.25 0 012.25 2.25V18A2.25 2.25 0 0118 20.25h-2.25A2.25 2.25 0 0113.5 18v-2.25z" />,
  import: <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3" />,
  admin: <path strokeLinecap="round" strokeLinejoin="round" d="M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.324.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 011.37.49l1.296 2.247a1.125 1.125 0 01-.26 1.431l-1.003.827c-.293.24-.438.613-.431.992a6.759 6.759 0 010 .255c-.007.378.138.75.43.99l1.005.828c.424.35.534.954.26 1.43l-1.298 2.247a1.125 1.125 0 01-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.57 6.57 0 01-.22.128c-.331.183-.581.495-.644.869l-.213 1.28c-.09.543-.56.941-1.11.941h-2.594c-.55 0-1.02-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 01-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 01-1.369-.49l-1.297-2.247a1.125 1.125 0 01.26-1.431l1.004-.827c.292-.24.437-.613.43-.992a6.932 6.932 0 010-.255c.007-.378-.138-.75-.43-.99l-1.004-.828a1.125 1.125 0 01-.26-1.43l1.297-2.247a1.125 1.125 0 011.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.087.22-.128.332-.183.582-.495.644-.869l.214-1.281z M15 12a3 3 0 11-6 0 3 3 0 016 0z" />,
  learning: <path strokeLinecap="round" strokeLinejoin="round" d="M4.26 10.147a60.436 60.436 0 00-.491 6.347A48.627 48.627 0 0112 20.904a48.627 48.627 0 018.232-4.41 60.46 60.46 0 00-.491-6.347m-15.482 0a50.57 50.57 0 00-2.658-.813A59.905 59.905 0 0112 3.493a59.902 59.902 0 0110.399 5.84c-.896.248-1.783.52-2.658.814m-15.482 0A50.697 50.697 0 0112 13.489a50.702 50.702 0 017.74-3.342M6.75 15a.75.75 0 100-1.5.75.75 0 000 1.5zm0 0v-3.675A55.378 55.378 0 0112 8.443m-7.007 11.55A5.981 5.981 0 006.75 15.75v-1.5" />,
  catalog: <path strokeLinecap="round" strokeLinejoin="round" d="M2.25 21h19.5m-18-18v18m10.5-18v18m6-13.5V21M6.75 6.75h.75m-.75 3h.75m-.75 3h.75m3-6h.75m-.75 3h.75m-.75 3h.75M6.75 21v-3.375c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125V21M3 3h12m-.75 4.5H21m-3.75 3.75h.008v.008h-.008v-.008zm0 3h.008v.008h-.008v-.008zm0 3h.008v.008h-.008v-.008z" />,
  superAdmin: <path strokeLinecap="round" strokeLinejoin="round" d="M12 21a9.004 9.004 0 008.716-6.747M12 21a9.004 9.004 0 01-8.716-6.747M12 21c2.485 0 4.5-4.03 4.5-9S14.485 3 12 3m0 18c-2.485 0-4.5-4.03-4.5-9S9.515 3 12 3m0 0a8.997 8.997 0 017.843 4.582M12 3a8.997 8.997 0 00-7.843 4.582m15.686 0A11.953 11.953 0 0112 10.5c-2.998 0-5.74-1.1-7.843-2.918m15.686 0A8.959 8.959 0 0121 12c0 .778-.099 1.533-.284 2.253m0 0A17.919 17.919 0 0112 16.5c-3.162 0-6.133-.815-8.716-2.247m0 0A9.015 9.015 0 013 12c0-1.605.42-3.113 1.157-4.418" />,
};

const NAV_SECTIONS_BY_ROLE: Record<string, NavSection[]> = {
  platform_admin: [
    {
      items: [
        { to: '/', labelKey: 'nav.dashboard', icon: 'home' },
        { to: '/super-admin', labelKey: 'nav.superAdmin', icon: 'superAdmin' },
      ],
    },
  ],
  tenant_admin: [
    {
      headingKey: 'Overview',
      items: [{ to: '/', labelKey: 'nav.dashboard', icon: 'home' }],
    },
    {
      headingKey: 'Teaching',
      items: [
        { to: '/courses', labelKey: 'nav.courses', icon: 'courses' },
        { to: '/enrollments', labelKey: 'nav.enrollments', icon: 'enrollments' },
        { to: '/gradebook', labelKey: 'nav.gradebook', icon: 'gradebook' },
        { to: '/announcements', labelKey: 'nav.announcements', icon: 'announcements' },
      ],
    },
    {
      headingKey: 'Tools',
      items: [
        { to: '/srs', labelKey: 'nav.srsPractice', icon: 'srs' },
        { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: 'diagnostics' },
        { to: '/analytics', labelKey: 'nav.analytics', icon: 'analytics' },
        { to: '/ai', labelKey: 'nav.ai', icon: 'ai' },
        { to: '/reference', labelKey: 'nav.referenceData', icon: 'reference' },
        { to: '/bulk-import', labelKey: 'nav.bulkImport', icon: 'import' },
      ],
    },
    {
      headingKey: 'Administration',
      items: [{ to: '/admin', labelKey: 'nav.adminPanel', icon: 'admin' }],
    },
  ],
  instructor: [
    {
      headingKey: 'Overview',
      items: [{ to: '/', labelKey: 'nav.dashboard', icon: 'home' }],
    },
    {
      headingKey: 'Teaching',
      items: [
        { to: '/courses', labelKey: 'nav.courses', icon: 'courses' },
        { to: '/gradebook', labelKey: 'nav.gradebook', icon: 'gradebook' },
        { to: '/announcements', labelKey: 'nav.announcements', icon: 'announcements' },
      ],
    },
    {
      headingKey: 'Tools',
      items: [
        { to: '/srs', labelKey: 'nav.srsPractice', icon: 'srs' },
        { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: 'diagnostics' },
        { to: '/analytics', labelKey: 'nav.analytics', icon: 'analytics' },
      ],
    },
    {
      headingKey: 'Administration',
      items: [{ to: '/admin', labelKey: 'nav.adminPanel', icon: 'admin' }],
    },
  ],
  registrar: [
    {
      headingKey: 'Overview',
      items: [{ to: '/', labelKey: 'nav.dashboard', icon: 'home' }],
    },
    {
      headingKey: 'Teaching',
      items: [
        { to: '/courses', labelKey: 'nav.courses', icon: 'courses' },
        { to: '/enrollments', labelKey: 'nav.enrollments', icon: 'enrollments' },
        { to: '/gradebook', labelKey: 'nav.gradebook', icon: 'gradebook' },
        { to: '/announcements', labelKey: 'nav.announcements', icon: 'announcements' },
      ],
    },
    {
      headingKey: 'Administration',
      items: [{ to: '/admin', labelKey: 'nav.adminPanel', icon: 'admin' }],
    },
  ],
  student: [
    {
      headingKey: 'Overview',
      items: [{ to: '/', labelKey: 'nav.dashboard', icon: 'home' }],
    },
    {
      headingKey: 'Learning',
      items: [
        { to: '/learning', labelKey: 'nav.myCourses', icon: 'learning' },
        { to: '/catalog', labelKey: 'nav.catalog', icon: 'catalog' },
        { to: '/srs', labelKey: 'nav.srsPractice', icon: 'srs' },
        { to: '/gradebook', labelKey: 'nav.grades', icon: 'gradebook' },
      ],
    },
    {
      headingKey: 'More',
      items: [
        { to: '/diagnostics', labelKey: 'nav.diagnostics', icon: 'diagnostics' },
        { to: '/analytics', labelKey: 'nav.analytics', icon: 'analytics' },
        { to: '/announcements', labelKey: 'nav.announcements', icon: 'announcements' },
      ],
    },
  ],
};

const DEFAULT_NAV = NAV_SECTIONS_BY_ROLE.student;

interface SidebarProps {
  role?: string;
}

export function Sidebar({ role = 'student' }: SidebarProps) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const sections = NAV_SECTIONS_BY_ROLE[role] || DEFAULT_NAV;

  return (
    <aside className="fixed start-0 top-14 h-[calc(100vh-3.5rem)] w-64 bg-white border-e border-neutral-200/80 flex flex-col z-30">
      <nav aria-label={t('nav.mainNav')} className="flex-1 px-3 py-4 space-y-5 overflow-y-auto">
        {sections.map((section, si) => (
          <div key={section.headingKey ?? si}>
            {section.headingKey && (
              <p className="px-3 mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
                {t(`nav.section${section.headingKey}`, { defaultValue: section.headingKey })}
              </p>
            )}
            <div className="space-y-0.5">
              {section.items.map((item) =>
                item.external ? (
                  <a
                    key={item.to}
                    href={item.to}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900 transition-colors"
                  >
                    <NavIcon name={item.icon} />
                    {t(item.labelKey)} ↗
                  </a>
                ) : (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.to === '/'}
                    className={({ isActive }) =>
                      `relative flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                        isActive
                          ? 'bg-primary-50 text-primary-700'
                          : 'text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900'
                      }`
                    }
                  >
                    {({ isActive }) => (
                      <>
                        {isActive && (
                          <span
                            aria-hidden="true"
                            className="absolute start-0 top-1/2 -translate-y-1/2 h-5 w-0.5 rounded-full bg-primary-600"
                          />
                        )}
                        <NavIcon name={item.icon} active={isActive} />
                        {t(item.labelKey)}
                      </>
                    )}
                  </NavLink>
                ),
              )}
            </div>
          </div>
        ))}
      </nav>

      {user && (
        <div className="border-t border-neutral-100 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div
              aria-hidden="true"
              className={`w-8 h-8 rounded-full ${getAvatarColor(user.id)} flex items-center justify-center text-white text-xs font-semibold`}
            >
              {getInitials(user.first_name, user.last_name)}
            </div>
            <div className="min-w-0">
              <p className="text-sm font-medium text-neutral-900 truncate">
                {user.first_name} {user.last_name}
              </p>
              <p className="text-xs text-neutral-500 truncate">
                {t(`roles.${user.role}`, { defaultValue: user.role.replace('_', ' ') })}
              </p>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}

function NavIcon({ name, active = false }: { name: string; active?: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className={`w-5 h-5 flex-shrink-0 transition-colors ${active ? 'text-primary-600' : 'text-neutral-400'}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      viewBox="0 0 24 24"
    >
      {ICONS[name] ?? ICONS.home}
    </svg>
  );
}
