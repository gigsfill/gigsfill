"""A minimal ASGI client, so the suite can drive the real app over HTTP.

Not a test. `starlette.testclient.TestClient` needs `httpx`, which is not in
the venv and which there was no appetite for adding to a production
environment on a Tuesday night. Everything TestClient is wanted for here —
real routing, real middleware, real dependency injection, real cookies — is
reachable by calling the ASGI app directly, which is forty lines of stdlib.

What this deliberately does NOT do: redirects, streaming, multipart,
WebSockets, lifespan (the app registers no startup hooks; `ensure_database()`
runs at import). If any of those are ever needed, add `httpx` and use
TestClient rather than growing this.

Two details that matter for anything security-shaped, learned the hard way:

  * **Send no `Origin` header.** `SecurityHeadersMiddleware` blocks a
    state-changing request whose Origin's host differs from `Host`, and
    allows one with no Origin at all (same-origin, curl). A sweep that sent
    a mismatched Origin would get 403 on every POST from the CSRF layer and
    look like proof of authorization it had not tested.
  * **Verify the accounts.** `EmailVerificationMiddleware` returns 403 on
    every state-changing `/api/` call for a signed-in, unverified,
    non-admin user. That 403 is indistinguishable from an authorization
    refusal, so a sweep of unverified accounts proves nothing.
"""
import asyncio
import json as _json
from http.cookies import SimpleCookie


class Response:
    def __init__(self, status, headers, body):
        self.status_code = status
        self.headers = headers
        self.content = body

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")

    def json(self):
        return _json.loads(self.content or b"null")


class AsgiClient:
    """One client per logged-in identity; cookies persist on the instance."""

    def __init__(self, app, host="testserver"):
        self.app = app
        self.host = host
        self.cookies = {}

    # ── the ASGI call ────────────────────────────────────────────────────
    def request(self, method, path, json=None, data=None, headers=None):
        if "?" in path:
            raw_path, _, query = path.partition("?")
        else:
            raw_path, query = path, ""

        body = b""
        hdrs = [(b"host", self.host.encode())]
        if json is not None:
            body = _json.dumps(json).encode()
            hdrs.append((b"content-type", b"application/json"))
        elif data is not None:
            body = data if isinstance(data, bytes) else str(data).encode()
            hdrs.append((b"content-type", b"application/x-www-form-urlencoded"))
        if body:
            hdrs.append((b"content-length", str(len(body)).encode()))
        if self.cookies:
            jar = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            hdrs.append((b"cookie", jar.encode()))
        for k, v in (headers or {}).items():
            hdrs.append((k.lower().encode(), str(v).encode()))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": raw_path,
            "raw_path": raw_path.encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": hdrs,
            "client": ("127.0.0.1", 50000),
            "server": (self.host, 80),
        }

        sent = {"status": 500, "headers": [], "body": b""}
        request_done = {"done": False}

        async def receive():
            if request_done["done"]:
                return {"type": "http.disconnect"}
            request_done["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                sent["status"] = message["status"]
                sent["headers"] = [
                    (k.decode("latin-1"), v.decode("latin-1"))
                    for k, v in message.get("headers", [])
                ]
            elif message["type"] == "http.response.body":
                sent["body"] += message.get("body", b"") or b""

        asyncio.run(self.app(scope, receive, send))

        # Starlette sends one Set-Cookie header per cookie.
        for name, value in sent["headers"]:
            if name.lower() == "set-cookie":
                jar = SimpleCookie()
                jar.load(value)
                for key, morsel in jar.items():
                    # An expiry in the past is a deletion.
                    if morsel.value in ("", '""') or morsel.get("max-age") == "0":
                        self.cookies.pop(key, None)
                    else:
                        self.cookies[key] = morsel.value

        return Response(sent["status"], sent["headers"], sent["body"])

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)

    def patch(self, path, **kw):
        return self.request("PATCH", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)
