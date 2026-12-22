"""P3 items 3 + 8: /api/v1 versioning and double-prefix route fixes.

The API patterns are defined once (``flexicash.urls.api_urlpatterns``)
and mounted at both ``/api/v1/`` (canonical, namespaced ``api-v1``) and
``/api/`` (deprecated alias, historical unnamespaced names). The former
``/api/api/...`` double-prefixed routes must not resolve.
"""
import uuid

import pytest
from django.urls import Resolver404, resolve, reverse
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix="versioning", role="instructor"):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Versioning",
        role=role,
        is_active=True,
    )


class TestVersionedMounts:
    def test_login_works_on_both_mounts(self, db):
        user = _user()
        for prefix in ("/api/v1", "/api"):
            client = APIClient(SERVER_NAME=TEST_DOMAIN)
            client.get(f"{prefix}/auth/csrf/")
            resp = client.post(
                f"{prefix}/auth/login/",
                {"email": user.email, "password": TEST_PASSWORD},
                format="json",
            )
            assert resp.status_code == 200, (prefix, resp.status_code)

    def test_offerings_works_on_both_mounts(self, db):
        user = _user()
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.force_authenticate(user)
        for prefix in ("/api/v1", "/api"):
            resp = client.get(f"{prefix}/offerings/")
            assert resp.status_code == 200, (prefix, resp.status_code)

    def test_reverse_namespaces(self):
        # Historical unnamespaced names keep resolving to the alias mount;
        # the canonical mount is reachable via the api-v1 namespace.
        assert reverse("api-login") == "/api/auth/login/"
        assert reverse("api-v1:api-login") == "/api/v1/auth/login/"
        assert reverse("offering-list") == "/api/offerings/"
        assert reverse("api-v1:offering-list") == "/api/v1/offerings/"

    def test_schema_publishes_v1_paths_only(self, db):
        user = _user()
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.force_authenticate(user)
        resp = client.get("/api/v1/schema/")
        assert resp.status_code == 200
        import yaml

        paths = yaml.safe_load(resp.content)["paths"]
        assert "/api/v1/offerings/" in paths
        assert "/api/v1/auth/login/" in paths
        # No unversioned operation paths (the alias mount is filtered out),
        # and no double-prefixed ones.
        assert paths
        assert all(p.startswith("/api/v1/") for p in paths), sorted(paths)[:5]


class TestDoublePrefixRemoved:
    @pytest.mark.parametrize("path", [
        "/api/api/scorm-packages/",
        "/api/api/originality/",
        "/api/api/scorm-runtime/1/commit/",
        "/api/api/item-chat/",
        "/api/api/notification-preferences/",
        "/api/v1/api/scorm-packages/",
    ])
    def test_double_prefixed_routes_do_not_resolve(self, path):
        with pytest.raises(Resolver404):
            resolve(path)

    @pytest.mark.parametrize("path", [
        "/api/scorm-packages/",
        "/api/v1/scorm-packages/",
        "/api/originality/",
        "/api/v1/originality/",
        "/api/scorm-runtime/1/commit/",
        "/api/v1/scorm-runtime/1/commit/",
        "/api/v1/item-chat/",
        "/api/notification-preferences/",
        "/api/v1/notification-preferences/",
        # mcp/connectors declare absolute api/ prefixes in their own
        # URLconfs; they are rebased onto both mounts.
        "/api/connectors/",
        "/api/v1/connectors/",
        "/api/mcp/",
        "/api/v1/mcp/",
    ])
    def test_clean_routes_resolve_on_both_mounts(self, path):
        assert resolve(path) is not None


class TestMfaAllowlistCoversV1:
    def test_auth_basics_allowed_on_both_mounts(self):
        from flexicash.api_versioning import VersionedMFAEnforcementMiddleware

        allowed = VersionedMFAEnforcementMiddleware.ALLOWED_PREFIXES
        for path in (
            "/api/auth/mfa/verify/",
            "/api/v1/auth/mfa/verify/",
            "/api/v1/auth/mfa/status/",
            "/api/v1/auth/csrf/",
            "/api/v1/auth/me/",
            "/api/v1/auth/logout/",
        ):
            assert path.startswith(allowed), path
        # Protected endpoints stay blocked on both mounts.
        assert not "/api/v1/offerings/".startswith(allowed)
        assert not "/api/offerings/".startswith(allowed)


class TestSeedCommandRename:
    def test_seed_demo_data_is_canonical_and_alias_kept(self):
        from django.core.management import get_commands

        commands = get_commands()
        assert commands.get("seed_demo_data") == "academic"
        assert commands.get("seed_tenant_data") == "academic"

        from academic.management.commands.seed_demo_data import (
            Command as DemoCommand,
        )
        from academic.management.commands.seed_tenant_data import (
            Command as AliasCommand,
        )

        assert issubclass(AliasCommand, DemoCommand)
        assert "Deprecated alias" in AliasCommand.help
