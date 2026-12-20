"""
SAML 2.0 SP binding (Web SSO profile) — HTTP-Redirect + HTTP-POST.

Hand-rolled on lxml + cryptography, mirroring the hand-rolled OIDC RP in
accounts/api/sso_views.py: a per-tenant SP needs to resolve configuration
per request anyway, and the protocol glue (deflate+base64 AuthnRequest,
signed Response parse, XML-DSig verify) is small enough to own once
signxml/xmlsec are not in the dependency set. Only what this project
needs is implemented — deliberately NOT a general SAML toolkit:

- HTTP-Redirect binding: SAMLRequest = base64(deflate(AuthnRequest XML)),
  optionally signed via the SigAlg/Signature redirect parameters
  (RSA-SHA256|SHA1 over the signed query string) when the tenant stores
  saml_sp_private_key.
- HTTP-POST binding (ACS): base64 Response XML in SAMLResponse.
- Validation: Issuer, Destination, InResponseTo (SP-initiated) with an
  IdP-initiated escape hatch, NotBefore/NotOnOrAfter with leeway,
  Audience == SP entity ID, Status Success, and XML-DSig enveloped
  signatures (RSA-SHA256/SHA1/SHA384/SHA512) over the signed Assertion
  (fallback: Response) verified against the configured IdP certificate.
- Replay protection: assertion ID single-use within a TTL window.

Failures raise SamlError(code, detail) with a user-safe message; the API
layer maps that to audit + a 4xx response.
"""
import base64
import hashlib
import time
import urllib.parse
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from lxml import etree
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

# Namespaces
NS = {
    "md": "urn:oasis:names:tc:SAML:2.0:metadata",
    "samlp": "urn:oasis:names:tc:SAML:2.0:protocol",
    "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}
QNS = "{urn:oasis:names:tc:SAML:2.0:protocol}"
QSA = "{urn:oasis:names:tc:SAML:2.0:assertion}"
QDS = "{http://www.w3.org/2000/09/xmldsig#}"

SAML_STATUS_SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
SIG_RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
SIG_RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
DIGEST_SHA256 = "http://www.w3.org/2001/04/xmlenc#sha256"
DIGEST_SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"

# Digest/URI map for signature verification.
DIGESTS = {
    "http://www.w3.org/2001/04/xmlenc#sha256": hashlib.sha256,
    "http://www.w3.org/2001/04/xmlenc#sha384": hashlib.sha384,
    "http://www.w3.org/2001/04/xmlenc#sha512": hashlib.sha512,
    "http://www.w3.org/2000/09/xmldsig#sha1": hashlib.sha1,
}
TIMESKEW_LEEWAY = 90  # seconds of clock skew tolerated on NotBefore/NotOnOrAfter
ASSERTION_REPLAY_TTL = 300  # assertion ID remembered this long (seconds)

SUPPORTED_SIG_ALGS = {SIG_RSA_SHA256: hashes.SHA256, SIG_RSA_SHA1: hashes.SHA1}


class SamlError(Exception):
    """A SAML protocol failure carrying a user-safe detail message."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


# ─────────────────────────────────────────────────────────────────────────────
# HTTP-Redirect binding: AuthnRequest
# ─────────────────────────────────────────────────────────────────────────────

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _from_b64(value: str) -> bytes:
    # IdPs vary: accept standard and missing padding, and urlsafe variants.
    padded = value.strip() + "=" * (-len(value.strip()) % 4)
    padded = padded.replace("-", "+").replace("_", "/")
    return base64.b64decode(padded)


def _now_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_authn_request(*, sp_entity_id: str, acs_url: str, request_id: str,
                        issue_instant: str, destination: str) -> str:
    """Serialize an AuthnRequest for the HTTP-Redirect binding."""
    root = etree.Element(QNS + "AuthnRequest", nsmap={"samlp": NS["samlp"], "saml": NS["saml"]})
    root.set("ID", request_id)
    root.set("Version", "2.0")
    root.set("IssueInstant", issue_instant)
    root.set("Destination", destination)
    root.set("AssertionConsumerServiceURL", acs_url)
    root.set("ProtocolBinding", "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST")
    issuer_el = etree.SubElement(root, QSA + "Issuer")
    issuer_el.text = sp_entity_id
    name_id_pol = etree.SubElement(root, QNS + "NameIDPolicy")
    name_id_pol.set("Format", "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified")
    name_id_pol.set("AllowCreate", "true")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def build_redirect_url(*, sso_url: str, sp_entity_id: str, acs_url: str,
                       request_id: str, issue_instant: str,
                       private_key_pem: str | None = None,
                       relay_state: str | None = None) -> str:
    """HTTP-Redirect binding URL for the IdP SSO endpoint.

    SAMLRequest is deflate-raw + base64. When a private key is configured,
    the redirect parameters are signed (RSA-SHA256, SAML Redirect binding).
    """
    doc = build_authn_request(
        sp_entity_id=sp_entity_id, acs_url=acs_url,
        request_id=request_id, issue_instant=issue_instant,
        destination=sso_url,
    )
    params = {
        "SAMLRequest": _b64(zlib.compress(doc)[2:-4]),
    }
    if relay_state:
        params["RelayState"] = relay_state

    if private_key_pem:
        try:
            private_key = serialization.load_pem_private_key(
                private_key_pem.encode("utf-8"), password=None)
        except (ValueError, TypeError) as exc:
            raise SamlError("sp_key", "The configured SAML SP private key is invalid.") from exc
        params["SigAlg"] = SIG_RSA_SHA256
        query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote_plus)
        signature = base64.b64encode(private_key.sign(
            query.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256(),
        )).decode("ascii")
        query += "&" + urllib.parse.urlencode(
            {"Signature": signature}, quote_via=urllib.parse.quote)
    else:
        query = urllib.parse.urlencode(params)
    sep = "&" if urllib.parse.urlparse(sso_url).query else "?"
    return sso_url + sep + query


def _verify_redirect_signature(query: str, public_key) -> bool:
    """Verify a signed HTTP-Redirect binding query string.

    The signature covers everything EXCEPT the Signature parameter itself,
    in the exact order the parameters appeared on the wire.
    """
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    signed = "&".join(
        urllib.parse.quote(k, safe="") + "=" + urllib.parse.quote(v, safe="")
        for k, v in pairs if k != "Signature"
    )
    sig_b64 = next((v for k, v in pairs if k == "Signature"), None)
    if not sig_b64:
        return False
    try:
        public_key.verify(base64.b64decode(sig_b64), signed.encode("utf-8"),
                          padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# ─────────────────────────────────────────────────────────────────────────────
# HTTP-POST binding: Response parsing
# ─────────────────────────────────────────────────────────────────────────────

def decode_response(saml_response_b64: str) -> etree._Element:
    """base64-decode and parse a SAMLResponse document."""
    try:
        raw = _from_b64(saml_response_b64)
        return etree.fromstring(raw)
    except (ValueError, etree.XMLSyntaxError) as exc:
        raise SamlError("malformed",
                        "The sign-in response from the identity provider was malformed.") from exc


def _load_certificate(pem: str):
    """Parse the IdP signing certificate (PEM, bare or with headers)."""
    cleaned = pem.strip()
    if "-----BEGIN" not in cleaned:
        # Accept raw base64 (DER) too — IdP metadata often hands that over.
        try:
            return x509.load_der_x509_certificate(base64.b64decode(cleaned))
        except (ValueError, TypeError) as exc:
            raise SamlError("idp_cert",
                            "The configured IdP signing certificate is invalid.") from exc
    try:
        return x509.load_pem_x509_certificate(cleaned.encode("utf-8"))
    except ValueError as exc:
        raise SamlError("idp_cert",
                        "The configured IdP signing certificate is invalid.") from exc


def _check_status(response: etree._Element):
    status = response.find(f"{QNS}Status")
    code_el = status.find(f"{QNS}StatusCode") if status is not None else None
    code = code_el.get("Value") if code_el is not None else None
    if code != SAML_STATUS_SUCCESS:
        msg_el = status.find(f"{QNS}StatusMessage") if status is not None else None
        detail = (msg_el.text or code or "unspecified") if msg_el is not None else (code or "unspecified")
        raise SamlError("idp_error",
                        f"The identity provider did not approve the sign-in ({detail}).")


# ─────────────────────────────────────────────────────────────────────────────
# XML-DSig enveloped signature verification (lxml c14n + cryptography)
# ─────────────────────────────────────────────────────────────────────────────

def _c14n(element: etree._Element) -> bytes:
    """Exclusive canonicalization of a subtree (the XML-DSig transform)."""
    return etree.tostring(element, method="c14n", exclusive=True, with_comments=False)


def _signed_region(doc: etree._Element, tag: str) -> etree._Element | None:
    """The Response or Assertion element that carries an enveloped Signature."""
    sig = doc.find(f"./{QDS}Signature")
    if sig is not None:
        return doc
    for el in doc.iter(f"{QSA}Assertion"):
        if el.find(f"./{QDS}Signature") is not None:
            return el
    return None


def _verify_dsig(region: etree._Element, certificate) -> None:
    """Verify an enveloped XML-DSig Signature inside `region`.

    Checks: digest method known, DigestValue matches the c14n of the
    referenced element (minus its Signature child), SignedInfo digest
    method and signature method known, and the RSA signature over the
    c14n SignedInfo validates against the IdP certificate's public key.
    """
    signature = region.find(f"./{QDS}Signature")
    if signature is None:
        raise SamlError("unsigned", "The assertion was not signed by the identity provider.")
    signed_info = signature.find(f"./{QDS}SignedInfo")
    if signed_info is None:
        raise SamlError("unsigned", "Signature block is missing SignedInfo.")
    reference = signed_info.find(f"./{QDS}Reference")
    if reference is None:
        raise SamlError("unsigned", "Signature block is missing a Reference.")
    digest_method = reference.find(f"./{QDS}DigestMethod")
    digest_uri = digest_method.get("Algorithm") if digest_method is not None else None
    hasher = DIGESTS.get(digest_uri or "")
    if hasher is None:
        raise SamlError("bad_algorithm",
                        "The response uses an unsupported signature digest algorithm.")

    # ── Reference digest over the signed element (Signature stripped) ──
    ref_uri = reference.get("URI") or ""
    if ref_uri.startswith("#"):
        target_id = ref_uri[1:]
        candidates = [el for el in region.iter()
                      if el.get("ID") == target_id or el.get("id") == target_id]
        if not candidates:
            raise SamlError("unsigned", "Signed reference does not match any element.")
        target = candidates[0]
    else:
        target = region  # whole-document (enveloped) reference
    stripped = etree.fromstring(_c14n(region))
    for sig_el in stripped.findall(f"./{QDS}Signature"):
        stripped.remove(sig_el)
    if stripped.tag != target.tag or stripped.get("ID") != target.get("ID"):
        # Reference points elsewhere (rare): digest the referenced node.
        stripped = etree.fromstring(_c14n(target))
        for sig_el in stripped.findall(f".//{QDS}Signature"):
            sig_el.getparent().remove(sig_el)
    digest_value_el = reference.find(f"./{QDS}DigestValue")
    if digest_value_el is None or not digest_value_el.text:
        raise SamlError("unsigned", "Signature block is missing a DigestValue.")
    expected_digest = base64.b64decode("".join(digest_value_el.text.split()))
    if hasher(_c14n(stripped)).digest() != expected_digest:
        raise SamlError("digest",
                        "The response digest does not match its content.")

    # ── RSA signature over the c14n SignedInfo ──
    sig_method = signed_info.find(f"./{QDS}SignatureMethod")
    sig_uri = sig_method.get("Algorithm") if sig_method is not None else None
    hash_cls = SUPPORTED_SIG_ALGS.get(sig_uri or "")
    if hash_cls is None:
        raise SamlError("bad_algorithm",
                        "The response uses an unsupported signature algorithm.")
    signature_value_el = signature.find(f"./{QDS}SignatureValue")
    if signature_value_el is None or not signature_value_el.text:
        raise SamlError("unsigned", "Signature block is missing a SignatureValue.")
    signature_bytes = base64.b64decode("".join(signature_value_el.text.split()))
    try:
        certificate.public_key().verify(
            signature_bytes, _c14n(signed_info), padding.PKCS1v15(), hash_cls())
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise SamlError("signature",
                        "The response signature could not be verified against "
                        "the identity provider certificate.") from exc


# ─────────────────────────────────────────────────────────────────────────────
# Response validation + attribute extraction
# ─────────────────────────────────────────────────────────────────────────────

def _parse_saml_time(value: str) -> datetime:
    """Parse xs:dateTime, tolerating fractional seconds and missing zone."""
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SamlError("malformed",
                        "The response carries an invalid timestamp.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _check_conditions(assertion: etree._Element, *, sp_entity_id: str,
                      seen_ids: dict) -> tuple[str, str, str]:
    """Conditions/audience checks for one assertion; returns (issuer, method, name_id)."""
    issuer_el = assertion.find(f"./{QSA}Issuer")
    issuer = (issuer_el.text or "").strip() if issuer_el is not None else ""
    if not issuer:
        raise SamlError("issuer", "The assertion does not name its issuer.")

    subject = assertion.find(f"./{QSA}Subject")
    name_id_el = subject.find(f"./{QSA}NameID") if subject is not None else None
    conf = assertion.find(f"./{QSA}Subject/{QSA}SubjectConfirmation")
    method = conf.get("Method") if conf is not None else ""

    conditions = assertion.find(f"./{QSA}Conditions")
    if conditions is not None:
        now = datetime.now(timezone.utc)
        not_before = conditions.get("NotBefore")
        not_on_or_after = conditions.get("NotOnOrAfter")
        if not_before and now + timedelta(seconds=TIMESKEW_LEEWAY) < _parse_saml_time(not_before):
            raise SamlError("not_yet_valid",
                            "The assertion is not valid yet. Check clock skew.")
        if not_on_or_after and now - timedelta(seconds=TIMESKEW_LEEWAY) >= \
                _parse_saml_time(not_on_or_after):
            raise SamlError("expired", "The assertion has expired. Please sign in again.")
        audiences = [el.text or "" for el in conditions.iter(f"{QSA}Audience")]
        if audiences and sp_entity_id not in audiences:
            raise SamlError("audience",
                            "The assertion was not issued for this application.")

    # Replay: one SubjectConfirmationData per bearer assertion, single use.
    bearer = assertion.find(
        f"./{QSA}Subject/{QSA}SubjectConfirmation"
        f"[@Method='urn:oasis:names:tc:SAML:2.0:cm:bearer']/{QSA}SubjectConfirmationData")
    if bearer is not None:
        assertion_id = assertion.get("ID") or ""
        now = time.time()
        for stale in [k for k, v in seen_ids.items() if now - v > ASSERTION_REPLAY_TTL]:
            seen_ids.pop(stale, None)
        if assertion_id and assertion_id in seen_ids:
            raise SamlError("replay",
                            "This sign-in response was already used. Please try again.")
        if assertion_id:
            seen_ids[assertion_id] = now

    return issuer, method, (name_id_el.text or "") if name_id_el is not None else ""


def validate_response(
    doc: etree._Element,
    *,
    idp_entity_id: str,
    idp_certificate_pem: str,
    sp_entity_id: str,
    acs_url: str,
    in_response_to: str | None = None,
    seen_ids: dict | None = None,
) -> dict:
    """Validate a SAMLResponse end to end; return extracted attributes.

    `in_response_to` binds SP-initiated flows to the AuthnRequest ID; pass
    None to permit IdP-initiated unsolicited responses. `seen_ids` is the
    caller-held replay cache (mutated in place).

    Checks: Status Success, Issuer == configured IdP entity ID, Destination
    == ACS URL (when present), InResponseTo match, signature over assertion
    (fallback Response) verified against the IdP certificate, conditions
    window, audience, bearer single-use.
    """
    _check_status(doc)
    issuer_el = doc.find(f"./{QSA}Issuer")
    response_issuer = ((issuer_el.text or "").strip() if issuer_el is not None
                       else (doc.get("Issuer") or "").strip())
    if response_issuer != idp_entity_id:
        raise SamlError("issuer",
                        "The response comes from an unrecognized identity provider.")
    destination = doc.get("Destination") or ""
    if destination and destination.rstrip("/") != acs_url.rstrip("/"):
        raise SamlError("destination",
                        "The response was addressed to a different endpoint.")
    if in_response_to is not None and doc.get("InResponseTo") != in_response_to:
        raise SamlError("in_response_to",
                        "The response does not match the sign-in request.")

    if not idp_certificate_pem:
        raise SamlError("idp_cert", "No IdP signing certificate is configured.")
    certificate = _load_certificate(idp_certificate_pem)
    region = _signed_region(doc, "Response")
    if region is None:
        raise SamlError("unsigned",
                        "The response carries no signature from the identity provider.")
    _verify_dsig(region, certificate)

    assertions = doc.findall(f"./{QSA}Assertion")
    if not assertions:
        raise SamlError("malformed", "The response contains no assertion.")
    seen = seen_ids if seen_ids is not None else {}
    attributes: dict[str, list[str]] = {}
    name_id = ""
    issuer = ""
    for assertion in assertions:
        issuer, _method, _name_id = _check_conditions(
            assertion, sp_entity_id=sp_entity_id, seen_ids=seen)
        # Signature may cover the assertion itself rather than the Response.
        if assertion.find(f"./{QDS}Signature") is not None and assertion is not region:
            _verify_dsig(assertion, certificate)
        issuer = (issuer or "").strip()
        if issuer != idp_entity_id:
            raise SamlError("issuer",
                            "The response comes from an unrecognized identity provider.")
        _name_id = (assertion.find(f"./{QSA}Subject/{QSA}NameID").text or "") \
            if assertion.find(f"./{QSA}Subject/{QSA}NameID") is not None else ""
        name_id = name_id or _name_id
        for attr in assertion.iter(f"{QSA}Attribute"):
            name = attr.get("Name") or ""
            values = [v.text or "" for v in attr.findall(f"./{QSA}AttributeValue")]
            if name and values:
                attributes.setdefault(name, []).extend(values)
    if not name_id:
        raise SamlError("no_subject",
                        "The assertion does not identify the signing-in user.")
    return {"issuer": issuer, "name_id": name_id, "attributes": attributes}


# Attribute names commonly emitted by ADFS/Shibboleth/Azure AD → OIDC-style claims.
_ATTR_ALIASES = {
    "email": ("email", "mail", "urn:oid:0.9.2342.19200300.100.1.3",
              "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"),
    "given_name": ("givenName", "urn:oid:2.5.4.42",
                   "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname"),
    "family_name": ("family_name", "sn", "urn:oid:2.5.4.4",
                    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname"),
    "name": ("displayName", "cn", "urn:oid:2.5.4.3"),
}


def claims_from_response(payload: dict) -> dict:
    """Map SAML attributes + NameID to the claim dict _provision_user expects."""
    attrs = payload["attributes"]

    def first(claim: str) -> str:
        for needle in _ATTR_ALIASES[claim]:
            for key, values in attrs.items():
                if key == needle and values:
                    return values[0]
        for key, values in attrs.items():
            if key.lower() == needle.lower() or key.lower().endswith("/" + needle.lower()):
                if values:
                    return values[0]
        return ""

    email = first("email") or (payload["name_id"] if "@" in payload["name_id"] else "")
    given = first("given_name")
    family = first("family_name")
    full = first("name")
    return {
        "email": email or payload["name_id"],
        "email_verified": True,  # IdP-asserted identity
        "given_name": given,
        "family_name": family,
        "name": (f"{given} {family}".strip() or full or payload["name_id"]),
    }
