import http.client
import json
from pathlib import Path
import io
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mars" / "server"))
from launch import addon_environment, hosts
from mars import Handler, Store, AdminAuth, VERSION


class DeploymentTests(unittest.TestCase):
    def test_addon_options(self):
        opts = addon_environment({"admin_password": "only-a-test-password",
                                  "allowed_hosts": "192.168.1.50, MARS.Internal ",
                                  "demo_data": False})
        self.assertEqual(opts["MARS_DATA_DIR"], "/data/mars")
        self.assertEqual(opts["MARS_DEMO_DATA"], "0")
        self.assertEqual(opts["MARS_PORT"], "8787")
        self.assertEqual(opts["MARS_INGRESS_PORT"], "8099")
        self.assertEqual(set(opts["MARS_ALLOWED_HOSTS"].split(",")),
                         {"192.168.1.50", "mars.internal", "127.0.0.1", "localhost"})
        for options in [{}, {"admin_password": "short"},
                        {"admin_password": "only-a-test-password", "demo_data": "true"},
                        {"admin_password": "only-a-test-password", "allowed_hosts": "*"}]:
            with self.assertRaises(ValueError):
                addon_environment(options)

    def test_hosts(self):
        for invalid in ["*", "http://mars", "mars:8787", "mars/path", "a..b", "a b"]:
            with self.assertRaises(ValueError):
                hosts(invalid)
        self.assertIn("2001:db8::1", hosts("2001:db8::1"))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.server = SimpleNamespace(store=Store(Path(temp.name) / "mars.sqlite3", demo=True),
                                      auth=AdminAuth("only-a-test-password"),
                                      allowed_hosts={"mars.local"}, secure_cookie=False)

    def request(self, method, path, body=b"", headers=None, host="mars.local:8787", peer="127.0.0.1"):
        # Exercise the real HTTP parser, handler, headers and response via a
        # byte-stream transport. No listening or socket privileges needed.
        class MemorySocket:
            def __init__(self, incoming):
                self.incoming = incoming
                self.outgoing = bytearray()

            def makefile(self, mode, *args, **kwargs):
                if "r" not in mode:
                    raise ValueError("Unexpected file mode")
                return io.BytesIO(self.incoming)

            def settimeout(self, timeout):
                pass

            def sendall(self, data):
                self.outgoing.extend(data)

        hdr = {"Host": host, "Connection": "close", "Content-Length": str(len(body)), **(headers or {})}
        data = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdr.items()) + "\r\n"
        transport = MemorySocket(data.encode() + body)
        Handler(transport, (peer, 12345), self.server)
        response = http.client.HTTPResponse(MemorySocket(bytes(transport.outgoing)))
        response.begin()
        return response.status, dict(response.getheaders()), response.read()

    def test_health_without_host_permission(self):
        status, _, body = self.request("GET", "/healthz", host="172.30.32.77:8787")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok", "version": VERSION})
        self.assertEqual(self.request("GET", "/api/v1/state", host="bad.invalid")[0], 400)

    def test_login_origin_policy(self):
        status, headers, _ = self.request("GET", "/login")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Referrer-Policy"], "same-origin")
        body = b"password=only-a-test-password"
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for rejected in (
            {},
            {"Origin": "null", "Referer": "http://mars.local:8787/login"},
            {"Origin": "http://other.invalid", "Referer": "http://mars.local:8787/login"},
            {"Referer": "http://other.invalid/login"},
            {"Referer": "http://mars.local:8788/login"},
            {"Referer": "http://mars.local:8787/login", "Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(self.request("POST", "/login", body, {**form, **rejected})[0], 403)
        self.assertEqual(self.request("POST", "/login", body,
                         {**form, "Referer": "http://mars.local:8787/login",
                          "Sec-Fetch-Site": "same-origin"})[0], 303)

    def test_complete_login_and_save_flow(self):
        self.assertEqual(self.request("GET", "/api/v1/state")[0], 401)
        auth_headers = {"Origin": "http://mars.local:8787", "Content-Type": "application/x-www-form-urlencoded"}
        status, headers, body = self.request("POST", "/login", b"password=only-a-test-password", auth_headers)
        self.assertEqual(status, 303)
        cookies = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookies)
        cookie = {"Cookie": cookies.split(";")[0]}
        status, _, page = self.request("GET", "/", headers=cookie)
        self.assertEqual(status, 200)
        self.assertIn(b'mars-runtime', page)
        status, _, body = self.request("GET", "/api/v1/state", headers=cookie)
        self.assertEqual(status, 200)
        packet = json.loads(body)
        packet["state"]["settings"]["company"] = "Example test company"
        payload = json.dumps({"revision": packet["revision"], "state": packet["state"]}).encode()
        write = {**cookie, "Origin": "http://mars.local:8787", "X-MARS-Request": "1",
                 "Content-Type": "application/json"}
        self.assertEqual(self.request("PUT", "/api/v1/state", payload, {**write, "Origin":"http://other.invalid"})[0], 403)
        self.assertEqual(self.request("PUT", "/api/v1/state", payload, write)[0], 200)
        self.assertEqual(self.request("PUT", "/api/v1/state", payload, write)[0], 409)
        _, _, saved = self.request("GET", "/api/v1/state", headers=cookie)
        self.assertEqual(json.loads(saved)["state"]["settings"]["company"], "Example test company")
        self.assertEqual(self.request("POST", "/api/v1/logout", headers=write)[0], 200)
        self.assertEqual(self.request("GET", "/api/v1/state", headers=cookie)[0], 401)

    def ingress_request(self, method, path, body=b"", headers=None, peer="172.30.32.2", **extra):
        self.server.ingress_only = True
        return self.request(method, path, body, {
            "X-Ingress-Path": "/api/hassio_ingress/test-token-123",
            "X-Forwarded-Host": "remote.example.invalid",
            "X-Forwarded-Proto": "https", **(headers or {})},
            host="internal:8099", peer=peer, **extra)

    def test_ingress_rejects_direct_peers_and_untrusted_metadata(self):
        for path in ("/", "/healthz", "/login", "/favicon.png", "/api/v1/state"):
            self.assertEqual(self.ingress_request("GET", path, peer="172.30.32.4")[0], 403)
        for bad in ({"X-Ingress-Path": "//attacker.invalid"},
                    {"X-Ingress-Path": "/api/hassio_ingress/../"},
                    {"X-Ingress-Path": ""},
                    {"X-Forwarded-Host": "remote.example.invalid, attacker.invalid"},
                    {"X-Forwarded-Host": "remote.example.invalid@attacker.invalid"},
                    {"X-Forwarded-Proto": "javascript"}):
            self.assertEqual(self.ingress_request("GET", "/", headers=bad)[0], 403)

    def test_direct_listener_ignores_ingress_headers(self):
        status, hdr, body = self.request("GET", "/login", headers={
            "X-Ingress-Path": "/api/hassio_ingress/test-token-123",
            "X-Forwarded-Host": "remote.example.invalid", "X-Forwarded-Proto": "https"},
            peer="172.30.32.2")
        self.assertEqual(status, 200)
        self.assertEqual(hdr["X-Frame-Options"], "DENY")
        self.assertIn(b'action="/login"', body)
        self.assertNotIn(b"hassio_ingress", body)

    def test_ingress_login_and_write(self):
        prefix = "/api/hassio_ingress/test-token-123"
        origin = "https://remote.example.invalid"
        status, hdr, _ = self.ingress_request("GET", "/")
        self.assertEqual((status, hdr["Location"]), (303, prefix + "/login"))
        self.assertEqual(hdr["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", hdr["Content-Security-Policy"])
        _, challenge_headers, login = self.ingress_request("GET", "/login")
        for url in ("/login", "/styles.css", "/mars-icon.png?v=1", "/favicon.png?v=1"):
            self.assertIn((prefix+url).encode(), login)
        self.assertEqual(self.ingress_request("GET", "/api/v1/state")[0], 401)
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        password = b"password=only-a-test-password"
        challenge = challenge_headers["Set-Cookie"]
        self.assertIn("mars_ingress_login=", challenge)
        self.assertIn(f"Path={prefix}/", challenge)
        self.assertIn("HttpOnly", challenge)
        self.assertIn("SameSite=Strict", challenge)
        self.assertIn("Secure", challenge)
        login_cookie = challenge.split(";")[0]
        proof = re.search(rb'name="csrf" value="([0-9a-f]{64})"', login).group(1)
        signed_password = password + b"&csrf=" + proof
        # A valid origin alone cannot compensate for a missing, wrong or
        # different browser's challenge. Explicit non-same-origin metadata
        # must be rejected even with the correct signed challenge.
        for body, header in [
            (password, {"Cookie": login_cookie, "Origin": origin}),
            (signed_password, {"Origin": origin}),
            (signed_password + b"0", {"Cookie": login_cookie, "Origin": origin}),
            (signed_password, {"Cookie": "mars_ingress_login=invalid", "Origin": origin}),
            (signed_password, {"Cookie": login_cookie, "Sec-Fetch-Site": "cross-site"}),
            (signed_password, {"Cookie": login_cookie, "Sec-Fetch-Site": "same-site"}),
            (signed_password, {"Cookie": login_cookie, "X-Ingress-Path": "/api/hassio_ingress/different"}),
        ]:
            self.assertEqual(self.ingress_request("POST", "/login", body, {**form, **header})[0], 403)
        # A legitimate login through a tunnel can have a rewritten upstream
        # host, protocol and a null/missing Origin.
        proxy = {"X-Forwarded-Host": "internal-cloud.invalid:8123", "X-Forwarded-Proto": "http"}
        status, hdr, _ = self.ingress_request("POST", "/login", signed_password,
            {**form, **proxy, "Cookie": login_cookie, "Origin": "null",
             "Referer": origin+prefix+"/login", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual((status, hdr["Location"]), (303, prefix+"/"))
        cookie = hdr["Set-Cookie"]
        self.assertIn("mars_ingress_session=", cookie)
        self.assertIn(f"Path={prefix}/", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        session = {"Cookie": cookie.split(";")[0]}
        status, _, page = self.ingress_request("GET", "/", headers={**session, **proxy})
        self.assertEqual(status, 200)
        self.assertIn(f'name="mars-base-path" content="{prefix}"'.encode(), page)
        session_proof = re.search(rb'name="mars-csrf" content="([0-9a-f]{64})"', page).group(1).decode()
        status, _, body = self.ingress_request("GET", "/api/v1/state", headers=session)
        self.assertEqual(status, 200)
        packet = json.loads(body)
        packet["state"]["settings"]["company"] = "Ingress test"
        payload = json.dumps({"revision": packet["revision"], "state": packet["state"]}).encode()
        write = {**session, **proxy, "X-MARS-Request": "1", "Content-Type": "application/json"}
        for bad in ({}, {"X-MARS-CSRF": "0"*64}, {"X-MARS-CSRF": proof.decode()},
                    {"X-MARS-CSRF": session_proof, "Sec-Fetch-Site": "cross-site"},
                    {"X-MARS-CSRF": session_proof, "Sec-Fetch-Site": "same-site"},
                    {"X-MARS-CSRF": session_proof, "X-Ingress-Path": "/api/hassio_ingress/different"}):
            self.assertEqual(self.ingress_request("PUT", "/api/v1/state", payload, {**write, **bad})[0], 403)
            self.assertEqual(self.ingress_request("POST", "/api/v1/logout", headers={**write, **bad})[0], 403)
        # A stolen/replayed signed token from a different live MARS session is
        # not sufficient to write with this session's credential.
        other_session = {"Cookie": "mars_ingress_session=" + self.server.store.create_session()}
        self.assertEqual(self.ingress_request("PUT", "/api/v1/state", payload,
                         {**write, **other_session, "X-MARS-CSRF": session_proof})[0], 403)
        # Even if proxy strips Origin and Fetch Metadata, signed session proof is required.
        valid = {**write, "X-MARS-CSRF": session_proof}
        self.assertEqual(self.ingress_request("PUT", "/api/v1/state", payload, valid)[0], 200)
        status, hdr, _ = self.ingress_request("POST", "/api/v1/logout", headers=valid)
        self.assertEqual(status, 200)
        self.assertIn(f"Path={prefix}/", hdr["Set-Cookie"])
        self.assertIn("Max-Age=0", hdr["Set-Cookie"])
        self.assertEqual(self.ingress_request("GET", "/api/v1/state", headers=session)[0], 401)

    def test_ingress_challenge_without_origin_metadata(self):
        # Test the original HTTPS host mismatch as well as an older browser
        # or proxy that omits both source headers.
        for origin_headers in ({"Origin": "https://public.remote.example.invalid", "Sec-Fetch-Site": "same-origin"}, {}):
            _, hdr, page = self.ingress_request("GET", "/login")
            cookie = hdr["Set-Cookie"].split(";")[0]
            proof = re.search(rb'name="csrf" value="([0-9a-f]{64})"', page).group(1)
            body = b"password=only-a-test-password&csrf="+proof
            status, _, _ = self.ingress_request("POST", "/login", body,
                {"Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded", **origin_headers})
            self.assertEqual(status, 303)


if __name__ == "__main__":
    unittest.main()
