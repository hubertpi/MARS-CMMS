import http.client
import json
from pathlib import Path
import io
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

    def request(self, method, path, body=b"", headers=None, host="mars.local:8787"):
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
        Handler(transport, ("127.0.0.1", 12345), self.server)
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


if __name__ == "__main__":
    unittest.main()
