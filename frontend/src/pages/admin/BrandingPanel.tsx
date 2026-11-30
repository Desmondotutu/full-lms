/**
 * BrandingPanel — shows the deployment's branding (ADMIN-TAB-UI-SPEC §3.3).
 *
 * Branding is deployment-level configuration (BRAND_COLOR / THEME_LOGO_URL,
 * read by flexicash.settings) rather than a stored row: this is a single-app
 * installation, so there is no per-organisation theme to edit here. The panel
 * is therefore read-only and reports the WCAG contrast of the live color
 * against white per UI_Design_Spec §4.5.
 */
import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { contrastViolation, contrastRatio, CONTRAST_MINIMUM } from './adminModules';

interface PlatformInfo {
  organization_name: string;
  brand_color: string;
}

export function BrandingPanel() {
  const { data, isLoading } = useQuery({
    queryKey: ['platform-info'],
    queryFn: async () => {
      const res = await apiClient.get<PlatformInfo>('/platform-info/');
      return res.data;
    },
  });

  if (isLoading) {
    return <p className="text-sm text-neutral-500">Loading brand settings…</p>;
  }

  const color = /^#[0-9a-fA-F]{6}$/.test(data?.brand_color || '')
    ? data!.brand_color
    : '#000000';
  const ratio = contrastRatio(color, '#ffffff');
  const violation = contrastViolation(color);

  return (
    <div className="max-w-xl">
      <p className="text-sm text-neutral-500 mb-4">
        Branding is set for the whole deployment through the BRAND_COLOR and
        THEME_LOGO_URL environment variables — there is nothing
        per-organisation to edit here. The color below is what tints the shell,
        buttons, and badges right now (white text is always rendered on top of
        it).
      </p>

      <span className="block text-sm font-medium text-neutral-700 mb-1">
        Brand color
      </span>
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className="w-12 h-10 rounded border border-neutral-200"
          style={{ backgroundColor: color }}
        />
        <code className="text-sm font-mono text-neutral-700">{color}</code>
        <span
          className={`text-xs px-2 py-1 rounded-full ${
            violation
              ? 'bg-red-50 text-red-700'
              : 'bg-green-50 text-green-700'
          }`}
        >
          {violation ? '✕' : '✓'} {ratio.toFixed(2)}:1 vs white (min {CONTRAST_MINIMUM}:1)
        </span>
        <span
          aria-hidden="true"
          className="w-24 h-10 rounded-md flex items-center justify-center text-white text-xs font-semibold border border-neutral-200"
          style={{ backgroundColor: color }}
        >
          Aa
        </span>
      </div>

      {violation && (
        <p className="mt-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">
          {violation}
        </p>
      )}
    </div>
  );
}
