/**
 * Shared AI-refusal vocabulary: where setup/approval live, and the
 * plain-language next step for each backend refusal code. Kept apart
 * from RefusalNotice.tsx so that file only exports the component.
 */

/** AI Infrastructure admin page — where providers/models are configured. */
export const AI_INFRASTRUCTURE_PATH = '/ai';

/** Approval desk — where drafts are approved/published (own drafts included). */
export const AI_OPERATIONS_PATH = '/ai-operations';

/**
 * Plain-language next step for a refusal, keyed by the backend code. The
 * code itself is never rendered; unknown codes get no guidance beyond the
 * detail the server already wrote for a human.
 */
export function refusalGuidanceKey(code: string): string | null {
  switch (code) {
    case 'no_route':
    case 'no_backend':
    case 'backend_misconfigured':
      return 'aiOps.refusal.guidanceNoRoute';
    case 'all_providers_down':
      return 'aiOps.refusal.guidanceProvidersDown';
    case 'budget_exceeded':
      return 'aiOps.refusal.guidanceBudget';
    case 'no_such_offering':
    case 'no_offering':
      return 'aiOps.refusal.guidanceNoOffering';
    case 'invalid_announcement':
    case 'invalid_assessment':
    case 'invalid_structure':
    case 'not_json':
    case 'truncated_json':
    case 'empty_reply':
    case 'missing_keys':
    case 'wrong_count':
    case 'bad_bloom_level':
    case 'bad_difficulty':
      return 'aiOps.refusal.guidanceValidation';
    default:
      return null;
  }
}
