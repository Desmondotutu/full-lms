"""Tests for the institution-seed preflight checker.

These exercise the pure static-analysis helpers, so no Django setup or
DB is involved.
"""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest

from tests.aviation.institution_seed_preflight import (
    _body_seeds_institution,
    _class_creates_institution,
    _collection_segment,
    _module_constants,
    _resolve_url,
    analyze_file,
)

SCOPED = {"simulators", "compliance-audits", "safety-risks", "bookings"}


# ── _module_constants / _resolve_url ────────────────────────────────────────


def test_module_constants_resolves_fstring_chains():
    tree = ast.parse(
        textwrap.dedent("""
        API = "/api/aviation"
        AUDITS = f"{API}/compliance-audits"
        DETAIL = f"{AUDITS}/42/"
    """)
    )
    constants = _module_constants(tree)
    assert constants == {
        "API": "/api/aviation",
        "AUDITS": "/api/aviation/compliance-audits",
        "DETAIL": "/api/aviation/compliance-audits/42/",
    }


def test_resolve_url_handles_name_constant_and_binop():
    tree = ast.parse('API = "/api/aviation"\n')
    constants = _module_constants(tree)
    expr = ast.parse('API + "/simulators/"', mode="eval").body
    assert _resolve_url(expr, constants) == "/api/aviation/simulators/"


def test_resolve_url_marks_dynamic_parts():
    expr = ast.parse('f"{client_id}/simulators/"', mode="eval").body
    assert _resolve_url(expr, {}) == "{?}/simulators/"


def test_resolve_url_returns_none_for_unresolvable():
    expr = ast.parse("some_call()", mode="eval").body
    assert _resolve_url(expr, {}) is None


# ── _collection_segment ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url,expected",
    [
        ("/api/aviation/simulators/", "simulators"),
        ("/api/aviation/compliance-audits", "compliance-audits"),
        ("/api/aviation/simulators/close/", "simulators"),  # list-level action
        ("/api/aviation/simulators/42/", None),  # literal-pk detail
        ("/api/aviation/compliance-audits/42/", None),  # literal-pk detail
        ("/api/aviation/flight-logs/", None),  # not scoped
        ("/api/other/simulators/", None),  # wrong prefix
        ("no-url-here", None),
    ],
)
def test_collection_segment(url, expected):
    assert _collection_segment(url, SCOPED) == expected


def test_collection_segment_skips_dynamic_urls():
    assert _collection_segment("{?}/simulators/", SCOPED) is None
    assert _collection_segment("/api/aviation/{?}/", SCOPED) is None


def test_module_constants_unwrap_formatted_values():
    tree = ast.parse(
        textwrap.dedent("""
        API = "/api/aviation"
        AUDITS = f"{API}/compliance-audits"
    """)
    )
    constants = _module_constants(tree)
    assert constants["AUDITS"] == "/api/aviation/compliance-audits"


def test_resolve_url_follows_fstring_constants():
    tree = ast.parse('API = "/api/aviation"\nAUDITS = f"{API}/compliance-audits"\n')
    constants = _module_constants(tree)
    expr = ast.parse('f"{AUDITS}/"', mode="eval").body
    assert _resolve_url(expr, constants) == "/api/aviation/compliance-audits/"


def test_module_constants_follow_sibling_import(tmp_path):
    (tmp_path / "test_base.py").write_text('API = "/api/aviation"\n', encoding="utf-8")
    tree = ast.parse('from tests.aviation.test_base import API\nRISKS = f"{API}/safety-risks"\n')
    constants = _module_constants(tree, tmp_path)
    assert constants == {
        "API": "/api/aviation",
        "RISKS": "/api/aviation/safety-risks",
    }


def test_end_to_end_imported_constant_violation(tmp_path):
    (tmp_path / "test_base.py").write_text('API = "/api/aviation"\n', encoding="utf-8")
    path = tmp_path / "test_importer.py"
    path.write_text(
        textwrap.dedent("""
        from tests.aviation.test_base import API

        RISKS = f"{API}/safety-risks"

        class TestUnseeded:
            def test_register_risk(self, client):
                r = client.post(f"{RISKS}/", {}, format="json")
                assert r.status_code == 201
    """),
        encoding="utf-8",
    )
    violations = analyze_file(path, SCOPED)
    assert len(violations) == 1
    assert violations[0].test == "TestUnseeded.test_register_risk"
    assert violations[0].endpoint == "/api/aviation/safety-risks/"


# ── _class_creates_institution ──────────────────────────────────────────────


def test_viewset_with_resolve_write_institution_is_scoped():
    tree = ast.parse(
        textwrap.dedent("""
        class AuditViewSet:
            def perform_create(self, serializer):
                resolve_write_institution(self.request)
                serializer.save()
    """)
    )
    cls = tree.body[0]
    assert _class_creates_institution(cls) is True


def test_viewset_with_serializer_save_institution_is_scoped():
    tree = ast.parse(
        textwrap.dedent("""
        class SimViewSet:
            def perform_create(self, serializer):
                serializer.save(institution=self.request.user.institution)
    """)
    )
    assert _class_creates_institution(tree.body[0]) is True


def test_plain_viewset_is_not_scoped():
    tree = ast.parse(
        textwrap.dedent("""
        class PlainViewSet:
            def perform_create(self, serializer):
                serializer.save(owner=self.request.user)
    """)
    )
    assert _class_creates_institution(tree.body[0]) is False


# ── _body_seeds_institution ─────────────────────────────────────────────────


def test_body_seeds_institution_detects_direct_create():
    body = ast.parse("Institution.objects.create(name='X')\n").body
    assert _body_seeds_institution(body) is True


def test_body_seeds_institution_detects_named_helper():
    body = ast.parse("_seed_institution(name='X')\n").body
    assert _body_seeds_institution(body) is True


def test_body_seeds_institution_negative():
    body = ast.parse("Simulator.objects.create(name='X')\nmake_user('pilot')\n").body
    assert _body_seeds_institution(body) is False


# ── end-to-end: analyze_file on synthetic modules ──────────────────────────


def _parse(tmp_path: Path, source: str) -> list:
    path = tmp_path / "test_synthetic.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return analyze_file(path, SCOPED)


def test_violation_for_unseeded_post(tmp_path):
    violations = _parse(
        tmp_path,
        """
        import pytest

        class TestUnseeded:
            @pytest.mark.django_db
            def test_create_simulator(self, client):
                response = client.post("/api/aviation/simulators/", {}, format="json")
                assert response.status_code == 201
    """,
    )
    assert len(violations) == 1
    v = violations[0]
    assert v.test == "TestUnseeded.test_create_simulator"
    assert v.endpoint == "/api/aviation/simulators/"
    assert "simulators" in v.reason


def test_no_violation_when_institution_fixture_param(tmp_path):
    violations = _parse(
        tmp_path,
        """
        import pytest

        @pytest.fixture
        def institution():
            from aviation.models import Institution
            return Institution.objects.create(name="inst")

        class TestSeeded:
            @pytest.mark.django_db
            def test_create_simulator(self, client, institution):
                response = client.post("/api/aviation/simulators/", {}, format="json")
                assert response.status_code == 201
    """,
    )
    assert violations == []


def test_no_violation_when_body_seeds(tmp_path):
    violations = _parse(
        tmp_path,
        """
        class TestSeedsInline:
            def test_create_audit(self, client):
                Institution.objects.create(name="inst")
                response = client.post("/api/aviation/compliance-audits/", {}, format="json")
                assert response.status_code == 201
    """,
    )
    assert violations == []


def test_no_violation_for_detail_urls_and_unscoped_segments(tmp_path):
    violations = _parse(
        tmp_path,
        """
        class TestOther:
            def test_close_simulator(self, client):
                response = client.post("/api/aviation/simulators/42/close/", {}, format="json")
                assert response.status_code == 200

            def test_create_flight_log(self, client):
                response = client.post("/api/aviation/flight-logs/", {}, format="json")
                assert response.status_code == 201
    """,
    )
    assert violations == []


def test_no_violation_for_non_aviation_urls(tmp_path):
    violations = _parse(
        tmp_path,
        """
        class TestOther:
            def test_login(self, client):
                response = client.post("/api/token/", {}, format="json")
                assert response.status_code == 200
    """,
    )
    assert violations == []


def test_transitive_fixture_seeding(tmp_path):
    violations = _parse(
        tmp_path,
        """
        import pytest

        @pytest.fixture
        def tenant(institution):
            return institution

        @pytest.fixture
        def institution():
            from aviation.models import Institution
            return Institution.objects.create(name="inst")

        class TestTransitive:
            def test_create_simulator(self, client, tenant):
                response = client.post("/api/aviation/simulators/", {}, format="json")
                assert response.status_code == 201
    """,
    )
    assert violations == []


def test_preflight_skip_marker(tmp_path):
    violations = _parse(
        tmp_path,
        """
        class TestSkipped:
            def test_create_simulator(self, client):
                response = client.post("/api/aviation/simulators/", {}, format="json")  # preflight-skip
                assert response.status_code == 201
    """,
    )
    assert violations == []


def test_violation_through_module_helper(tmp_path):
    violations = _parse(
        tmp_path,
        """
        def _post_simulator(client):
            return client.post("/api/aviation/simulators/", {}, format="json")

        class TestViaHelper:
            def test_create(self, client):
                response = _post_simulator(client)
                assert response.status_code == 201
    """,
    )
    assert len(violations) == 1
    assert violations[0].test == "TestViaHelper.test_create"
