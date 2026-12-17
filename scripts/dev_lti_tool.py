"""
Dev-only fake LTI 1.3 external tool for end-to-end testing.

Serves on http://localhost:9001 with its own RSA keypair:
  GET  /oidc/login      -> OIDC login initiation (redirects back with state)
  POST /launch          -> validates the platform id_token, shows the launch
  POST /deep-linking    -> signs + returns two content items (LtiDeepLinkingResponse)
  GET  /jwks.json       -> the tool's public keys
  POST /ags/send-score  -> demo: obtains a service token and posts a score

Run:  .venv/Scripts/python scripts/dev_lti_tool.py
"""

import base64
import json
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

PORT = 9001
TOOL_ORIGIN = f"http://localhost:{PORT}"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {
    "keys": [
        dict(
            RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key(), as_dict=True),
            kid="tool-key-1",
            use="sig",
            alg="RS256",
        )
    ]
}

_last_launch = {}  # deployment_id -> claims summary (for the demo page)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _platform_jwks(platform_base):
    resp = requests.get(f"{platform_base}/api/lti/jwks.json", timeout=10)
    resp.raise_for_status()
    return resp.json()


def _validate_platform_token(id_token: str, platform_base: str) -> dict:
    jwks = _platform_jwks(platform_base)
    header = jwt.get_unverified_header(id_token)
    key_data = next(k for k in jwks["keys"] if k.get("kid") == header.get("kid"))
    public_key = jwt.PyJWK.from_dict(key_data).key
    return jwt.decode(id_token, public_key, algorithms=["RS256"], options={"verify_aud": False})


def _page(title: str, body: str, status: int = 200) -> tuple[int, bytes]:
    html = f"""<!doctype html><html><head><title>{title}</title>
<style>
 body {{ font-family: system-ui, sans-serif; background:#f8fafc; margin:0 }}
 .wrap {{ max-width: 720px; margin: 48px auto; background:#fff; border:1px solid #e2e8f0;
          border-radius: 10px; padding: 32px }}
 h1 {{ margin-top: 0; color: #1e40af }}
 table {{ border-collapse: collapse; width: 100% }}
 td, th {{ border: 1px solid #e2e8f0; padding: 6px 10px; text-align: left; font-size: 14px }}
 th {{ background: #f1f5f9 }}
 code, pre {{ background:#f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 13px }}
</style></head><body><div class="wrap"><h1>📘 {title}</h1>{body}
<p style="margin-top:24px"><em>Dev reference tool on :{PORT} — not for production.</em></p>
</div></body></html>"""
    return status, html.encode()


class ToolHandler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, fmt, *args):
        print("[tool]", fmt % args)

    def _send_html(self, status, body: bytes, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status, payload, headers=None):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        return {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(length).decode()).items()}

    def _platform_base(self) -> str:
        """Platform origin from the Referer of the form POST (the platform's
        launch page) — robust for multi-tenant dev hosts (demo.localhost vs
        localhost hit the same Django process but different schemas). The
        referer may carry the Vite dev port (:3000); the API lives on :8000.
        """
        referer = self.headers.get("Referer", "")
        if referer:
            parts = urllib.parse.urlparse(referer)
            if parts.scheme and parts.netloc:
                host = parts.netloc
                if host.endswith(":3000"):
                    host = host[: -len(":3000")] + ":8000"
                return f"{parts.scheme}://{host}"
        return _last_launch.get("__platform", "http://demo.localhost:8000")

    # ── OIDC login initiation ────────────────────────────────────────
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

        if parsed.path == "/jwks.json":
            self._send_json(200, JWKS)

        elif parsed.path == "/oidc/login":
            # Spec: validate iss, echo state/nonce handling — we simply pass
            # through to the platform launch endpoint with the received state.
            platform = q.get("platform_base", "http://localhost:8000")
            _last_launch["__platform"] = platform
            launch_url = (
                f"{platform}/api/lti/launch/?state={urllib.parse.quote(q.get('state', ''))}"
            )
            self._send_html(302, b"", headers={"Location": launch_url})

        elif parsed.path == "/":
            _, body = _page(
                "Reference LTI tool",
                """
<p>This fake tool validates real platform id_tokens and demonstrates
Deep Linking + AGS. Register it in AviatoLMS with:</p>
<pre>OIDC initiation: http://localhost:9001/oidc/login
Launch URL:      http://localhost:9001/launch
Deep Linking:    http://localhost:9001/deep-linking
JWKS:            http://localhost:9001/jwks.json</pre>""",
            )
            self._send_html(200, body)

        else:
            self._send_json(404, {"error": "not_found", "path": parsed.path})

    # ── Launch / deep linking / AGS demo ─────────────────────────────
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        form = self._form()

        if parsed.path == "/launch":
            platform = self._platform_base()
            _last_launch["__platform"] = platform
            try:
                claims = _validate_platform_token(form.get("id_token", ""), platform)
            except Exception as exc:
                status, body = _page("Launch REJECTED", f"<pre>{exc}</pre>", 400)
                self._send_html(status, body)
                return

            ctx = claims.get("https://purl.imsglobal.org/spec/lti/claim/context", {})
            roles = claims.get("https://purl.imsglobal.org/spec/lti/claim/roles", [])
            dep = claims.get("https://purl.imsglobal.org/spec/lti/claim/deployment_id", "")
            _last_launch[dep] = {
                "sub": claims.get("sub"),
                "context": ctx.get("label", ""),
                "roles": [r.rsplit("#", 1)[-1] for r in roles],
                "aud": claims.get("aud"),
            }
            ags = claims.get("https://purl.imsglobal.org/spec/lti-ags/claim/endpoint")
            body_rows = "".join(
                f"<tr><td>{k}</td><td><code>{v}</code></td></tr>"
                for k, v in [
                    ("user (sub)", claims.get("sub")),
                    ("context", ctx.get("label", "")),
                    ("roles", ", ".join(r.rsplit("#", 1)[-1] for r in roles)),
                    ("deployment", dep),
                    (
                        "message_type",
                        claims.get("https://purl.imsglobal.org/spec/lti/claim/message_type", ""),
                    ),
                ]
            )
            ags_html = ""
            if ags:
                ags_html = f"""
<h2>Send a demo grade (AGS)</h2>
<form method="post" action="/ags/send-score">
  <input type="hidden" name="deployment_id" value="{dep}">
  <input type="hidden" name="lineitems" value="{ags.get("lineitems", "")}">
  <input type="hidden" name="platform" value="{platform}">
  <label>User id <input name="user_id" value="{claims.get("sub", "")}"></label>
  <label>Score <input name="score" value="9"></label>
  <button type="submit">Send 9/10 via AGS</button>
</form>"""
            _, body = _page(
                "Launch accepted ✔",
                f"""
<p>The platform's id_token passed JWKS validation.</p>
<table>{body_rows}</table>{ags_html}""",
            )
            self._send_html(200, body)

        elif parsed.path == "/deep-linking":
            platform = self._platform_base()
            _last_launch["__platform"] = platform
            try:
                claims = _validate_platform_token(form.get("id_token", ""), platform)
            except Exception as exc:
                status, body = _page("Deep Linking REJECTED", f"<pre>{exc}</pre>", 400)
                self._send_html(status, body)
                return

            dl_settings = (
                claims.get("https://purl.imsglobal.org/spec/lti-dl/claim/deep_linking_settings")
                or {}
            )
            return_url = dl_settings.get("deep_link_return_url", "")
            now = int(time.time())
            content_jwt = jwt.encode(
                {
                    "iss": _tool_client_id(platform),
                    "aud": [claims.get("aud")],
                    "exp": now + 300,
                    "iat": now,
                    "nonce": uuid.uuid4().hex,
                    "https://purl.imsglobal.org/spec/lti-dl/claim/msg_type": "LtiDeepLinkingResponse",
                    "https://purl.imsglobal.org/spec/lti-dl/claim/content_items": [
                        {
                            "type": "ltiResourceLink",
                            "title": "Chapter 1: Practice Set",
                            "url": f"{TOOL_ORIGIN}/content/quiz-1",
                            "custom": {"resource_id": "quiz-1"},
                        },
                        {
                            "type": "link",
                            "title": "Reference Reading",
                            "url": "https://example.com/reading",
                        },
                    ],
                    "https://purl.imsglobal.org/spec/lti-dl/claim/data": dl_settings.get(
                        "data", {}
                    ),
                },
                PRIVATE_KEY,
                algorithm="RS256",
                headers={"kid": "tool-key-1"},
            )

            self._send_html(
                200,
                f"""<!doctype html><html><body>
<form id="f" method="post" action="{return_url}">
<input type="hidden" name="id_token" value="{content_jwt}">
<input type="hidden" name="state" value="{form.get("state", "")}">
</form>
<p>Returning content to the platform…</p>
<script>document.getElementById('f').submit()</script>
</body></html>""".encode(),
            )

        elif parsed.path == "/ags/send-score":
            # lineitems URL is absolute and carries the platform origin
            lineitems_origin = urllib.parse.urlparse(form.get("lineitems", ""))
            platform = (
                f"{lineitems_origin.scheme}://{lineitems_origin.netloc}"
                if lineitems_origin.netloc
                else self._platform_base()
            )
            try:
                self._ags_send(platform, form)
            except Exception as exc:
                status, body = _page("AGS demo failed", f"<pre>{exc}</pre>", 500)
                self._send_html(status, body)
                return

        else:
            self._send_json(404, {"error": "not_found", "path": parsed.path})

    def _ags_send(self, platform: str, form: dict):
        """client_credentials + private_key_jwt, then POST a score."""
        now = int(time.time())
        token_url = f"{platform}/api/lti/token/"
        client_id = _tool_client_id(platform)
        assertion = jwt.encode(
            {
                "iss": client_id,
                "sub": client_id,
                "aud": token_url,
                "exp": now + 300,
                "iat": now,
                "jti": uuid.uuid4().hex,
            },
            PRIVATE_KEY,
            algorithm="RS256",
            headers={"kid": "tool-key-1"},
        )

        resp = requests.post(
            token_url,
            data={
                "grant_type": "client_credentials",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": assertion,
                "scope": "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem "
                "https://purl.imsglobal.org/spec/lti-ags/scope/score",
            },
            timeout=10,
        )
        token = resp.json().get("access_token")
        if not token:
            raise RuntimeError(f"token endpoint said: {resp.text[:200]}")

        lineitems = form.get("lineitems", "").rstrip("/")
        # Reuse our lineitem when it already exists (idempotent demo)
        list_resp = requests.get(
            lineitems + "/",
            headers={
                "Authorization": f"Bearer {token}",
            },
            timeout=10,
        )
        existing = next(
            (
                li
                for li in list_resp.json().get("lineItems", [])
                if li.get("label") == "Tool demo quiz"
            ),
            None,
        )
        if existing:
            lineitem = existing
        else:
            create_resp = requests.post(
                lineitems + "/",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={"scoreMaximum": 10, "label": "Tool demo quiz"},
                timeout=10,
            )
            lineitem = create_resp.json()
        li_id = lineitem.get("id", "").rstrip("/").rsplit("/", 1)[-1]

        score_resp = requests.post(
            f"{platform}/api/lti/ags/lineitems/{form.get('deployment_id')}/{li_id}/scores/",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "userId": form.get("user_id"),
                "scoreGiven": float(form.get("score", 9)),
                "timestamp": "2026-09-29T12:00:00Z",
            },
            timeout=10,
        )
        status, body = _page(
            "AGS grade sent ✔",
            f"""
<table>
<tr><th>Step</th><th>Result</th></tr>
<tr><td>Token (private_key_jwt)</td><td>OK</td></tr>
<tr><td>Lineitem</td><td><code>{lineitem.get("id", "(no id returned)")}</code></td></tr>
<tr><td>Score posted</td><td><code>{score_resp.status_code} {score_resp.text[:120]}</code></td></tr>
</table><p>Check the AviatoLMS gradebook for the new score.</p>""",
        )
        self._send_html(status, body)


def _tool_client_id(platform: str) -> str:
    """Our client_id as registered on the platform (dev registry file)."""
    import os

    registry = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), os.pardir, ".lti_tool_registry.json"
    )
    try:
        with open(registry, encoding="utf-8") as fh:
            return json.load(fh).get(platform.rstrip("/"), "tool-dev")
    except Exception:
        return "tool-dev"


def _discover_platform_aud(platform: str, form: dict) -> str:
    try:
        data = json.loads(form.get("data", "{}") or "{}")
        return data.get("platform_client_id", "platform")
    except Exception:
        return "platform"


if __name__ == "__main__":
    print(f"Dev LTI tool on {TOOL_ORIGIN}")
    ThreadingHTTPServer(("127.0.0.1", PORT), ToolHandler).serve_forever()
