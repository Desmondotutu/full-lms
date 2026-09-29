/**
 * SsoCallback — the OAuth2 redirect lands here. This page relays the
 * authorization code + state to the API (POST /api/auth/sso/callback/), so
 * the session cookie is set through the normal authenticated API path, then
 * continues into the app (or the MFA challenge) like a password login.
 */
import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import apiClient from '@/api/client';

export function SsoCallback() {
  const navigate = useNavigate();
  const { fetchUser } = useAuth();
  const [error, setError] = useState('');
  const startedRef = useRef(false);

  useEffect(() => {
    if (startedRef.current) return; // StrictMode double-invoke guard
    startedRef.current = true;

    const params = new URLSearchParams(window.location.search);
    const code = params.get('code') || '';
    const state = params.get('state') || '';
    const idpError = params.get('error');

    if (idpError) {
      setError(`The identity provider rejected the sign-in (${idpError}).`);
      return;
    }
    if (!code || !state) {
      setError('Missing sign-in parameters. Please start again from the login page.');
      return;
    }

    apiClient
      .post('/auth/sso/callback/', { code, state })
      .then((res) => {
        if (res.data?.mfa_required) {
          navigate('/login?sso=mfa', { replace: true });
        } else {
          fetchUser();
          navigate('/', { replace: true });
        }
      })
      .catch((err) => {
        setError(err?.response?.data?.detail || 'Sign-in failed. Please try again.');
      });
  }, [navigate, fetchUser]);

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-neutral-50">
        <div className="w-full max-w-md bg-white rounded-lg border border-red-200 p-8 shadow-sm text-center">
          <h1 className="text-xl font-semibold text-red-700 mb-2">Sign-in failed</h1>
          <p className="text-sm text-neutral-600 mb-6">{error}</p>
          <a href="/login"
             className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors inline-block">
            Back to login
          </a>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-neutral-50">
      <div className="text-neutral-500 text-lg animate-pulse">Signing you in…</div>
    </div>
  );
}
