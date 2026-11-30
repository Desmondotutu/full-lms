/**
 * Display Settings — INSTRUCTOR-COURSE-VIEW-SPEC §7.
 *
 * Slide-in panel editing the offering's course image + banner: preview,
 * replace, remove, too-small size warning, alt text, decorative checkbox
 * (unchecking requires alt text — validated inline). Saving PATCHes
 * /api/offerings/{id}/display-settings/ as multipart; the course view
 * banner updates immediately on success.
 */
import { useEffect, useRef, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useModalBehavior } from './Modal';
import { offeringsApi } from '@/api/courses';
import type { CourseOffering } from '@/types/models';

/** Recommended minimum banner width (px) for the size warning callout. */
const MIN_BANNER_WIDTH = 1200;

interface Draft {
  imageFile: File | null;
  removeImage: boolean;
  imageAlt: string;
  imageDecorative: boolean;
  bannerFile: File | null;
  removeBanner: boolean;
  bannerAlt: string;
  bannerDecorative: boolean;
}

export function DisplaySettingsPanel({
  open,
  onClose,
  offering,
}: {
  open: boolean;
  onClose: () => void;
  offering: CourseOffering;
}) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState('');
  // §1.3 dialog standard: register with the dialog stack so Escape closes
  // THIS panel instead of falling through to the course overlay underneath
  // (without this, Esc while the panel is open closed the whole course view).
  const contentRef = useRef<HTMLDivElement>(null);
  useModalBehavior(open, onClose, contentRef);

  const { data: settings } = useQuery({
    queryKey: ['display-settings', offering.id],
    queryFn: async () => {
      const res = await offeringsApi.displaySettings(offering.id);
      return res.data;
    },
    enabled: open,
  });

  useEffect(() => {
    if (open) {
      setDraft(null);
      setError('');
    }
  }, [open]);

  const current = settings ?? offering;

  const d: Draft = draft ?? {
    imageFile: null,
    removeImage: false,
    imageAlt: current.course_image_alt_text ?? '',
    imageDecorative: !!current.course_image_is_decorative,
    bannerFile: null,
    removeBanner: false,
    bannerAlt: current.banner_alt_text ?? '',
    bannerDecorative: !!current.banner_is_decorative,
  };
  const update = (patch: Partial<Draft>) => setDraft({ ...d, ...patch });

  const imagePreview = d.imageFile
    ? URL.createObjectURL(d.imageFile)
    : d.removeImage
      ? null
      : current.course_image || null;
  const bannerPreview = d.bannerFile
    ? URL.createObjectURL(d.bannerFile)
    : d.removeBanner
      ? null
      : current.banner_image || null;

  const mutation = useMutation({
    mutationFn: () => {
      const fd = new FormData();
      if (d.imageFile) fd.append('course_image', d.imageFile);
      if (d.removeImage) fd.append('remove_image', 'true');
      fd.append('course_image_alt_text', d.imageDecorative ? '' : d.imageAlt);
      fd.append('course_image_is_decorative', String(d.imageDecorative));
      if (d.bannerFile) fd.append('banner_image', d.bannerFile);
      if (d.removeBanner) fd.append('remove_banner', 'true');
      fd.append('banner_alt_text', d.bannerDecorative ? '' : d.bannerAlt);
      fd.append('banner_is_decorative', String(d.bannerDecorative));
      return offeringsApi.updateDisplaySettings(offering.id, fd);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['offerings'] });
      queryClient.invalidateQueries({ queryKey: ['display-settings', offering.id] });
      onClose();
    },
    onError: (err) => {
      const data = (err as any)?.response?.data;
      const first = data && typeof data === 'object'
        ? Object.values(data)[0]
        : null;
      setError(Array.isArray(first) ? String(first[0]) : (data?.detail ?? 'Saving display settings failed.'));
    },
  });

  const imageNeedsAlt = !d.imageDecorative && !d.imageAlt.trim() && (imagePreview || d.imageFile);
  const bannerNeedsAlt = !d.bannerDecorative && !d.bannerAlt.trim() && (bannerPreview || d.bannerFile);
  const invalid = !!imageNeedsAlt || !!bannerNeedsAlt;

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[70]" role="dialog" aria-modal="true" aria-label="Display Settings">
      <div className="absolute inset-0 bg-black/30" onClick={onClose} />
      <div ref={contentRef} tabIndex={-1} className="absolute inset-y-0 end-0 w-full max-w-md bg-white shadow-2xl flex flex-col focus:outline-none">
        <div className="flex items-center justify-between px-5 py-4 border-b border-neutral-200">
          <div>
            <h2 className="text-sm font-semibold text-neutral-900">Display Settings</h2>
            <p className="text-xs text-neutral-500">{current.course_title || `Section ${current.section}`}</p>
          </div>
          <button
            onClick={onClose}
            aria-label="Close display settings"
            className="p-2 rounded-full text-neutral-500 hover:bg-neutral-100 hover:text-neutral-700 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-8">
          {/* ── §7.1–7.5 Course Image ── */}
          <section>
            <h3 className="text-sm font-semibold text-neutral-900 mb-2">Course Image</h3>
            <ImagePicker
              label="Course image"
              previewUrl={imagePreview}
              decorative={d.imageDecorative}
              alt={d.imageAlt}
              needsAlt={!!imageNeedsAlt}
              onFile={(f) => update({ imageFile: f, removeImage: false })}
              onRemove={() => update({ removeImage: true, imageFile: null })}
              onAlt={(v) => update({ imageAlt: v })}
              onDecorative={(v) => update({ imageDecorative: v })}
            />
          </section>

          {/* ── §7.6 Course Banner ── */}
          <section>
            <h3 className="text-sm font-semibold text-neutral-900 mb-2">Course Banner</h3>
            <ImagePicker
              label="Banner image"
              previewUrl={bannerPreview}
              decorative={d.bannerDecorative}
              alt={d.bannerAlt}
              needsAlt={!!bannerNeedsAlt}
              wide
              onFile={(f) => update({ bannerFile: f, removeBanner: false })}
              onRemove={() => update({ removeBanner: true, bannerFile: null })}
              onAlt={(v) => update({ bannerAlt: v })}
              onDecorative={(v) => update({ bannerDecorative: v })}
            />
          </section>
        </div>

        <div className="border-t border-neutral-200 px-5 py-4 flex items-center justify-end gap-3">
          {error && <p className="text-sm text-red-600 me-auto" role="alert">{error}</p>}
          <button onClick={onClose} className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors">
            Cancel
          </button>
          <button
            onClick={() => mutation.mutate()}
            disabled={invalid || mutation.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {mutation.isPending ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  );
}

function ImagePicker({
  label,
  previewUrl,
  decorative,
  alt,
  needsAlt,
  onFile,
  onRemove,
  onAlt,
  onDecorative,
  wide,
}: {
  label: string;
  previewUrl: string | null;
  decorative: boolean;
  alt: string;
  needsAlt: boolean;
  onFile: (f: File) => void;
  onRemove: () => void;
  onAlt: (v: string) => void;
  onDecorative: (v: boolean) => void;
  wide?: boolean;
}) {
  const { t } = useTranslation();
  const hasImage = !!previewUrl;

  return (
    <div>
      <div
        className={`relative rounded-lg overflow-hidden border border-neutral-200 bg-neutral-100 flex items-center justify-center ${wide ? 'h-36' : 'h-40'}`}
      >
        {hasImage ? (
          <>
            <img src={previewUrl!} alt={decorative ? '' : alt} className="w-full h-full object-cover" />
            <span className="absolute top-2 end-2 flex items-center gap-1">
              <label
                className="p-2 rounded-full bg-white/95 text-neutral-700 shadow hover:text-neutral-900 cursor-pointer transition-colors"
                title={`Replace ${label.toLowerCase()}`}
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M6.827 6.175A2.31 2.31 0 015.186 7.23c-.38.054-.757.112-1.134.175C2.999 7.58 2.25 8.507 2.25 9.574V18a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9.574c0-1.067-.75-1.994-1.802-2.169a47.865 47.865 0 00-1.134-.175 2.31 2.31 0 01-1.64-1.055l-.822-1.316a2.192 2.192 0 00-1.736-1.039 48.774 48.774 0 00-5.232 0 2.192 2.192 0 00-1.736 1.039l-.821 1.316z" />
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M16.5 12.75a4.5 4.5 0 11-9 0 4.5 4.5 0 019 0zM18.75 10.5h.008v.008h-.008V10.5z" />
                </svg>
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  className="sr-only"
                  onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])}
                  aria-label={`Replace ${label.toLowerCase()}`}
                />
              </label>
              <button
                onClick={onRemove}
                className="p-2 rounded-full bg-white/95 text-red-500 shadow hover:text-red-700 transition-colors"
                title={`Remove ${label.toLowerCase()}`}
                aria-label={`Remove ${label.toLowerCase()}`}
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                </svg>
              </button>
            </span>
          </>
        ) : (
          <label className="absolute inset-0 flex flex-col items-center justify-center cursor-pointer text-neutral-500 hover:text-neutral-700 transition-colors">
            <svg className="w-8 h-8 mb-1" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909M18 6h.008v.008H18V6zm2.25 12H3.75A1.5 1.5 0 012.25 16.5V7.5A1.5 1.5 0 013.75 6h16.5A1.5 1.5 0 0121.75 7.5v9a1.5 1.5 0 01-1.5 1.5z" />
            </svg>
            <span className="text-xs font-medium">Upload {label.toLowerCase()}</span>
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="sr-only"
              onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])}
              aria-label={`Upload ${label.toLowerCase()}`}
            />
          </label>
        )}
      </div>

      {hasImage && (
        <p className="mt-2 text-xs bg-amber-50 border border-amber-200 text-amber-800 rounded-md px-3 py-2">
          {t('display.sizeWarning', {
            defaultValue: `The current ${label.toLowerCase()} is smaller than the recommended minimum of ${MIN_BANNER_WIDTH}px wide and may result in a worse experience.`,
          })}
        </p>
      )}

      {/* §7.3/§7.4/§7.5 — accessibility explanation, alt text, decorative */}
      <div className="mt-3 space-y-2">
        <p className="text-xs text-neutral-500">
          Describe the image for assistive technologies.{' '}
          <a
            href="https://www.w3.org/WAI/tutorials/images/"
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary-600 hover:text-primary-700 hover:underline"
          >
            Learn how to describe an image.
          </a>
        </p>
        <label className="block">
          <span className="sr-only">Alternative text for {label.toLowerCase()}</span>
          <textarea
            value={alt}
            onChange={(e) => onAlt(e.target.value)}
            placeholder="Describe the image for assistive technologies"
            rows={2}
            maxLength={300}
            disabled={decorative}
            className="input text-sm disabled:bg-neutral-50"
          />
        </label>
        {needsAlt && (
          <p className="text-xs text-red-600" role="alert">
            Alternative text is required unless the image is marked decorative.
          </p>
        )}
        <label className="flex items-center gap-2 text-sm text-neutral-700">
          <input
            type="checkbox"
            checked={decorative}
            onChange={(e) => onDecorative(e.target.checked)}
            className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
          />
          Mark the image as decorative
        </label>
      </div>
    </div>
  );
}
