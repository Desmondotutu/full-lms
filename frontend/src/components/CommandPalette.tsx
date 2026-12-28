/**
 * CommandPalette — Suggested-features §2.3, global Cmd+K / Ctrl+K spotlight.
 *
 * Groups, in result order:
 *  - Courses: the shared COURSES_QUERY_KEY list, filtered as you type;
 *    opens the Course Detail overlay (§1 background-location pattern).
 *  - People: student search against /api/admin/users (user-view permission),
 *    jumping to the Users console pre-filtered on the matched email.
 *  - Go to: the Sidebar's own navSectionsFor() sections, so a destination
 *    can never appear for a role the sidebar would hide (single source —
 *    the same rule the codebase already applies to router guards).
 *  - Admin: every ADMIN-TAB-UI-SPEC entry the role may open (/admin/{key}).
 *
 * Accessibility: combobox pattern — the input owns the keyboard (↑/↓/Enter),
 * aria-activedescendant tracks the highlighted option, Esc closes through
 * the shared useModalBehavior dialog stack (topmost dialog wins).
 */
import { useEffect, useMemo, useRef, useState, useDeferredValue } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { rolesOf, permissionsOf, canReach } from '@/hooks/useRoles';
import { useModalBehavior } from '@/components/Modal';
import { navSectionsFor } from '@/components/layout/Sidebar';
import { useDisabledPluginNavPaths } from '@/hooks/usePlugins';
import { buildModules } from '@/pages/admin/adminModules';
import { coursesApi } from '@/api/courses';
import { adminList } from '@/api/admin';
import { unpackList } from '@/api/pagination';
import { COURSES_QUERY_KEY } from '@/hooks/useCourses';
import { openCourseDetail } from '@/lib/courseNav';
import type { CourseListEntry } from '@/types/models';

/** Roles whose Users console (and therefore student search) is open. */
const PEOPLE_SEARCH_ROLES = ['institution_admin', 'platform_admin', 'user_admin'];

interface PaletteCommand {
  id: string;
  group: string;
  label: string;
  hint?: string;
  run: () => void;
}

const matches = (q: string, text: string) =>
  !q || text.toLowerCase().includes(q);

export function CommandPalette() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const contentRef = useRef<HTMLDivElement>(null);

  useModalBehavior(open, () => setOpen(false), contentRef);

  // Global chord: Cmd+K on macOS, Ctrl+K elsewhere. preventDefault keeps
  // the browser's own quick-find from stealing the shortcut.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    const onOpenEvent = () => setOpen(true);
    document.addEventListener('keydown', onKey);
    window.addEventListener('app:open-command-palette', onOpenEvent);
    return () => {
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('app:open-command-palette', onOpenEvent);
    };
  }, []);

  // Fresh state on every open.
  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIndex(0);
    }
  }, [open]);

  // Deferred keeps typing responsive while the course/user searches run.
  const deferredQuery = useDeferredValue(query).trim();
  const q = deferredQuery.toLowerCase();

  const roles = rolesOf(user);
  const permissions = permissionsOf(user);
  const canSearchPeople = roles.some((r) => PEOPLE_SEARCH_ROLES.includes(r));
  const disabledPluginPaths = useDisabledPluginNavPaths();

  const { data: coursesResp } = useQuery({
    queryKey: COURSES_QUERY_KEY,
    queryFn: async () => {
      const res = await coursesApi.list({ page_size: '500' });
      return res.data;
    },
    enabled: open,
    staleTime: 60_000,
  });

  const { data: peopleResp } = useQuery({
    queryKey: ['command-palette-people', deferredQuery],
    queryFn: () => adminList<any>('/admin/users', { search: deferredQuery, page_size: 25 }),
    enabled: open && canSearchPeople && deferredQuery.length >= 2,
    retry: false,
    staleTime: 30_000,
  });

  const commands = useMemo<PaletteCommand[]>(() => {
    const result: PaletteCommand[] = [];

    const courses = unpackList<CourseListEntry>(coursesResp)
      .filter((c) => matches(q, `${c.code} ${c.title}`))
      .slice(0, q ? 8 : 5);
    for (const c of courses) {
      result.push({
        id: `course-${c.id}`,
        group: 'Courses',
        label: `${c.code} — ${c.title}`,
        hint: c.department_name || undefined,
        run: () => openCourseDetail(navigate, c.id),
      });
    }

    if (q && canSearchPeople) {
      const students = unpackList<any>(peopleResp)
        .filter((u) => u.role === 'student')
        .slice(0, 5);
      for (const s of students) {
        const name = `${s.first_name ?? ''} ${s.last_name ?? ''}`.trim() || s.email;
        result.push({
          id: `person-${s.id}`,
          group: 'People',
          label: name,
          hint: s.email,
          // The Users console reads ?search= on mount, so the palette lands
          // directly on the matched record's filtered list.
          run: () => navigate(`/admin/users?search=${encodeURIComponent(s.email)}`),
        });
      }
    }

    for (const section of navSectionsFor(roles, disabledPluginPaths, permissions)) {
      const group = section.headingKey
        ? t(`nav.section${section.headingKey}`, { defaultValue: section.headingKey })
        : 'Go to';
      for (const item of section.items) {
        const label = t(item.labelKey, { defaultValue: item.labelKey });
        if (!matches(q, `${label} ${item.to}`)) continue;
        result.push({
          id: `nav-${item.to}`,
          group,
          label,
          hint: item.to,
          run: () => navigate(item.to),
        });
      }
    }

    if (canReach('/admin', roles, permissions)) {
      // The palette jumps to `/admin/<entry>`, which is the institution
      // console's deep-link route — so it must search the institution
      // catalog, not the variant-neutral one. Platform-console-only entries
      // (Groups, Permissions) have no `/admin/:entry` equivalent and would
      // land on the shell's "unknown administrator tool" notice.
      for (const m of buildModules(roles, 'institution')) {
        for (const e of m.entries) {
          if (!matches(q, `${e.label} ${e.hint} ${m.group}`)) continue;
          result.push({
            id: `admin-${e.key}`,
            group: 'Admin',
            label: e.label,
            hint: e.hint,
            run: () => navigate(`/admin/${e.key}`),
          });
        }
      }
    }

    return result.slice(0, 30);
  }, [q, roles, permissions, coursesResp, peopleResp, canSearchPeople, navigate, t, disabledPluginPaths]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    document
      .getElementById(`palette-option-${activeIndex}`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, commands.length]);

  if (!open) return null;

  const runActive = () => {
    const cmd = commands[activeIndex];
    if (!cmd) return;
    setOpen(false);
    cmd.run();
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((i) => Math.min(i + 1, commands.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((i) => Math.max(i - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      runActive();
    }
  };

  let lastGroup: string | null = null;

  return (
    <div
      className="fixed inset-0 z-[60] bg-black/40 flex items-start justify-center pt-[12vh] px-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) setOpen(false);
      }}
    >
      <div
        ref={contentRef}
        role="dialog"
        aria-modal="true"
        aria-label={t('palette.label', { defaultValue: 'Command palette' })}
        className="w-full max-w-xl bg-white rounded-xl shadow-2xl border border-neutral-200 overflow-hidden"
      >
        <input
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls="palette-listbox"
          aria-autocomplete="list"
          aria-activedescendant={
            commands[activeIndex] ? `palette-option-${activeIndex}` : undefined
          }
          aria-label={t('palette.placeholder', {
            defaultValue: 'Type a command or search…',
          })}
          placeholder={t('palette.placeholder', {
            defaultValue: 'Type a command or search…',
          })}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          className="w-full px-4 py-3.5 text-sm border-b border-neutral-200 focus:outline-none"
          autoComplete="off"
        />

        <div
          id="palette-listbox"
          role="listbox"
          aria-label={t('palette.label', { defaultValue: 'Command palette' })}
          className="max-h-80 overflow-y-auto py-1"
        >
          {commands.length === 0 ? (
            <p className="px-4 py-6 text-sm text-neutral-500 text-center">
              {t('palette.noResults', {
                defaultValue: 'No commands match “{{query}}”.',
                query: query,
              })}
            </p>
          ) : (
            commands.map((cmd, i) => {
              const header = cmd.group !== lastGroup ? cmd.group : null;
              lastGroup = cmd.group;
              const active = i === activeIndex;
              return (
                <div key={cmd.id}>
                  {header && (
                    <div className="px-4 pt-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
                      {header}
                    </div>
                  )}
                  <div
                    id={`palette-option-${i}`}
                    role="option"
                    aria-selected={active}
                    onMouseEnter={() => setActiveIndex(i)}
                    onMouseDown={(e) => {
                      e.preventDefault();
                      setOpen(false);
                      cmd.run();
                    }}
                    className={`mx-1 px-3 py-2 rounded-md cursor-pointer flex items-baseline justify-between gap-3 ${
                      active ? 'bg-primary-50' : ''
                    }`}
                  >
                    <span className="text-sm text-neutral-800 truncate">
                      {cmd.label}
                    </span>
                    {cmd.hint && (
                      <span className="text-xs text-neutral-400 shrink-0 truncate max-w-[45%]">
                        {cmd.hint}
                      </span>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="px-4 py-2 border-t border-neutral-100 text-[11px] text-neutral-400 flex gap-4">
          <span>↑↓ {t('palette.navigate', { defaultValue: 'navigate' })}</span>
          <span>↵ {t('palette.select', { defaultValue: 'select' })}</span>
          <span>Esc {t('palette.close', { defaultValue: 'close' })}</span>
        </div>
      </div>
    </div>
  );
}
