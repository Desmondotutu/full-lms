/**
 * PasswordPolicyPanel — ADMIN-TAB-UI-SPEC §3.1 Password Settings + Account
 * Lock Settings, rendered from the REAL policy the backend enforces
 * (Django AUTH_PASSWORD_VALIDATORS + login lockout in accounts.api.views).
 *
 * §4.1 — settings without a backing implementation are not faked: the
 * validators themselves are code-configured, so this page surfaces them
 * read-only with the live lockout policy inline.
 */
import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface PolicyResponse {
  min_length: number;
  validators: Array<{ name: string; summary: string }>;
  lockout: {
    threshold: number;
    window_minutes: number;
    duration_minutes: number;
  };
}

export function PasswordPolicyPanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-password-policy'],
    queryFn: async () => {
      const res = await apiClient.get<PolicyResponse>('/admin/password-policy/');
      return res.data;
    },
  });

  if (isLoading) return <p className="text-sm text-neutral-500">Loading password policy…</p>;

  if (isError || !data) {
    return (
      <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2 max-w-xl" role="alert">
        The password policy could not be loaded.
      </p>
    );
  }

  return (
    <div className="max-w-2xl space-y-6">
      <section className="bg-white border border-neutral-200 rounded-lg p-4">
        <h3 className="text-sm font-semibold text-neutral-900 mb-1">Password rules</h3>
        <p className="text-xs text-neutral-500 mb-3">
          Enforced at every password set/change. Minimum length: {data.min_length} characters.
        </p>
        <ul className="space-y-2">
          {data.validators.map((v) => (
            <li key={v.name} className="flex items-start gap-2 text-sm text-neutral-700">
              <span aria-hidden="true" className="text-green-600 mt-0.5">✓</span>
              <span>{v.summary}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="bg-white border border-neutral-200 rounded-lg p-4">
        <h3 className="text-sm font-semibold text-neutral-900 mb-1">Account lock settings</h3>
        <p className="text-xs text-neutral-500 mb-3">
          Failed sign-in lockout, enforced by the login endpoint. Successful sign-in clears the counter; unlock happens automatically.
        </p>
        <dl className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-xs text-neutral-500">Locks after</dt>
            <dd className="text-sm font-semibold text-neutral-900">{data.lockout.threshold} failed attempts</dd>
          </div>
          <div className="border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-xs text-neutral-500">Failure window</dt>
            <dd className="text-sm font-semibold text-neutral-900">{data.lockout.window_minutes} minutes</dd>
          </div>
          <div className="border border-neutral-100 rounded-md px-3 py-2">
            <dt className="text-xs text-neutral-500">Lock duration</dt>
            <dd className="text-sm font-semibold text-neutral-900">{data.lockout.duration_minutes} minutes</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
