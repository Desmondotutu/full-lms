# AviatoLMS Alert Runbook

**Version:** v1.0 (DEC-16)
**Date:** 2026-07-19
**Last Updated:** 2026-07-19
**Owner:** Platform Engineering / SRE

---

## Overview

This runbook defines the alert categories, severity levels, and response procedures for the AviatoLMS multi-tenant Learning Management System. It is designed for on-call engineers and platform operators.

Alerts are routed through Sentry (error events), Prometheus Alertmanager (metric thresholds), and platform health checks. Every alert includes trigger conditions, immediate actions, diagnosis steps, resolution steps, and an escalation path.

---

## Severity Levels

| Severity | Name | Definition | Response SLA | Example |
|----------|------|-----------|-------------|---------|
| **P0** | Critical | Complete platform outage or data loss event | 5 minutes | Database is down for all tenants, tenant isolation breach |
| **P1** | Urgent | Core feature unavailable for all tenants or significant degradation | 15 minutes | Assessment module down during active exam window, auth failure for all users |
| **P2** | High | Feature degraded for subset of tenants or non-critical feature broken | 1 hour | Celery queue backlog > 500 tasks, audio transcode failure rate > 10% |
| **P3** | Medium | Non-critical issue, workaround exists | Next business day | Disk usage > 80%, slow query alert, single tenant backup failure |
| **P4** | Low | Cosmetic or informational | Next sprint | Deprecation warning spike, non-critical 4xx errors, expired session cleanup |

---

## Escalation Path

```
Alert fires → PagerDuty / Slack #alerts channel

P3/P4: On-call engineer acknowledges within SLA
  → Investigate within business hours
  → If unresolved at EOD, escalate to P2

P2: On-call engineer responds within 1 hour
  → Diagnose, fix, or mitigate
  → If > 2 hours without resolution, escalate to Platform Lead

P1: On-call engineer responds within 15 minutes
  → Incident Commander role activated
  → Notify #incidents channel
  → If > 1 hour without mitigation, escalate to Engineering Manager

P0: All-hands response
  → IC + Platform Lead + Engineering Manager activated immediately
  → Follow DR runbook (core_platform/dr_runbook.py)
  → Status page updated within 15 minutes
  → Executive communication initiated

On-Call Rotation:
  Primary: [TBD — assign in PagerDuty]
  Secondary: [TBD]
  Escalation: Platform Lead → Engineering Manager → CTO
```

---

## Alert Catalog

### ALERT-01: High HTTP Error Rate

**Severity:** P2 (may escalate to P1 if > 5%)

**Trigger:**
- Prometheus: `rate(http_requests_total{status=~"5.."}[5m]) / rate(http_requests_total[5m]) > 0.01`
- Sentry: Spike in `django.request` ERROR events per minute

**Immediate action:**
1. Check `/health/` endpoint — is the platform healthy overall?
2. Check Sentry for the most frequent exception type and traceback.
3. Check if the error rate is concentrated on a single endpoint or tenant.

**Diagnosis steps:**
1. Examine Sentry event stream — filter by `level:error` and group by exception type.
2. Check Datadog/CloudWatch logs for the correlation IDs of failed requests.
3. Query Prometheus for individual endpoint error rates:
   ```
   rate(http_requests_total{status=~"5.."}[5m]) by (path)
   ```
4. Check recent deployments — did a new release coincide with the spike?
5. Check database connection pool: `SELECT count(*) FROM pg_stat_activity WHERE state='active'`

**Resolution steps:**
- If single endpoint: investigate view/task logic, check for recent migrations.
- If database error: see ALERT-08 (DB connection pool exhaustion).
- If memory exhaustion: restart workers, increase instance size.
- If third-party dependency (AI, storage): see ALERT-09, ALERT-11.

**Escalation path:**
- P2 unresolved within 2 hours → Platform Lead.
- If error rate > 5% for > 15 minutes → escalate to P1.

**Runbook references:** [Incident Playbook 1](incident-playbooks.md), [Incident Playbook 3](incident-playbooks.md)

---

### ALERT-02: Elevated Request Latency

**Severity:** P2 (may escalate to P1 if p95 > 5s)

**Trigger:**
- Prometheus: `histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m])) > 3`
- Synthetic check: login / course access / assessment start > 5s p95

**Immediate action:**
1. Check `/health/` for component status.
2. Identify which endpoint(s) are slow:
   ```
   histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m])) by (path)
   ```
3. Check resource utilization: CPU, memory, DB connections.

**Diagnosis steps:**
1. Check Celery queue length — backed-up tasks may be consuming DB connections.
2. Check Redis latency: `redis-cli --latency`
3. Check for N+1 queries: enable `django.db.backends` logging at DEBUG level temporarily.
4. Check S3/Supabase storage latency if endpoints involve file operations.

**Resolution steps:**
- Celery backlog: scale up workers, check for stuck tasks.
- N+1 queries: add `select_related`/`prefetch_related`, add query-count alerting.
- DB connection pool exhausted: see ALERT-08.
- Storage latency: check S3 metrics, verify network routes.

**Escalation path:**
- P2 unresolved within 2 hours → Platform Lead.
- If p95 > 10s → escalate to P1.

**Runbook references:** [Incident Playbook 1](incident-playbooks.md), [Incident Playbook 3](incident-playbooks.md)

---

### ALERT-03: Database Connection Pool Exhaustion

**Severity:** P1

**Trigger:**
- Prometheus: `db_connections_active` gauge approaches connection limit (default: 100 for Neon free tier).
- Django error: `remaining connection slots are reserved for superusers`
- Health check: database component unhealthy.

**Immediate action:**
1. Confirm via health check or direct query:
   ```sql
   SELECT count(*) FROM pg_stat_activity;
   ```
2. Identify connection sources:
   ```sql
   SELECT application_name, count(*) FROM pg_stat_activity GROUP BY application_name;
   ```
3. If critically low on slots, kill idle connections (with caution).

**Diagnosis steps:**
1. Check if a Celery worker pool is consuming excess connections.
2. Check if database connection settings (`CONN_MAX_AGE`, pool limits) are correct.
3. Are there any long-running queries blocking others?
   ```sql
   SELECT pid, now() - pg_stat_activity.query_start AS duration, query
   FROM pg_stat_activity
   WHERE state != 'idle' ORDER BY duration DESC;
   ```

**Resolution steps:**
- Reduce `CELERY_WORKER_CONCURRENCY` temporarily.
- Reduce `CONN_MAX_AGE` to release connections faster.
- Kill idle connections: `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state = 'idle' AND ...;`
- Scale database (upgrade Neon plan, increase max connections).
- If persistent: implement connection pooling via PgBouncer.

**Escalation path:**
- If database is unresponsive → P0, initiate DR (see `core_platform/dr_runbook.py`).

**Runbook references:** [Incident Playbook 1](incident-playbooks.md), [DR Runbook](../core_platform/dr_runbook.py)

---

### ALERT-04: Celery Queue Backlog

**Severity:** P2 (may escalate to P1 if > 500 tasks queued for > 10 minutes)

**Trigger:**
- Prometheus: `rate(celery_tasks_total{status="failure"}[5m]) / rate(celery_tasks_total[5m]) > 0.1`
- Manual inspection: `celery -A flexicash inspect active` shows excessive active tasks.
- Task latency: `celery_task_duration_seconds` p95 exceeds thresholds.

**Immediate action:**
1. Check Celery worker status:
   ```bash
   celery -A flexicash inspect active_queues
   celery -A flexicash inspect active
   ```
2. Check Redis memory usage: `redis-cli INFO memory`
3. Identify stuck or slow task types:
   ```
   rate(celery_task_duration_seconds_bucket[5m]) by (task_name)
   ```

**Diagnosis steps:**
1. Are workers running? `celery -A flexicash inspect stats`
2. Are there tasks in a retry loop? Check task logs for repeated failure/retry patterns.
3. Is Redis the bottleneck? Check Redis CPU, memory, and connection count.
4. Are tasks failing silently? Check Sentry for unhandled exceptions in Celery tasks.

**Resolution steps:**
- Restart Celery workers: `docker compose restart celery_worker`
- Purge stuck queue (emergency): `celery -A flexicash purge -Q <queue_name>`
- Scale workers: increase worker count or instance size.
- If a specific task type is slow: disable it temporarily, investigate root cause.

**Escalation path:**
- If queue > 1000 tasks for > 30 minutes → P1.
- If assessment autosave tasks are backed up during exam → immediate P1.

**Runbook references:** [Runbook - Celery Worker Management](runbook.md), [Incident Playbook 3](incident-playbooks.md)

---

### ALERT-05: Disk Space Low

**Severity:** P3 (escalates to P2 if > 90%, P1 if > 95%)

**Trigger:**
- Host-level check: disk usage on `/backups`, `/media`, `/tmp` exceeds thresholds.
- Backup failure caused by disk full.

**Immediate action:**
1. Check disk usage:
   ```bash
   df -h /app/backups /app/media /tmp
   ```
2. Identify largest directories:
   ```bash
   du -sh /app/backups/* | sort -rh | head -10
   du -sh /app/media/* | sort -rh | head -10
   ```

**Diagnosis steps:**
1. Are old backups accumulating? Check retention policy enforcement.
2. Are audio temp files not being cleaned up? Check `AUDIO_CLEANUP_DAYS` and the cleanup task.
3. Are media uploads unusually large? Check for large file uploads in the last 24h.

**Resolution steps:**
- Run backup cleanup: remove backups older than retention period.
- Run audio cleanup: `python manage.py cleanup_temp_files`
- Increase disk size or move backups to cold storage (S3 Glacier).
- If media disk is full: check S3 bucket, verify files are stored there, not locally.

**Escalation path:**
- If > 95% and critical processes failing → P1.

---

### ALERT-06: Audio Transcode Failures

**Severity:** P2

**Trigger:**
- Prometheus: `rate(audio_uploads_total{status="failure"}[15m]) / rate(audio_uploads_total[15m]) > 0.1`
- Sentry: exception related to `ffmpeg`, `transcode`, or `audio` modules.
- User reports: audio uploads fail or produce corrupted output.

**Immediate action:**
1. Check if `ffmpeg` is installed and accessible on worker nodes:
   ```bash
   which ffmpeg && ffmpeg -version
   ```
2. Check transcode duration metrics for anomalies:
   ```
   histogram_quantile(0.95, rate(audio_transcode_duration_seconds_bucket[15m]))
   ```

**Diagnosis steps:**
1. Check failed transcode logs for specific errors (codec, format, size).
2. Check if the failure is correlated with specific MIME types or file sizes.
3. Check disk space on `/tmp` (ffmpeg uses temp files).
4. Check CPU utilization on Celery workers during transcode.

**Resolution steps:**
- Reinstall or upgrade ffmpeg if missing/corrupted.
- Increase worker memory if transcoding large files.
- Implement file size limits at upload if oversized files are the issue.
- If specific codec issue: add validation before transcode, log unsupported formats.

**Escalation path:**
- If affecting active assessments → P1 (students cannot submit audio responses).
- Unresolved within 4 hours → Platform Lead.

---

### ALERT-07: AI Provider Failures

**Severity:** P2

**Trigger:**
- Prometheus: `rate(ai_evaluations_total{status="failure"}[15m]) / rate(ai_evaluations_total[15m]) > 0.1`
- Sentry: exceptions from AI provider SDKs (OpenAI, Anthropic, etc.).
- AI evaluation latency: `ai_evaluation_latency_seconds` p95 > 30s.

**Immediate action:**
1. Check AI provider status pages (e.g., https://status.openai.com).
2. Check if the failure is credential-related (expired API key, billing).
3. Check `ai_evaluations_total` by model to see if a specific model is affected.

**Diagnosis steps:**
1. Check API key validity — attempt a simple completion request manually.
2. Check rate limits — are we hitting provider rate limits?
3. Check billing status — has the account exceeded its quota?
4. Check network connectivity from worker nodes to the AI provider endpoint.

**Resolution steps:**
- Rotate API keys if expired/revoked.
- Implement exponential backoff and retry logic for transient failures.
- Add fallback model configuration (if primary model fails, use secondary).
- If provider is down: enable graceful degradation — queue evaluations for retry, surface status to users.

**Escalation path:**
- If during active assessment grading window → P1.
- Provider outage > 2 hours → implement fallback grading (rubric-based only).

---

### ALERT-08: Tenant Provisioning Failure

**Severity:** P2 (escalates to P1 if multiple consecutive failures)

**Trigger:**
- Sentry: exceptions in the tenant creation flow (`onboarding` module).
- Custom metric: tenant provisioning failure rate > 0.
- User report: new institution cannot complete signup.

**Immediate action:**
1. Check the failed tenant creation log — what step failed (schema creation, admin user, billing)?
2. Verify database has free capacity for new schemas.

**Diagnosis steps:**
1. Check if schema name is valid (no special characters, within length limits).
2. Check if domain is unique (not already claimed).
3. Check if migrations can run on a new schema: `python manage.py migrate_schemas --dry-run`
4. Check Neon/Supabase connection limits — are we approaching the max schema count?

**Resolution steps:**
- Clean up partial/failed schemas: `DROP SCHEMA IF EXISTS <schema_name> CASCADE`
- Retry provisioning manually: `python manage.py create_tenant ...`
- If connection-limited: upgrade database plan.
- Implement provisioning idempotency to handle partial failures.

**Escalation path:**
- If > 3 consecutive failures → P1.
- If affecting a paying customer's onboarding → Platform Lead.

---

### ALERT-09: Backup Failure

**Severity:** P2

**Trigger:**
- No successful backup in > 1 hour (check `backup_manifest_*.json` or Sentry events).
- Prometheus: custom gauge for `last_backup_success_timestamp_seconds` age.
- `backup_all_tenants` Celery task failure rate > 0.

**Immediate action:**
1. Check the backup task logs for error details.
2. Verify storage backend (filesystem or S3) is accessible and has space.
3. Run a manual backup for a single tenant to isolate:
   ```bash
   python manage.py backup_tenant --schema=<test_schema> --verify
   ```

**Diagnosis steps:**
1. Disk full? See ALERT-05.
2. Database connection issues? See ALERT-03.
3. Permission issues on backup directory?
4. GPG key expired or unavailable (if encryption is enabled)?

**Resolution steps:**
- Clear disk space if full.
- Fix permissions on backup directory.
- Rotate GPG keys if expired.
- If S3 backup: verify credentials and network path.
- Restart the backup Celery Beat scheduler if stuck.

**Escalation path:**
- If no backup for > 4 hours → P1 (violates RPO).
- If during a known database issue → P0, follow DR runbook.

**Runbook references:** [DR Runbook](../core_platform/dr_runbook.py), [Runbook - Backup & Restore](runbook.md)

---

### ALERT-10: Health Check Degraded or Unhealthy

**Severity:** P2 (degraded) / P1 (unhealthy) / P0 (database unhealthy for all tenants)

**Trigger:**
- Health check endpoint returns `status: "degraded"` or `status: "unhealthy"`.
- Synthetic monitoring: `/health/` fails to return 200.

**Immediate action:**
1. Check which component is unhealthy:
   ```bash
   curl -s https://<domain>/health/ | jq '.components'
   ```
2. For each degraded/unhealthy component, follow its specific alert.

**Component-specific responses:**

| Component | Degraded | Unhealthy |
|-----------|----------|-----------|
| Database | Check connection pool (ALERT-03) | Initiate DR (P0) |
| Redis | Check memory, restart if needed | Celery will fail — restart Redis |
| Celery | No workers responding — restart workers | Queue monitoring, worker restart |
| Storage | Check S3 connectivity, credentials | File uploads broken — investigate S3 |

**Escalation path:**
- Database unhealthy → P0, follow DR runbook immediately.
- Two or more components unhealthy → P1.
- Single component degraded → P2.

**Runbook references:** [Health Check Management Command](../core_platform/management/commands/health_check.py), [DR Runbook](../core_platform/dr_runbook.py)

---

### ALERT-11: Login Failure Spike

**Severity:** P2 (escalates to P1 if > 50% failure rate)

**Trigger:**
- Sentry: spike in `AuthenticationFailed` or login-related exceptions.
- Prometheus: `rate(http_requests_total{path=~".*login.*",status=~"4.."}[5m])` increase.

**Immediate action:**
1. Check if this is a credential-stuffing / brute-force attack.
2. Check auth backend health — database and cache availability.
3. Check rate limiting — are legitimate users being throttled?

**Diagnosis steps:**
1. Examine failure reasons: wrong password vs. account locked vs. tenant not found.
2. Check if failures are concentrated on a specific tenant or IP range.
3. Check Redis (session backend) connectivity.
4. Check database for auth queries: `SELECT * FROM accounts_customuser WHERE ...`

**Resolution steps:**
- Brute-force attack: enable stricter rate limiting, block suspicious IPs at CDN/WAF.
- Auth backend issue: restart application servers, check session configuration.
- Rate limit too aggressive: adjust `login` throttle rate temporarily.

**Escalation path:**
- If DDoS suspected → follow [Incident Playbook 6](incident-playbooks.md).
- If > 50% failure rate for > 15 minutes → P1.

**Runbook references:** [Incident Playbook 6](incident-playbooks.md)

---

## On-Call Rotation

### Schedule Placeholder

| Week | Primary On-Call | Secondary On-Call | Manager Escalation |
|------|----------------|-------------------|-------------------|
| Week 1 | [TBD] | [TBD] | [TBD] |
| Week 2 | [TBD] | [TBD] | [TBD] |
| Week 3 | [TBD] | [TBD] | [TBD] |
| Week 4 | [TBD] | [TBD] | [TBD] |

Rotation management: PagerDuty / Opsgenie (configure before production launch).

### Handoff Checklist

- [ ] Review all open alerts from the previous shift.
- [ ] Verify health check is green for all environments.
- [ ] Check Sentry for new error patterns.
- [ ] Check backup status — latest successful backup < 1 hour old.
- [ ] Update the on-call log with any notable events.

---

## Related Documentation

- [Operations Runbook](runbook.md) — daily/weekly/monthly operational tasks
- [Incident Playbooks](incident-playbooks.md) — detailed incident response procedures
- [DR Runbook](../core_platform/dr_runbook.py) — disaster recovery for database outages
- [Support Model](support-model.md) — L1/L2/L3 escalation framework
- [SLO Definitions](SLOs.md) — service level objectives and error budgets
