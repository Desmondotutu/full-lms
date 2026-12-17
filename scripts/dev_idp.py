"""
Dev-only fake OIDC identity provider for local SSO testing.

Serves on http://localhost:9000:
  GET  /.well-known/openid-configuration
  GET  /jwks.json
  GET  /authorize    -> HTML sign-in page (simulates the IdP login form)
  POST /approve      -> redirects back to the SPA with ?code=&state=
  POST /token        -> code exchange (validates client + redirect_uri)
  GET  /userinfo     -> claims for the bearer access token

Run:  .venv/Scripts/python scripts/dev_idp.py
Then point a tenant's SSO config at issuer http://localhost:9000
(http issuers are allowed for localhost only) and use the SPA sign-in button.
"""

import base64
import hashlib
import json
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

ISSUER = "http://localhost:9000"
CLIENT_ID = "aviato-lms-dev"
CLIENT_SECRET = "dev-secret-please-change"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {
    "keys": [
        dict(
            RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key(), as_dict=True),
            kid="dev-key-1",
            use="sig",
            alg="RS256",
        )
    ]
}

_pending = {}  # code -> {nonce, redirect_uri, email, exp}
_tokens = {}  # access_token -> email


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class IdPHandler(BaseHTTPRequestHandler):
    timeout = 30  # drop idle keep-alive sockets instead of blocking forever

    def log_message(self, fmt, *args):  # quieter console
        print("[idp]", fmt % args)

    def _send(self, status, body: bytes, content_type="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload).encode())

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        return {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(length).decode()).items()}

    # ── GET routes ───────────────────────────────────────────────────────
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

        if parsed.path == "/.well-known/openid-configuration":
            self._json(
                200,
                {
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "userinfo_endpoint": f"{ISSUER}/userinfo",
                    "jwks_uri": f"{ISSUER}/jwks.json",
                    "scopes_supported": ["openid", "profile", "email"],
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )

        elif parsed.path == "/jwks.json":
            self._json(200, JWKS)

        elif parsed.path == "/authorize":
            email = q.get("email", "casey.jones@university.test")
            self._send(
                200,
                f"""<!doctype html>
<html><head><title>University IdP — Sign in</title>
<style>
 body {{ font-family: system-ui, sans-serif; background:#f5f5f5; display:flex;
        align-items:center; justify-content:center; height:100vh; margin:0 }}
 .card {{ background:#fff; border:1px solid #ddd; border-radius:8px; padding:32px; width:340px }}
 input {{ width:100%; padding:8px; margin:6px 0 14px; box-sizing:border-box }}
 button {{ width:100%; padding:10px; background:#2563eb; color:#fff; border:0;
          border-radius:6px; font-size:15px; cursor:pointer }}
 .muted {{ color:#777; font-size:13px }}
</style></head>
<body><div class="card">
 <h2 style="margin-top:0">University IdP</h2>
 <p class="muted">AviatoLMS is requesting: {q.get("scope", "openid")} — signing in as:</p>
 <form method="post" action="/approve">
   <input type="hidden" name="state" value="{q.get("state", "")}">
   <input type="hidden" name="nonce" value="{q.get("nonce", "")}">
   <input type="hidden" name="redirect_uri" value="{q.get("redirect_uri", "")}">
   <label>Email <input name="email" value="{email}"></label>
   <button type="submit">Approve sign-in</button>
 </form>
</div></body></html>""".encode(),
                content_type="text/html",
            )

        elif parsed.path == "/userinfo":
            auth = self.headers.get("Authorization", "")
            email = _tokens.get(auth.removeprefix("Bearer ").strip())
            if not email:
                self._json(401, {"error": "invalid_token"})
                return
            self._json(
                200,
                {
                    "sub": "dev-" + hashlib.md5(email.encode()).hexdigest()[:10],
                    "email": email,
                    "email_verified": True,
                    "given_name": email.split("@")[0].split(".")[0].title(),
                    "family_name": email.split("@")[0].split(".")[1].title()
                    if "." in email.split("@")[0]
                    else "Provider",
                },
            )

        else:
            self._json(404, {"error": "not_found", "path": parsed.path})

    # ── POST routes ──────────────────────────────────────────────────────
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/approve":
            form = self._form()
            code = (
                "code-"
                + _b64url(hashlib.sha256((form["state"] + str(time.time())).encode()).digest())[:24]
            )
            _pending[code] = {
                "nonce": form["nonce"],
                "redirect_uri": form["redirect_uri"],
                "email": form.get("email") or "casey.jones@university.test",
                "exp": time.time() + 120,
            }
            sep = "&" if "?" in form["redirect_uri"] else "?"
            location = (
                f"{form['redirect_uri']}{sep}code={code}&state={urllib.parse.quote(form['state'])}"
            )
            self._send(302, b"", headers={"Location": location})

        elif parsed.path == "/token":
            form = self._form()
            auth = self.headers.get("Authorization", "")
            expected_basic = (
                "Basic " + base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
            )
            creds_ok = auth == expected_basic or (
                form.get("client_id") == CLIENT_ID and form.get("client_secret") == CLIENT_SECRET
            )
            pending = _pending.get(form.get("code") or "")

            if not creds_ok:
                self._json(401, {"error": "invalid_client"})
            elif not pending or pending["exp"] < time.time():
                self._json(400, {"error": "invalid_grant"})
            elif form.get("redirect_uri") != pending["redirect_uri"]:
                self._json(400, {"error": "invalid_grant", "hint": "redirect_uri mismatch"})
            else:
                del _pending[form["code"]]  # single-use
                email = pending["email"]
                now = int(time.time())
                id_token = jwt.encode(
                    {
                        "iss": ISSUER,
                        "sub": "dev-" + email.split("@")[0],
                        "aud": CLIENT_ID,
                        "exp": now + 300,
                        "iat": now,
                        "auth_time": now,
                        "nonce": pending["nonce"],
                        "email": email,
                        "email_verified": True,
                        "given_name": email.split("@")[0].split(".")[0].title(),
                        "family_name": email.split("@")[0].split(".")[1].title()
                        if "." in email.split("@")[0]
                        else "Provider",
                    },
                    PRIVATE_KEY,
                    algorithm="RS256",
                    headers={"kid": "dev-key-1"},
                )
                access = "at-" + _b64url(hashlib.sha256(form["code"].encode()).digest())[:20]
                _tokens[access] = email
                self._json(
                    200,
                    {
                        "access_token": access,
                        "token_type": "Bearer",
                        "expires_in": 300,
                        "id_token": id_token,
                        "scope": "openid profile email",
                    },
                )

        else:
            self._json(404, {"error": "not_found", "path": parsed.path})


if __name__ == "__main__":
    print(f"Dev IdP on {ISSUER}  (client_id={CLIENT_ID})")
    # Threading: a browser holding a keep-alive connection must never block
    # the server-side token exchange.
    ThreadingHTTPServer(("127.0.0.1", 9000), IdPHandler).serve_forever()
