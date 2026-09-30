import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import apiClient from '@/api/client';
import { MfaCard } from '@/components/MfaCard';
import { PrivacyCard } from '@/components/PrivacyCard';
import { CalendarFeedCard } from '@/components/CalendarFeedCard';
import { NotificationPreferences } from '@/components/NotificationPreferences';

export function Profile() {
  const { user } = useAuth();
  const [editing, setEditing] = useState(false);
  const [firstName, setFirstName] = useState(user?.first_name || '');
  const [lastName, setLastName] = useState(user?.last_name || '');
  const [saved, setSaved] = useState(false);

  const updateMutation = useMutation({
    mutationFn: (data: { first_name: string; last_name: string }) =>
      apiClient.patch('/auth/me/update/', data),
    onSuccess: () => {
      setEditing(false);
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    },
  });

  const startEditing = () => {
    setFirstName(user?.first_name || '');
    setLastName(user?.last_name || '');
    setEditing(true);
  };

  const cancelEditing = () => {
    setFirstName(user?.first_name || '');
    setLastName(user?.last_name || '');
    setEditing(false);
  };

  // ── Change password ───────────────────────────────────────────────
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
      setPwError('New password and confirmation do not match.');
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

  const avatarColor = ['bg-blue-500', 'bg-green-500', 'bg-purple-500', 'bg-amber-500',
    'bg-rose-500', 'bg-teal-500', 'bg-indigo-500', 'bg-pink-500'][user.id % 8];
  const initials = (user.first_name?.charAt(0)?.toUpperCase() || '') +
    (user.last_name?.charAt(0)?.toUpperCase() || '') || '?';

  return (
    <div className="max-w-2xl">
      <h1 className="text-2xl font-bold text-neutral-900 mb-6">Profile</h1>

      {/* Avatar & identity */}
      <div className="bg-white border border-neutral-200 rounded-lg p-6 mb-6">
        <div className="flex items-center gap-4 mb-6">
          <div
            className={`w-16 h-16 rounded-full ${avatarColor} flex items-center justify-center text-white text-xl font-bold shadow-card`}
          >
            {initials}
          </div>
          <div>
            <h2 className="text-lg font-semibold text-neutral-900">
              {user.first_name} {user.last_name}
            </h2>
            <p className="text-sm text-neutral-500">{user.email}</p>
            <span className="pill-primary capitalize mt-1">
              {user.role.replace('_', ' ')}
            </span>
          </div>
        </div>

        {/* Identity — read-only until the user explicitly edits */}
        <div className="border-t border-neutral-100 pt-6">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-sm font-semibold text-neutral-900">Personal Information</h3>
            {!editing && (
              <button
                onClick={startEditing}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded-md hover:bg-primary-100 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
              >
                <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                </svg>
                Edit Profile
              </button>
            )}
          </div>

          {editing ? (
            <>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-4">
                <Field label="First Name">
                  <input
                    className="input"
                    value={firstName}
                    onChange={(e) => setFirstName(e.target.value)}
                    autoFocus
                    aria-label="First Name"
                  />
                </Field>
                <Field label="Last Name">
                  <input
                    className="input"
                    value={lastName}
                    onChange={(e) => setLastName(e.target.value)}
                    aria-label="Last Name"
                  />
                </Field>
              </div>

              <div className="flex items-center gap-3">
                <button
                  onClick={() => updateMutation.mutate({ first_name: firstName, last_name: lastName })}
                  disabled={updateMutation.isPending}
                  className="btn-primary"
                >
                  {updateMutation.isPending ? 'Saving...' : 'Save Changes'}
                </button>
                <button onClick={cancelEditing} disabled={updateMutation.isPending} className="btn-secondary">
                  Cancel
                </button>
                {updateMutation.isError && (
                  <span className="text-sm text-danger-600" role="alert">Failed to save.</span>
                )}
              </div>
            </>
          ) : (
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6">
              <DetailRow label="First Name" value={user.first_name || '—'} />
              <DetailRow label="Last Name" value={user.last_name || '—'} />
            </dl>
          )}
          {saved && !editing && (
            <p className="mt-3 text-sm text-green-600 font-medium" role="status">✓ Changes saved</p>
          )}
        </div>
      </div>

      {/* Calendar subscription */}
      <div className="mb-6">
        <CalendarFeedCard />
      </div>

      {/* Change password */}
      <div className="card p-6 mb-6">
        <h3 className="text-sm font-semibold text-neutral-900 mb-0.5">Change Password</h3>
        <p className="text-xs text-neutral-500 mb-4">
          Minimum 8 characters. Must not be too similar to your email or personal details.
        </p>
        <form onSubmit={handlePasswordSubmit} className="space-y-4 max-w-md">
          <Field label="Current Password">
            <input
              type="password"
              className="input"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </Field>
          <Field label="New Password">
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
          <Field label="Confirm New Password">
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
              ✓ Password changed successfully.
            </p>
          )}

          <button type="submit" disabled={passwordMutation.isPending} className="btn-primary">
            {passwordMutation.isPending ? 'Updating...' : 'Update Password'}
          </button>
        </form>
      </div>

      {/* Two-factor authentication */}
      <NotificationPreferences />
      <MfaCard />
      <PrivacyCard />

      {/* Account info (read-only) */}
      <div className="card p-6">
        <h3 className="text-sm font-semibold text-neutral-900 mb-4">Account Details</h3>
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6">
          <DetailRow label="Email" value={user.email} />
          <DetailRow label="Staff ID" value={user.staff_id || '—'} />
          <DetailRow label="Role" value={user.role.replace('_', ' ')} />
          <DetailRow label="User ID" value={String(user.id)} />
        </dl>
      </div>
    </div>
  );
}

/** Pull a human-readable message out of a DRF error response. */
function extractErrorDetail(err: unknown): string {
  const data = (err as any)?.response?.data;
  if (!data) return 'Failed to change password.';
  if (typeof data.detail === 'string') return data.detail;
  const first = Object.values(data)[0];
  if (Array.isArray(first)) return String(first[0]);
  if (typeof first === 'string') return first;
  return 'Failed to change password.';
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between py-2 border-b border-neutral-100 last:border-0">
      <dt className="text-sm text-neutral-500">{label}</dt>
      <dd className="text-sm font-medium text-neutral-900">{value}</dd>
    </div>
  );
}
