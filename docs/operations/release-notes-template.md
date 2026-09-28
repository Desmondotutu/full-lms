# AviatoLMS Release Notes — v1.0.0 (Production v1)

**Release Date:** TBD
**Release Manager:** TBD
**Deployed By:** CI/CD pipeline (GitHub Actions → staging → production)

---

## Overview

Production v1 marks the General Availability launch of AviatoLMS. This release includes the platform foundation, academic core, assessment engine, and language alpha.

---

## New Features

### Phase 1: Platform Foundation
- Multi-tenant architecture with schema-per-tenant isolation
- Identity and access management with RBAC (platform_admin, tenant_admin, instructor, student)
- Core platform services: audit logging, notifications (email/SMS), file storage (S3-compatible)
- REST API with OpenAPI 3.1 documentation (drf-spectacular)
- Admin console (Jazzmin-skinned Django admin)

### Phase 2: Academic Core
- Institution, program, course, and offering management
- Enrollment lifecycle with add/drop/audit trail
- Content management with versioning
- Gradebook and grading engine with weighted components
- PDF grade reports (WeasyPrint)

### Phase 3: Assessment Engine & Language Alpha
- Question bank with versioning and immutable answer keys
- Assessment delivery engine with autosave and idempotent submission
- Scoring engine with rubrics, manual marking, and moderation
- Grade appeals workflow
- Language test framework with CEFR mapping and score conversion
- Answer leakage prevention (role-aware serializers, permission gates)

### Phase 4: Production Hardening
- Security hardening: CSP, HSTS, secure cookies, rate limiting, CORS
- Observability: structured JSON logging, correlation IDs, PII redaction
- Health check endpoint with database/Redis/Celery/storage components
- Backup and restore management commands per tenant
- CI/CD pipeline with migration safety checks, smoke tests, and deployment pipeline
- Sentry error monitoring integration
- Operations runbooks, incident playbooks, SLO definitions

---

## Known Issues

| ID | Description | Workaround | Target Fix |
|----|-------------|------------|------------|
| TBD | | | |

---

## Breaking Changes

None. This is the initial production release.

---

## Upgrade Instructions

### For New Deployments
1. Clone the repository
2. Copy `.env.example` to `.env` and configure
3. Run `docker-compose up -d`
4. Create public schema: `python manage.py migrate_schemas --shared`
5. Create super admin: `python manage.py create_super_admin`
6. Provision tenant(s) via admin or management command

### For Pilot Tenants (from staging)
1. Backup current schema: `python manage.py backup_tenant --schema=<name>`
2. Pull latest release
3. Run migrations: `python manage.py migrate_schemas`
4. Verify: `python manage.py health_check`

---

## Dependencies

- Python 3.12+
- PostgreSQL 14+ (Supabase)
- Redis 7+
- S3-compatible object storage

---

## Contributors

- Engineering team
- QA team
- SRE team
- Technical writers

---

🤖 Generated with [Claude Code](https://claude.com/claude-code)
