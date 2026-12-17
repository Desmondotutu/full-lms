/**
 * Standards API (Phase 4, Sprint 20).
 *
 * The runtime is **stateless from the client's point of view**: there is no
 * session id. A call names the package, and the server resolves the learner's
 * latest attempt for that package. This mirrors SCORM itself — the runtime data
 * model is addressed by name, and the *content* holds no opaque handle it could
 * lose on a reload.
 *
 * Every call has the same shape, because the backend has one dispatcher:
 * `{ call, package, key?, value? } → { result, last_error, error_string }`.
 * Eight separate URLs would spread the CSRF and membership checks across eight
 * places; one keeps them in one.
 *
 * `last_error` is not decoration. SCORM content branches on it: an SCO that
 * receives `101` (element not implemented) is expected to degrade, while `401`
 * (not implemented in this version) is terminal. Every UI surface here has to
 * pass it through rather than collapsing it to a boolean, which is why
 * `RuntimeReply` keeps the numeric code and the prose side by side.
 */
import apiClient from './client';

export type ScormVersion = '1.2' | '2004' | 'cmi5';

/** The eight ADL calls. Passed as `call`, not implied by the URL. */
export type ScormCall =
  | 'Initialize'
  | 'Terminate'
  | 'GetValue'
  | 'SetValue'
  | 'Commit'
  | 'GetLastError'
  | 'GetErrorString'
  | 'GetDiagnostic';

/** AICC's seven — no `GetDiagnostic`, because AICC never had it. */
export type AiccCall =
  | 'Initialize'
  | 'Terminate'
  | 'GetValue'
  | 'SetValue'
  | 'Commit'
  | 'GetLastError'
  | 'GetErrorString';

export interface RuntimeReply {
  /** The call's own answer: `"true"`, a CMI value, or a diagnostic string. */
  result: string;
  /** The numeric SCORM error code, as a string. `"0"` is no error. */
  last_error?: string;
  /** Prose for `last_error`, resolved server-side. */
  error_string?: string;
  /** Only on `GetValue` over AICC. */
  value?: string;
  /** Only on `GetValue` when the answer is state, not data. */
  runtime?: number;
  attempt_number?: number;
  version?: ScormVersion;
  completion_status?: string;
  success_status?: string;
  score_raw?: string | null;
  location?: string;
  total_time?: string;
}

export interface ScormPackage {
  id: number;
  title: string;
  version: string;
  launch_file: string;
  course: number;
}

export interface ToolFile {
  external_id: string;
  name: string;
  mime_type: string;
  size_bytes: number;
  modified_at: string | null;
  owner: string;
  web_url: string;
  /** Video vendors only: `ready` or `processing`. */
  state: string;
}

export interface ToolConnector {
  id: number;
  provider_key: string;
  label: string;
  display_label: string;
  kind: 'document_library' | 'video_library' | 'originality' | 'lti_tool';
  is_authorised: boolean;
  authorised_at: string | null;
  settings: Record<string, unknown>;
  last_used_at: string | null;
  capabilities: string[];
  has_adapter: boolean;
  offerable_kinds: string[];
}

export interface AdapterDescriptor {
  key: string;
  label: string;
  capabilities: string[];
  requires_oauth: boolean;
  is_custom: boolean;
}

/**
 * The three refusals a connector call can produce, kept apart because they need
 * different things from the reader:
 *
 * - **not-authorised** — someone has to complete an OAuth grant. The user has
 *   an action to take, or someone else does.
 * - **not-available** — the connector exists but is not offered on this course.
 *   Nothing to do; showing it as an error would be noise.
 * - **adapter-missing** — the platform is misconfigured. Worth a support ticket,
 *   and completely invisible if collapsed into "unavailable".
 */
export type ConnectorRefusal =
  | {
      kind: 'not-authorised';
      provider: string;
      detail: string;
      remediation: { action: string; provider: string };
    }
  | {
      kind: 'unsupported-capability';
      provider: string;
      detail: string;
      capabilities: string[];
    }
  | { kind: 'adapter-missing'; provider: string; detail: string }
  | { kind: 'not-available' }
  | { kind: 'unknown'; status: number; detail: string };

/** Classify a connector failure. `null` when the failure was not a refusal. */
export function readConnectorRefusal(error: unknown): ConnectorRefusal | null {
  const response = (
    error as { response?: { status?: number; data?: Record<string, unknown> } }
  )?.response;
  if (!response) return null;
  const data = (response.data ?? {}) as Record<string, unknown>;
  const detail = typeof data.detail === 'string' ? data.detail : '';
  const provider = (data.provider as string) ?? '';

  if (response.status === 403 && data.code === 'not_authorised') {
    return {
      kind: 'not-authorised',
      provider,
      detail,
      remediation: (data.remediation ?? { action: 'authorise_account', provider }) as {
        action: string;
        provider: string;
      },
    };
  }
  if (response.status === 400 && data.code === 'capability_unsupported') {
    return {
      kind: 'unsupported-capability',
      provider,
      detail,
      capabilities: (data.capabilities as string[]) ?? [],
    };
  }
  if (response.status === 502) {
    return { kind: 'adapter-missing', provider, detail };
  }
  if (response.status === 404) return { kind: 'not-available' };
  return {
    kind: 'unknown',
    status: response.status ?? 0,
    detail,
  };
}

/**
 * The SCORM error codes content actually branches on, for the player's log.
 *
 * 101 is *not* an error — it means "element not implemented, carry on". The
 * player records it and keeps going; showing it in red trains authors to
 * distrust the console.
 */
export const SCORM_ERRORS: Record<string, { code: string; fatal: boolean }> = {
  '0': { code: 'No error', fatal: false },
  '101': { code: 'General exception', fatal: true },
  '201': { code: 'Invalid argument error', fatal: true },
  '301': { code: 'Not initialized', fatal: true },
  '401': { code: 'Not implemented error', fatal: true },
  '402': { code: 'Element is read only', fatal: false },
  '403': { code: 'Element is write only', fatal: false },
  '404': { code: 'Incorrect data type', fatal: true },
  '405': { code: 'Incorrect value range', fatal: true },
};

export const standardsApi = {
  /**
   * One ADL call. `key` is the **bare** CMI name — `lesson_status`, not
   * `cmi.core.lesson_status` — because the version lives on the package and 1.2
   * and 2004 disagree about which names exist. A client that qualifies the name
   * itself is how a 1.2 SCO ends up asking for a 2004-only key.
   */
  scormCall(
    call: ScormCall,
    packageId: number,
    key?: string,
    value?: string,
  ) {
    return apiClient.post<RuntimeReply>('/standards/scorm/runtime/', {
      call,
      package: packageId,
      key: key ?? '',
      value: value ?? '',
    });
  },

  aiccCall(
    call: AiccCall,
    packageId: number,
    key?: string,
    value?: string,
  ) {
    return apiClient.post<RuntimeReply>('/standards/aicc/runtime/', {
      call,
      package: packageId,
      key: key ?? '',
      value: value ?? '',
    });
  },

  // ── xAPI LRS ────────────────────────────────────────────────────────────
  /**
   * Statements go to the LRS with **no trailing slash**: `/xapi/statements` and
   * `/xapi/statements/` are different URLs, and a client that guesses wrong gets
   * a 404 that looks like a broken server.
   */
  postStatements(statements: unknown[]) {
    return apiClient.post('/standards/xapi/statements', { statements });
  },

  // ── vendor connectors ───────────────────────────────────────────────────
  listConnectors() {
    return apiClient.get<{ results?: ToolConnector[] } & Partial<ToolConnector[]>>(
      '/standards/tools/',
    );
  },

  listAdapters() {
    return apiClient.get<{ results?: AdapterDescriptor[] } & Partial<AdapterDescriptor[]>>(
      '/standards/tools/registry/',
    );
  },

  /**
   * Call one adapter capability.
   *
   * Capabilities are server-declared, so the UI never hard-codes which vendors
   * exist: adding a connector row surfaces here with no frontend change. That is
   * the seam working as intended.
   */
  callTool(key: string, capability: string, args: Record<string, unknown>) {
    return apiClient.post(`/standards/tools/${key}/${capability}/`, args);
  },

  /** Tolerates either a bare list or a DRF page. */
  unwrapList<T>(payload: unknown): T[] {
    if (!payload) return [];
    if (Array.isArray(payload)) return payload as T[];
    const results = (payload as { results?: T[] }).results;
    return results ?? [];
  },
};
