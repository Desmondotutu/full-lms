/**
 * Extract a user-facing message from a failed API call.
 *
 * Django REST Framework returns either `{"detail": "..."}` (non-field
 * errors, 403/404/429) or a field-error map such as
 * `{"email": ["A user with that email already exists."]}` for 400s.
 * Falling back to the axios message only ever produced
 * "Request failed with status code 400", which tells the user nothing
 * about what to fix — so every surface (toast, inline form error) should
 * render this instead.
 */
export function apiErrorMessage(error: unknown, fallback = 'Something went wrong.'): string {
  const err = error as { response?: { data?: unknown }; message?: string };
  const data = err?.response?.data;

  // No HTTP response at all (offline / timeout) — axios' message is the
  // only useful detail available, unless it is the useless status string.
  if (data === undefined || data === null) {
    const msg = err?.message;
    if (msg && !msg.startsWith('Request failed with status code')) return msg;
    return fallback;
  }

  // Plain-text bodies (some proxies / Django debug pages render HTML).
  if (typeof data === 'string') {
    const trimmed = data.trim();
    if (trimmed && !trimmed.startsWith('<')) return trimmed;
    return fallback;
  }

  const parts = collectMessages(data);
  return parts.length ? parts.join('  ') : fallback;
}

/** Turn one DRF payload into readable "field: message" fragments. */
function collectMessages(data: unknown): string[] {
  if (Array.isArray(data)) {
    return data.filter((m): m is string => typeof m === 'string' && m.trim() !== '');
  }
  if (typeof data !== 'object' || data === null) return [];

  const entries = Object.entries(data as Record<string, unknown>);
  const out: string[] = [];
  for (const [key, value] of entries) {
    const messages = Array.isArray(value) ? value : [value];
    const first = messages.find((m): m is string => typeof m === 'string' && m.trim() !== '');
    if (first === undefined) continue;
    // `detail` / `non_field_errors` already read as full sentences.
    const label = key === 'detail' || key === 'non_field_errors' ? '' : key.replace(/_/g, ' ');
    out.push(label ? `${label}: ${first}` : first);
    if (out.length >= 4) {
      const remaining = entries.length - out.length;
      if (remaining > 0) out.push(`(+${remaining} more)`);
      break;
    }
  }
  return out;
}
