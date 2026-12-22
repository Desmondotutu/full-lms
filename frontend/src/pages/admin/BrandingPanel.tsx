/**
 * BrandingPanel — admin-editable deployment branding (P3 H6).
 *
 * Backed by GET/PATCH /api/admin/branding/ (core_platform.PlatformBranding
 * singleton, seeded from PLATFORM_NAME / BRAND_COLOR / THEME_LOGO_URL env
 * values, which remain the per-field fallback). Saving updates
 * /platform-info/, so the shell and login page pick up the new name,
 * logo, colour and login text immediately. The WCAG contrast gate
 * (UI_Design_Spec §4.5) blocks saving a colour white text cannot sit on.
 */
import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { contrastViolation, contrastRatio, CONTRAST_MINIMUM } from './adminModules';

interface Branding {
  platform_name: string;
  logo_url: string | null;
  has_uploaded_logo: boolean;
  brand_color: string;
  login_heading: string;
  login_text: string;
}

export function BrandingPanel() {
  const queryClient = useQueryClient();
  const [platformName, setPlatformName] = useState('');
  const [brandColor, setBrandColor] = useState('#000000');
  const [loginHeading, setLoginHeading] = useState('');
  const [loginText, setLoginText] = useState('');
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [logoPreview, setLogoPreview] = useState<string | null>(null);
  const [removeLogo, setRemoveLogo] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['admin-branding'],
    queryFn: async () => {
      const res = await apiClient.get<Branding>('/admin/branding/');
      return res.data;
    },
  });

  useEffect(() => {
    if (!data) return;
    setPlatformName(data.platform_name || '');
    setBrandColor(/^#[0-9a-fA-F]{6}$/.test(data.brand_color || '') ? data.brand_color : '#000000');
    setLoginHeading(data.login_heading || '');
    setLoginText(data.login_text || '');
  }, [data]);

  useEffect(() => {
    if (!logoFile) { setLogoPreview(null); return; }
    const url = URL.createObjectURL(logoFile);
    setLogoPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [logoFile]);

  const mutation = useMutation({
    mutationFn: async () => {
      const form = new FormData();
      form.append('platform_name', platformName);
      form.append('brand_color', brandColor);
      form.append('login_heading', loginHeading);
      form.append('login_text', loginText);
      if (logoFile) form.append('logo', logoFile);
      if (removeLogo && !logoFile) form.append('remove_logo', 'true');
      const res = await apiClient.patch<Branding>('/admin/branding/', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      return res.data;
    },
    onSuccess: () => {
      setError(''); setSaved(true); setLogoFile(null); setRemoveLogo(false);
      if (fileRef.current) fileRef.current.value = '';
      queryClient.invalidateQueries({ queryKey: ['admin-branding'] });
      queryClient.invalidateQueries({ queryKey: ['platform-info'] });
      setTimeout(() => setSaved(false), 3000);
    },
    onError: (err: any) => {
      const payload = err?.response?.data;
      const first = payload && typeof payload === 'object'
        ? Object.values(payload).flat()[0] : null;
      setError(typeof first === 'string'
        ? first
        : 'Branding could not be saved. Check the values and try again.');
    },
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading brand settings…</p>;
  }

  const color = /^#[0-9a-fA-F]{6}$/.test(brandColor) ? brandColor : '#000000';
  const ratio = contrastRatio(color, '#ffffff');
  const violation = contrastViolation(color);
  const previewLogo = logoPreview || (!removeLogo ? data?.logo_url : null);

  return (
    <div className="max-w-xl">
      <p className="text-sm text-neutral-500 mb-4">
        Branding for the whole deployment. Changes apply immediately to the
        shell and the login page; blank fields fall back to the deployment
        environment values.
      </p>
      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}
      {saved && (
        <p className="mb-3 text-sm text-green-700 bg-green-50 border border-green-200 rounded-md px-3 py-2" role="status">Branding saved.</p>
      )}

      <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="brand-name">Platform name</label>
      <input id="brand-name" className="input mb-4" value={platformName} maxLength={120}
        onChange={(e) => setPlatformName(e.target.value)} placeholder="AviatoLMS" />

      <span className="block text-sm font-medium text-neutral-700 mb-1">Logo</span>
      <div className="flex items-center gap-3 mb-2">
        {previewLogo ? (
          <img src={previewLogo} alt="Platform logo preview"
            className="h-12 max-w-[160px] object-contain rounded border border-neutral-200 bg-white p-1" />
        ) : (
          <span className="h-12 px-3 flex items-center rounded border border-dashed border-neutral-300 text-xs text-neutral-400">No logo</span>
        )}
        <input ref={fileRef} type="file"
          accept="image/png,image/jpeg,image/gif,image/svg+xml,image/webp"
          aria-label="Upload logo"
          onChange={(e) => { setLogoFile(e.target.files?.[0] ?? null); setRemoveLogo(false); }}
          className="text-sm text-neutral-700" />
      </div>
      {data?.has_uploaded_logo && !logoFile && (
        <label className="flex items-center gap-2 mb-4 text-sm text-neutral-700">
          <input type="checkbox" checked={removeLogo}
            onChange={(e) => setRemoveLogo(e.target.checked)}
            className="rounded border-neutral-300" />
          Remove uploaded logo (fall back to the environment logo)
        </label>
      )}

      <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="brand-color">Brand colour</label>
      <div className="flex items-center gap-3 mb-1">
        <input id="brand-color" type="color" value={color}
          onChange={(e) => setBrandColor(e.target.value)}
          className="w-12 h-10 rounded border border-neutral-200 bg-white cursor-pointer" />
        <input aria-label="Brand colour hex value" className="input w-32 font-mono"
          value={brandColor} maxLength={7}
          onChange={(e) => setBrandColor(e.target.value)} />
        <span className={`text-xs px-2 py-1 rounded-full ${violation ? 'bg-red-50 text-red-700' : 'bg-green-50 text-green-700'}`}>
          {violation ? '✕' : '✓'} {ratio.toFixed(2)}:1 vs white (min {CONTRAST_MINIMUM}:1)
        </span>
        <span aria-hidden="true"
          className="w-24 h-10 rounded-md flex items-center justify-center text-white text-xs font-semibold border border-neutral-200"
          style={{ backgroundColor: color }}>Aa</span>
      </div>
      {violation && (
        <p className="mt-2 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{violation}</p>
      )}

      <label className="block text-sm font-medium text-neutral-700 mb-1 mt-4" htmlFor="login-heading">Login heading</label>
      <input id="login-heading" className="input mb-4" value={loginHeading} maxLength={160}
        onChange={(e) => setLoginHeading(e.target.value)}
        placeholder="Welcome to your training portal" />

      <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="login-text">Login text</label>
      <textarea id="login-text" className="input mb-4" rows={3} value={loginText}
        onChange={(e) => setLoginText(e.target.value)}
        placeholder="Shown under the heading on the sign-in page." />

      <div className="mb-4 rounded-lg border border-neutral-200 bg-neutral-50 p-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-neutral-400 mb-2">Login preview</p>
        <div className="text-center">
          {previewLogo && <img src={previewLogo} alt="" className="h-10 mx-auto mb-2 object-contain" />}
          <p className="text-xl font-bold" style={{ color }}>{platformName || 'AviatoLMS'}</p>
          {loginHeading && <p className="text-sm font-medium text-neutral-700 mt-1">{loginHeading}</p>}
          {loginText && <p className="text-sm text-neutral-500 mt-1">{loginText}</p>}
          <span aria-hidden="true"
            className="inline-block mt-3 px-4 py-2 rounded-md text-white text-sm font-medium"
            style={{ backgroundColor: color }}>Sign in</span>
        </div>
      </div>

      <button type="button" disabled={mutation.isPending || !!violation}
        onClick={() => mutation.mutate()}
        className="px-4 py-2 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50">
        {mutation.isPending ? 'Saving…' : 'Save branding'}
      </button>
    </div>
  );
}
