"""
LTI 1.3 platform tests.

Uses a fake external tool with its own RSA keypair (served via mocked JWKS)
to exercise the real protocol paths: OIDC login initiation → state → signed
platform id_token (verified with PyJWT against the platform JWKS) → Deep
Linking return signed by the tool → client_credentials token → AGS grade
passback into the gradebook → NRPS membership.
"""

import json
import time
import uuid
from unittest import mock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import Client
from jwt.algorithms import RSAAlgorithm

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

LOGIN_URL = "/api/lti/login/"
LAUNCH_URL = "/api/lti/launch/"
JWKS_URL = "/api/lti/jwks.json"
STATE_URL = "/api/lti/oidc/state/"
DL_RETURN_URL = "/api/lti/deep-linking/return/{deployment_id}/"
TOKEN_URL = "/api/lti/token/"
LINEITEMS_URL = "/api/lti/ags/lineitems/{deployment_id}/"
SCORES_URL = "/api/lti/ags/lineitems/{deployment_id}/{li_id}/scores/"
NRPS_URL = "/api/lti/nrps/membership/{deployment_id}/"
TOOLS_URL = "/api/lti/tools/"
DEPLOYMENTS_URL = "/api/lti/deployments/"
DEPLOYMENTS_CREATE_URL = "/api/lti/deployments/create/"

ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


# ── Fixtures & helpers ───────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def tool_keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def fake_tool_jwks(tool_keypair):
    jwk = RSAAlgorithm.to_jwk(tool_keypair.public_key(), as_dict=True)
    jwk.update({"use": "sig", "alg": "RS256", "kid": "tool-key-1"})
    return {"keys": [jwk]}


def _make_offering():
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"LTI Inst {suffix}", short_name=f"L{suffix}")
    today = __import__("django.utils.timezone", fromlist=["timezone"]).now().date()
    session = AcademicSession.objects.create(
        institution=institution,
        name=f"S{suffix}",
        code=f"S{suffix}",
        start_date=today,
        end_date=today,
    )
    term = Term.objects.create(
        session=session,
        name=f"T{suffix}",
        code=f"T{suffix}",
        start_date=today,
        end_date=today,
        registration_open=today,
        registration_close=today,
        add_deadline=today,
        drop_deadline=today,
        grade_submission_deadline=today,
    )
    course = Course.objects.create(
        code=f"LTI{suffix.upper()}", title="LTI Course", credits=1, institution=institution
    )
    return CourseOffering.objects.create(course=course, term=term, section="01")


PLATFORM_CLIENT_ID = "aviato-test-platform"


@pytest.fixture
def platform_config(db):
    """Deterministic platform identity for the test schema."""
    from lti.models import LtiPlatformConfig

    config = LtiPlatformConfig.get_solo()
    config.client_id = PLATFORM_CLIENT_ID
    config.save(update_fields=["client_id"])
    return config


@pytest.fixture
def tool(db, platform_config, fake_tool_jwks, tool_keypair):
    from lti.models import LtiTool

    with mock.patch("lti.services.requests.get") as mock_get:
        resp = mock.Mock(status_code=200)
        resp.raise_for_status = lambda: None
        resp.json.return_value = fake_tool_jwks
        mock_get.return_value = resp
        yield LtiTool.objects.create(
            name="Publisher Tool",
            oidc_initiation_url="https://tool.example.com/oidc/login",
            launch_url="https://tool.example.com/launch",
            deep_linking_url="https://tool.example.com/dl",
            jwks_url="https://tool.example.com/jwks.json",
        )


@pytest.fixture
def offering(db):
    return _make_offering()


@pytest.fixture
def deployment(db, tool, offering, admin_user):
    from lti.models import LtiDeployment

    return LtiDeployment.objects.create(tool=tool, course_offering=offering, created_by=admin_user)


@pytest.fixture
def admin_user(db):
    return CustomUser.objects.create_user(
        email=f"ltiadmin_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="L",
        last_name="Admin",
        role="institution_admin",
        is_staff=True,
        is_active=True,
    )


@pytest.fixture
def student(db):
    return CustomUser.objects.create_user(
        email=f"ltistudent_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="L",
        last_name="Student",
        role="student",
        is_active=True,
    )


def _spa_client():
    from rest_framework.test import APIClient

    return APIClient(SERVER_NAME=TEST_DOMAIN)


# ── Admin CRUD ───────────────────────────────────────────────────────────────


class TestToolAdmin:
    def test_admin_creates_and_updates_tool(self, admin_user):
        c = _spa_client()
        c.force_authenticate(admin_user)
        r = c.post(
            TOOLS_URL,
            {
                "name": "Lab Tool",
                "launch_url": "https://lab.example.com/lti",
                "oidc_initiation_url": "https://lab.example.com/oidc",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["client_id"].startswith("tool-")

        r = c.put(f"{TOOLS_URL}{r.data['id']}/", {"name": "Renamed Tool"}, format="json")
        assert r.status_code == 200 and r.data["name"] == "Renamed Tool"

    def test_student_cannot_manage_tools(self, student):
        c = _spa_client()
        c.force_authenticate(student)
        assert c.get(TOOLS_URL).status_code == 403
        assert c.post(TOOLS_URL, {"name": "x"}, format="json").status_code == 403

    def test_create_deployment(self, admin_user, tool, offering):
        c = _spa_client()
        c.force_authenticate(admin_user)
        r = c.post(
            DEPLOYMENTS_CREATE_URL,
            {"tool_id": tool.id, "course_offering": offering.id},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["deployment_id"]
        # Idempotent second placement
        r2 = c.post(
            DEPLOYMENTS_CREATE_URL,
            {"tool_id": tool.id, "course_offering": offering.id},
            format="json",
        )
        assert r2.status_code == 200 and r2.data["deployment_id"] == r.data["deployment_id"]

    def test_list_deployments_for_offering(self, admin_user, deployment, offering):
        c = _spa_client()
        c.force_authenticate(admin_user)
        r = c.get(f"{DEPLOYMENTS_URL}?offering={offering.id}")
        assert r.status_code == 200, r.content
        rows = r.data
        assert len(rows) == 1
        assert rows[0]["tool_name"] == "Publisher Tool"
        assert rows[0]["deep_linking"] is True


# ── Launch flow ──────────────────────────────────────────────────────────────


class TestLaunchFlow:
    def test_full_launch_produces_valid_id_token(self, admin_user, deployment):
        c = _spa_client()
        c.force_authenticate(admin_user)

        # 1. SPA requests an OIDC state
        r = c.post(STATE_URL, {"deployment_id": deployment.deployment_id}, format="json")
        assert r.status_code == 200, r.content
        state = r.data["state"]

        # 2. Tool-initiated login (OIDC third-party) with login_hint
        r = _spa_client().get(
            f"{LOGIN_URL}?iss=x&login_hint={admin_user.id}"
            f"&target_link_uri={deployment.tool.launch_url}"
            f"&lti_deployment_id={deployment.deployment_id}"
        )
        assert r.status_code == 200, r.content
        assert "state=" in json.loads(r.content)["redirect_url"]

        # 3. Exchange the state for the signed id_token (auto-submit form)
        r = c.post(LAUNCH_URL, {"state": state}, format="json")
        assert r.status_code == 200, r.content
        assert "id_token" in r.content.decode()

        # 4. The tool-side validation: verify against the platform JWKS
        token = _extract_id_token(r.content.decode())
        jwks = _spa_client().get(JWKS_URL).json()
        key = RSAAlgorithm.from_jwk(json.dumps(jwks["keys"][0]))
        claims = jwt.decode(token, key, algorithms=["RS256"], options={"verify_aud": False})
        assert claims["sub"] == str(admin_user.id)
        dl = "https://purl.imsglobal.org/spec/lti/claim/deployment_id"
        assert claims[dl] == deployment.deployment_id
        roles = "https://purl.imsglobal.org/spec/lti/claim/roles"
        assert any("Instructor" in role for role in claims[roles])
        ctx = "https://purl.imsglobal.org/spec/lti/claim/context"
        assert claims[ctx]["id"] == str(deployment.course_offering_id)
        # AGS + NRPS endpoints advertised
        assert "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint" in claims
        assert "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroles" in claims

    def test_state_is_single_use(self, admin_user, deployment):
        c = _spa_client()
        c.force_authenticate(admin_user)
        state = c.post(STATE_URL, {"deployment_id": deployment.deployment_id}, format="json").data[
            "state"
        ]
        assert c.post(LAUNCH_URL, {"state": state}, format="json").status_code == 200
        assert c.post(LAUNCH_URL, {"state": state}, format="json").status_code == 400

    def test_expired_state_rejected(self, admin_user, deployment):
        from django.utils import timezone

        from lti.models import Lti_oidc_state

        c = _spa_client()
        c.force_authenticate(admin_user)
        state = c.post(STATE_URL, {"deployment_id": deployment.deployment_id}, format="json").data[
            "state"
        ]
        st = Lti_oidc_state.objects.get(state=state)
        st.created_at = timezone.now() - timezone.timedelta(minutes=15)
        st.save(update_fields=["created_at"])
        assert c.post(LAUNCH_URL, {"state": state}, format="json").status_code == 400

    def test_anonymous_state_request_rejected(self, db):
        # DRF SessionAuthentication answers unauthenticated JSON with 403
        assert _spa_client().post(STATE_URL, {"deployment_id": "x"}, format="json").status_code in (
            401,
            403,
        )

    def test_login_initiation_unknown_user_rejected(self, db, deployment):
        r = _spa_client().get(
            f"{LOGIN_URL}?iss=x&login_hint=999999&target_link_uri={deployment.tool.launch_url}"
        )
        assert r.status_code == 403


def _extract_id_token(html: str) -> str:
    marker = 'name="id_token" value="'
    start = html.index(marker) + len(marker)
    end = html.index('"', start)
    return html[start:end]


# ── Deep Linking ─────────────────────────────────────────────────────────────


class TestDeepLinking:
    def test_instructor_dl_return_stores_content(self, admin_user, deployment, tool_keypair):
        c = _spa_client()
        c.force_authenticate(admin_user)
        state = c.post(
            STATE_URL,
            {"deployment_id": deployment.deployment_id, "deep_linking": True},
            format="json",
        ).data
        assert state["deep_linking"] is True
        state = state["state"]

        from lti.models import Lti_oidc_state

        nonce = Lti_oidc_state.objects.get(state=state).nonce
        now = int(time.time())
        content_jwt = jwt.encode(
            {
                "iss": tool_client_id(deployment),
                "aud": [PLATFORM_CLIENT_ID],
                "exp": now + 300,
                "iat": now,
                "nonce": nonce,
                "https://purl.imsglobal.org/spec/lti-dl/claim/msg_type": "LtiDeepLinkingResponse",
                "https://purl.imsglobal.org/spec/lti-dl/claim/content_items": [
                    {
                        "type": "ltiResourceLink",
                        "title": "Chapter 1 Quiz",
                        "url": "https://tool.example.com/content/quiz-1",
                        "custom": {"resource_id": "quiz-1"},
                    },
                    {"type": "link", "title": "Reading", "url": "https://example.com/read"},
                ],
                "https://purl.imsglobal.org/spec/lti-dl/claim/data": {
                    "deployment_id": deployment.deployment_id
                },
            },
            tool_keypair,
            algorithm="RS256",
            headers={"kid": "tool-key-1"},
        )

        r = c.post(
            DL_RETURN_URL.format(deployment_id=deployment.deployment_id),
            {"id_token": content_jwt, "state": state},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert json.loads(r.content)["detail"].startswith("Stored 2")

        from lti.models import LtiResourceLink

        links = LtiResourceLink.objects.filter(deployment=deployment)
        assert links.count() == 2
        assert links.filter(title="Chapter 1 Quiz", tool_resource_id="quiz-1").exists()

    def test_dl_return_requires_matching_deployment(self, admin_user, deployment, tool_keypair):
        other = _make_offering()
        from lti.models import LtiDeployment, LtiTool

        other_tool = LtiTool.objects.create(
            name="Other",
            oidc_initiation_url="https://o.example.com/oidc",
            launch_url="https://o.example.com/launch",
            deep_linking_url="https://o.example.com/dl",
        )
        other_deployment = LtiDeployment.objects.create(tool=other_tool, course_offering=other)

        c = _spa_client()
        c.force_authenticate(admin_user)
        state = c.post(
            STATE_URL,
            {"deployment_id": other_deployment.deployment_id, "deep_linking": True},
            format="json",
        ).data["state"]
        # Token claims to be for `deployment`'s tool but state belongs to the other one
        now = int(time.time())
        content_jwt = jwt.encode(
            {
                "iss": tool_client_id(deployment),
                "aud": ["aviatolms"],
                "exp": now + 300,
                "iat": now,
                "nonce": "whatever",
                "https://purl.imsglobal.org/spec/lti-dl/claim/msg_type": "LtiDeepLinkingResponse",
                "https://purl.imsglobal.org/spec/lti-dl/claim/content_items": [],
            },
            tool_keypair,
            algorithm="RS256",
        )
        r = c.post(
            DL_RETURN_URL.format(deployment_id=deployment.deployment_id),
            {"id_token": content_jwt, "state": state},
            format="json",
        )
        assert r.status_code == 400

    def test_deep_linking_hidden_from_students(self, student, deployment):
        c = _spa_client()
        c.force_authenticate(student)
        data = c.post(
            STATE_URL,
            {"deployment_id": deployment.deployment_id, "deep_linking": True},
            format="json",
        ).data
        assert data["deep_linking"] is False


def tool_client_id(deployment) -> str:
    return deployment.tool.client_id


# ── Services: token, AGS, NRPS ──────────────────────────────────────────────


def _client_assertion(tool, keypair, aud_url):
    now = int(time.time())
    return jwt.encode(
        {
            "iss": tool.client_id,
            "sub": tool.client_id,
            "aud": aud_url,
            "exp": now + 300,
            "iat": now,
            "jti": uuid.uuid4().hex,
        },
        keypair,
        algorithm="RS256",
        headers={"kid": "tool-key-1"},
    )


class TestServices:
    def test_token_endpoint_and_ags_round_trip(
        self, admin_user, student, deployment, tool, tool_keypair
    ):
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        component = AssessmentComponent.objects.create(
            name="Tool Quiz", course_offering=deployment.course_offering, max_score=10, weight=10
        )
        from academic.models.enrollment import Enrollment

        Enrollment.objects.create(
            student=student, course_offering=deployment.course_offering, status="active"
        )

        c = Client(SERVER_NAME=TEST_DOMAIN)
        aud = f"http://{TEST_DOMAIN}{TOKEN_URL}"

        # 1. Tool gets a service token via private_key_jwt
        response = c.post(
            TOKEN_URL,
            {
                "grant_type": "client_credentials",
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": _client_assertion(tool, tool_keypair, aud),
                "scope": "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem "
                "https://purl.imsglobal.org/spec/lti-ags/scope/score "
                "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly",
            },
        )
        assert response.status_code == 200, response.content
        token = json.loads(response.content)["access_token"]

        # 2. Create a lineitem
        r = c.post(
            LINEITEMS_URL.format(deployment_id=deployment.deployment_id),
            data=json.dumps({"scoreMaximum": 10, "label": "Quiz 1", "resourceId": "quiz-1"}),
            content_type="application/json",
            **{"HTTP_AUTHORIZATION": f"Bearer {token}"},
        )
        assert r.status_code == 201, r.content
        li = json.loads(r.content)
        assert li["scoreMaximum"] == 10.0

        # Link the lineitem to the gradebook component
        from lti.models import LtiLineItem

        li_row = LtiLineItem.objects.get(id=li["id"].rstrip("/").rsplit("/", 1)[-1])
        li_row.assessment_component = component
        li_row.save(update_fields=["assessment_component"])

        # 3. Tool sends a score
        r = c.post(
            SCORES_URL.format(deployment_id=deployment.deployment_id, li_id=li_row.id),
            data=json.dumps(
                {"userId": student.id, "scoreGiven": 8.5, "timestamp": "2026-09-29T10:00:00Z"}
            ),
            content_type="application/json",
            **{"HTTP_AUTHORIZATION": f"Bearer {token}"},
        )
        assert r.status_code == 201, r.content

        entry = ScoreEntry.objects.get(student=student, component=component)
        assert float(entry.earned_score) == 8.5
        assert entry.status == "graded"

        # 4. NRPS membership lists the enrolled student
        r = c.get(
            NRPS_URL.format(deployment_id=deployment.deployment_id),
            **{"HTTP_AUTHORIZATION": f"Bearer {token}"},
        )
        assert r.status_code == 200, r.content
        members = json.loads(r.content)["members"]
        assert any(m["user_id"] == str(student.id) for m in members)

    def test_nrps_scope_cannot_access_ags(self, deployment, tool, tool_keypair):
        c = Client(SERVER_NAME=TEST_DOMAIN)
        aud = f"http://{TEST_DOMAIN}{TOKEN_URL}"
        response = c.post(
            TOKEN_URL,
            {
                "grant_type": "client_credentials",
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": _client_assertion(tool, tool_keypair, aud),
                "scope": "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly",
            },
        )
        token = json.loads(response.content)["access_token"]
        r = c.post(
            LINEITEMS_URL.format(deployment_id=deployment.deployment_id),
            data=json.dumps({"scoreMaximum": 10}),
            content_type="application/json",
            **{"HTTP_AUTHORIZATION": f"Bearer {token}"},
        )
        assert r.status_code == 403

    def test_wrong_client_assertion_rejected(self, deployment, tool, tool_keypair):
        c = Client(SERVER_NAME=TEST_DOMAIN)
        r = c.post(
            TOKEN_URL,
            {
                "grant_type": "client_credentials",
                "client_assertion_type": ASSERTION_TYPE,
                "client_assertion": _client_assertion(
                    tool, tool_keypair, "https://wrong-aud.example"
                ),
                "scope": "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem",
            },
        )
        assert r.status_code == 400

    def test_unsigned_service_call_rejected(self, deployment):
        c = Client(SERVER_NAME=TEST_DOMAIN)
        r = c.get(NRPS_URL.format(deployment_id=deployment.deployment_id))
        assert r.status_code == 401
