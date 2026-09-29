/**
 * LtiLaunchButtons — the "External tools" row for a course offering: a
 * Launch button per deployed tool (plus Deep Linking for staff). Renders
 * nothing when the offering has no tool deployments. Clicking asks the API
 * for a fresh OIDC state, then opens a new tab at the launch endpoint,
 * which completes the signed form_post into the tool.
 */
import { useEffect, useState } from 'react';
import apiClient from '@/api/client';

interface Deployment {
  deployment_id: string;
  tool_name: string;
  deep_linking: boolean;
  tool_active: boolean;
}

export function LtiLaunchButtons({ offeringId, canEdit }: {
  offeringId: number;
  canEdit: boolean;
}) {
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiClient.get<Deployment[]>('/lti/deployments/', { params: { offering: offeringId } })
      .then((res) => { if (!cancelled) setDeployments(res.data); })
      .catch(() => { /* tool list is optional chrome */ });
    return () => { cancelled = true; };
  }, [offeringId]);

  if (deployments.length === 0) return null;

  const launch = async (deployment: Deployment, deepLinking: boolean) => {
    setBusy(deployment.deployment_id);
    try {
      const res = await apiClient.post('/lti/oidc/state/', {
        deployment_id: deployment.deployment_id,
        deep_linking: deepLinking,
      });
      // States are single-use and short-lived: the new tab must consume it
      // immediately via the browser-navigable launch endpoint.
      window.open(`/api/lti/launch/?state=${encodeURIComponent(res.data.state)}`,
                  '_blank', 'noopener');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-3">
      <span className="text-xs font-medium text-neutral-500 uppercase tracking-wide">External tools</span>
      {deployments.map((d) => (
        <span key={d.deployment_id} className="flex items-center gap-1">
          <button
            type="button"
            disabled={busy === d.deployment_id}
            onClick={() => launch(d, false)}
            className="text-xs px-2 py-1 font-medium border border-neutral-300 rounded-md text-neutral-700 hover:bg-neutral-50 disabled:opacity-50 transition-colors"
            title={`Open ${d.tool_name} in a new tab`}
          >
            🚀 {d.tool_name}
          </button>
          {canEdit && d.deep_linking && (
            <button
              type="button"
              disabled={busy === d.deployment_id}
              onClick={() => launch(d, true)}
              className="text-xs px-2 py-1 font-medium border border-primary-200 rounded-md text-primary-700 hover:bg-primary-50 disabled:opacity-50 transition-colors"
              title={`Pick content from ${d.tool_name}`}
            >
              + Add content
            </button>
          )}
        </span>
      ))}
    </div>
  );
}
