/**
 * MfaCard — two-factor authentication management in Profile.
 *
 * States:
 *  - disabled → "Enable" flow: setup (QR/secret) → enter code → recovery codes
 *  - enabled  → show remaining recovery codes count + Disable (password-gated)
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface MfaStatus {
  enabled: boolean;
  session_verified: boolean;
  recovery_codes_remaining: number;
}

export function MfaCard() {
  const queryClient = useQueryClient();
  const [setupData, setSetupData] = useState<{ secret: string; otpauth_url: string; qr_data_url: string | null } | null>(null);
  const [code, setCode] = useState('');
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');

  const { data: status } = useQuery({
    queryKey: ['mfa-status'],
    queryFn: async () => {
      const res = await apiClient.get<MfaStatus>('/auth/mfa/status/');
      return res.data;
    },
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['mfa-status'] });

  const setupMutation = useMutation({
    mutationFn: async () => {
      const res = await apiClient.post('/auth/mfa/setup/');
      return res.data as { secret: string; otpauth_url: string; qr_data_url: string | null };
    },
    onSuccess: setSetupData,
    onError: () => setError('Failed to start MFA setup.'),
  });

  const activateMutation = useMutation({
    mutationFn: async (c: string) => {
      const res = await apiClient.post('/auth/mfa/activate/', { code: c });
      return res.data as { recovery_codes: string[] };
    },
    onSuccess: (data) => {
      setRecoveryCodes(data.recovery_codes);
      setSetupData(null);
      setCode('');
      invalidate();
    },
    onError: () => setError('Invalid code. Check your authenticator app.'),
  });

  const disableMutation = useMutation({
    mutationFn: async (pw: string) => {
      await apiClient.post('/auth/mfa/disable/', { password: pw });
    },
    onSuccess: () => {
      setPassword('');
      invalidate();
    },
    onError: () => setError('Incorrect password.'),
  });

  const dismissError = () => {
    if (error) setError('');
  };

  const enabled = status?.enabled ?? false;

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-6 mb-6">
      <div className="flex items-center justify-between mb-1">
        <h3 className="text-sm font-medium text-neutral-700">Two-Factor Authentication</h3>
        {status && (
          <span className={`text-xs px-2 py-0.5 rounded-full ${enabled ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
            {enabled ? 'Enabled' : 'Disabled'}
          </span>
        )}
      </div>
      <p className="text-xs text-neutral-500 mb-4">
        Add an extra layer of security using an authenticator app (Google Authenticator, Microsoft Authenticator, Authy…).
      </p>

      {error && (
        <p className="mb-4 text-sm text-red-600 bg-red-50 border border-red-200 rounded-md px-3 py-2" onClick={dismissError}>{error}</p>
      )}

      {/* Disabled → offer setup */}
      {!enabled && !setupData && !recoveryCodes && (
        <button
          onClick={() => { dismissError(); setupMutation.mutate(); }}
          disabled={setupMutation.isPending}
          className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50"
        >
          {setupMutation.isPending ? 'Preparing…' : 'Enable Two-Factor'}
        </button>
      )}

      {/* Setup in progress → show QR + code entry */}
      {setupData && (
        <div className="space-y-4 max-w-md">
          <div className="flex flex-col sm:flex-row gap-4 items-start">
            {setupData.qr_data_url && (
              <img src={setupData.qr_data_url} alt="QR code for authenticator app" className="w-40 h-40 border border-neutral-200 rounded-md" />
            )}
            <div className="text-sm text-neutral-600">
              <p className="mb-2">Scan with your authenticator app, or enter this key manually:</p>
              <code className="block bg-neutral-50 border border-neutral-200 rounded px-2 py-1 text-xs break-all select-all">
                {setupData.secret}
              </code>
            </div>
          </div>
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Enter the 6-digit code to confirm</label>
            <input
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="123456"
              className="input max-w-[12rem] tracking-widest text-center"
              maxLength={6}
            />
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => { dismissError(); activateMutation.mutate(code); }}
              disabled={activateMutation.isPending || code.trim().length < 6}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
            >
              {activateMutation.isPending ? 'Verifying…' : 'Confirm & Activate'}
            </button>
            <button
              onClick={() => { setSetupData(null); setCode(''); }}
              className="px-4 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Just activated → show recovery codes once */}
      {recoveryCodes && (
        <div className="max-w-md">
          <p className="text-sm text-green-700 bg-green-50 border border-green-200 rounded-md px-3 py-2 mb-3">
            ✓ Two-factor authentication is now active. Save your recovery codes — they are shown only once:
          </p>
          <div className="grid grid-cols-2 gap-2 bg-neutral-50 border border-neutral-200 rounded-md p-3 mb-4">
            {recoveryCodes.map((rc) => (
              <code key={rc} className="text-sm font-mono select-all">{rc}</code>
            ))}
          </div>
          <button
            onClick={() => setRecoveryCodes(null)}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md"
          >
            I've saved them
          </button>
        </div>
      )}

      {/* Enabled → manage */}
      {enabled && !recoveryCodes && (
        <div className="max-w-md space-y-3">
          <p className="text-sm text-neutral-600">
            Recovery codes remaining: <strong>{status?.recovery_codes_remaining ?? 0}</strong>
          </p>
          <div className="flex items-end gap-2">
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Password to disable</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                className="input max-w-xs"
              />
            </div>
            <button
              onClick={() => { dismissError(); disableMutation.mutate(password); }}
              disabled={disableMutation.isPending || !password}
              className="px-4 py-2 text-sm font-medium text-red-600 border border-red-200 hover:bg-red-50 rounded-md disabled:opacity-50"
            >
              {disableMutation.isPending ? 'Disabling…' : 'Disable'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
