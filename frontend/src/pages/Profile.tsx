/**
 * Profile — GLOBAL-VIEWS-SPEC §2.
 *
 * Field set (§2 is the contract — layout is not mandated): header with
 * cover + avatar + name; Basic Information (Full Name, Pronunciation,
 * Email, Pronouns, Student ID, Password — change-only); System Settings
 * (Language, Privacy, Global Notification Settings with Stream/Email/Push);
 * Additional Information (Gender, Additional Name, Birthday, Education
 * Level, Website); Contact Information (Mailing Address, Phone, Business
 * Fax); Job Information (Company, Job Title, Department).
 *
 * Row pattern: label inline-start, value or "Add …" action inline-end;
 * values open inline editors with validation and inline feedback. Avatar
 * replace works reliably (the Phase-0 fixed behavior is the bar). Edits go
 * through /auth/me/update/ (identity keys + profile block + avatar file).
 */
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import apiClient from '@/api/client';
import { Avatar } from '@/components/Avatar';
import { MfaCard } from '@/components/MfaCard';
import { PrivacyCard } from '@/components/PrivacyCard';
import { CalendarFeedCard } from '@/components/CalendarFeedCard';
import { NotificationPreferences } from '@/components/NotificationPreferences';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import type { Profile as ProfileModel } from '@/types/models';

const TIMEZONES = [
  'UTC',
  'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles',
  'America/Sao_Paulo', 'Europe/London', 'Europe/Paris', 'Europe/Berlin',
  'Europe/Madrid', 'Africa/Lagos', 'Africa/Johannesburg', 'Asia/Dubai',
  'Asia/Karachi', 'Asia/Kolkata', 'Asia/Shanghai', 'Asia/Tokyo',
  'Asia/Singapore', 'Australia/Sydney', 'Pacific/Auckland',
];

interface ProfileFormState {
  firstName: string;
  lastName: string;
  middleName: string;
  phone: string;
  jobTitle: string;
  pronouns: string;
  pronunciation: string;
  secondaryPhone: string;
  timezone: string;
  websiteUrl: string;
  officeLocation: string;
  bio: string;
  gender: string;
  dateOfBirth: string;
  educationLevel: string;
  businessFax: string;
  company: string;
  department: string;
  address: string;
}

const EMPTY_FORM: ProfileFormState = {
  firstName: '', lastName: '', middleName: '', phone: '', jobTitle: '',
  pronouns: '', pronunciation: '', secondaryPhone: '', timezone: 'UTC',
  websiteUrl: '', officeLocation: '', bio: '', gender: '', dateOfBirth: '',
  educationLevel: '', businessFax: '', company: '', department: '', address: '',
};

export function Profile() {
  const { user, fetchUser } = useAuth();
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [form, setForm] = useState<ProfileFormState>(EMPTY_FORM);
  const [avatarFile, setAvatarFile] = useState<File | null>(null);
  const [avatarPreview, setAvatarPreview] = useState<string | null>(null);
  const [removeAvatar, setRemoveAvatar] = useState(false);

  const p: ProfileModel | undefined = user?.profile;

  const startEditing = () => {
    setForm({
      firstName: user?.first_name || '',
      lastName: user?.last_name || '',
      middleName: p?.middle_name || '',
      phone: (user as any)?.phone_number || '',
      jobTitle: p?.job_title || '',
      pronouns: p?.pronouns || '',
      pronunciation: p?.pronunciation || '',
      secondaryPhone: p?.phone_number_secondary || '',
      timezone: p?.timezone || 'UTC',
      websiteUrl: p?.website_url || '',
      officeLocation: p?.office_location || '',
      bio: p?.bio || '',
      gender: p?.gender || '',
      dateOfBirth: p?.date_of_birth || '',
      educationLevel: p?.education_level || '',
      businessFax: p?.business_fax || '',
      company: p?.company || '',
      department: p?.department || '',
      address: p?.address || '',
    });
    setAvatarFile(null);
    setAvatarPreview(null);
    setRemoveAvatar(false);
    setSaveError('');
    setEditing(true);
  };

  const cancelEditing = () => {
    setEditing(false);
    setAvatarFile(null);
    setAvatarPreview(null);
    setRemoveAvatar(false);
    setSaveError('');
  };

  const set = (key: keyof ProfileFormState) => (
    e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>,
  ) => setForm((f) => ({ ...f, [key]: e.target.value }));

  const pickAvatar = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setAvatarFile(file);
    setRemoveAvatar(false);
    setAvatarPreview(URL.createObjectURL(file));
  };

  const clearAvatar = () => {
    setAvatarFile(null);
    setAvatarPreview(null);
    if (p?.avatar_url) setRemoveAvatar(true);
  };

  const updateMutation = useMutation({
    mutationFn: async () => {
      const fd = new FormData();
      fd.append('first_name', form.firstName);
      fd.append('last_name', form.lastName);
      fd.append('middle_name', form.middleName);
      fd.append('phone_number', form.phone);
      fd.append('profile', JSON.stringify({
        job_title: form.jobTitle,
        pronouns: form.pronouns,
        pronunciation: form.pronunciation,
        phone_number_secondary: form.secondaryPhone,
        timezone: form.timezone,
        website_url: form.websiteUrl,
        office_location: form.officeLocation,
        bio: form.bio,
        gender: form.gender,
        date_of_birth: form.dateOfBirth || null,
        education_level: form.educationLevel,
        business_fax: form.businessFax,
        company: form.company,
        department: form.department,
        address: form.address,
      }));
      if (avatarFile) fd.append('avatar', avatarFile);
      if (removeAvatar) fd.append('avatar', 'null');
      return apiClient.patch('/auth/me/update/', fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    },
    onSuccess: async () => {
      await fetchUser();
      setEditing(false);
      setAvatarFile(null);
      setAvatarPreview(null);
      setRemoveAvatar(false);
      setSaveError('');
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    },
    onError: (err) => {
      setSaveError(extractErrorDetail(err));
    },
  });

  // ── Change password (§2 — password is never displayed) ─────────────
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pwError, setPwError] = useState('');
  const [pwSaved, setPwSaved] = useState(false);

  const passwordMutation = useMutation({
    mutationFn: (data: { current_password: string; new_password: string; confirm_password: string }) =>
      apiClient.post('/auth/change-password/', data),
    onSuccess: () => {
      setPwSaved(true);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setTimeout(() => setPwSaved(false), 3000);
    },
    onError: (err) => setPwError(extractErrorDetail(err)),
  });

  const handlePasswordSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setPwError('');
    if (newPassword !== confirmPassword) {
      setPwError(t('profile.passwordMismatch'));
      return;
    }
    passwordMutation.mutate({
      current_password: currentPassword,
      new_password: newPassword,
      confirm_password: confirmPassword,
    });
  };

  if (!user) {
    return <div className="text-neutral-500">Loading...</div>;
  }

  const displayAvatar = avatarPreview ?? (removeAvatar ? null : user.avatar_url);
  const fullName = `${user.first_name} ${user.last_name}`.trim();
  const username = user.email;

  return (
    <div className="max-w-3xl">
      {/* ── §2 Header — cover area, overlapping avatar, name, username ── */}
      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden mb-6">
        <div className="h-32 bg-gradient-to-br from-primary-800 via-primary-600 to-indigo-500" aria-hidden="true" />
        <div className="px-6 pb-5">
          <div className="flex items-end justify-between -mt-10">
            <div className="relative">
              <div className="rounded-full ring-4 ring-white bg-white">
                <Avatar
                  src={displayAvatar}
                  firstName={user.first_name}
                  lastName={user.last_name}
                  userId={user.id}
                  size="xl"
                />
              </div>
              {editing && (
                <>
                  <label
                    className="absolute -bottom-1 -end-1 w-7 h-7 rounded-full bg-primary-600 text-white flex items-center justify-center cursor-pointer hover:bg-primary-700 shadow-md"
                    title={t('profile.changePhoto')}
                  >
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 9a2 2 0 012-2h.93a2 2 0 001.664-.89l.812-1.22A2 2 0 0110.07 4h3.86a2 2 0 011.664.89l.812 1.22A2 2 0 0018.07 7H19a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2V9z" />
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 13a3 3 0 11-6 0 3 3 0 016 0z" />
                    </svg>
                    <input
                      type="file"
                      accept="image/png,image/jpeg,image/webp,image/gif"
                      className="sr-only"
                      onChange={pickAvatar}
                      aria-label={t('profile.changePhoto')}
                    />
                  </label>
                  {(avatarFile || removeAvatar) && (
                    <button
                      onClick={clearAvatar}
                      className="absolute top-0 -end-9 text-xs text-danger-600 hover:text-danger-700 font-medium whitespace-nowrap"
                    >
                      {t('profile.removePhoto')}
                    </button>
                  )}
                </>
              )}
            </div>
            {!editing && (
              <button
                onClick={startEditing}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded-md hover:bg-primary-100 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
              >
                <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                </svg>
                {t('profile.editProfile')}
              </button>
            )}
          </div>

          <h1 className="text-xl font-bold text-neutral-900 mt-3">{fullName || '—'}</h1>
          <p className="text-sm text-neutral-500">{username}</p>
          <div className="flex items-center gap-2 mt-2 flex-wrap">
            <span className="pill-primary">
              {t(`roles.${user.role}`, { defaultValue: user.role.replace('_', ' ') })}
            </span>
            {p?.pronunciation && <span className="text-xs text-neutral-500">“{p.pronunciation}”</span>}
            {p?.pronouns && <span className="text-xs text-neutral-500">· {p.pronouns}</span>}
            {p?.job_title && <span className="text-xs text-neutral-500">· {p.job_title}</span>}
          </div>
          {saved && !editing && (
            <p className="mt-2 text-sm text-success-700 font-medium" role="status">✓ {t('profile.changesSaved')}</p>
          )}
          {saveError && editing && (
            <p className="mt-2 text-sm text-danger-600" role="alert">{saveError}</p>
          )}
        </div>
      </div>

      {/* ── Basic Information (§2) ── */}
      <ProfileSection title="Basic Information">
        {editing ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Field label={t('profile.firstName')}>
              <input className="input" value={form.firstName} onChange={set('firstName')} autoFocus aria-label="First Name" />
            </Field>
            <Field label={t('profile.lastName')}>
              <input className="input" value={form.lastName} onChange={set('lastName')} aria-label="Last Name" />
            </Field>
            <Field label="Additional Name">
              <input className="input" value={form.middleName} onChange={set('middleName')} maxLength={150} />
            </Field>
            <Field label="Pronunciation">
              <input className="input" value={form.pronunciation} onChange={set('pronunciation')} placeholder="so-FEE-a" maxLength={120} />
            </Field>
            <Field label={t('profile.pronouns')}>
              <input className="input" value={form.pronouns} onChange={set('pronouns')} maxLength={50} placeholder="she/her, he/him, they/them…" />
            </Field>
            <Field label={t('profile.phoneNumber')}>
              <input className="input" value={form.phone} onChange={set('phone')} maxLength={20} />
            </Field>
            <Field label={t('profile.secondaryPhone')}>
              <input className="input" value={form.secondaryPhone} onChange={set('secondaryPhone')} maxLength={20} />
            </Field>
            <Field label={t('profile.timezone')}>
              <select className="input" value={form.timezone} onChange={set('timezone')}>
                {TIMEZONES.map((tz) => <option key={tz} value={tz}>{tz}</option>)}
              </select>
            </Field>
            <Field label={t('profile.officeLocation')}>
              <input className="input" value={form.officeLocation} onChange={set('officeLocation')} maxLength={120} />
            </Field>
            <Field label={t('profile.website')}>
              <input className="input" type="url" value={form.websiteUrl} onChange={set('websiteUrl')} maxLength={300} placeholder="https://" />
            </Field>
            <Field label="Gender">
              <input className="input" value={form.gender} onChange={set('gender')} maxLength={40} />
            </Field>
            <Field label="Birthday">
              <input className="input" type="date" value={form.dateOfBirth} onChange={set('dateOfBirth')} />
            </Field>
            <Field label="Education Level">
              <input className="input" value={form.educationLevel} onChange={set('educationLevel')} maxLength={80} placeholder="e.g. Undergraduate" />
            </Field>
            <Field label="Business Fax">
              <input className="input" value={form.businessFax} onChange={set('businessFax')} maxLength={20} />
            </Field>
            <Field label="Company">
              <input className="input" value={form.company} onChange={set('company')} maxLength={120} />
            </Field>
            <Field label="Department">
              <input className="input" value={form.department} onChange={set('department')} maxLength={120} />
            </Field>
            <Field label={t('profile.jobTitle')}>
              <input className="input" value={form.jobTitle} onChange={set('jobTitle')} maxLength={100} />
            </Field>
          </div>
        ) : (
          <>
            <Row label="Full Name" value={fullName || undefined} fallback />
            <Row label="Pronunciation" value={p?.pronunciation} />
            <Row label="Email Address" value={user.email} />
            <Row label="Pronouns" value={p?.pronouns} />
            <Row label="Student ID" value={user.staff_id || undefined} />
            <Row label="Password" value="••••••••" action={
              <a href="#change-password" className="text-xs text-primary-600 hover:text-primary-700 hover:underline">
                Change password
              </a>
            } />
          </>
        )}
        {editing && (
          <>
            <Field label={t('profile.bio')}>
              <textarea
                className="input min-h-24"
                value={form.bio}
                onChange={set('bio')}
                maxLength={2000}
                rows={4}
              />
            </Field>
            <p className="mt-1 text-xs text-neutral-400">{form.bio.length}/2000</p>
            <div className="flex items-center gap-3 mt-4">
              <button
                onClick={() => updateMutation.mutate()}
                disabled={updateMutation.isPending}
                className="btn-primary"
              >
                {updateMutation.isPending ? t('common.saving') : t('common.saveChanges')}
              </button>
              <button onClick={cancelEditing} disabled={updateMutation.isPending} className="btn-secondary">
                {t('common.cancel')}
              </button>
              {updateMutation.isError && (
                <span className="text-sm text-danger-600" role="alert">{saveError || t('profile.saveFailed')}</span>
              )}
            </div>
          </>
        )}
      </ProfileSection>

      {/* ── Additional Information (§2) ── */}
      {!editing && (
        <ProfileSection title="Additional Information">
          <Row label="Gender" value={p?.gender} />
          <Row label="Additional Name" value={p?.middle_name} />
          <Row label="Birthday" value={p?.date_of_birth} />
          <Row label="Education Level" value={p?.education_level} />
          <Row label="Website" value={p?.website_url} href={p?.website_url || undefined} />
        </ProfileSection>
      )}

      {/* ── Contact Information (§2) ── */}
      {!editing && (
        <ProfileSection title="Contact Information">
          <Row label="Mailing Address" value={p?.address} multiline />
          <Row label="Phone Number" value={(user as any)?.phone_number || p?.phone_number_secondary} />
          <Row label="Business Fax Number" value={p?.business_fax} />
        </ProfileSection>
      )}

      {/* ── Job Information (§2) ── */}
      {!editing && (
        <ProfileSection title="Job Information">
          <Row label="Company" value={p?.company} />
          <Row label="Job Title" value={p?.job_title} />
          <Row label="Department" value={p?.department} />
        </ProfileSection>
      )}

      {/* ── System Settings (§2) — Language · Privacy · Global notifications ── */}
      <ProfileSection title="System Settings">
        <Row label="Language" value={<LanguageSwitcher />} />
        <Row label="Time Zone" value={p?.timezone || 'UTC'} />
        <Row label="Privacy Settings" value={<span className="text-sm text-neutral-600">{t('privacy.title')} — see below</span>} />
        <Row label="Global Notification Settings" value={<span className="text-sm text-neutral-600">{t('notifications.settings')} — see below</span>} />
      </ProfileSection>

      {/* Calendar subscription */}
      <div className="mb-6">
        <CalendarFeedCard />
      </div>

      {/* Change password */}
      <div className="card p-6 mb-6" id="change-password">
        <h3 className="text-sm font-semibold text-neutral-900 mb-0.5">{t('profile.changePassword')}</h3>
        <p className="text-xs text-neutral-500 mb-4">
          {t('profile.passwordHint')}
        </p>
        <form onSubmit={handlePasswordSubmit} className="space-y-4 max-w-md">
          <Field label={t('profile.currentPassword')}>
            <input
              type="password"
              className="input"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </Field>
          <Field label={t('profile.newPassword')}>
            <input
              type="password"
              className="input"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              autoComplete="new-password"
              minLength={8}
              required
            />
          </Field>
          <Field label={t('profile.confirmNewPassword')}>
            <input
              type="password"
              className="input"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              autoComplete="new-password"
              minLength={8}
              required
            />
          </Field>

          {pwError && (
            <p className="text-sm text-danger-600 bg-danger-50 border border-danger-600/20 rounded-lg px-3 py-2" role="alert">{pwError}</p>
          )}
          {pwSaved && (
            <p className="text-sm text-success-700 bg-success-50 border border-success-600/20 rounded-lg px-3 py-2" role="status">
              ✓ {t('profile.passwordChanged')}
            </p>
          )}

          <button type="submit" disabled={passwordMutation.isPending} className="btn-primary">
            {passwordMutation.isPending ? t('profile.updating') : t('profile.updatePassword')}
          </button>
        </form>
      </div>

      {/* Notification settings (Stream/Email/Digest channels) + MFA + Privacy */}
      <div className="mb-6" id="notification-settings">
        <NotificationPreferences />
      </div>
      <MfaCard />
      <PrivacyCard />

      {/* Account info (read-only) */}
      <div className="card p-6">
        <h3 className="text-sm font-semibold text-neutral-900 mb-4">{t('profile.accountDetails')}</h3>
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6">
          <DetailRow label={t('common.email')} value={user.email} />
          <DetailRow label={t('profile.staffId')} value={user.staff_id || '—'} />
          <DetailRow label={t('common.role')} value={t(`roles.${user.role}`, { defaultValue: user.role.replace('_', ' ') })} />
          <DetailRow label={t('profile.userId')} value={String(user.id)} />
        </dl>
      </div>
    </div>
  );
}

// ── §2 building blocks ───────────────────────────────────────────────

function ProfileSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="bg-white border border-neutral-200 rounded-lg p-6 mb-6" aria-label={title}>
      <h2 className="text-sm font-semibold text-neutral-900 mb-3">{title}</h2>
      <div className="divide-y divide-neutral-100">{children}</div>
    </section>
  );
}

function Row({
  label,
  value,
  action,
  href,
  multiline,
  fallback,
}: {
  label: string;
  value?: React.ReactNode;
  action?: React.ReactNode;
  href?: string;
  multiline?: boolean;
  fallback?: boolean;
}) {
  const empty = value === undefined || value === null || value === '' || value === false;
  return (
    <div className="flex items-start justify-between gap-4 py-2.5">
      <dt className="text-sm text-neutral-500 shrink-0">{label}</dt>
      <dd className={`text-sm font-medium text-neutral-900 ${multiline ? 'whitespace-pre-line text-end' : 'truncate'} ${fallback && empty ? 'text-neutral-400 font-normal' : ''}`}>
        {empty && !action
          ? <span className="text-neutral-400 font-normal">—</span>
          : href && typeof value === 'string'
            ? <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary-600 hover:text-primary-700 hover:underline break-all">{value}</a>
            : action ?? value}
      </dd>
    </div>
  );
}

/** Pull a human-readable message out of a DRF error response. */
function extractErrorDetail(err: unknown): string {
  const data = (err as any)?.response?.data;
  if (!data) return 'Failed to save.';
  if (typeof data.detail === 'string') return data.detail;
  const first = Object.values(data)[0];
  if (Array.isArray(first)) return String(first[0]);
  if (typeof first === 'string') return first;
  return 'Failed to save.';
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function DetailRow({ label, value, href }: { label: string; value: string; href?: string }) {
  return (
    <div className="flex items-center justify-between py-2 border-b border-neutral-100 last:border-0 gap-4">
      <dt className="text-sm text-neutral-500">{label}</dt>
      <dd className="text-sm font-medium text-neutral-900 truncate">
        {href ? (
          <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary-600 hover:text-primary-700 hover:underline break-all">
            {value}
          </a>
        ) : (
          value
        )}
      </dd>
    </div>
  );
}
