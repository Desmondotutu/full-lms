# AviatoLMS Operations Runbook

**Version:** v1.0 (Phase 4)
**Date:** 2026-07-18
**Last Updated:** 2026-07-18

---

## Daily Operations Checklist

- [ ] Verify health endpoint: `curl https://<domain>/health/` — all components green
- [ ] Check Celery worker status: `celery -A flexicash inspect active_queues`
- [ ] Review error logs (Sentry / log output) for new errors in last 24h
- [ ] Check disk usage on backups directory
- [ ] Verify latest backup completed: `ls -lt backups/ | head -5`
- [ ] Review synthetic check results (login, course access, assessment flow)

## Weekly Operations Checklist

- [ ] Review SLA/SLO dashboard for burn-rate alerts
- [ ] Check database connection pool utilization
- [ ] Review slow query log (if available)
- [ ] Verify SSL certificate expiry (> 30 days remaining)
- [ ] Check storage bucket usage and quotas
- [ ] Review open support tickets for patterns

## Month-End Operations

- [ ] Run full backup verification: restore latest backup to verify schema
- [ ] Review user account audit (inactive accounts, privilege escalations)
- [ ] Dependency vulnerability scan: `pip-audit` or `safety check`
- [ ] Capacity planning review: projected vs actual usage
- [ ] Update incident playbooks with lessons learned

---

## Common Operational Tasks

### Tenant Provisioning

```bash
# Create a new tenant
python manage.py create_tenant \
    --name "Institution Name" \
    --schema-name "institution_slug" \
    --domain "institution.aviatolms.com" \
    --admin-email "admin@institution.edu"

# Verify tenant
python manage.py health_check --tenant=institution_slug
```

### Backup & Restore

```bash
# Backup a specific tenant
python manage.py backup_tenant --schema=test --verify

# Backup all tenants
python manage.py backup_tenant --all --output-dir=/mnt/backups/

# Restore a tenant (interactive confirmation)
python manage.py restore_tenant \
    --schema=test \
    --backup-file=backups/aviatolms_test_20260718T120000Z.sql \
    --backup-first

# Database-wide backup (via django-dbbackup)
python manage.py dbbackup --encrypt
```

### Maintenance Mode

```bash
# Put a tenant in maintenance mode (via admin)
python manage.py shell
>>> from tenants.models import Tenant
>>> t = Tenant.objects.get(schema_name='test')
>>> t.status = 'maintenance'
>>> t.save()

# Resume normal operation
>>> t.status = 'active'
>>> t.save()
```

### Deployment

```bash
# Pre-deployment
python manage.py check --deploy
python manage.py makemigrations --check --dry-run
python -m pytest --tb=short

# Deploy
git push origin main  # CI/CD pipeline handles the rest

# Post-deployment verification
curl -f https://staging.aviatolms.com/health/
python manage.py health_check --json
```

### Manual Migration Rollback

```bash
# List applied migrations per schema
python manage.py showmigrations --schema=test

# Roll back one migration
python manage.py migrate assessment 0002 --schema=test

# Roll back across all schemas
python manage.py migrate_schemas assessment 0002
```

### Redis Cache Flush

```bash
redis-cli -u $REDIS_URL FLUSHDB   # Flush current DB
redis-cli -u $REDIS_URL FLUSHALL  # Flush all DBs (careful!)
```

### Celery Worker Management

```bash
# Start workers
celery -A flexicash worker -l info -c 4

# Graceful shutdown (drain tasks first)
celery -A flexicash control shutdown

# Purge all queued tasks (emergency only)
celery -A flexicash purge

# Inspect active tasks
celery -A flexicash inspect active
```

---

## Environment Variables Reference

See `.env.example` for the complete list. Critical variables:

| Variable | Required | Description |
|----------|----------|-------------|
| `DJANGO_SECRET_KEY` | **Yes** | Secret key for cryptographic signing |
| `PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE` | **Yes** | Database connection |
| `REDIS_URL` | **Yes** | Redis for Celery and caching |
| `AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY` | **Yes** | S3 object storage credentials |
| `HSTS_ENABLED` | Production | Enable HSTS (set `true` in production) |
| `SENTRY_DSN` | Production | Sentry error tracking DSN |
| `DEBUG` | **Yes** | Must be `False` in production |

---

## Alert Reference

| Alert | Trigger | Severity | Runbook |
|-------|---------|----------|---------|
| Health check degraded | Redis/Celery component unhealthy | P2 | [Playbook 1](#) |
| Health check unhealthy | DB unreachable | P1 | Playbook 1 |
| Assessment autosave latency > 5s p95 | SLO burn-rate alert | P1 | Playbook 3 |
| API error rate > 1% | SLO burn-rate alert | P2 | General triage |
| Login failure spike | > 20% failed logins in 5 min | P2 | Playbook 6 (DDoS) |
| Backup failure | No successful backup in 1 hour | P2 | Check storage, credentials |
| Migration drift | `makemigrations --check --dry-run` fails | P2 | Review and commit missing migrations |

---

## Support Escalation Path

```
L1 (Tenant Admin)
  → Tenant administrator resolves basic user issues
  → Escalates to L2 if admin tooling is broken or data looks corrupted

L2 (Platform Support)
  → Investigates platform-level issues
  → Can run health checks, check logs, restart workers
  → Escalates to L3 if code change needed or unknown root cause

L3 (Engineering)
  → Debugs root cause, writes fix, deploys patch
  → Root cause analysis for P1/P2 incidents
  → Available during business hours; on-call rotation for P1
```
