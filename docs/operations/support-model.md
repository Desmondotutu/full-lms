# AviatoLMS Support Model

**Version:** v1.0 (Phase 4 — Production v1 Pilot)
**Date:** 2026-07-18

---

## Support Tiers

### L1 — Tenant Administrator

**Who:** Designated administrator at each tenant institution.
**Scope:** Account management, course setup, enrollment, gradebook, basic troubleshooting.
**Tools:** Django Admin panel (tenant-scoped), knowledge base.

**Responsibilities:**
- User account creation, role assignment, password resets
- Course and offering setup
- Student enrollment management
- Grade viewing and basic reporting
- Common issue triage using knowledge base

**Escalation to L2 when:**
- Platform-level bug suspected (not tenant configuration)
- Data appears corrupted or incorrect
- Feature is broken for all users in the tenant
- Security concern identified

### L2 — Platform Support

**Who:** AviatoLMS support team (staffed during business hours with on-call for P1).
**Scope:** Platform-level investigation, health checks, log review, worker/queue management.
**Tools:** Django Admin (super-admin), health check endpoints, log access, Celery monitoring, Sentry.

**Responsibilities:**
- Investigate tenant-escalated issues
- Run health checks and diagnostics
- Restart workers, clear queues
- File bug reports with reproduction steps
- Manage support ticket lifecycle

**Escalation to L3 when:**
- Root cause requires code change
- Unknown root cause after thorough investigation
- P1/P2 incidents requiring immediate engineering response

### L3 — Engineering

**Who:** Backend, frontend, and SRE engineers.
**Scope:** Root cause analysis, code fixes, patch deployment, incident response.
**Tools:** Full codebase access, CI/CD pipeline, database admin, infrastructure.

**Responsibilities:**
- Root cause analysis for escalated issues
- Code fixes and patch deployment
- On-call P1/P2 incident response
- Post-incident reviews and regression test additions

---

## SLA Response Times

| Severity | Initial Response | Resolution Target | Coverage |
|----------|-----------------|-------------------|----------|
| P1 — Critical | 15 minutes | 4 hours | 24/7 on-call |
| P2 — High | 1 hour | 1 business day | Business hours + on-call |
| P3 — Medium | 4 hours | 5 business days | Business hours |
| P4 — Low | Next business day | Next sprint | Business hours |

---

## Communication Channels

- **Support email:** support@aviatolms.com (creates ticket)
- **Status page:** status.aviatolms.com (tenant-facing)
- **Incident channel:** #incidents (internal Slack/Teams)
- **Knowledge base:** kb.aviatolms.com (tenant self-service)

---

## Hypercare Period

During the 2-week post-cutover hypercare:
- Daily standup with implementation team and tenant administrators
- All issues triaged within 1 hour during business hours
- Engineering on standby for immediate fixes
- Extended to 4 weeks if severity-1 issues persist
