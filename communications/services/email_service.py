"""
Branded email notification service for AviatoLMS.

All emails are rendered through Django's template engine with tenant branding
injected automatically. Templates live in communications/templates/emails/.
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
            context={"tenant_name": "Springfield Elementary"},
            tenant=tenant_obj,
        )
    """

    # Mapping of template_name keys to template file paths
    TEMPLATE_MAP = {
        "welcome": "emails/welcome.html",
        "password_reset": "emails/password_reset.html",
        "account_activation": "emails/account_activation.html",
        "assessment_graded": "emails/assessment_graded.html",
        "instructor_override": "emails/instructor_override.html",
        "tenant_suspended": "emails/tenant_suspended.html",
        "backup_complete": "emails/backup_complete.html",
    }

    def send(
        self,
        to_email: str,
        template_name: str,
        context: Optional[dict] = None,
        tenant: Any = None,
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
            tenant: Tenant model instance for branding injection.
            subject: Override subject line. If empty, derived from template.
            bcc: Optional BCC recipient list.
            reply_to: Optional Reply-To header values.

        Returns:
            Number of emails sent (1 on success, 0 on failure).
        """
        context = dict(context or {})
        resolved_context = self._build_context(context, tenant)

        html_body = self.render_email(template_name, resolved_context, tenant)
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
                "EMAIL_SENT | template=%s | to=%s | tenant=%s",
                template_name,
                to_email,
                getattr(tenant, "organization_name", None) or "platform",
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

    # ── backward-compatible convenience method ─────────────────────────────

    def send_welcome_email(self, tenant: Any, admin_user: Any) -> int:
        """
        Backward-compatible wrapper used by onboarding flows.

        Called as: service.send_welcome_email(tenant, admin_user)
        where admin_user has a `._raw_password` attribute set by the create command.
        """
        base_url = getattr(settings, "BASE_DOMAIN", "localhost")
        full_name = f"{admin_user.first_name} {admin_user.last_name}".strip()
        raw_password = getattr(admin_user, "_raw_password", None)

        if not raw_password:
            logger.warning("Raw password not available for admin %s", admin_user.email)
            return 0

        login_url = f"https://{tenant.subdomain}.{base_url}/tenant-admin/"

        context = {
            "tenant_name": tenant.organization_name,
            "tenant_url": login_url,
            "admin_email": admin_user.email,
            "first_login_url": login_url,
            "full_name": full_name,
            "email": admin_user.email,
            "password": raw_password,
            "login_url": login_url,
        }
        subject = f"Welcome to {settings.PLATFORM_NAME}!"
        return self.send(
            to_email=admin_user.email,
            template_name="welcome",
            context=context,
            tenant=tenant,
            subject=subject,
        )

    def send_bulk(
        self,
        recipients: List[str],
        template_name: str,
        context: Optional[dict] = None,
        tenant: Any = None,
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
            tenant: Tenant model instance for branding.
            subject: Override subject line.

        Returns:
            Number of emails sent.
        """
        if not recipients:
            logger.warning("send_bulk called with empty recipients list")
            return 0

        context = dict(context or {})
        resolved_context = self._build_context(context, tenant)

        html_body = self.render_email(template_name, resolved_context, tenant)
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
                "EMAIL_BULK_SENT | template=%s | recipients=%d | tenant=%s",
                template_name,
                len(recipients),
                getattr(tenant, "organization_name", None) or "platform",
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
        tenant: Any = None,
    ) -> str:
        """
        Render an email template to an HTML string.

        If the named template does not exist, falls back to base_email.html
        with the context content rendered as a plain paragraph.

        Args:
            template_name: Template key or full path.
            context: Template context dict (should already include branding).
            tenant: Unused (branding is already in context). Kept for API symmetry.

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

    def _build_context(self, context: dict, tenant: Any) -> dict:
        """
        Build a complete template context with platform defaults and
        tenant branding injected.
        """
        resolved = {
            "platform_name": getattr(settings, "PLATFORM_NAME", "AviatoLMS"),
            "support_email": getattr(settings, "SUPPORT_EMAIL", "support@aviatolms.com"),
            "current_year": datetime.now(timezone.utc).year,
        }

        # Tenant branding
        if tenant is not None:
            resolved["tenant_name"] = getattr(tenant, "organization_name", "")
            resolved["contact_email"] = getattr(tenant, "organization_email", "") or resolved["support_email"]
            resolved["brand_color"] = getattr(tenant, "brand_color", "#1a56db") or "#1a56db"

            logo = getattr(tenant, "logo", None)
            if logo and hasattr(logo, "url"):
                resolved["logo_url"] = logo.url
            else:
                resolved["logo_url"] = ""

        else:
            # Platform defaults when no tenant is provided
            resolved.setdefault("tenant_name", "")
            resolved.setdefault("contact_email", resolved["support_email"])
            resolved.setdefault("brand_color", "#1a56db")
            resolved.setdefault("logo_url", "")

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
            "tenant_suspended": f"{platform} — Account Suspended",
            "backup_complete": f"{platform} — Tenant Backup Complete",
        }
        return subjects.get(template_name, f"{platform} Notification")
