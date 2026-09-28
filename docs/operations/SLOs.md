# AviatoLMS Service Level Objectives

**Version:** v1.0 (Phase 4 — Production v1 Pilot)
**Date:** 2026-07-18
**Owner:** SRE Lead

---

## Availability

| SLO | Target | Measurement Window | Severity |
|-----|--------|-------------------|----------|
| API uptime (authenticated endpoints) | 99.9% | 30-day rolling | Critical |
| Health endpoint uptime (unauthenticated) | 99.95% | 30-day rolling | Critical |
| Tenant provisioning success rate | 99.5% | 30-day rolling | High |
| Login availability | 99.9% | 30-day rolling | Critical |

## Latency

| SLO | Target | Measurement | Severity |
|-----|--------|-------------|----------|
| API p95 read latency | < 500ms | Per-endpoint, 1-hour window | High |
| API p95 write latency | < 1s | Per-endpoint, 1-hour window | High |
| Assessment autosave latency | < 2s | p95, 1-hour window | Critical |
| PDF generation latency | < 10s | p95, 1-hour window | Medium |

## Data Integrity

| SLO | Target | Measurement | Severity |
|-----|--------|-------------|----------|
| Assessment attempt commit success rate | 99.99% | 30-day rolling | Critical |
| Grade calculation accuracy | 100% | Per-term, spot-check verified | Critical |
| Migration reconciliation accuracy | > 99.9% | Per-migration run | Critical |
| Backup RPO | ≤ 15 minutes | Per-backup run | High |
| Backup RTO | ≤ 4 hours | Per-restore exercise | High |

## Error Budgets

Burn-rate alert thresholds based on 30-day windows:

| SLO | Error Budget (30d) | Burn-Rate Alert (1h) | Burn-Rate Alert (6h) |
|-----|-------------------|----------------------|----------------------|
| 99.9% availability | 43m 50s downtime | 14.3x (2% of budget) | 14.3x (10% of budget) |
| 99.95% health check | 21m 55s downtime | 14.3x (2% of budget) | 14.3x (10% of budget) |

## Monitoring

- **Dashboard:** TBD (Grafana / Datadog / Supabase dashboard)
- **Synthetic checks:** Login, course access, assessment launch, save, submission, PDF generation — every 5 minutes
- **Alert routing:** P1 → on-call SRE + Engineering Manager (15min response), P2 → on-call SRE (1hr response), P3 → next business day

## Exclusions

- Planned maintenance windows (announced ≥ 48 hours in advance)
- Force majeure (upstream provider outages beyond our control)
- Beta/experimental features behind feature flags
