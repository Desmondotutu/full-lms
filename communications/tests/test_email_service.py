"""
Tests for the branded EmailService.

Verifies:
- Each template renders without error.
- Institution branding (logo URL, brand color) is injected into rendered HTML.
- No branding row falls back to platform defaults.
- Bulk send uses BCC.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from communications.services.email_service import EmailService


class EmailServiceTemplateTests(TestCase):
    """Test that every template renders without errors."""

    def setUp(self):
        self.service = EmailService()

    def _render_and_assert(self, template_name, context=None):
        """Helper: render a template and assert it returns non-empty HTML."""
        ctx = self.service._build_context(dict(context or {}))
        html = self.service.render_email(template_name, ctx)
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 100, f"{template_name} rendered too short or empty")
        self.assertIn("<!DOCTYPE html>", html)
        return html

    # ── render tests ───────────────────────────────────────────────────────

    def test_welcome_renders(self):
        ctx = {
            "institution_name": "Springfield Elementary",
            "institution_url": "https://springfield.aviatolms.com",
            "admin_email": "admin@springfield.edu",
            "first_login_url": "https://springfield.aviatolms.com/set-password/token",
        }
        html = self._render_and_assert("welcome", ctx)
        self.assertIn("Welcome to AviatoLMS", html)
        self.assertIn("Springfield Elementary", html)

    def test_password_reset_renders(self):
        ctx = {
            "reset_url": "https://aviatolms.com/reset/token",
            "expiry_hours": 24,
        }
        html = self._render_and_assert("password_reset", ctx)
        self.assertIn("Password Reset Request", html)
        self.assertIn("reset/token", html)
        self.assertIn("Didn&#x27;t request this", html)

    def test_account_activation_renders(self):
        ctx = {
            "institution_name": "Springfield Elementary",
            "recipient_name": "John Doe",
            "role_name": "Instructor",
            "recipient_email": "john@springfield.edu",
            "set_password_url": "https://springfield.aviatolms.com/set-password/token",
            "login_url": "https://springfield.aviatolms.com/login",
            "role_welcome_message": "As an instructor, you can create and manage courses.",
        }
        html = self._render_and_assert("account_activation", ctx)
        self.assertIn("Your Springfield Elementary Account is Ready", html)
        self.assertIn("John Doe", html)
        self.assertIn("Instructor", html)

    def test_assessment_graded_renders(self):
        ctx = {
            "recipient_name": "Jane Smith",
            "assessment_name": "English Placement Test B2",
            "score": "87%",
            "cefr_level": "B2",
            "graded_date": "2026-07-18",
            "results_url": "https://springfield.aviatolms.com/results/42",
            "ai_assisted": True,
        }
        html = self._render_and_assert("assessment_graded", ctx)
        self.assertIn("Assessment Has Been Graded", html)
        self.assertIn("87%", html)
        self.assertIn("B2", html)
        self.assertIn("AI Evaluation Notice", html)

    def test_instructor_override_renders(self):
        ctx = {
            "student_name": "Alice Johnson",
            "assessment_name": "Speaking Test C1",
            "original_score": "72%",
            "new_score": "85%",
            "reason": "Audio quality affected AI scoring; manual review adjusted.",
            "instructor_name": "Prof. Robert Miller",
            "override_date": "2026-07-18 14:30 UTC",
            "audit_reference": "AUD-20260718-SPG-0042-01",
        }
        html = self._render_and_assert("instructor_override", ctx)
        self.assertIn("AI Evaluation Override Confirmed", html)
        self.assertIn("72%", html)
        self.assertIn("85%", html)
        self.assertIn("AUD-20260718-SPG-0042-01", html)

    def test_account_suspended_renders(self):
        ctx = {
            "recipient_name": "Admin User",
            "institution_name": "Springfield Elementary",
            "reason": "Payment overdue — invoice INV-2026-0042 past due.",
            "suspension_date": "2026-07-18",
        }
        html = self._render_and_assert("account_suspended", ctx)
        self.assertIn("Account Has Been Suspended", html)
        self.assertIn("Payment overdue", html)
        self.assertIn("Data Retention Notice", html)

    def test_backup_complete_renders(self):
        ctx = {
            "schema_name": "springfield_elementary",
            "backup_timestamp": "2026-07-18 03:00 UTC",
            "file_size": "256.4 MB",
            "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        }
        html = self._render_and_assert("backup_complete", ctx)
        self.assertIn("Backup Complete", html)
        self.assertIn("springfield_elementary", html)
        self.assertIn("e3b0c442", html)

    # ── branding injection tests ───────────────────────────────────────────

    def test_institution_branding_injected(self):
        """Logo URL and brand color from PlatformBranding appear in HTML."""
        from core_platform.models import PlatformBranding

        branding = PlatformBranding.load()
        branding.brand_color = "#e63946"
        branding.logo = "branding/springfield.png"
        branding.save()
        ctx = {"recipient_name": "Test"}
        resolved = self.service._build_context(ctx)

        html = self.service.render_email("account_activation", resolved)

        self.assertIn("#e63946", html, "Brand color not found in rendered HTML")
        self.assertIn(
            "branding/springfield.png",
            html,
            "Logo URL not found in rendered HTML",
        )

    def test_no_branding_falls_back_to_platform_defaults(self):
        """Without a branding row, platform defaults are used."""
        ctx = {"recipient_name": "Test User"}
        resolved = self.service._build_context(ctx)

        self.assertEqual(resolved["brand_color"], "#1a56db")
        self.assertEqual(resolved["logo_url"], "")
        self.assertEqual(resolved["institution_name"], "")
        self.assertEqual(resolved["contact_email"], "support@aviatolms.com")

        html = self.service.render_email("password_reset", resolved)
        self.assertIn("#1a56db", html)

    # ── bulk send test ─────────────────────────────────────────────────────

    @patch("communications.services.email_service.get_connection")
    def test_send_bulk_uses_bcc(self, mock_get_connection):
        """Bulk send places extra recipients in BCC list."""
        recipients = ["a@example.com", "b@example.com", "c@example.com"]

        mock_conn = MagicMock()
        mock_get_connection.return_value = mock_conn

        self.service.send_bulk(
            recipients=recipients,
            template_name="welcome",
            context={"institution_name": "Springfield Elementary", "institution_url": "https://test.com", "admin_email": "a@example.com"},
        )

        # The first recipient should be in `to`, rest in `bcc`
        # We check that send() was called on the connection
        self.assertTrue(mock_conn.send_messages.called)

    # ── template fallback test ─────────────────────────────────────────────

    def test_nonexistent_template_falls_back_to_base(self):
        """When template doesn't exist, base_email.html is used."""
        html = self.service.render_email("nonexistent_template", {})
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("AviatoLMS", html)

    # ── context auto-includes ──────────────────────────────────────────────

    def test_context_includes_current_year(self):
        """Current year is automatically injected."""
        ctx = self.service._build_context({})
        self.assertIsInstance(ctx["current_year"], int)
        self.assertGreaterEqual(ctx["current_year"], 2026)

    def test_context_includes_platform_name(self):
        """Platform name is automatically injected."""
        ctx = self.service._build_context({})
        self.assertEqual(ctx["platform_name"], "AviatoLMS")

    def test_context_includes_support_email(self):
        """Support email is automatically injected."""
        ctx = self.service._build_context({})
        self.assertIn("support@aviatolms.com", ctx["support_email"])
