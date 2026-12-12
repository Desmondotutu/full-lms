from decimal import Decimal

# ADR-008: single source of truth for the default pass mark.
# Both assessment.Assessment.passing_score_pct and
# aviation.CertificateRun.pass_threshold fall back to this value.
DEFAULT_PASS_MARK = Decimal("70")
