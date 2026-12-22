import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  externalContentApi,
  type OEmbedPreview,
  type YouTubeResult,
} from '@/api/externalContent';
import { useToast } from '@/hooks/useToast';

/**
 * Mashups (Blackboard parity C10): YouTube search-and-embed plus a
 * generic embed-by-URL flow with an oEmbed preview.
 *
 * YouTube search needs YOUTUBE_API_KEY on the server; when it is unset
 * the API returns 503 and this component shows that state — never fake
 * results. Embeds are created as video_embed (YouTube/Vimeo) or link
 * content items in the given module.
 */
export function MashupPicker({
  moduleId,
  onCreated,
}: {
  moduleId: number;
  onCreated?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<YouTubeResult[] | null>(null);
  const [notConfigured, setNotConfigured] = useState<string[] | null>(null);
  const [embedUrl, setEmbedUrl] = useState('');
  const [preview, setPreview] = useState<OEmbedPreview | null>(null);

  const search = useMutation({
    mutationFn: async (q: string) => (await externalContentApi.youtubeSearch(q)).data,
    onSuccess: (data) => {
      setNotConfigured(null);
      setResults(data.results);
    },
    onError: (error: unknown) => {
      const data = (error as any)?.response?.data;
      if ((error as any)?.response?.status === 503) {
        setResults(null);
        setNotConfigured(data?.missing_env ?? ['YOUTUBE_API_KEY']);
      } else {
        toast(
          typeof data?.detail === 'string'
            ? data.detail
            : t('mashup.searchFailed', { defaultValue: 'YouTube search failed.' }),
          'error',
        );
      }
    },
  });

  const loadPreview = useMutation({
    mutationFn: async (url: string) => (await externalContentApi.oembed(url)).data,
    onSuccess: setPreview,
    onError: (error: unknown) => {
      setPreview(null);
      const detail = (error as any)?.response?.data?.detail;
      toast(
        typeof detail === 'string'
          ? detail
          : t('mashup.previewFailed', { defaultValue: 'Could not preview that URL.' }),
        'error',
      );
    },
  });

  const embed = useMutation({
    mutationFn: (data: { url: string; title?: string }) =>
      externalContentApi.embed({ module_id: moduleId, ...data }),
    onSuccess: () => {
      setPreview(null);
      setEmbedUrl('');
      toast(t('mashup.added', { defaultValue: 'Embed added to the module.' }), 'success');
      onCreated?.();
    },
    onError: (error: unknown) => {
      const detail = (error as any)?.response?.data?.detail;
      toast(
        typeof detail === 'string'
          ? detail
          : t('mashup.addFailed', { defaultValue: 'Could not add that embed.' }),
        'error',
      );
    },
  });

  return (
    <section className="space-y-4 rounded border border-neutral-200 bg-white p-3">
      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('mashup.youtubeTitle', { defaultValue: 'Add a YouTube video' })}
        </h3>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (query.trim()) search.mutate(query.trim());
          }}
        >
          <label className="min-w-0 flex-1 text-xs text-neutral-600">
            {t('mashup.searchLabel', { defaultValue: 'Search YouTube' })}
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <button
            type="submit"
            disabled={!query.trim() || search.isPending}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {search.isPending
              ? t('mashup.searching', { defaultValue: 'Searching…' })
              : t('mashup.search', { defaultValue: 'Search' })}
          </button>
        </form>
        {notConfigured ? (
          <p className="rounded bg-amber-50 px-2 py-1.5 text-xs text-amber-800">
            {t('mashup.notConfigured', {
              defaultValue:
                'YouTube search is not configured — set {{vars}} on the server. You can still embed a video by URL below.',
              vars: notConfigured.join(' + '),
            })}
          </p>
        ) : null}
        {results !== null && results.length === 0 ? (
          <p className="text-xs text-neutral-500">
            {t('mashup.noResults', { defaultValue: 'No videos found.' })}
          </p>
        ) : null}
        {results && results.length > 0 ? (
          <ul className="space-y-2">
            {results.map((result) => (
              <li key={result.video_id} className="flex items-start gap-3">
                {result.thumbnail_url ? (
                  <img
                    src={result.thumbnail_url}
                    alt=""
                    className="h-14 w-24 shrink-0 rounded object-cover"
                  />
                ) : null}
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-neutral-800">
                    {result.title}
                  </p>
                  <p className="text-[11px] text-neutral-500">{result.channel_title}</p>
                </div>
                <button
                  type="button"
                  disabled={embed.isPending}
                  onClick={() => embed.mutate({ url: result.url, title: result.title })}
                  className="shrink-0 rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                >
                  {t('mashup.embed', { defaultValue: 'Embed' })}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className="space-y-2 border-t border-neutral-100 pt-3">
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('mashup.genericTitle', { defaultValue: 'Embed from a URL' })}
        </h3>
        <p className="text-[11px] text-neutral-500">
          {t('mashup.genericHint', {
            defaultValue:
              'YouTube, Vimeo, SlideShare, SoundCloud, Spotify, or Flickr links.',
          })}
        </p>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (embedUrl.trim()) loadPreview.mutate(embedUrl.trim());
          }}
        >
          <label className="min-w-0 flex-1 text-xs text-neutral-600">
            {t('mashup.urlLabel', { defaultValue: 'Embed URL' })}
            <input
              value={embedUrl}
              onChange={(event) => setEmbedUrl(event.target.value)}
              placeholder="https://www.youtube.com/watch?v=…"
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <button
            type="submit"
            disabled={!embedUrl.trim() || loadPreview.isPending}
            className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-800 hover:bg-neutral-100 disabled:opacity-50"
          >
            {t('mashup.preview', { defaultValue: 'Preview' })}
          </button>
        </form>
        {preview ? (
          <div className="space-y-2 rounded border border-neutral-200 p-2">
            <p className="text-xs font-medium text-neutral-800">
              {preview.title || preview.url}
              {preview.author_name ? (
                <span className="font-normal text-neutral-500"> — {preview.author_name}</span>
              ) : null}
            </p>
            {preview.embed_url ? (
              <div className="aspect-video w-full overflow-hidden rounded bg-black">
                <iframe
                  src={preview.embed_url}
                  title={preview.title || 'Embedded content'}
                  className="h-full w-full"
                  allow="accelerometer; autoplay; encrypted-media; picture-in-picture"
                  allowFullScreen
                />
              </div>
            ) : preview.thumbnail_url ? (
              <img src={preview.thumbnail_url} alt="" className="max-h-40 rounded" />
            ) : null}
            <button
              type="button"
              disabled={embed.isPending}
              onClick={() =>
                embed.mutate({ url: preview.url, title: preview.title || undefined })
              }
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {t('mashup.addToModule', { defaultValue: 'Add to module' })}
            </button>
          </div>
        ) : null}
      </div>
    </section>
  );
}
