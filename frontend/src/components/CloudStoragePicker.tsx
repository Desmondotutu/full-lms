import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  detectCloudProvider,
  externalContentApi,
  type CloudProvider,
  type CloudProviderId,
} from '@/api/externalContent';
import { useToast } from '@/hooks/useToast';

/**
 * Cloud-storage picker (Blackboard parity C4): attach a Google Drive /
 * OneDrive / Dropbox file link as a course content item (moduleId) or an
 * assignment submission attachment (submissionId).
 *
 * Provider SDKs load only when the server reports the provider configured
 * (env vars set — see .env.example). Unconfigured providers show that
 * state explicitly; no files are ever faked. Pasting a sharing link is
 * always available and is validated server-side against the provider's
 * host allowlist.
 */

declare global {
  interface Window {
    Dropbox?: any;
    gapi?: any;
    google?: any;
    OneDrive?: any;
  }
}

function loadScript(src: string, attrs: Record<string, string> = {}): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${src}"]`);
    if (existing) {
      if (existing.dataset.loaded) resolve();
      else {
        existing.addEventListener('load', () => resolve());
        existing.addEventListener('error', () => reject(new Error(src)));
      }
      return;
    }
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    Object.entries(attrs).forEach(([key, value]) => script.setAttribute(key, value));
    script.onload = () => {
      script.dataset.loaded = '1';
      resolve();
    };
    script.onerror = () => reject(new Error(src));
    document.head.appendChild(script);
  });
}

interface PickedFile {
  name: string;
  url: string;
  mimeType?: string;
}

async function pickWithSdk(provider: CloudProvider): Promise<PickedFile | null> {
  if (provider.id === 'dropbox') {
    await loadScript('https://www.dropbox.com/static/api/2/dropins.js', {
      id: 'dropboxjs',
      'data-app-key': provider.config.app_key ?? '',
    });
    return new Promise((resolve) => {
      window.Dropbox.choose({
        linkType: 'preview',
        multiselect: false,
        success: (files: any[]) =>
          resolve(files[0] ? { name: files[0].name, url: files[0].link } : null),
        cancel: () => resolve(null),
      });
    });
  }
  if (provider.id === 'onedrive') {
    await loadScript('https://js.live.net/v7.2/OneDrive.js');
    return new Promise((resolve, reject) => {
      window.OneDrive.open({
        clientId: provider.config.client_id,
        action: 'share',
        multiSelect: false,
        advanced: { createLinkParameters: { type: 'view', scope: 'anonymous' } },
        success: (response: any) => {
          const file = response?.value?.[0];
          const url = file?.permissions?.[0]?.link?.webUrl ?? file?.webUrl;
          resolve(file && url ? { name: file.name, url, mimeType: file.file?.mimeType } : null);
        },
        cancel: () => resolve(null),
        error: (error: any) => reject(error),
      });
    });
  }
  // Google Drive Picker: OAuth token (GIS) + Picker API.
  await loadScript('https://apis.google.com/js/api.js');
  await loadScript('https://accounts.google.com/gsi/client');
  await new Promise<void>((resolve) => window.gapi.load('picker', () => resolve()));
  const token: string = await new Promise((resolve, reject) => {
    const client = window.google.accounts.oauth2.initTokenClient({
      client_id: provider.config.client_id,
      scope: 'https://www.googleapis.com/auth/drive.readonly',
      callback: (response: any) =>
        response?.access_token ? resolve(response.access_token) : reject(response),
    });
    client.requestAccessToken();
  });
  return new Promise((resolve) => {
    const picker = new window.google.picker.PickerBuilder()
      .addView(window.google.picker.ViewId.DOCS)
      .setOAuthToken(token)
      .setDeveloperKey(provider.config.api_key)
      .setCallback((data: any) => {
        if (data.action === window.google.picker.Action.PICKED && data.docs?.[0]) {
          const doc = data.docs[0];
          resolve({ name: doc.name, url: doc.url, mimeType: doc.mimeType });
        } else if (data.action === window.google.picker.Action.CANCEL) {
          resolve(null);
        }
      })
      .build();
    picker.setVisible(true);
  });
}

export function CloudStoragePicker({
  moduleId,
  submissionId,
  onAttached,
}: {
  moduleId?: number;
  submissionId?: number;
  onAttached?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [pasteUrl, setPasteUrl] = useState('');
  const [pasteName, setPasteName] = useState('');
  const [picking, setPicking] = useState<CloudProviderId | null>(null);

  const providersQuery = useQuery({
    queryKey: ['cloud-providers'],
    queryFn: async () => (await externalContentApi.cloudProviders()).data.providers,
  });
  const providers = providersQuery.data ?? [];

  const attach = useMutation({
    mutationFn: (data: {
      provider: CloudProviderId;
      url: string;
      name?: string;
      mime_type?: string;
    }) =>
      externalContentApi.attachCloud({
        ...data,
        ...(moduleId ? { module_id: moduleId } : { submission_id: submissionId }),
      }),
    onSuccess: () => {
      setPasteUrl('');
      setPasteName('');
      toast(t('cloud.attached', { defaultValue: 'Cloud file attached.' }), 'success');
      onAttached?.();
    },
    onError: (error: unknown) => {
      const detail = (error as any)?.response?.data?.detail;
      toast(
        typeof detail === 'string'
          ? detail
          : t('cloud.attachFailed', { defaultValue: 'Could not attach that file.' }),
        'error',
      );
    },
  });

  const openPicker = async (provider: CloudProvider) => {
    setPicking(provider.id);
    try {
      const picked = await pickWithSdk(provider);
      if (picked) {
        attach.mutate({
          provider: provider.id,
          url: picked.url,
          name: picked.name,
          mime_type: picked.mimeType,
        });
      }
    } catch {
      toast(
        t('cloud.pickerFailed', {
          defaultValue: 'The provider picker could not load; paste a sharing link instead.',
        }),
        'error',
      );
    } finally {
      setPicking(null);
    }
  };

  const detected = detectCloudProvider(pasteUrl.trim());

  return (
    <section className="space-y-3 rounded border border-neutral-200 bg-white p-3">
      <h3 className="text-sm font-semibold text-neutral-900">
        {t('cloud.title', { defaultValue: 'Attach from cloud storage' })}
      </h3>
      {providersQuery.isLoading ? (
        <p className="text-xs text-neutral-500">
          {t('cloud.loading', { defaultValue: 'Loading providers…' })}
        </p>
      ) : (
        <div className="flex flex-wrap gap-2">
          {providers.map((provider) => (
            <div key={provider.id} className="space-y-1">
              <button
                type="button"
                disabled={!provider.configured || picking !== null || attach.isPending}
                onClick={() => openPicker(provider)}
                className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-800 hover:bg-neutral-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {picking === provider.id
                  ? t('cloud.opening', { defaultValue: 'Opening…' })
                  : provider.name}
              </button>
              {!provider.configured ? (
                <p className="max-w-44 text-[11px] text-neutral-500">
                  {t('cloud.notConfigured', {
                    defaultValue:
                      'Not configured — set {{vars}} on the server to enable the picker.',
                    vars: provider.missing_env.join(' + '),
                  })}
                </p>
              ) : null}
            </div>
          ))}
        </div>
      )}

      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!detected) return;
          attach.mutate({
            provider: detected,
            url: pasteUrl.trim(),
            name: pasteName.trim() || undefined,
          });
        }}
      >
        <label className="min-w-0 flex-1 text-xs text-neutral-600">
          {t('cloud.pasteLabel', {
            defaultValue: 'Or paste a Drive / OneDrive / Dropbox sharing link',
          })}
          <input
            value={pasteUrl}
            onChange={(event) => setPasteUrl(event.target.value)}
            placeholder="https://drive.google.com/…"
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('cloud.nameLabel', { defaultValue: 'Name (optional)' })}
          <input
            value={pasteName}
            onChange={(event) => setPasteName(event.target.value)}
            className="mt-1 block rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <button
          type="submit"
          disabled={!detected || attach.isPending}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {t('cloud.attach', { defaultValue: 'Attach' })}
        </button>
      </form>
      {pasteUrl.trim() && !detected ? (
        <p className="text-[11px] text-danger-700">
          {t('cloud.unknownHost', {
            defaultValue: 'That link is not from Google Drive, OneDrive, or Dropbox.',
          })}
        </p>
      ) : null}
    </section>
  );
}
