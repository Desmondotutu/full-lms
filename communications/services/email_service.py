"""
Branded email notification service for AviatoLMS.

All emails are rendered through Django's template engine with the
institution's platform branding injected automatically. Templates live
in communications/templates/emails/.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, List, Optional

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)

# Audit logger for email send events
audit_logger = logging.getLogger("core_platform.audit")

DEFAULT_TEMPLATE = "emails/base_email.html"


class EmailService:
    """
    Central email service for sending branded, template-based emails.

    Usage:
        svc = EmailService()
        svc.send(
            to_email="admin@school.edu",
            template_name="welcome",
            context={"institution_name": "Springfield Elementary"},
        )
    """

    # Mapping of template_name keys to template file paths
    TEMPLATE_MAP = {
        "welcome": "emails/welcome.html",
        "password_reset": "emails/password_reset.html",
        "account_activation": "emails/account_activation.html",
        "assessment_graded": "emails/assessment_graded.html",
        "instructor_override": "emails/instructor_override.html",
        "account_suspended": "emails/account_suspended.html",
        "backup_complete": "emails/backup_complete.html",
    }

    def send(
        self,
        to_email: str,
        template_name: str,
        context: Optional[dict] = None,
        subject: str = "",
        bcc: Optional[List[str]] = None,
        reply_to: Optional[List[str]] = None,
    ) -> int:
        """
        Send a single branded email.

        Args:
            to_email: Recipient email address.
            template_name: Key from TEMPLATE_MAP (e.g. 'welcome') or a full template path.
            context: Template context variables.
            subject: Override subject line. If empty, derived from template.
            bcc: Optional BCC recipient list.
            reply_to: Optional Reply-To header values.

        Returns:
            Number of emails sent (1 on success, 0 on failure).
        """
        context = dict(context or {})
        resolved_context = self._build_context(context)

        html_body = self.render_email(template_name, resolved_context)
        plain_body = strip_tags(html_body)

        resolved_subject = subject or self._derive_subject(template_name)

        email = EmailMultiAlternatives(
            subject=resolved_subject,
            body=plain_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[to_email],
            bcc=bcc or [],
            reply_to=reply_to or [],
        )
        email.attach_alternative(html_body, "text/html")

        try:
            result = email.send(fail_silently=False)
            audit_logger.info(
                "EMAIL_SENT | template=%s | to=%s",
                template_name,
                to_email,
            )
            return result
        except Exception as exc:
            logger.exception("Failed to send email to %s: %s", to_email, exc)
            audit_logger.error(
                "EMAIL_FAILED | template=%s | to=%s | error=%s",
                template_name,
                to_email,
                exc,
            )
            return 0

    def send_bulk(
        self,
        recipients: List[str],
        template_name: str,
        context: Optional[dict] = None,
        subject: str = "",
    ) -> int:
        """
        Send a branded email to multiple recipients via BCC.

        All recipients receive the same email. BCC is used so recipients
        do not see each other's addresses.

        Args:
            recipients: List of recipient email addresses.
            template_name: Template key to render.
            context: Template context variables (same for all recipients).
            subject: Override subject line.

        Returns:
            Number of emails sent.
        """
        if not recipients:
            logger.warning("send_bulk called with empty recipients list")
            return 0

        context = dict(context or {})
        resolved_context = self._build_context(context)

        html_body = self.render_email(template_name, resolved_context)
        plain_body = strip_tags(html_body)

        resolved_subject = subject or self._derive_subject(template_name)

        # Use a single connection for efficiency
        connection = get_connection(fail_silently=False)

        # Django's EmailMultiAlternatives expects at least one `to` address;
        # we put the first recipient in `to` and the rest in `bcc`.
        primary_to = recipients[0]
        bcc_list = recipients[1:] if len(recipients) > 1 else []

        email = EmailMultiAlternatives(
            subject=resolved_subject,
            body=plain_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[primary_to],
            bcc=bcc_list,
            connection=connection,
        )
        email.attach_alternative(html_body, "text/html")

        try:
            result = email.send(fail_silently=False)
            audit_logger.info(
                "EMAIL_BULK_SENT | template=%s | recipients=%d",
                template_name,
                len(recipients),
            )
            return result
        except Exception as exc:
            logger.exception("Failed to send bulk email: %s", exc)
            audit_logger.error(
                "EMAIL_BULK_FAILED | template=%s | recipients=%d | error=%s",
                template_name,
                len(recipients),
                exc,
            )
            return 0

    def render_email(
        self,
        template_name: str,
        context: dict,
    ) -> str:
        """
        Render an email template to an HTML string.

        If the named template does not exist, falls back to base_email.html
        with the context content rendered as a plain paragraph.

        Args:
            template_name: Template key or full path.
            context: Template context dict (should already include branding).

        Returns:
            Rendered HTML string.
        """
        template_path = self.TEMPLATE_MAP.get(template_name, template_name)

        try:
            return render_to_string(template_path, context)
        except Exception:
            logger.warning(
                "Template '%s' not found, falling back to base_email.html with plain content.",
                template_path,
            )
            return render_to_string(DEFAULT_TEMPLATE, context)

    # ── private helpers ────────────────────────────────────────────────────

    def _build_context(self, context: dict) -> dict:
        """
        Build a complete template context with platform defaults and
        the institution's branding (PlatformBranding singleton) injected.
        """
        resolved = {
            "platform_name": getattr(settings, "PLATFORM_NAME", "AviatoLMS"),
            "support_email": getattr(settings, "SUPPORT_EMAIL", "support@aviatolms.com"),
            "current_year": datetime.now(timezone.utc).year,
            "institution_name": "",
            "contact_email": getattr(settings, "SUPPORT_EMAIL", "support@aviatolms.com"),
            "brand_color": getattr(settings, "BRAND_COLOR", "") or "#1a56db",
            "logo_url": getattr(settings, "THEME_LOGO_URL", "") or "",
        }

        # Institution branding from the admin-edited singleton row.
        try:
            from core_platform.models import PlatformBranding

            branding = PlatformBranding.current()
        except Exception:  # DB unavailable — env defaults above stand
            branding = None
        if branding is not None:
            if branding.platform_name:
                resolved["platform_name"] = branding.platform_name
            if branding.brand_color:
                resolved["brand_color"] = branding.brand_color
            if branding.logo:
                resolved["logo_url"] = branding.logo.url

        # User-provided context overrides everything
        resolved.update(context)

        return resolved

    @staticmethod
    def _derive_subject(template_name: str) -> str:
        """Derive a human-readable subject line from the template name."""
        platform = getattr(settings, "PLATFORM_NAME", "AviatoLMS")
        subjects = {
            "welcome": f"Welcome to {platform}!",
            "password_reset": f"{platform} — Password Reset Request",
            "account_activation": f"{platform} — Your Account is Ready",
            "assessment_graded": f"{platform} — Assessment Graded",
            "instructor_override": f"{platform} — AI Evaluation Override Confirmed",
            "account_suspended": f"{platform} — Account Suspended",
            "backup_complete": f"{platform} — Backup Complete",
        }
        return subjects.get(template_name, f"{platform} Notification")
