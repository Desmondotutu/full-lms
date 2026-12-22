/**
 * Cloud-storage picker (C4) + mashups (C10) API.
 *
 * Providers are configured server-side via env vars; the providers
 * endpoint reports which are configured and only ever returns public
 * browser identifiers (picker client id / API key / app key).
 */
import client from './client';
import type { ContentItem } from '@/types/models';

export type CloudProviderId = 'google_drive' | 'onedrive' | 'dropbox';

export interface CloudProvider {
  id: CloudProviderId;
  name: string;
  configured: boolean;
  missing_env: string[];
  config: { client_id?: string; api_key?: string; app_key?: string };
}

export interface CloudAttachment {
  name: string;
  url: string;
  provider: CloudProviderId;
  mime_type: string;
  source: 'cloud';
}

export interface YouTubeResult {
  video_id: string;
  title: string;
  description: string;
  channel_title: string;
  published_at: string | null;
  thumbnail_url: string;
  url: string;
  embed_url: string;
}

export interface OEmbedPreview {
  provider: string;
  url: string;
  title: string;
  author_name: string;
  type: string;
  thumbnail_url: string;
  embed_url: string | null;
}

export const externalContentApi = {
  cloudProviders() {
    return client.get<{ providers: CloudProvider[] }>('/cloud-storage/providers/');
  },
  attachCloud(data: {
    provider: CloudProviderId;
    url: string;
    name?: string;
    mime_type?: string;
    module_id?: number;
    submission_id?: number;
  }) {
    return client.post<ContentItem | { submission: number; attachment: CloudAttachment }>(
      '/cloud-storage/attach/',
      data,
    );
  },
  youtubeSearch(q: string) {
    return client.get<{ configured: boolean; results: YouTubeResult[] }>(
      '/mashups/youtube/search/',
      { params: { q } },
    );
  },
  oembed(url: string) {
    return client.get<OEmbedPreview>('/mashups/oembed/', { params: { url } });
  },
  embed(data: { module_id: number; url: string; title?: string }) {
    return client.post<ContentItem>('/mashups/embed/', data);
  },
};

/** Provider detection mirroring the server host allowlists. */
export function detectCloudProvider(url: string): CloudProviderId | null {
  let host = '';
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return null;
  }
  if (host === 'drive.google.com' || host === 'docs.google.com') return 'google_drive';
  if (host === 'onedrive.live.com' || host === '1drv.ms' || host.endsWith('.sharepoint.com')) {
    return 'onedrive';
  }
  if (host === 'dropbox.com' || host === 'www.dropbox.com' || host === 'dl.dropboxusercontent.com') {
    return 'dropbox';
  }
  return null;
}
