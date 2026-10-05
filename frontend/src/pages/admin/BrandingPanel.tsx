/**
 * BrandingPanel — ADMIN-TAB-UI-SPEC §3.3 Brands + §4.6 feedback.
 *
 * Edits the tenant theme color with the WCAG contrast gate from
 * UI_Design_Spec §4.5: a brand that fails contrast cannot be saved, and the
 * failure names the failing pair. On save the shell re-tints immediately
 * (the Header reads tenant brand_color via react-query, so invalidating
 * ['tenant-info'] updates every surface that uses it).
 */
import { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { contrastViolation, contrastRatio, CONTRAST_MINIMUM } from './adminModules';

interface TenantInfo {
  organization_name: string;
  brand_color: string;
}

export function BrandingPanel() {
  const queryClient = useQueryClient();
  const [color, setColor] = useState('');
  const [touched, setTouched] = useState(false);
  const [saved, setSaved] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ['tenant-info'],
    queryFn: async () => {
      const res = await apiClient.get<TenantInfo>('/tenant-info/');
      return res.data;
    },
  });

  useEffect(() => {
    if (data && !touched) setColor(data.brand_color || '#000000');
  }, [data, touched]);

  const violation = color ? contrastViolation(color) : null;

  const saveMutation = useMutation({
    mutationFn: (next: string) =>
      apiClient.patch('/admin/tenants/self/', { brand_color: next }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tenant-info'] });
      setSaved(true);
      setTimeout(() => setSaved(false), 3000);
    },
  });

  if (isLoading) return <p className="text-sm text-neutral-500">Loading brand settings…</p>;

  const ratio = color ? contrastRatio(color, '#ffffff') : null;

  return (
    <div className="max-w-xl">
      <p className="text-sm text-neutral-500 mb-4">
        The brand color tints the shell, buttons, and badges across the platform
        (white text is always rendered on top of it). The default navy is #003366.
      </p>

      <label htmlFor="brand-color" className="block text-sm font-medium text-neutral-700 mb-1">
        Brand color
      </label>
      <div className="flex items-center gap-3">
        <input
          id="brand-color"
          type="color"
          value={/^#[0-9a-fA-F]{6}$/.test(color) ? color : '#000000'}
          onChange={(e) => { setColor(e.target.value); setTouched(true); }}
          className="w-12 h-10 rounded border border-neutral-300 cursor-pointer"
        />
        <input
          type="text"
          value={color}
          onChange={(e) => { setColor(e.target.value); setTouched(true); }}
          placeholder="#003366"
          maxLength={7}
          className="input w-36 font-mono"
          aria-describedby="brand-contrast-note"
        />
        {ratio !== null && (
          <span
            className={`text-xs px-2 py-1 rounded-full ${
              violation
                ? 'bg-red-50 text-red-700'
                : 'bg-green-50 text-green-700'
            }`}
            id="brand-contrast-note"
          >
            {violation ? '✕' : '✓'} {ratio.toFixed(2)}:1 vs white (min {CONTRAST_MINIMUM}:1)
          </span>
        )}
        <span
          aria-hidden="true"
          className="w-24 h-10 rounded-md flex items-center justify-center text-white text-xs font-semibold border border-neutral-200"
          style={{ backgroundColor: /^#[0-9a-fA-F]{6}$/.test(color) ? color : '#000000' }}
        >
          Aa
        </span>
      </div>

      {violation && (
        <p className="mt-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">
          {violation}
        </p>
      )}
      {saved && (
        <p className="mt-3 text-sm text-green-700 bg-green-50 border border-green-200 rounded-md px-3 py-2" role="status">
          ✓ Brand saved — the shell re-tinted immediately.
        </p>
      )}
      {saveMutation.isError && (
        <p className="mt-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">
          {(saveMutation.error as any)?.response?.data?.detail || 'Saving the brand failed. Your previous color is untouched.'}
        </p>
      )}

      <div className="flex items-center gap-3 mt-5 pt-4 border-t border-neutral-200">
        <button
          onClick={() => saveMutation.mutate(color)}
          disabled={!!violation || saveMutation.isPending || !color}
          className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {saveMutation.isPending ? 'Saving…' : 'Save'}
        </button>
        <button
          onClick={() => { setColor(data?.brand_color || '#000000'); setTouched(false); }}
          disabled={saveMutation.isPending}
          className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
