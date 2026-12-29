import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import { ThemeToggle } from '@/components/ThemeToggle';
import { Avatar } from '@/components/Avatar';
import { getInitials } from '@/lib/avatar';
import { plainText } from '@/lib/plainText';
import { platformApi } from '@/api/platform';
import { notificationsApi, type InAppNotification } from '@/api/notifications';
import type { User } from '@/types/models';

const RELATIVE_TIME_KEYS = [
  { limit: 1, key: 'nav.justNow' },
  { limit: 60, key: 'nav.minutesAgo' },
  { limit: 1440, key: 'nav.hoursAgo' },
  { limit: Infinity, key: 'nav.daysAgo' },
] as const;

export function Header() {
  const { user, logout } = useAuth();

  const { data: platform } = useQuery({
    queryKey: ['platform-info'],
    queryFn: async () => {
      const res = await platformApi.info();
      return res.data;
    },
    staleTime: 5 * 60_000,
  });

  const orgName = platform?.organization_name || 'AviatoLMS';
  const orgInitial = orgName.charAt(0).toUpperCase();
  const brandBg = platform?.brand_color || '#7c3aed';

  // A logo URL that fails to load must fall back to the initial tile,
  // never a broken-image placeholder. Reset when the logo changes
  // (e.g. admin re-uploads) so the new image gets its chance.
  const [logoFailed, setLogoFailed] = useState(false);
  useEffect(() => { setLogoFailed(false); }, [platform?.logo_url]);

  return (
    <header className="fixed top-0 inset-x-0 h-14 bg-white/95 backdrop-blur border-b border-neutral-200/80 shadow-xs flex items-center justify-between px-6 z-40">
      {/* Left: Platform branding */}
      <div className="flex items-center gap-3">
        {platform?.logo_url && !logoFailed ? (
          <img
            src={platform.logo_url}
            alt={orgName}
            onError={() => setLogoFailed(true)}
            className="w-8 h-8 rounded-md object-contain"
          />
        ) : (
          <div
            className="w-8 h-8 rounded-md flex items-center justify-center text-white text-sm font-semibold"
            style={{ backgroundColor: brandBg }}
          >
            {orgInitial}
          </div>
        )}
        <span className="font-semibold text-neutral-900">{orgName}</span>
      </div>

      {/* Right: Language + Theme + Notification bell + User avatar */}
      <div className="flex items-center gap-3">
        <CommandPaletteButton />
        <LanguageSwitcher />
        <ThemeToggle />
        <NotificationBell />
        <UserMenu user={user} onLogout={logout} />
      </div>
    </header>
  );
}

/**
 * 2.3 — visible affordance for the Cmd+K / Ctrl+K command palette. The
 * shortcut itself is registered globally by <CommandPalette />; this
 * button just makes the feature discoverable for pointer users.
 */
function CommandPaletteButton() {
  const { t } = useTranslation();
  const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
  return (
    <button
      onClick={() => window.dispatchEvent(new CustomEvent('app:open-command-palette'))}
      className="hidden sm:flex items-center gap-2 px-2.5 py-1.5 text-xs text-neutral-500 bg-neutral-50 hover:bg-neutral-100 border border-neutral-200 rounded-lg transition-colors"
      aria-label={`${isMac ? '⌘K' : 'Ctrl+K'} — ${t('palette.open', { defaultValue: 'Open command palette' })}`}
      title={`${t('palette.open', { defaultValue: 'Open command palette' })} (${isMac ? '⌘' : 'Ctrl+'}K)`}
    >
      <svg aria-hidden="true" className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-4.35-4.35M17 10.5a6.5 6.5 0 11-13 0 6.5 6.5 0 0113 0z" />
      </svg>
      <span className="font-medium">{isMac ? '⌘K' : 'Ctrl+K'}</span>
    </button>
  );
}

function UserMenu({ user, onLogout }: { user: User | null; onLogout: () => Promise<void> }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleEscape(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false);
    }
    if (open) {
      document.addEventListener('mousedown', handleClick);
      document.addEventListener('keydown', handleEscape);
    }
    return () => {
      document.removeEventListener('mousedown', handleClick);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [open]);

  if (!user) return null;

  return (
    <div className="relative" ref={menuRef}>
      <button
        onClick={() => setOpen(!open)}
        aria-label={`${getInitials(user.first_name || '', user.last_name || '')} ${user.first_name} ${user.last_name}`.trim()}
        aria-expanded={open}
        aria-haspopup="menu"
        className="flex items-center gap-2 hover:bg-neutral-100 rounded-lg px-2 py-1.5 transition-colors"
      >
        <Avatar
          src={user.avatar_url}
          firstName={user.first_name}
          lastName={user.last_name}
          userId={user.id}
          size="md"
        />
        <svg aria-hidden="true" className="w-4 h-4 text-neutral-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
        </svg>
      </button>        {open && (
        <div className="absolute end-0 top-full mt-1 w-64 bg-white rounded-xl border border-neutral-200/80 shadow-lg py-1 z-50">
          <div className="px-4 py-3 border-b border-neutral-100 flex items-center gap-3">
            <Avatar
              src={user.avatar_url}
              firstName={user.first_name}
              lastName={user.last_name}
              userId={user.id}
              size="lg"
            />
            <div className="min-w-0">
              <p className="text-sm font-medium text-neutral-900 truncate">
                {user.first_name} {user.last_name}
              </p>
              <p className="text-xs text-neutral-500 mt-0.5 truncate">{user.email}</p>
            </div>
            {user.staff_id && (
              <p className="text-xs text-neutral-500 mt-0.5">{t('profile.staffId')}: {user.staff_id}</p>
            )}
          </div>

          <div className="py-1">
            <button
              role="menuitem"
              onClick={() => { setOpen(false); navigate('/profile'); }}
              className="w-full text-left px-4 py-2 text-sm text-neutral-700 hover:bg-neutral-50 transition-colors"
            >
              {t('nav.profile')}
            </button>
            <button
              role="menuitem"
              onClick={() => { setOpen(false); navigate('/profile'); }}
              className="w-full text-left px-4 py-2 text-sm text-neutral-700 hover:bg-neutral-50 transition-colors"
            >
              {t('nav.settings')}
            </button>
          </div>

          <div className="border-t border-neutral-100 py-1">
            <button
              onClick={async () => {
                setOpen(false);
                await onLogout();
                navigate('/login', { replace: true });
              }}
              role="menuitem"
              className="w-full text-left px-4 py-2 text-sm text-red-600 hover:bg-red-50 transition-colors"
            >
              {t('nav.signOut')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function NotificationBell() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const bellRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  // Close on outside click and escape
  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (bellRef.current && !bellRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleEscape(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false);
    }
    if (open) {
      document.addEventListener('mousedown', handleClick);
      document.addEventListener('keydown', handleEscape);
    }
    return () => {
      document.removeEventListener('mousedown', handleClick);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [open]);

  const { data: unreadResp } = useQuery({
    queryKey: ['notifications-unread-count'],
    queryFn: async () => {
      const res = await notificationsApi.unreadCount();
      return res.data;
    },
    refetchInterval: 30_000, // poll every 30s
  });

  const { data: notificationsResp, isLoading } = useQuery({
    queryKey: ['notifications'],
    queryFn: async () => {
      const res = await notificationsApi.list({ limit: '10' });
      return res.data;
    },
    enabled: open, // only fetch when the dropdown is open
  });

  const markReadMutation = useMutation({
    mutationFn: (id: number) => notificationsApi.markRead(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notifications-unread-count'] });
      queryClient.invalidateQueries({ queryKey: ['notifications'] });
    },
  });

  const markAllReadMutation = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notifications-unread-count'] });
      queryClient.invalidateQueries({ queryKey: ['notifications'] });
    },
  });

  const unreadCount = unreadResp?.unread_count ?? 0;
  const notifications: InAppNotification[] = Array.isArray(notificationsResp) ? notificationsResp : (notificationsResp as any)?.results ?? [];

  const timeAgo = (dateStr: string) => {
    const ms = Date.now() - new Date(dateStr).getTime();
    const mins = Math.floor(ms / 60000);
    for (const { limit, key } of RELATIVE_TIME_KEYS) {
      if (mins < limit) {
        return key === 'nav.justNow' ? t(key) : t(key, { count: limit === Infinity ? Math.floor(mins / 1440) : limit === 1440 ? Math.floor(mins / 60) : mins });
      }
    }
    return t('nav.justNow');
  };

  return (
    <div className="relative" ref={bellRef}>
      <button
        onClick={() => setOpen(!open)}
        className="relative p-2 rounded-lg hover:bg-neutral-100 transition-colors"
        aria-label={
          unreadCount > 0
            ? `${t('nav.notifications')}, ${unreadCount > 99 ? '99+' : unreadCount}`
            : t('nav.notifications')
        }
        aria-expanded={open}
      >
        <svg className="w-5 h-5 text-neutral-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
        </svg>
        {unreadCount > 0 && (
          <span className="absolute -top-0.5 -right-0.5 bg-red-600 text-white text-[10px] font-bold rounded-full min-w-[18px] h-[18px] flex items-center justify-center px-1">
            {unreadCount > 99 ? '99+' : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute end-0 top-full mt-1 w-80 bg-white rounded-xl border border-neutral-200/80 shadow-lg z-50">
          <div className="flex items-center justify-between px-4 py-3 border-b border-neutral-100">
            <h3 className="text-sm font-semibold text-neutral-900">{t('nav.notifications')}</h3>
            {unreadCount > 0 && (
              <button
                onClick={() => markAllReadMutation.mutate()}
                className="text-xs text-primary-600 hover:text-primary-700 font-medium"
              >
                {t('nav.markAllRead')}
              </button>
            )}
          </div>

          <div className="max-h-80 overflow-y-auto">
            {isLoading ? (
              <div className="p-4 text-center text-sm text-neutral-500">{t('auth.loading')}</div>
            ) : notifications.length === 0 ? (
              <div className="p-6 text-center text-sm text-neutral-500">
                <svg className="w-8 h-8 mx-auto mb-2 text-neutral-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M20 13V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7m16 0v5a2 2 0 01-2 2H6a2 2 0 01-2-2v-5m16 0h-2.586a1 1 0 00-.707.293l-2.414 2.414a1 1 0 01-.707.293h-3.172a1 1 0 01-.707-.293l-2.414-2.414A1 1 0 006.586 13H4" />
                </svg>
                {t('nav.noNotifications')}
              </div>
            ) : (
              <div>
                {notifications.map((notif) => (
                  <button
                    key={notif.id}
                    onClick={() => {
                      markReadMutation.mutate(notif.id);
                      if (notif.link_url) {
                        setOpen(false);
                        navigate(notif.link_url);
                      }
                    }}
                    className={`w-full text-left px-4 py-3 border-b border-neutral-50 hover:bg-neutral-50 transition-colors ${
                      !notif.is_read ? 'bg-primary-50/30' : ''
                    }`}
                  >
                    <div className="flex items-start gap-2">
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          {!notif.is_read && (
                            <span className="w-2 h-2 rounded-full bg-primary-500 flex-shrink-0" />
                          )}
                          <p className="text-sm font-medium text-neutral-900 truncate">{plainText(notif.title)}</p>
                        </div>
                        <p className="text-xs text-neutral-500 mt-0.5 line-clamp-2">{plainText(notif.body)}</p>
                        <p className="text-xs text-neutral-500 mt-1">{timeAgo(notif.created_at)}</p>
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
