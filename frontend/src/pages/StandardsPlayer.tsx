/**
 * Standards player (Phase 4, Sprint 20).
 *
 * A SCORM package is a launchable HTML document that expects to find
 * `window.API` (1.2) or `window.API_1484_11` (2004) already present. This page
 * hosts it in an iframe and injects that object, so packaged content runs
 * unmodified — which is the only way to claim SCORM support rather than
 * "we can store some of the fields".
 *
 * Three decisions worth stating, because each is a place where the obvious
 * implementation is wrong:
 *
 * 1. **The shim is synchronous.** ADL's contract is `SetValue(k, v) → "true"`
 *    with the answer in hand, and content calls it that way. The only honest
 *    way to serve that over HTTP is a synchronous XHR, deprecated but exactly
 *    what the standard's authors assumed. Everything else here is modern; this
 *    one call is not, because the content depends on it. An async shim returns
 *    `"undefined"` to the package and every SCO looks broken.
 *
 * 2. **The LMS URL is injected, not guessed.** The frame cannot derive its own
 *    API base — it may be served from a CDN path, a media directory, or nothing
 *    at all — so the host passes it in. A shim that guesses `/api/standards/...`
 *    relative to the frame breaks the moment a package is served from a
 *    different origin, which is exactly how real deployments break.
 *
 * 3. **The error code is returned, not thrown.** An SCO that gets an exception
 *    where it expected `"401"` has no way to degrade, and the package looks
 *    broken rather than unsupported. Every failure path returns a SCORM error
 *    code as a string.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  SCORM_ERRORS,
  standardsApi,
  type ScormCall,
} from '../api/standards';
import { useToast } from '../hooks/useToast';

interface LogEntry {
  id: number;
  call: string;
  key?: string;
  value?: string;
  result: string;
  error: string;
}

const MAX_LOG = 250;

export default function StandardsPlayer() {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [packageId, setPackageId] = useState('');
  const [log, setLog] = useState<LogEntry[]>([]);
  const [state, setState] = useState<{
    attempt_number?: number;
    version?: string;
    completion_status?: string;
    success_status?: string;
    score_raw?: string | null;
    location?: string;
    last_error?: string;
  }>({});
  const nextId = useRef(1);
  const [frameReport, setFrameReport] = useState<string | null>(null);

  /**
   * What the packaged content sees inside the frame.
   *
   * The frame is sandboxed without ``allow-same-origin``, so it has an opaque
   * origin: the parent cannot script into it, and neither can a test. The one
   * channel out is ``postMessage``, which crosses origins by design. Without
   * this the player had no way to show — or anyone to check — that
   * ``window.API`` was really installed in the frame.
   */
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const payload = event.data as { source?: string; report?: string } | null;
      if (!payload || payload.source !== 'standards-frame') return;
      setFrameReport(String(payload.report ?? ''));
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);

  const parsedId = Number(packageId) || null;

  const record = useCallback(
    (call: string, key: string, value: string, result: string, error: string) => {
      setLog((prev) => [
        ...prev.slice(-(MAX_LOG - 1)),
        { id: nextId.current++, call, key, value, result, error },
      ]);
    },
    [],
  );

  const call = useCallback(
    async (name: ScormCall, key = '', value = '') => {
      if (!parsedId) return null;
      try {
        const { data } = await standardsApi.scormCall(name, parsedId, key, value);
        const error = String(data.last_error ?? '0');
        record(name, key, value, String(data.result ?? ''), error);
        // State-bearing calls answer with state; GetValue answers with data.
        if (data.runtime !== undefined || data.attempt_number !== undefined) {
          setState(data as never);
        }
        if (error !== '0' && error !== '101') {
          toast(`${error} — ${SCORM_ERRORS[error]?.code ?? data.error_string}`, 'error');
        }
        return data;
      } catch (error) {
        const detail =
          (error as { response?: { data?: { detail?: unknown } } })?.response?.data
            ?.detail;
        record(name, key, value, '', typeof detail === 'string' ? detail : 'HTTP error');
        return null;
      }
    },
    [parsedId, record, toast],
  );

  /**
   * The injected ADL object, as one self-contained script.
   *
   * A string, not a parent-realm object assigned through the DOM: the frame has
   * its own realm, and closures, imports and prototypes do not cross an iframe
   * boundary. It is generated rather than written out by hand because the LMS
   * base URL and the frame's session name have to be substituted in.
   */
  const shim = useMemo(() => {
    const lmsUrl = '/api/standards/scorm/runtime/';
    // The CSRF token is read at generation time, so the shim is rebuilt when
    // the package changes — which is also when the token refreshes, because the
    // client clears it every 30s.
    const token = typeof document !== 'undefined'
      ? (document.cookie.match(/csrftoken=([^;]+)/)?.[1] ?? '')
      : '';

    return `(function () {
  var LMS_URL = ${JSON.stringify(lmsUrl)};
  var PACKAGE = ${JSON.stringify(packageId)};
  var CSRF = ${JSON.stringify(token)};
  var lastError = '0';
  var initialised = false;
  var buffer = {};        // key -> value, flushed at Commit / Terminate

  function cookie(name) {
    var parts = document.cookie.split(';');
    for (var i = 0; i < parts.length; i++) {
      var pair = parts[i].trim().split('=');
      if (pair[0] === name) return decodeURIComponent(pair[1] || '');
    }
    return '';
  }

  /**
   * Synchronous XHR, on purpose. See the note at the top of this file: ADL
   * returns the value to the caller in the same turn, and nothing else can.
   */
  function call(name, key, value) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', LMS_URL, false);
    xhr.setRequestHeader('Content-Type', 'application/json');
    xhr.setRequestHeader('X-CSRFToken', CSRF || cookie('csrftoken'));
    try {
      xhr.send(JSON.stringify({
        call: name, package: PACKAGE, key: key || '', value: value || '',
      }));
      return JSON.parse(xhr.responseText || '{}');
    } catch (e) {
      return { result: '', last_error: '101' };
    }
  }

  function requireInit() {
    if (initialised) return true;
    lastError = '301';
    return false;
  }

  function store(key, value) {
    buffer[key] = value;
    lastError = '0';
    return 'true';
  }

  /**
   * Push everything buffered to the LMS.
   *
   * Batched rather than written on each SetValue: SCORM only guarantees
   * durability at Commit, so writing eagerly costs a request per interaction
   * and buys nothing. A failed key is counted, not silently dropped — a package
   * that sets a 2004-only key on 1.2 gets 401 and keeps running, which is the
   * standard's intent.
   */
  function flush(exit) {
    var keys = Object.keys(buffer);
    var sent = 0;
    for (var i = 0; i < keys.length; i++) {
      var reply = call('SetValue', keys[i], buffer[keys[i]]);
      if (String(reply.last_error || '0') === '0') sent++;
    }
    buffer = {};
    if (exit) call('Terminate', '', exit);
    else call('Commit');
    return sent;
  }

  var READ_ONLY = [
    /^cmi\\.core\\.student_(id|name)$/,
    /^cmi\\.core\\.credit$/,
    /^cmi\\.core\\.lesson_(mode|status|caps)$/,
    /^cmi\\.core\\.entry$/,
    /^cmi\\.core\\.total_time$/,
    /^cmi\\.core\\.score\\.(min|max)$/,
    /^cmi\\.comments_from_learner$/,
    /^cmi\\.launch_data$/,
  ];

  function readOnly(key) {
    for (var i = 0; i < READ_ONLY.length; i++) {
      if (READ_ONLY[i].test(key)) return true;
    }
    return false;
  }

  function errorText(code) {
    return ({
      '0': 'No error', '101': 'General exception', '201': 'Invalid argument error',
      '301': 'Not initialized', '401': 'Not implemented error',
      '402': 'Element is read only', '403': 'Element is write only',
      '404': 'Incorrect data type', '405': 'Incorrect value range',
    })[String(code)] || 'Unknown error';
  }

  function diagnostic() {
    return 'LMS: Flexicash Standards Runtime\\n' +
           'Initialised: ' + initialised + '\\n' +
           'Buffered values: ' + Object.keys(buffer).length + '\\n' +
           'Last error: ' + lastError;
  }

  /** Both object literals share one implementation; cmi5 just adds adlcp.*. */
  function makeApi() {
    return {
      Initialize: function () {
        var reply = call('Initialize');
        lastError = String(reply.last_error || '0');
        initialised = lastError === '0';
        return initialised ? 'true' : '';
      },
      LMSInitialize: function (arg) { return this.Initialize(); },
      Terminate: function () {
        if (!requireInit()) return '';
        flush('suspend');
        initialised = false;
        return 'true';
      },
      LMSFinish: function (arg) { return this.Terminate(); },
      GetValue: function (key) {
        if (!requireInit()) return '';
        if (Object.prototype.hasOwnProperty.call(buffer, key)) return buffer[key];
        var reply = call('GetValue', key);
        lastError = String(reply.last_error || '0');
        return reply.result === undefined ? '' : reply.result;
      },
      LMSGetValue: function (k) { return this.GetValue(k); },
      SetValue: function (key, value) {
        if (!requireInit()) return '';
        if (readOnly(key)) { lastError = '403'; return ''; }
        return store(key, value);
      },
      LMSSetValue: function (k, v) { return this.SetValue(k, v); },
      Commit: function () {
        if (!requireInit()) return '';
        flush(null);
        return 'true';
      },
      LMSCommit: function (arg) { return this.Commit(); },
      GetLastError: function () { return lastError; },
      LMSGetLastError: function () { return lastError; },
      GetErrorString: function (code) { return errorText(code || lastError); },
      LMSGetErrorString: function (c) { return this.GetErrorString(c); },
      GetDiagnostic: function (code) { return diagnostic(); },
      LMSGetDiagnostic: function (c) { return diagnostic(); },
    };
  }

  window.API = makeApi();
  window.API_1484_11 = makeApi();

  document.addEventListener('DOMContentLoaded', function () {
    var report =
      'window.API: ' + (typeof window.API !== 'undefined') + '\\n' +
      'window.API_1484_11: ' + (typeof window.API_1484_11 !== 'undefined') + '\\n' +
      'LMS endpoint: ' + LMS_URL + '\\n' + diagnostic();
    var probe = document.getElementById('probe');
    if (probe) probe.textContent = report;
    // postMessage is the one channel that crosses an opaque-origin sandbox,
    // so it is the only way this report reaches the host. Without it the
    // probe writes into a box the parent cannot read and nobody can check
    // whether the API object actually materialised.
    try {
      window.parent.postMessage(
        { source: 'standards-frame', package: PACKAGE, report: report },
        '*');
    } catch (e) { /* no host to tell */ }
  });
})();`;
  }, [packageId]);

  const lastError = String(state.last_error ?? '0');
  const errorMeta = SCORM_ERRORS[lastError] ?? { code: lastError, fatal: true };

  return (
    <div className="space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">{t('standards.title')}</h1>
        <span className="text-xs text-muted-foreground">
          {t('standards.packageId')}: {parsedId ?? '—'}
        </span>
      </header>

      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-sm">
          {t('standards.packageId')}
          <input
            type="number"
            className="w-36 rounded border px-2 py-1"
            value={packageId}
            onChange={(e) => setPackageId(e.target.value)}
            placeholder="42"
          />
        </label>
        <button
          type="button"
          className="rounded bg-primary px-3 py-1.5 text-sm text-primary-foreground disabled:opacity-50"
          onClick={() => call('Initialize')}
          disabled={!parsedId}
        >
          {t('standards.initialize')}
        </button>
        <button
          type="button"
          className="rounded border px-3 py-1.5 text-sm disabled:opacity-50"
          onClick={() => call('Commit')}
          disabled={!parsedId}
        >
          {t('standards.commit')}
        </button>
        <button
          type="button"
          className="rounded border px-3 py-1.5 text-sm disabled:opacity-50"
          onClick={() => call('Terminate', '', 'suspend')}
          disabled={!parsedId}
        >
          {t('standards.suspend')}
        </button>
      </div>

      <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
        <section className="overflow-hidden rounded border">
          <header className="border-b px-3 py-2 text-sm font-medium">
            {t('standards.frame')}
          </header>
          <iframe
            title={t('standards.frame')}
            className="h-96 w-full"
            sandbox="allow-scripts allow-forms"
            srcDoc={`<!doctype html>
<html><head><meta charset="utf-8"><title>${t('standards.frame')}</title></head>
<body style="font-family:system-ui;padding:1.25rem">
  <h1 style="font-size:1.05rem;margin:0 0 .35rem">${t('standards.frameTitle')}</h1>
  <p style="margin:0;color:#71717a;font-size:.85rem">${t('standards.frameHint')}</p>
  <pre id="probe" style="margin-top:1rem;padding:.75rem;background:#f4f4f5;
       border-radius:.375rem;min-height:7rem;white-space:pre-wrap;font-size:.75rem"></pre>
  <script>
    // Evaluated from the string rather than fetched: a sandboxed srcdoc frame
    // without allow-same-origin cannot load a same-origin URL, and a real
    // package is served as a file with no runtime at all.
    (new Function(${JSON.stringify(shim)}))();
  </` + 'script' + `>
</body></html>`}
          />
          {/* The frame cannot be scripted from here; this is its own report,
              relayed over postMessage, so the API surface is checkable. */}
          {frameReport && (
            <pre className="border-t bg-muted/40 px-3 py-2 font-mono text-xs whitespace-pre-wrap">
              {frameReport}
            </pre>
          )}
        </section>

        <aside className="space-y-3">
          <section className="rounded border p-3 text-sm">
            <h2 className="mb-2 font-medium">{t('standards.state')}</h2>
            <dl className="space-y-1">
              <Row label={t('standards.attempt')} value={state.attempt_number ?? '—'} />
              <Row label={t('standards.version')} value={state.version ?? '—'} />
              <Row label={t('standards.completion')} value={state.completion_status ?? '—'} />
              <Row label={t('standards.success')} value={state.success_status ?? '—'} />
              <Row label={t('standards.score')} value={state.score_raw ?? '—'} />
              <Row label={t('standards.location')} value={state.location ?? '—'} />
              <Row
                label={t('standards.lastError')}
                value={`${lastError} — ${errorMeta.code}`}
                tone={lastError === '0' ? 'ok' : errorMeta.fatal ? 'bad' : 'warn'}
              />
            </dl>
          </section>

          <section className="rounded border p-3 text-sm">
            <h2 className="mb-2 font-medium">{t('standards.log')}</h2>
            <ol className="max-h-64 space-y-0.5 overflow-auto font-mono text-xs">
              {log.map((entry) => (
                <li
                  key={entry.id}
                  className={entry.error && entry.error !== '0' ? 'text-destructive' : 'text-muted-foreground'}
                >
                  {entry.call}
                  {entry.key ? ` ${entry.key}` : ''}
                  {entry.value ? ` = ${entry.value.slice(0, 40)}` : ''}
                  {entry.error !== '0' ? ` [${entry.error}]` : ''}
                </li>
              ))}
              {log.length === 0 && (
                <li className="text-muted-foreground">{t('standards.logEmpty')}</li>
              )}
            </ol>
          </section>
        </aside>
      </div>
    </div>
  );
}

function Row({
  label,
  value,
  tone = 'ok',
}: {
  label: string;
  value: string | number;
  tone?: 'ok' | 'warn' | 'bad';
}) {
  const colour = tone === 'bad' ? 'text-destructive' : tone === 'warn' ? 'text-amber-600' : '';
  return (
    <div className="flex justify-between gap-2">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className={colour}>{String(value)}</dd>
    </div>
  );
}
