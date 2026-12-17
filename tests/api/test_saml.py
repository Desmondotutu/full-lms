"""
SAML 2.0 binding endpoint tests.

Builds REAL signed SAMLResponse documents with an in-test RSA keypair +
self-signed X.509 certificate, then drives the full SP flow: begin →
redirect URL → ACS POST → 200 with a live session. Signature verification
runs the production path (lxml exclusive c14n + cryptography RSA), so the
fixtures exercise exactly what a real ADFS/Shibboleth IdP would send.
"""

import base64
import urllib.parse
import uuid
import zlib
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from lxml import etree
from rest_framework.test import APIClient

from accounts.models.sso_config import SsoConfig

User = get_user_model()

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

BEGIN_URL = "/api/auth/sso/saml/begin/"
ACS_URL = "/api/auth/sso/saml/acs/"
METADATA_URL = "/api/auth/sso/saml/metadata/"
CONFIG_URL = "/api/auth/sso/config/"
ME_URL = "/api/auth/me/"

IDP_ENTITY = "https://idp.university.test/saml/metadata"
SP_ENTITY = "http://test.localhost/api/auth/sso/saml/acs/"
ACS = SP_ENTITY
ISSUER_URL = "https://idp.university.test"


@pytest.fixture(scope="module")
def rsa_keypair():
    return rsa_generate()


def rsa_generate():
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def idp_cert_pem(rsa_keypair):
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "university-idp-test"),
        ]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(rsa_keypair.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(days=1))
        .not_valid_after(datetime.now(UTC) + timedelta(days=365))
        .sign(rsa_keypair, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _pem_private(rsa_keypair) -> str:
    return rsa_keypair.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


# ── Fake IdP: builds real signed SAMLResponses ───────────────────────────


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _sign_enveloped(parent, key, *, exclude=None):
    """Attach an enveloped XML-DSig Signature over `parent` (c14n-excl)."""
    import hashlib as _hashlib

    ds = "http://www.w3.org/2000/09/xmldsig#"
    nsmap = {"ds": ds}
    target_id = parent.get("ID")
    sig = etree.Element(f"{{{ds}}}Signature", nsmap=nsmap)
    signed_info = etree.SubElement(sig, f"{{{ds}}}SignedInfo")
    cm = etree.SubElement(signed_info, f"{{{ds}}}CanonicalizationMethod")
    cm.set("Algorithm", "http://www.w3.org/2001/10/xml-exc-c14n#")
    sm = etree.SubElement(signed_info, f"{{{ds}}}SignatureMethod")
    sm.set("Algorithm", "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256")
    ref = etree.SubElement(signed_info, f"{{{ds}}}Reference")
    ref.set("URI", "#" + target_id)
    tr = etree.SubElement(ref, f"{{{ds}}}Transforms")
    trm = etree.SubElement(tr, f"{{{ds}}}Transform")
    trm.set("Algorithm", "http://www.w3.org/2000/09/xmldsig#enveloped-signature")
    dm = etree.SubElement(ref, f"{{{ds}}}DigestMethod")
    dm.set("Algorithm", "http://www.w3.org/2001/04/xmlenc#sha256")

    # Digest over the element WITHOUT its Signature child.
    clone = etree.fromstring(etree.tostring(parent))
    for s in clone.findall(f"./{{{ds}}}Signature"):
        clone.remove(s)
    digest = _hashlib.sha256(
        etree.tostring(clone, method="c14n", exclusive=True, with_comments=False)
    ).digest()
    dv = etree.SubElement(ref, f"{{{ds}}}DigestValue")
    dv.text = base64.b64encode(digest).decode()

    sig_value = key.sign(
        etree.tostring(signed_info, method="c14n", exclusive=True, with_comments=False),
        asym_padding.PKCS1v15(),
        hashes.SHA256(),
    )
    sv = etree.SubElement(sig, f"{{{ds}}}SignatureValue")
    sv.text = base64.b64encode(sig_value).decode()
    parent.insert(0, sig)
    return sig


def _build_response(
    rsa_keypair,
    *,
    email,
    in_response_to=None,
    destination=ACS,
    audience=SP_ENTITY,
    issuer=IDP_ENTITY,
    now=None,
    sign_assertion=True,
    sign_response=False,
    not_before_shift=None,
    not_after_shift=None,
    assertion_id=None,
):
    now = now or datetime.now(UTC)
    aid = assertion_id or "_a" + uuid.uuid4().hex
    samlp = "urn:oasis:names:tc:SAML:2.0:protocol"
    saml = "urn:oasis:names:tc:SAML:2.0:assertion"
    nsmap = {"samlp": samlp, "saml": saml}

    resp = etree.Element(f"{{{samlp}}}Response", nsmap=nsmap)
    resp.set("ID", "_r" + uuid.uuid4().hex)
    resp.set("Version", "2.0")
    resp.set("IssueInstant", _iso(now))
    resp.set("Destination", destination)
    if in_response_to:
        resp.set("InResponseTo", in_response_to)
    if sign_response:
        resp.set("ID", resp.get("ID"))
    riss = etree.SubElement(resp, f"{{{saml}}}Issuer")
    riss.text = issuer
    st = etree.SubElement(resp, f"{{{samlp}}}Status")
    stc = etree.SubElement(st, f"{{{samlp}}}StatusCode")
    stc.set("Value", "urn:oasis:names:tc:SAML:2.0:status:Success")

    assertion = etree.SubElement(resp, f"{{{saml}}}Assertion")
    assertion.set("ID", aid)
    assertion.set("Version", "2.0")
    assertion.set("IssueInstant", _iso(now))
    aiss = etree.SubElement(assertion, f"{{{saml}}}Issuer")
    aiss.text = issuer
    subj = etree.SubElement(assertion, f"{{{saml}}}Subject")
    nid = etree.SubElement(subj, f"{{{saml}}}NameID")
    nid.text = email
    sc = etree.SubElement(subj, f"{{{saml}}}SubjectConfirmation")
    sc.set("Method", "urn:oasis:names:tc:SAML:2.0:cm:bearer")
    scd = etree.SubElement(sc, f"{{{saml}}}SubjectConfirmationData")
    scd.set("Recipient", destination)
    scd.set("NotOnOrAfter", _iso(now + timedelta(minutes=5)))
    if in_response_to:
        scd.set("InResponseTo", in_response_to)
    cond = etree.SubElement(assertion, f"{{{saml}}}Conditions")
    cond.set("NotBefore", _iso(now + (not_before_shift or timedelta(0))))
    cond.set("NotOnOrAfter", _iso(now + timedelta(minutes=5) + (not_after_shift or timedelta(0))))
    ar = etree.SubElement(cond, f"{{{saml}}}AudienceRestriction")
    aud = etree.SubElement(ar, f"{{{saml}}}Audience")
    aud.text = audience
    attr_stmt = etree.SubElement(assertion, f"{{{saml}}}AttributeStatement")
    for name, value in (("email", email), ("givenName", "Sela"), ("sn", "Mly")):
        at = etree.SubElement(attr_stmt, f"{{{saml}}}Attribute")
        at.set("Name", name)
        av = etree.SubElement(at, f"{{{saml}}}AttributeValue")
        av.text = value

    if sign_assertion:
        # Sign the assertion BEFORE embedding: digest must match final content.
        assertion_copy = etree.fromstring(etree.tostring(assertion))
        _sign_enveloped(assertion_copy, rsa_keypair)
        resp.remove(assertion)
        resp.append(assertion_copy)
    if sign_response:
        _sign_enveloped(resp, rsa_keypair)
    return etree.tostring(resp, xml_declaration=True, encoding="UTF-8")


def _b64_response(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


@pytest.fixture
def saml_config(db, idp_cert_pem, rsa_keypair):
    return SsoConfig.objects.create(
        enabled=False,
        saml_enabled=True,
        label="University SAML",
        saml_idp_entity_id=IDP_ENTITY,
        saml_sso_url=ISSUER_URL + "/sso",
        saml_idp_certificate=idp_cert_pem,
        saml_sp_private_key=_pem_private(rsa_keypair),
        default_role="student",
    )


# ── Helpers (mirror test_sso.py) ──────────────────────────────────────


def _client() -> APIClient:
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _session_for(client: APIClient):
    from importlib import import_module

    from django.conf import settings

    engine = import_module(settings.SESSION_ENGINE)
    cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    return engine.SessionStore(session_key=cookie.value)


def _begin(client: APIClient, next_url=None):
    resp = client.get(BEGIN_URL + (f"?next={next_url}" if next_url else ""))
    assert resp.status_code == 200, resp.content
    states = _session_for(client).get("saml_state") or {}
    state, entry = next(iter(states.items()))
    return resp.data["redirect_url"], state, entry["request_id"]


def _acs_post(client, raw_xml, state=None):
    data = {"SAMLResponse": _b64_response(raw_xml)}
    if state:
        data["RelayState"] = state
    return client.post(ACS_URL, data, format="multipart")


def _make_admin(**extra):
    return User.objects.create_user(
        email=f"admin_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="Tena",
        last_name="Ntadmin",
        role="institution_admin",
        is_staff=True,
        is_active=True,
        **extra,
    )


def _make_user(email=None, **extra):
    return User.objects.create_user(
        email=email or f"saml_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="Sam",
        last_name="Local",
        role="student",
        is_active=True,
        **extra,
    )


# ── begin + metadata ────────────────────────────────────────────────────


class TestSamlBegin:
    def test_begin_builds_deflated_signed_request(self, saml_config, rsa_keypair, db):
        c = _client()
        redirect_url, state, request_id = _begin(c, "/dashboard")
        assert redirect_url.startswith(ISSUER_URL + "/sso?")
        params = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_url).query)
        assert params["SigAlg"] == ["http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"]
        assert params["RelayState"] == [state]
        raw = zlib.decompress(base64.b64decode(params["SAMLRequest"][0]), -15)
        doc = etree.fromstring(raw)
        assert doc.get("ID") == request_id
        assert doc.get("AssertionConsumerServiceURL").endswith("/saml/acs/")
        assert doc.find(".//{urn:oasis:names:tc:SAML:2.0:assertion}Issuer").text == SP_ENTITY

    def test_begin_409_when_saml_disabled(self, db):
        resp = _client().get(BEGIN_URL)
        assert resp.status_code == 409

    def test_begin_400_when_idp_fields_missing(self, db, idp_cert_pem):
        SsoConfig.objects.create(saml_enabled=True, saml_idp_certificate=idp_cert_pem)
        resp = _client().get(BEGIN_URL)
        assert resp.status_code == 400

    def test_begin_unsigned_request_when_no_sp_key(self, db, idp_cert_pem):
        SsoConfig.objects.create(
            saml_enabled=True,
            saml_idp_entity_id=IDP_ENTITY,
            saml_sso_url=ISSUER_URL + "/sso",
            saml_idp_certificate=idp_cert_pem,
        )
        resp = _client().get(BEGIN_URL)
        assert resp.status_code == 200
        q = urllib.parse.parse_qs(urllib.parse.urlparse(resp.data["redirect_url"]).query)
        assert "Signature" not in q and "SigAlg" not in q


class TestSamlMetadata:
    def test_metadata_serves_entity_descriptor(self, saml_config, db):
        resp = _client().get(METADATA_URL)
        assert resp.status_code == 200
        assert resp["Content-Type"].startswith("application/samlmetadata+xml")
        doc = etree.fromstring(resp.content)
        assert doc.get("entityID") == SP_ENTITY
        acs_el = doc.find(".//{urn:oasis:names:tc:SAML:2.0:metadata}AssertionConsumerService")
        assert acs_el.get("Location").endswith("/saml/acs/")

    def test_metadata_409_when_not_configured(self, db):
        assert _client().get(METADATA_URL).status_code == 409


# ── ACS ─────────────────────────────────────────────────────────────────


class TestSamlAcs:
    def test_full_flow_provisions_and_logs_in(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c, "/dashboard")
        raw = _build_response(
            rsa_keypair,
            email=f"fresh.{uuid.uuid4().hex[:6]}@university.test",
            in_response_to=request_id,
        )
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 200, resp.content

        user = User.objects.get(email__endswith="@university.test", first_name="Sela")
        assert user.role == "student"
        assert not user.has_usable_password()
        me = c.get(ME_URL)
        assert me.status_code == 200 and me.data["email"] == user.email

    def test_existing_user_linked(self, saml_config, rsa_keypair, db):
        user = _make_user(f"linked.{uuid.uuid4().hex[:6]}@university.test")
        user.first_name = ""
        user.is_email_verified = False
        user.save()
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(rsa_keypair, email=user.email, in_response_to=request_id)
        assert _acs_post(c, raw, state).status_code == 200
        user.refresh_from_db()
        assert user.first_name == "Sela"
        assert user.is_email_verified is True

    def test_bad_signature_rejected(self, saml_config, rsa_keypair, db):
        attacker = rsa_generate()
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(attacker, email="evil@university.test", in_response_to=request_id)
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 400
        assert not User.objects.filter(email="evil@university.test").exists()

    def test_wrong_issuer_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(
            rsa_keypair,
            email="x@university.test",
            in_response_to=request_id,
            issuer="https://evil.example.com/saml",
        )
        assert _acs_post(c, raw, state).status_code == 400

    def test_expired_assertion_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(
            rsa_keypair,
            email="old@university.test",
            in_response_to=request_id,
            now=datetime.now(UTC) - timedelta(minutes=30),
        )
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 400
        assert "expired" in resp.data["detail"].lower()

    def test_future_assertion_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(
            rsa_keypair,
            email="fut@university.test",
            in_response_to=request_id,
            now=datetime.now(UTC) + timedelta(hours=2),
        )
        assert _acs_post(c, raw, state).status_code == 400

    def test_wrong_audience_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(
            rsa_keypair,
            email="a@university.test",
            in_response_to=request_id,
            audience="https://other-sp.example.com",
        )
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 400
        assert "application" in resp.data["detail"].lower()

    def test_in_response_to_mismatch_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(
            rsa_keypair, email="x@university.test", in_response_to="_some-other-request"
        )
        assert _acs_post(c, raw, state).status_code == 400

    def test_replayed_assertion_rejected(self, saml_config, rsa_keypair, db):
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(rsa_keypair, email="rep@university.test", in_response_to=request_id)
        assert _acs_post(c, raw, state).status_code == 200
        # Second flow: new state + request id, but SAME assertion ID → replay.
        _, state2, request_id2 = _begin(c)
        raw2 = _build_response(
            rsa_keypair,
            email="rep@university.test",
            in_response_to=request_id2,
            assertion_id=etree.fromstring(raw)
            .find(".//{urn:oasis:names:tc:SAML:2.0:assertion}Assertion")
            .get("ID"),
        )
        resp = _acs_post(c, raw2, state2)
        assert resp.status_code == 400
        assert "already used" in resp.data["detail"].lower()

    def test_relay_state_required(self, saml_config, rsa_keypair, db):
        raw = _build_response(rsa_keypair, email="x@university.test")
        resp = _acs_post(_client(), raw)
        assert resp.status_code == 400

    def test_multipart_required_when_no_response(self, saml_config, db):
        resp = _client().post(ACS_URL, {"RelayState": "junk"}, format="multipart")
        assert resp.status_code == 400

    def test_mfa_pending_after_login_for_device_user(self, saml_config, rsa_keypair, db):
        from django_otp.plugins.otp_totp.models import TOTPDevice

        user = _make_user(f"mfa.{uuid.uuid4().hex[:6]}@university.test")
        TOTPDevice.objects.create(
            user=user, name="authenticator", confirmed=True, digits=6, tolerance=1
        )
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(rsa_keypair, email=user.email, in_response_to=request_id)
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 200
        assert resp.data.get("mfa_required") is True
        assert c.get("/api/enrollments/").status_code == 403

    def test_domain_restriction_blocks_outsiders(self, saml_config, rsa_keypair, db):
        SsoConfig.objects.update(restrict_email_domain="university.test")
        c = _client()
        _, state, request_id = _begin(c)
        raw = _build_response(rsa_keypair, email="intruder@gmail.com", in_response_to=request_id)
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 403
        assert not User.objects.filter(email="intruder@gmail.com").exists()

    def test_idp_initiated_unsolicited_response_rejected(self, saml_config, rsa_keypair, db):
        # Only SP-initiated flows exist here: begin() minted the state and the
        # AuthnRequest ID, so an unsolicited response cannot complete sign-in.
        c = _client()
        _, state, _ = _begin(c)
        raw = _build_response(rsa_keypair, email="idpin@university.test", in_response_to=None)
        resp = _acs_post(c, raw, state)
        assert resp.status_code == 400


# ── config API ────────────────────────────────────────────────────────


class TestSamlConfigAPI:
    def test_private_key_write_only(self, db, idp_cert_pem, rsa_keypair):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(
            CONFIG_URL,
            {
                "saml_enabled": True,
                "saml_idp_entity_id": IDP_ENTITY,
                "saml_sso_url": ISSUER_URL + "/sso",
                "saml_idp_certificate": idp_cert_pem,
                "saml_sp_private_key": _pem_private(rsa_keypair),
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.data["has_saml_sp_private_key"] is True
        assert "saml_sp_private_key" not in resp.data
        config = SsoConfig.objects.get()
        assert config.saml_sp_private_key == _pem_private(rsa_keypair)

        c.put(CONFIG_URL, {"label": "renamed"}, format="json")
        config.refresh_from_db()
        assert config.saml_sp_private_key == _pem_private(rsa_keypair)

    def test_enable_saml_requires_idp_fields(self, db):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(CONFIG_URL, {"saml_enabled": True}, format="json")
        assert resp.status_code == 400

    def test_oidc_and_saml_mutually_exclusive(self, db, idp_cert_pem):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(
            CONFIG_URL,
            {
                "enabled": True,
                "issuer": ISSUER_URL,
                "client_id": "x",
                "client_secret": "y",
                "saml_enabled": True,
                "saml_idp_entity_id": IDP_ENTITY,
                "saml_sso_url": ISSUER_URL + "/sso",
                "saml_idp_certificate": idp_cert_pem,
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "both" in resp.data["detail"].lower()

    def test_config_requires_manager(self, db):
        c = _client()
        c.force_authenticate(user=_make_user())
        assert c.get(CONFIG_URL).status_code == 403
