import { useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, Navigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import apiClient from '@/api/client';

export function Login() {
  const { login, verifyMfa, isAuthenticated, isLoading } = useAuth();
  const { t } = useTranslation();
  const navigate = useNavigate();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  // MFA challenge state
  const [mfaStage, setMfaStage] = useState(false);
  const [mfaCode, setMfaCode] = useState('');
  const [mfaError, setMfaError] = useState('');
  const [mfaLoading, setMfaLoading] = useState(false);

  // Branding (P3 H6): admin-editable name/logo/colour/login text served
  // by /platform-info/; defaults preserve the previous static rendering.
  const [brandName, setBrandName] = useState('AviatoLMS');
  const [brandLogo, setBrandLogo] = useState<string | null>(null);
  const [brandColor, setBrandColor] = useState('');
  const [loginHeading, setLoginHeading] = useState('');
  const [loginText, setLoginText] = useState('');

  // SSO state
  const [ssoAvailable, setSsoAvailable] = useState(false);
  const [ssoLabel, setSsoLabel] = useState('Sign in with SSO');
  const [ssoLoading, setSsoLoading] = useState(false);

  // Arriving from the SSO callback with MFA pending: show the code entry step
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('sso') === 'mfa') {
      setMfaStage(true);
    }
  }, []);

  // Check whether this deployment offers SSO (public endpoint, branding only).
  // Served by /platform-info/ since the tenants→institution rename.
  useEffect(() => {
    apiClient.get('/platform-info/')
      .then((res) => {
        setSsoAvailable(!!res.data?.features?.sso_enabled);
        if (res.data?.features?.sso_label) setSsoLabel(res.data.features.sso_label);
        if (res.data?.organization_name) setBrandName(res.data.organization_name);
        if (res.data?.logo_url) setBrandLogo(res.data.logo_url);
        if (/^#[0-9a-fA-F]{6}$/.test(res.data?.brand_color || '')) {
          setBrandColor(res.data.brand_color);
        }
        if (res.data?.login_heading) setLoginHeading(res.data.login_heading);
        if (res.data?.login_text) setLoginText(res.data.login_text);
      })
      .catch(() => { /* platform-info unavailable — hide the button */ });
  }, []);

  // Already logged in — redirect to dashboard
  if (isAuthenticated) {
    return <Navigate to="/" replace />;
  }

  const handleSso = async () => {
    setSsoLoading(true);
    setError('');
    try {
      const res = await apiClient.get('/auth/sso/begin/', { params: { next: '/' } });
      window.location.href = res.data.redirect_url; // off to the IdP
    } catch (err: any) {
      setError(err?.response?.data?.detail || t('common.error'));
      setSsoLoading(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const { mfaRequired } = await login(email, password);
      if (mfaRequired) {
        setMfaStage(true); // show the code entry step
      } else {
        navigate('/');
      }
    } catch (err: any) {
      // Do not flatten every failure into "bad password": a throttled (429) or
      // unavailable (5xx) server must say so, otherwise a locked-out user is
      // told their credentials are wrong and keeps retrying into the throttle.
      const status = err?.response?.status;
      const detail = err?.response?.data?.detail;
      setError(
        // No response at all (network down) or a 5xx (e.g. the dev proxy's
        // 502 while Django restarts) is a server problem, not a credential
        // problem — saying "invalid password" sends the user retrying
        // correct credentials (28 Dec 2026).
        !status || status >= 500
          ? t('auth.serverUnavailable')
          : status === 429
            ? t('auth.tooManyAttempts')
            : typeof detail === 'string' && detail
              ? detail
              : t('auth.invalidCredentials'),
      );
    } finally {
      setLoading(false);
    }
  };

  const handleMfaSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setMfaError('');
    setMfaLoading(true);
    try {
      await verifyMfa(mfaCode);
      navigate('/');
    } catch (err) {
      const status = (err as any)?.response?.status;
      const data = (err as any)?.response?.data;
      setMfaError(
        !status || status >= 500
          ? t('auth.serverUnavailable')
          : data?.detail || t('auth.mfaInvalidCode'),
      );
    } finally {
      setMfaLoading(false);
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-neutral-500 text-lg animate-pulse">{t('auth.loading')}</div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-neutral-50">
      <div className="w-full max-w-md">
        <div className="bg-white rounded-lg border border-neutral-200 p-8 shadow-sm">
          <div className="text-center mb-8">
            {brandLogo && (
              <img src={brandLogo} alt={`${brandName} logo`}
                onError={() => setBrandLogo(null)}
                className="h-14 mx-auto mb-3 object-contain" />
            )}
            <h1 className="text-2xl font-bold text-primary-700"
              style={brandColor ? { color: brandColor } : undefined}>
              {brandName}
            </h1>
            {loginHeading && !mfaStage && (
              <p className="text-base font-medium text-neutral-700 mt-2">{loginHeading}</p>
            )}
            {loginText && !mfaStage && (
              <p className="text-sm text-neutral-500 mt-1">{loginText}</p>
            )}
            <p className="text-sm text-neutral-500 mt-1">
              {mfaStage ? t('auth.mfaTitle') : t('auth.signInTitle')}
            </p>
          </div>

          {mfaStage && (
            <form onSubmit={handleMfaSubmit} className="space-y-4">
              <p className="text-sm text-neutral-600">
                {t('auth.mfaPrompt')}
              </p>
              <input
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                autoFocus
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                placeholder={t('auth.mfaCodePlaceholder')}
                className="input text-center text-lg tracking-widest"
                required
              />
              {mfaError && (
                <p role="alert" className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-md px-3 py-2">{mfaError}</p>
              )}
              <button
                type="submit"
                disabled={mfaLoading}
                className="w-full py-2 px-4 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50 transition-colors"
                style={brandColor ? { backgroundColor: brandColor } : undefined}
              >
                {mfaLoading ? t('auth.verifying') : t('auth.verify')}
              </button>
            </form>
          )}

          {!mfaStage && (<>
          <div className="text-center mb-8">
          </div>

          {error && (
            <div role="alert" className="mb-4 p-3 rounded-md bg-red-50 border border-red-200 text-sm text-red-700">
              {error}
            </div>
          )}

          {ssoAvailable && (
            <button
              type="button"
              onClick={handleSso}
              disabled={ssoLoading}
              className="w-full mb-4 py-2 px-4 border border-neutral-300 bg-white text-neutral-800 rounded-md text-sm font-medium hover:bg-neutral-50 disabled:opacity-50 transition-colors flex items-center justify-center gap-2"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="3" y="11" width="18" height="11" rx="2" />
                <path d="M7 11V7a5 5 0 0 1 10 0v4" />
              </svg>
              {ssoLoading ? 'Redirecting…' : ssoLabel}
            </button>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="email" className="block text-sm font-medium text-neutral-700 mb-1">
                {t('auth.email')}
              </label>
              <input
                id="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                className="w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent"
                placeholder="you@institution.edu"
              />
            </div>
            <div>
              <label htmlFor="password" className="block text-sm font-medium text-neutral-700 mb-1">
                {t('auth.password')}
              </label>
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className="w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent"
                placeholder="••••••••"
              />
            </div>
            <button
              type="submit"
              disabled={loading}
              className="w-full py-2 px-4 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              style={brandColor ? { backgroundColor: brandColor } : undefined}
            >
              {loading ? t('auth.signingIn') : t('auth.signIn')}
            </button>
          </form>

          {ssoAvailable && (
            <div className="my-4 flex items-center gap-3 text-xs text-neutral-400">
              <span className="flex-1 border-t border-neutral-200" />
              {t('auth.orEmail')}
              <span className="flex-1 border-t border-neutral-200" />
            </div>
          )}

          <div className="mt-4 text-center">
            <Link
              to="/forgot-password"
              className="text-sm text-primary-600 hover:text-primary-700 font-medium"
            >
              {t('auth.forgotPassword')}
            </Link>

            <LanguageSwitcher variant="buttons" />
          </div>
          </>)}
        </div>
      </div>
    </div>
  );
}
