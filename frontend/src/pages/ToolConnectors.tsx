/**
 * Vendor connectors (Phase 4, Sprint 20, task 3).
 *
 * Staff-facing. The page's real job is not listing files — it is refusing
 * well. Three different failures need three different messages, and the single
 * most common way to get this wrong is to render all of them as "unavailable":
 *
 * - **403 not-authorised** — an OAuth grant has not been completed. Somebody has
 *   an action to take, and saying so is the difference between an integration
 *   that looks broken and one that looks pending.
 * - **404 not-available** — the connector exists but is not offered on this
 *   course. Nothing is wrong; showing it as an error trains people to ignore
 *   this page.
 * - **502 adapter-missing** — the platform has an authorised connector with no
 *   adapter behind it. That is a bug here, not with the user, and it is
 *   invisible unless it is named.
 *
 * The connector list is read from the server, and capabilities are declared by
 * the adapters, so this page contains no vendor names of its own.
 *
 * **The desk is course-scoped, and the page has to be too.** The proxy resolves
 * `offering` from the request body and 404s without one — correctly, because
 * vendor access is granted per course section, not institution-wide. An earlier
 * version of this page sent no offering at all, so *every* Browse button
 * returned "not offered on this course" and the four distinct refusals this
 * page exists to distinguish were all unreachable from the only screen that
 * offered them. The picker below is what makes the distinctions observable.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  readConnectorRefusal,
  standardsApi,
  type ConnectorRefusal,
  type ToolConnector,
  type ToolFile,
} from '../api/standards';
import { offeringsApi } from '../api/courses';
import apiClient from '../api/client';
import { unpackList } from '../api/pagination';
import { formatWhen } from '../lib/campusTime';
import { useToast } from '../hooks/useToast';
import { useAuth } from '../hooks/useAuth';

interface BrowseState {
  key: string;
  refusal: ConnectorRefusal | null;
  files: ToolFile[];
  capability: string;
  offeringLabel: string;
}

export default function ToolConnectors() {
  const { t } = useTranslation();
  const { toast } = useToast();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [browse, setBrowse] = useState<BrowseState | null>(null);
  const [offeringId, setOfferingId] = useState('');

  // Only offerings this user could actually browse a vendor library for. An
  // instructor gets their own sections; an institution-wide list would fill the
  // picker with courses that answer 404, which is the same misleading message
  // the missing offering produced.
  const offerings = useQuery({
    queryKey: ['tool-connector-offerings', user?.role, user?.id],
    queryFn: async () => {
      const params: Record<string, string> = { page_size: '200' };
      if (user?.role === 'instructor' || user?.role === 'chief_flight_instructor') {
        params.instructor_id = String(user.id);
      }
      const res = await offeringsApi.list(params);
      return unpackList(res.data);
    },
    staleTime: 60_000,
  });

  // Memoised: a bare `?? []` builds a fresh array every render, which makes the
  // auto-select effect below re-run on every unrelated state change.
  const offeringRows = useMemo(() => offerings.data ?? [], [offerings.data]);
  const offeringLabel = useCallback(
    (id: string) => {
      const row = offeringRows.find((o) => String(o.id) === id);
      if (!row) return '';
      const code = 'course_code' in row ? row.course_code : '';
      return [code, row.section].filter(Boolean).join(' · ');
    },
    [offeringRows],
  );

  // Auto-select when there is exactly one choice, so the single-section case
  // does not present a picker whose only option is already obvious.
  useEffect(() => {
    if (offeringId || offeringRows.length !== 1) return;
    setOfferingId(String(offeringRows[0].id));
  }, [offeringRows, offeringId]);

  // A result belongs to the course it was fetched for. Switching course has to
  // drop it, or the table below reads as the new course's files.
  useEffect(() => {
    setBrowse(null);
  }, [offeringId]);

  const connectors = useQuery({
    queryKey: ['tool-connectors'],
    queryFn: async () =>
      standardsApi.unwrapList<ToolConnector>(
        (await standardsApi.listConnectors()).data,
      ),
  });

  const adapters = useQuery({
    queryKey: ['tool-adapters'],
    queryFn: async () =>
      standardsApi.unwrapList<{
        key: string;
        label: string;
        capabilities: string[];
        requires_oauth: boolean;
        is_custom: boolean;
      }>((await standardsApi.listAdapters()).data),
  });

  // Monday.com is an institution-level connector (not course-scoped like
  // the vendor tools below), so its connection state gets its own panel.
  // The status endpoint is admin-only; a 403 just means this viewer is
  // not an admin, which the panel says instead of failing the page.
  const mondayStatus = useQuery({
    queryKey: ['monday-connector-status'],
    queryFn: async () =>
      (await apiClient.get<MondayStatus>('/connectors/monday/status/')).data,
    retry: false,
    staleTime: 60_000,
  });

  const open = useCallback(
    async (connector: ToolConnector, capability: string) => {
      if (!offeringId) {
        // Guarded in the UI too, but the button and this function must agree:
        // posting no offering is the bug this picker exists to remove.
        toast(t('tools.pickCourseFirst'), 'error');
        return;
      }
      const scope = offeringLabel(offeringId);
      try {
        const { data } = await standardsApi.callTool(
          connector.provider_key,
          capability,
          { offering: Number(offeringId) },
        );
        const files = Array.isArray(data) ? (data as ToolFile[]) : [];
        setBrowse({
          key: connector.provider_key,
          refusal: null,
          files,
          capability,
          offeringLabel: scope,
        });
        // The call stamped `last_used_at` server-side. Without this the card
        // keeps reading "never" until a reload, which looks like the browse
        // did not happen.
        queryClient.invalidateQueries({ queryKey: ['tool-connectors'] });
      } catch (error) {
        const refusal = readConnectorRefusal(error);
        if (refusal?.kind === 'not-authorised') {
          // Expected and not exceptional: the row exists, the grant does not.
          setBrowse({
            key: connector.provider_key,
            refusal,
            files: [],
            capability,
            offeringLabel: scope,
          });
        } else if (refusal) {
          setBrowse({
            key: connector.provider_key,
            refusal,
            files: [],
            capability,
            offeringLabel: scope,
          });
        } else {
          toast(t('tools.browseFailed'), 'error');
        }
      }
    },
    [t, toast, offeringId, offeringLabel, queryClient],
  );

  const rows = connectors.data ?? [];
  const byKey = useMemo(
    () => new Map((adapters.data ?? []).map((a) => [a.key, a])),
    [adapters.data],
  );

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-xl font-semibold">{t('tools.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('tools.subtitle')}</p>
      </header>

      {connectors.isError && (
        <Notice kind="bad" title={t('tools.loadFailed')} body={t('tools.retry')} />
      )}

      <MondayStatusPanel
        status={mondayStatus.data}
        isError={mondayStatus.isError}
        isLoading={mondayStatus.isLoading}
      />

      {/* Vendor access is granted per course section, so the section is part of
          the question, not a detail. Saying so up front is what keeps the 404
          below legible when it does happen. */}
      <div className="flex flex-wrap items-end gap-2 rounded border p-3">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-xs text-muted-foreground">{t('tools.scope')}</span>
          <select
            className="rounded border bg-background px-2 py-1 text-sm"
            value={offeringId}
            onChange={(e) => setOfferingId(e.target.value)}
          >
            <option value="">{t('tools.scopeNone')}</option>
            {offeringRows.map((row) => {
              const code = 'course_code' in row ? row.course_code : '';
              return (
                <option key={row.id} value={String(row.id)}>
                  {[code, row.section].filter(Boolean).join(' · ')}
                </option>
              );
            })}
          </select>
        </label>
        <p className="max-w-md text-xs text-muted-foreground">{t('tools.scopeHint')}</p>
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {rows.map((connector) => {
          const adapter = byKey.get(connector.provider_key);
          const label = adapter?.label ?? connector.display_label;
          const capabilities = adapter?.capabilities ?? connector.capabilities;
          const listCapability =
            capabilities.find((c) => c.startsWith('list_')) ?? capabilities[0];

          return (
            <article key={connector.id} className="rounded border p-3">
              <header className="mb-1 flex items-start justify-between gap-2">
                <div>
                  <h2 className="font-medium">{label}</h2>
                  <p className="font-mono text-xs text-muted-foreground">
                    {connector.provider_key} · {connector.kind}
                  </p>
                </div>
                <StateBadge authorised={connector.is_authorised} />
              </header>

              {!connector.has_adapter && (
                <Notice
                  kind="bad"
                  title={t('tools.noAdapter')}
                  body={t('tools.noAdapterBody')}
                />
              )}

              {connector.is_authorised && (
                <p className="mb-2 text-xs text-muted-foreground">
                  {t('tools.lastUsed')}:{' '}
                  {connector.last_used_at
                    ? formatWhen(connector.last_used_at)
                    : t('tools.never')}
                </p>
              )}

              <ul className="mb-3 flex flex-wrap gap-1">
                {capabilities.map((c) => (
                  <li
                    key={c}
                    className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs"
                  >
                    {c}
                  </li>
                ))}
              </ul>

              <div className="flex flex-wrap gap-2">
                {listCapability && (
                  <button
                    type="button"
                    className="rounded border px-2.5 py-1 text-xs disabled:opacity-50"
                    disabled={!connector.is_authorised || !offeringId}
                    onClick={() => open(connector, listCapability)}
                  >
                    {t('tools.browse')} ({listCapability})
                  </button>
                )}
              </div>

              {!connector.is_authorised && (
                <p className="mt-2 text-xs text-muted-foreground">
                  {t('tools.grantHint')}
                </p>
              )}
            </article>
          );
        })}
      </div>

      {browse && (
        <section className="rounded border p-3">
          <header className="mb-2 flex items-center justify-between">
            <h2 className="font-medium">
              {browse.key} · {browse.capability}
              {browse.offeringLabel && (
                <span className="ml-1 font-normal text-muted-foreground">
                  · {browse.offeringLabel}
                </span>
              )}
            </h2>
            <button
              type="button"
              className="text-xs text-muted-foreground underline"
              onClick={() => setBrowse(null)}
            >
              {t('tools.close')}
            </button>
          </header>

          {browse.refusal && <RefusalNotice refusal={browse.refusal} />}

          {browse.files.length > 0 && (
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr>
                  <th className="py-1">{t('tools.name')}</th>
                  <th className="py-1">{t('tools.type')}</th>
                  <th className="py-1">{t('tools.size')}</th>
                  <th className="py-1">{t('tools.state')}</th>
                  <th className="py-1">{t('tools.owner')}</th>
                </tr>
              </thead>
              <tbody>
                {browse.files.map((file) => (
                  <tr key={file.external_id} className="border-t">
                    <td className="py-1">
                      <a href={file.web_url} className="underline" target="_blank" rel="noreferrer">
                        {file.name}
                      </a>
                    </td>
                    <td className="py-1 font-mono text-xs">{file.mime_type}</td>
                    <td className="py-1">{formatBytes(file.size_bytes)}</td>
                    <td className="py-1">
                      <span
                        className={
                          file.state === 'ready' || !file.state
                            ? 'text-muted-foreground'
                            : 'text-amber-600'
                        }
                      >
                        {file.state || '—'}
                      </span>
                    </td>
                    <td className="py-1 text-xs text-muted-foreground">{file.owner}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {browse.files.length === 0 && !browse.refusal && (
            <p className="text-sm text-muted-foreground">{t('tools.noFiles')}</p>
          )}
        </section>
      )}

      {adapters.data && (
        <section className="rounded border p-3 text-xs">
          <h2 className="mb-1 text-sm font-medium">{t('tools.available')}</h2>
          <ul className="flex flex-wrap gap-2">
            {adapters.data.map((a) => (
              <li key={a.key} className="rounded bg-muted px-2 py-1 font-mono">
                {a.key}
                {a.is_custom && <span className="ml-1 text-amber-600">custom</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function StateBadge({ authorised }: { authorised: boolean }) {
  const { t } = useTranslation();
  return (
    <span
      className={`rounded px-2 py-0.5 text-xs ${
        authorised
          ? 'bg-emerald-100 text-emerald-800'
          : 'bg-muted text-muted-foreground'
      }`}
    >
      {authorised ? t('tools.authorised') : t('tools.notAuthorised')}
    </span>
  );
}

function RefusalNotice({ refusal }: { refusal: ConnectorRefusal }) {
  const { t } = useTranslation();
  switch (refusal.kind) {
    case 'not-authorised':
      return (
        <Notice
          kind="warn"
          title={t('tools.refusal.authorised.title')}
          body={`${t('tools.refusal.authorised.body')} (${refusal.provider})`}
        />
      );
    case 'adapter-missing':
      return (
        <Notice
          kind="bad"
          title={t('tools.refusal.adapter.title')}
          body={`${t('tools.refusal.adapter.body')} (${refusal.provider})`}
        />
      );
    case 'unsupported-capability':
      return (
        <Notice
          kind="warn"
          title={t('tools.refusal.capability.title')}
          body={`${refusal.provider}: ${refusal.capabilities.join(', ')}`}
        />
      );
    case 'not-available':
      return (
        <Notice kind="info" title={t('tools.refusal.unavailable.title')} body={t('tools.refusal.unavailable.body')} />
      );
    default:
      return (
        <Notice
          kind="bad"
          title={t('tools.refusal.unknown.title')}
          body={`${refusal.status} ${refusal.detail}`}
        />
      );
  }
}

function Notice({
  kind,
  title,
  body,
}: {
  kind: 'info' | 'warn' | 'bad';
  title: string;
  body: string;
}) {
  const tone =
    kind === 'bad'
      ? 'border-destructive/40 bg-destructive/5'
      : kind === 'warn'
        ? 'border-amber-500/40 bg-amber-500/5'
        : 'border-border bg-muted/40';
  return (
    <div className={`my-2 rounded border px-3 py-2 text-sm ${tone}`}>
      <p className="font-medium">{title}</p>
      <p className="text-muted-foreground">{body}</p>
    </div>
  );
}

function formatBytes(bytes: number): string {
  if (!bytes) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}
interface MondayStatus {
  system: string;
  state: 'configured' | 'local_fake' | 'not_configured';
  configured: boolean;
  transport: string;
  board_id: string | null;
  webhook_secret_configured: boolean;
  missing_config: string[];
  is_authorised: boolean;
  last_sync_at: string | null;
  last_sync_result: {
    status: string;
    at: string;
    code?: string;
    detail?: string;
    applied?: number;
    skipped?: number;
    errors?: number;
  } | null;
}

function MondayStatusPanel({
  status,
  isError,
  isLoading,
}: {
  status: MondayStatus | undefined;
  isError: boolean;
  isLoading: boolean;
}) {
  if (isLoading) return null;
  if (isError || !status) {
    return (
      <section className="rounded border p-3 text-sm">
        <h2 className="font-medium">Monday.com</h2>
        <p className="text-muted-foreground">
          Connection status is visible to institution admins only.
        </p>
      </section>
    );
  }
  const badge =
    status.state === 'configured'
      ? 'bg-emerald-100 text-emerald-800'
      : status.state === 'local_fake'
        ? 'bg-amber-100 text-amber-800'
        : 'bg-muted text-muted-foreground';
  const label =
    status.state === 'configured'
      ? 'Configured'
      : status.state === 'local_fake'
        ? 'Local fake (tests/demos only)'
        : 'Not configured';
  const last = status.last_sync_result;
  return (
    <section className="rounded border p-3 text-sm">
      <header className="mb-1 flex items-start justify-between gap-2">
        <div>
          <h2 className="font-medium">Monday.com</h2>
          <p className="font-mono text-xs text-muted-foreground">
            monday · {status.transport}
            {status.board_id ? ` · board ${status.board_id}` : ''}
          </p>
        </div>
        <span className={`rounded px-2 py-0.5 text-xs ${badge}`}>{label}</span>
      </header>
      {status.state === 'not_configured' && (
        <p className="text-muted-foreground">
          No Monday data is syncing. Set{' '}
          <span className="font-mono">{status.missing_config.join(', ')}</span>{' '}
          on the server to enable the real transport.
        </p>
      )}
      {status.state === 'local_fake' && (
        <p className="text-muted-foreground">
          Showing the deterministic local fake because
          CONNECTORS_ALLOW_LOCAL_FAKES is on. This is not live Monday data.
        </p>
      )}
      <p className="mt-1 text-xs text-muted-foreground">
        Last sync:{' '}
        {status.last_sync_at ? formatWhen(status.last_sync_at) : 'never'}
        {last
          ? last.status === 'ok'
            ? ` — ok (${last.applied ?? 0} applied, ${last.skipped ?? 0} skipped, ${last.errors ?? 0} errors)`
            : ` — failed${last.code ? ` (${last.code})` : ''}${last.detail ? `: ${last.detail}` : ''}`
          : ''}
        {' · '}Webhook secret:{' '}
        {status.webhook_secret_configured ? 'configured' : 'not configured'}
      </p>
    </section>
  );
}
