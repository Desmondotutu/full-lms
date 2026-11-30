/**
 * WorkflowAuthoringPanel — Admin Tools › Workflows (T-WF-06/07).
 *
 * The authoring surface for the workflow engine. It exposes the one thing the
 * engine never allowed before: a way to build and change automations without
 * Python.
 *
 * Held to the engine's own rules:
 *  - a template is changed by **publishing a new version**; existing versions
 *    are read-only (the API has no PATCH for a version, by design), so the rules
 *    instantiated from v1 keep evaluating v1 until somebody repoints them;
 *  - a template may only trigger the closed event vocabulary the API returns;
 *  - a live rule is only ever enabled or disabled from here.
 *
 * Loaded on demand and gated server-side to platform_admin / head_of_training /
 * qm — the panel hides itself from roles the API would refuse, but it does not
 * pretend to be the security boundary.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  workflowsApi,
  type WorkflowDefinition,
  type WorkflowEvent,
  type WorkflowExecution,
  type WorkflowRule,
  type WorkflowTemplate,
} from '@/api/workflows';

const inputClass =
  'w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';
const buttonClass =
  'text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-60 transition-colors';
const quietButtonClass =
  'text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-60 transition-colors';

interface Draft {
  name: string;
  description: string;
  department: string;
  events: string[];
  conditions: string;
  actions: string;
}

const EMPTY_DRAFT: Draft = {
  name: '',
  description: '',
  department: '',
  events: [],
  conditions: '[]',
  actions: '[]',
};

const STATUS_STYLE: Record<string, string> = {
  fired: 'bg-green-50 text-green-700',
  conditions_failed: 'bg-amber-50 text-amber-800',
  not_matching: 'bg-neutral-100 text-neutral-600',
};

/** Parse the two JSON textareas into a definition, or say what is wrong. */
function buildDefinition(draft: Draft): { definition: WorkflowDefinition | null; error: string | null } {
  let conditions: unknown;
  let actions: unknown;
  try {
    conditions = JSON.parse(draft.conditions.trim() || '[]');
  } catch {
    return { definition: null, error: 'Conditions must be valid JSON (a list of conditions).' };
  }
  try {
    actions = JSON.parse(draft.actions.trim() || '[]');
  } catch {
    return { definition: null, error: 'Actions must be valid JSON (a list of actions).' };
  }
  if (!Array.isArray(conditions)) {
    return { definition: null, error: 'Conditions must be a JSON list.' };
  }
  if (!Array.isArray(actions)) {
    return { definition: null, error: 'Actions must be a JSON list.' };
  }
  return {
    definition: {
      events: draft.events,
      conditions: conditions as WorkflowDefinition['conditions'],
      actions: actions as WorkflowDefinition['actions'],
    },
    error: null,
  };
}

function DefinitionFields({
  draft,
  onChange,
  events,
  idPrefix,
}: {
  draft: Draft;
  onChange: (next: Draft) => void;
  events: WorkflowEvent[];
  idPrefix: string;
}) {
  const toggleEvent = (key: string) => {
    onChange({
      ...draft,
      events: draft.events.includes(key)
        ? draft.events.filter((e) => e !== key)
        : [...draft.events, key],
    });
  };
  return (
    <div className="space-y-3">
      <fieldset>
        <legend className="text-xs font-semibold text-neutral-700 mb-1">
          Trigger events (a template may only use these)
        </legend>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-56 overflow-y-auto border border-neutral-200 rounded-md p-2">
          {events.map((event) => (
            <label key={event.key} className="flex items-start gap-2 text-xs text-neutral-700">
              <input
                type="checkbox"
                checked={draft.events.includes(event.key)}
                onChange={() => toggleEvent(event.key)}
                className="mt-0.5"
              />
              <span>
                {event.label}
                <span className="block text-[11px] text-neutral-400 font-mono">{event.key}</span>
              </span>
            </label>
          ))}
          {events.length === 0 && (
            <p className="text-xs text-neutral-500">Loading the event vocabulary…</p>
          )}
        </div>
      </fieldset>
      <div>
        <label htmlFor={`${idPrefix}-conditions`} className="block text-xs font-semibold text-neutral-700 mb-1">
          Conditions (JSON list — all must hold)
        </label>
        <textarea
          id={`${idPrefix}-conditions`}
          rows={3}
          value={draft.conditions}
          onChange={(e) => onChange({ ...draft, conditions: e.target.value })}
          className={`${inputClass} font-mono text-xs`}
          spellCheck={false}
        />
      </div>
      <div>
        <label htmlFor={`${idPrefix}-actions`} className="block text-xs font-semibold text-neutral-700 mb-1">
          Actions (JSON list — notify, record_audit, log)
        </label>
        <textarea
          id={`${idPrefix}-actions`}
          rows={3}
          value={draft.actions}
          onChange={(e) => onChange({ ...draft, actions: e.target.value })}
          className={`${inputClass} font-mono text-xs`}
          spellCheck={false}
        />
      </div>
    </div>
  );
}

export function WorkflowAuthoringPanel() {
  const [events, setEvents] = useState<WorkflowEvent[]>([]);
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [template, setTemplate] = useState<WorkflowTemplate | null>(null);
  const [rules, setRules] = useState<WorkflowRule[]>([]);
  const [executions, setExecutions] = useState<WorkflowExecution[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [showCreate, setShowCreate] = useState(false);
  const [createDraft, setCreateDraft] = useState<Draft>(EMPTY_DRAFT);

  const [showVersion, setShowVersion] = useState(false);
  const [versionDraft, setVersionDraft] = useState<Draft>(EMPTY_DRAFT);

  const [ruleName, setRuleName] = useState('');
  const [ruleVersionId, setRuleVersionId] = useState<number | null>(null);

  const loadTemplates = useCallback(async () => {
    const res = await workflowsApi.templates();
    setTemplates(res.data.results);
    return res.data.results;
  }, []);

  const loadDetail = useCallback(async (id: number) => {
    const [detail, ruleRes, execRes] = await Promise.all([
      workflowsApi.template(id),
      workflowsApi.rules({ template: id }),
      workflowsApi.executions({ template: id, limit: 50 }),
    ]);
    setTemplate(detail.data);
    setRules(ruleRes.data.results);
    setExecutions(execRes.data.results);
    // Always follow the selected template's current version: keeping the
    // previous template's version here is how a rule lands on the wrong
    // template.
    setRuleVersionId(detail.data.current_version?.id ?? null);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [eventRes, list] = await Promise.all([workflowsApi.events(), workflowsApi.templates()]);
        if (cancelled) return;
        setEvents(eventRes.data);
        setTemplates(list.data.results);
        if (list.data.results.length > 0) setSelectedId(list.data.results[0].id);
      } catch {
        if (!cancelled) setMessage({ kind: 'err', text: 'Could not load the workflow library.' });
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (selectedId == null) {
      setTemplate(null);
      setRules([]);
      setExecutions([]);
      return;
    }
    loadDetail(selectedId).catch(() =>
      setMessage({ kind: 'err', text: 'Could not load that template.' }),
    );
  }, [selectedId, loadDetail]);

  const currentVersion = template?.current_version ?? null;

  const draftFromVersion = (): Draft => {
    const definition = currentVersion?.definition;
    if (!definition) return EMPTY_DRAFT;
    return {
      name: template?.name ?? '',
      description: template?.description ?? '',
      department: template?.department ?? '',
      events: definition.events ?? [],
      conditions: JSON.stringify(definition.conditions ?? [], null, 2),
      actions: JSON.stringify(definition.actions ?? [], null, 2),
    };
  };

  const refreshAll = async (id: number) => {
    await loadTemplates();
    await loadDetail(id);
  };

  const submitCreate = async () => {
    const { definition, error } = buildDefinition(createDraft);
    if (error) {
      setMessage({ kind: 'err', text: error });
      return;
    }
    if (!createDraft.name.trim()) {
      setMessage({ kind: 'err', text: 'Give the template a name.' });
      return;
    }
    if (!definition || definition.events.length === 0) {
      setMessage({ kind: 'err', text: 'Pick at least one trigger event.' });
      return;
    }
    setBusy(true);
    try {
      const res = await workflowsApi.createTemplate({
        name: createDraft.name.trim(),
        description: createDraft.description,
        department: createDraft.department,
        definition,
      });
      setShowCreate(false);
      setCreateDraft(EMPTY_DRAFT);
      setSelectedId(res.data.id);
      await refreshAll(res.data.id);
      setMessage({ kind: 'ok', text: `Template “${res.data.name}” created at version 1.` });
    } catch (err: any) {
      const detail = err?.response?.data?.definition ?? err?.response?.data?.detail;
      setMessage({ kind: 'err', text: String(detail ?? 'The template could not be created.') });
    } finally {
      setBusy(false);
    }
  };

  const submitVersion = async () => {
    if (!template) return;
    const { definition, error } = buildDefinition(versionDraft);
    if (error) {
      setMessage({ kind: 'err', text: error });
      return;
    }
    if (!definition || definition.events.length === 0) {
      setMessage({ kind: 'err', text: 'Pick at least one trigger event.' });
      return;
    }
    setBusy(true);
    try {
      const res = await workflowsApi.publishVersion(template.id, definition);
      setShowVersion(false);
      await refreshAll(template.id);
      setMessage({
        kind: 'ok',
        text: `Published version ${res.data.version_number}. Rules on earlier versions keep running as they were.`,
      });
    } catch (err: any) {
      const detail = err?.response?.data?.definition ?? err?.response?.data?.detail;
      setMessage({ kind: 'err', text: String(detail ?? 'The version could not be published.') });
    } finally {
      setBusy(false);
    }
  };

  const toggleRule = async (rule: WorkflowRule) => {
    try {
      const res = await workflowsApi.setRuleEnabled(rule.id, !rule.enabled);
      setRules((prev) => prev.map((r) => (r.id === rule.id ? res.data : r)));
      setMessage({
        kind: 'ok',
        text: `Rule “${rule.name}” ${res.data.enabled ? 'enabled' : 'disabled'}.`,
      });
    } catch {
      setMessage({ kind: 'err', text: 'The rule could not be updated.' });
    }
  };

  const addRule = async () => {
    if (!template || ruleVersionId == null) return;
    if (!ruleName.trim()) {
      setMessage({ kind: 'err', text: 'Give the rule a name.' });
      return;
    }
    setBusy(true);
    try {
      await workflowsApi.createRule({ name: ruleName.trim(), version: ruleVersionId });
      setRuleName('');
      await refreshAll(template.id);
      setMessage({ kind: 'ok', text: 'Rule instantiated and enabled.' });
    } catch {
      setMessage({ kind: 'err', text: 'The rule could not be created.' });
    } finally {
      setBusy(false);
    }
  };

  const versions = useMemo(
    () => [...(template?.versions ?? [])].sort((a, b) => b.version_number - a.version_number),
    [template],
  );

  if (loading) {
    return <p className="text-sm text-neutral-500">Loading the workflow library…</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-neutral-900">Workflows</h2>
          <p className="text-sm text-neutral-500 mt-0.5">
            Automations over platform events. Editing a template publishes a new version; rules
            already running keep the version they were built from.
          </p>
        </div>
        <button onClick={() => setShowCreate((v) => !v)} className={buttonClass} aria-expanded={showCreate}>
          + New template
        </button>
      </div>

      {message && (
        <p
          role={message.kind === 'err' ? 'alert' : 'status'}
          className={`text-sm px-3 py-2 rounded-md border ${
            message.kind === 'err'
              ? 'bg-red-50 border-red-200 text-red-700'
              : 'bg-green-50 border-green-200 text-green-700'
          }`}
        >
          {message.text}
        </p>
      )}

      {showCreate && (
        <section className="bg-white border border-neutral-200 rounded-lg p-4 space-y-3">
          <h3 className="text-sm font-semibold text-neutral-800">New template</h3>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label htmlFor="wf-new-name" className="block text-xs font-semibold text-neutral-700 mb-1">
                Name
              </label>
              <input
                id="wf-new-name"
                value={createDraft.name}
                onChange={(e) => setCreateDraft({ ...createDraft, name: e.target.value })}
                className={inputClass}
              />
            </div>
            <div className="sm:col-span-2">
              <label htmlFor="wf-new-desc" className="block text-xs font-semibold text-neutral-700 mb-1">
                Description
              </label>
              <input
                id="wf-new-desc"
                value={createDraft.description}
                onChange={(e) => setCreateDraft({ ...createDraft, description: e.target.value })}
                className={inputClass}
              />
            </div>
          </div>
          <DefinitionFields
            draft={createDraft}
            onChange={setCreateDraft}
            events={events}
            idPrefix="wf-new"
          />
          <div className="flex items-center gap-2">
            <button onClick={submitCreate} disabled={busy} className={buttonClass}>
              Create template
            </button>
            <button onClick={() => setShowCreate(false)} className={quietButtonClass}>
              Cancel
            </button>
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <nav aria-label="Workflow templates" className="lg:col-span-1">
          {templates.length === 0 ? (
            <p className="text-sm text-neutral-500 bg-white border border-neutral-200 rounded-lg p-4">
              No templates yet. Create one to start.
            </p>
          ) : (
            <ul className="space-y-1">
              {templates.map((t) => (
                <li key={t.id}>
                  <button
                    onClick={() => setSelectedId(t.id)}
                    aria-current={selectedId === t.id ? 'true' : undefined}
                    className={`w-full text-start px-3 py-2 rounded-md border transition-colors ${
                      selectedId === t.id
                        ? 'border-primary-300 bg-primary-50'
                        : 'border-neutral-200 bg-white hover:bg-neutral-50'
                    }`}
                  >
                    <span className="block text-sm font-medium text-neutral-900">{t.name}</span>
                    <span className="block text-xs text-neutral-500">
                      v{t.current_version?.version_number ?? '—'} · {t.version_count} version
                      {t.version_count === 1 ? '' : 's'} · {t.rule_count} rule
                      {t.rule_count === 1 ? '' : 's'}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </nav>

        <div className="lg:col-span-2 space-y-4">
          {!template ? (
            <p className="text-sm text-neutral-500 bg-white border border-neutral-200 rounded-lg p-4">
              Select a template to see its versions, rules and recent runs.
            </p>
          ) : (
            <>
              <section className="bg-white border border-neutral-200 rounded-lg p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-neutral-900">{template.name}</h3>
                    <p className="text-xs text-neutral-500">
                      {template.description || 'No description'}
                      {template.author_name ? ` · created by ${template.author_name}` : ''}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => {
                        setVersionDraft(draftFromVersion());
                        setShowVersion((v) => !v);
                      }}
                      className={quietButtonClass}
                      aria-expanded={showVersion}
                    >
                      Publish new version
                    </button>
                  </div>
                </div>

                {currentVersion && (
                  <dl className="grid grid-cols-1 sm:grid-cols-3 gap-2 mt-3 text-xs">
                    <div>
                      <dt className="text-neutral-500">Current version</dt>
                      <dd className="font-medium text-neutral-900">v{currentVersion.version_number}</dd>
                    </div>
                    <div>
                      <dt className="text-neutral-500">Triggers</dt>
                      <dd className="text-neutral-800 font-mono">
                        {(currentVersion.definition.events ?? []).join(', ') || '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-neutral-500">Actions</dt>
                      <dd className="text-neutral-800 font-mono">
                        {(currentVersion.definition.actions ?? [])
                          .map((a) => a.type ?? '?')
                          .join(', ') || '—'}
                      </dd>
                    </div>
                  </dl>
                )}

                {showVersion && (
                  <div className="mt-4 border-t border-neutral-100 pt-3 space-y-3">
                    <p className="text-xs text-neutral-500">
                      This publishes version {(currentVersion?.version_number ?? 0) + 1}. Version
                      {' '}
                      {currentVersion?.version_number ?? '—'} stays on record, and every rule built
                      from it keeps running exactly as it does now.
                    </p>
                    <DefinitionFields
                      draft={versionDraft}
                      onChange={setVersionDraft}
                      events={events}
                      idPrefix="wf-version"
                    />
                    <div className="flex items-center gap-2">
                      <button onClick={submitVersion} disabled={busy} className={buttonClass}>
                        Publish version
                      </button>
                      <button onClick={() => setShowVersion(false)} className={quietButtonClass}>
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </section>

              <section className="bg-white border border-neutral-200 rounded-lg p-4">
                <h3 className="text-sm font-semibold text-neutral-900 mb-2">Version history</h3>
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-neutral-500 text-start">
                      <th className="text-start font-medium py-1">Version</th>
                      <th className="text-start font-medium py-1">Triggers</th>
                      <th className="text-start font-medium py-1">Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {versions.map((v) => (
                      <tr key={v.id} className="border-t border-neutral-100">
                        <td className="py-1.5">
                          v{v.version_number}
                          {v.is_current && (
                            <span className="ms-2 text-[11px] px-1.5 py-0.5 rounded bg-primary-50 text-primary-700">
                              current
                            </span>
                          )}
                        </td>
                        <td className="py-1.5 font-mono text-neutral-700">
                          {(v.definition.events ?? []).join(', ') || '—'}
                        </td>
                        <td className="py-1.5 text-neutral-500">
                          {new Date(v.created_at).toLocaleDateString()}
                          {v.created_by_name ? ` · ${v.created_by_name}` : ''}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>

              <section className="bg-white border border-neutral-200 rounded-lg p-4">
                <h3 className="text-sm font-semibold text-neutral-900 mb-2">Rules</h3>
                {currentVersion && (
                  <div className="flex flex-wrap items-end gap-2 mb-3">
                    <div className="flex-1 min-w-40">
                      <label htmlFor="wf-rule-name" className="block text-xs text-neutral-600 mb-1">
                        New rule name
                      </label>
                      <input
                        id="wf-rule-name"
                        value={ruleName}
                        onChange={(e) => setRuleName(e.target.value)}
                        className={inputClass}
                      />
                    </div>
                    <div>
                      <label htmlFor="wf-rule-version" className="block text-xs text-neutral-600 mb-1">
                        From version
                      </label>
                      <select
                        id="wf-rule-version"
                        value={ruleVersionId ?? currentVersion.id}
                        onChange={(e) => setRuleVersionId(Number(e.target.value))}
                        className={inputClass}
                      >
                        {versions.map((v) => (
                          <option key={v.id} value={v.id}>
                            v{v.version_number}
                            {v.is_current ? ' (current)' : ''}
                          </option>
                        ))}
                      </select>
                    </div>
                    <button onClick={addRule} disabled={busy} className={quietButtonClass}>
                      Instantiate rule
                    </button>
                  </div>
                )}
                {rules.length === 0 ? (
                  <p className="text-xs text-neutral-500">No rules built from this template yet.</p>
                ) : (
                  <ul className="space-y-1.5">
                    {rules.map((rule) => (
                      <li
                        key={rule.id}
                        className="flex items-center justify-between gap-2 border border-neutral-100 rounded-md px-3 py-2"
                      >
                        <div className="min-w-0">
                          <span className="text-sm text-neutral-800">{rule.name}</span>
                          <span className="block text-xs text-neutral-500">
                            v{rule.version_number} · {rule.definition.events.join(', ') || 'no events'}
                            {rule.context_kind ? ` · ${rule.context_kind}` : ''}
                          </span>
                        </div>
                        <label className="flex items-center gap-1.5 text-xs text-neutral-600 shrink-0">
                          <input
                            type="checkbox"
                            checked={rule.enabled}
                            onChange={() => toggleRule(rule)}
                            aria-label={`${rule.enabled ? 'Disable' : 'Enable'} rule ${rule.name}`}
                          />
                          {rule.enabled ? 'Enabled' : 'Disabled'}
                        </label>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="bg-white border border-neutral-200 rounded-lg p-4">
                <h3 className="text-sm font-semibold text-neutral-900 mb-2">Recent runs</h3>
                {executions.length === 0 ? (
                  <p className="text-xs text-neutral-500">
                    No rule has run against this template yet.
                  </p>
                ) : (
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-neutral-500">
                        <th className="text-start font-medium py-1">When</th>
                        <th className="text-start font-medium py-1">Rule</th>
                        <th className="text-start font-medium py-1">Event</th>
                        <th className="text-start font-medium py-1">Outcome</th>
                      </tr>
                    </thead>
                    <tbody>
                      {executions.slice(0, 20).map((execution) => (
                        <tr key={execution.id} className="border-t border-neutral-100">
                          <td className="py-1.5 text-neutral-500">
                            {new Date(execution.created_at).toLocaleString()}
                          </td>
                          <td className="py-1.5 text-neutral-800">{execution.rule_name}</td>
                          <td className="py-1.5 font-mono text-neutral-700">{execution.event_key}</td>
                          <td className="py-1.5">
                            <span
                              className={`px-1.5 py-0.5 rounded ${
                                STATUS_STYLE[execution.status] ?? 'bg-neutral-100 text-neutral-600'
                              }`}
                            >
                              {execution.status.replace('_', ' ')}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
