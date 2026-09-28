# AviatoLMS Incident Management Playbooks

**Version:** v1.0 (Phase 4)
**Owner:** SRE Lead + Engineering Manager

---

## Incident Severity Classification

| Severity | Definition | Response Time | Examples |
|----------|-----------|---------------|----------|
| **P1 — Critical** | Platform unavailable for all tenants, or data loss | 15 min | DB down, tenant isolation breach, assessment outage during active exam |
| **P2 — High** | Feature unavailable for subset of tenants, or degraded performance > 50% | 1 hour | Payment failure, PDF generation broken, authentication degraded |
| **P3 — Medium** | Non-critical feature broken, workaround exists | Next business day | Email notifications delayed, admin UI rendering issue |
| **P4 — Low** | Cosmetic, no functional impact | Next sprint | Typo in template, minor layout issue |

## Incident Commander Role

1. Assigned per-incident (first on-call responder unless escalated)
2. Owns communication and timeline
3. Can escalate, delegate, and declare incident resolved
4. Must not be the person fixing the issue (if possible)

---

## Playbook 1: Database Failure

**Scenario:** PostgreSQL (Supabase) is unreachable or rejecting connections.

**Detection:** Health check failing (database component), connection errors in logs, user reports of 500 errors.

**Response:**
1. **IC declares incident** — note time, severity, and notify #incidents channel
2. **Verify scope:**
   ```bash
   python manage.py health_check --json  # check all schemas
   ```
3. **Check Supabase dashboard:** Pooler status, connection limits, resource utilization
4. **If connection pool exhausted:**
   - Identify connection leak source (check logs for `remaining connection slots`)
   - Restart affected workers/celery if needed
   - Increase pooler size (Supabase dashboard)
5. **If database is down:**
   - Check Supabase status page for upstream incidents
   - Initiate DR if RTO is threatened (> 2 hours elapsed)
6. **Recovery validation:** Run health check, verify login + assessment launch
7. **Post-incident:** RCA within 48 hours, add regression test for connection leak pattern

---

## Playbook 2: Tenant Isolation Breach

**Scenario:** Data from Tenant A is visible to Tenant B.

**Detection:** User report, automated isolation test failure, audit log anomaly.

**Response:**
1. **IC declares P1 incident immediately**
2. **Isolate affected tenants:** Take them offline if necessary
3. **Preserve evidence:** Snapshot logs, request traces, DB query logs
4. **Identify vector:**
   - Check tenant context middleware (was `TenantMainMiddleware` bypassed?)
   - Check Celery tasks (was `tenant_task` decorator missing?)
   - Check management commands (was schema correctly set?)
   - Check direct schema-qualified queries (was `search_path` set?)
5. **Fix the root cause:** Deploy patch, run full isolation test suite
6. **Notify affected tenants:** Per data breach notification policy (DEC-15)
7. **Post-incident:** Full security review, extend isolation test suite, review all tenant-context-dependent code

---

## Playbook 3: Assessment Outage

**Scenario:** Students cannot start, save, or submit assessments.

**Detection:** Synthetic check failure, user reports, autosave error spike.

**Response:**
1. **IC declares incident** — P1 if during active exam window
2. **Triage:**
   - `/health/` — which component?
   - Assessment endpoint latency (p95 > 5s?)
   - Autosave endpoint errors (429 rate limiting?)
   - Submission endpoint failures
3. **Common causes:**
   - Rate limiting too aggressive → adjust throttle rates
   - DB connection pool exhausted → see Playbook 1
   - Celery queue backed up → autosave processing delayed
   - File upload size limit → students uploading large media
4. **Mitigation:**
   - Extend assessment deadlines for affected students
   - Communicate status to instructors via support channel
5. **Recovery validation:** Student completes test submission flow end-to-end

---

## Playbook 4: Payment Failure

**Scenario:** Stripe payments fail or webhook delivery interrupted.

**Detection:** Payment error logs, webhook delivery failures (Stripe dashboard), user reports.

**Response (P2):**
1. Check Stripe dashboard for API status
2. Verify webhook endpoint is reachable (`/api/payments/webhook/`)
3. Check webhook signature verification logs
4. Replay failed webhooks from Stripe dashboard (last 7 days)
5. Notify affected users with payment retry instructions

---

## Playbook 5: Data Corruption

**Scenario:** Grade records, enrollment data, or user records are corrupted or incorrectly modified.

**Detection:** Anomaly alerts, user report, audit log review, parallel-operation discrepancy.

**Response (P1):**
1. **Stop writes** to affected tables if possible
2. **Identify scope:** Which tenants, which records, what time window?
3. **Restore from audit trail:** Check `EnrollmentAudit`, soft-delete records, version history
4. **If audit insufficient:** Initiate restore from latest backup into verify schema, compare
5. **Fix:** Point-in-time restore if needed (Supabase PITR)
6. **Notify affected tenants**
7. **Validate:** Run grade calculation verification, enrollment counts match

---

## Playbook 6: DDoS / Traffic Spike

**Scenario:** Abnormal traffic volume overwhelming the platform.

**Detection:** Latency alerts, error rate spike, health check degradation, CDN metrics.

**Response (P2/P1):**
1. Identify traffic pattern (legitimate spike vs. attack)
2. **If legitimate:** Scale up (add workers, increase pool limits)
3. **If attack:**
   - Enable rate limiting if not already active
   - Block suspicious IPs at CDN/WAF level
   - Contact hosting provider (Heroku/Supabase)
4. Monitor recovery

---

## Playbook 7: Secrets Leak

**Scenario:** API key, password, or token committed to repository or exposed in logs.

**Detection:** Gitleaks alert, security audit, user report.

**Response (P1):**
1. **Revoke immediately:** Rotate the leaked secret
2. **Purge from history:** Use BFG Repo-Cleaner or `git filter-branch`
3. **Audit access:** Check who had access to the exposed secret
4. **Review logs:** Check if secret was used maliciously before rotation
5. **Post-incident:** Review `.gitleaks.toml` rules, add pre-commit hooks

---

## Playbook 8: PII Exposure

**Scenario:** Personally identifiable information exposed through API, logs, or error messages.

**Detection:** Security review, user report, automated PII scan.

**Response (P1):**
1. **Stop exposure:** Patch the endpoint or log source immediately
2. **Identify scope:** What data, how many users, for how long?
3. **Redact logs:** Remove PII from log files
4. **Notify:** Per privacy policy and regulatory requirements
5. **Post-incident:** Extend PII redaction patterns in `core_platform.observability`

---

## Playbook 9: Storage Failure

**Scenario:** Object storage (S3/Supabase) unreachable or returning errors.

**Detection:** File upload failures, media serving errors, health check degradation.

**Response (P2):**
1. Check S3/Supabase status
2. Verify credentials and bucket permissions
3. Check storage usage (quota exceeded?)
4. Fallback: Serve from local cache if available
5. Contact provider if upstream issue

---

## Playbook 10: CDN Outage

**Scenario:** Static assets (JS, CSS, fonts) not loading.

**Detection:** User reports of broken UI, CDN health check.

**Response (P2):**
1. Check CDN provider status
2. Verify DNS resolution
3. **Fallback:** Serve assets directly from Django/Whitenoise if CDN is down
4. Monitor recovery
