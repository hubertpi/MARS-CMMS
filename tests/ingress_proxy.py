"""CI-only HTTPS proxy reproducing HA Core/Supervisor's Ingress routing.

This is NOT an alternate production gateway and does not implement HA auth.
Its Docker network location emulates Supervisor's source IP for integration tests.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import ssl
import os

PREFIX = "/api/hassio_ingress/mars-ci-test-token"
UPSTREAM = os.getenv("MARS_TEST_INGRESS_UPSTREAM", "172.30.32.3")


class Proxy(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            page = ('<!doctype html><html><head><title>HA ingress test fixture</title></head>'
                    '<body style="margin:0"><iframe id="mars-frame" '
                    f'src="{PREFIX}/" style="position:fixed;inset:0;width:100%;height:100%;border:0;display:block" '
                    'sandbox="allow-forms allow-scripts allow-same-origin allow-downloads"></iframe></body></html>').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        self.forward()

    def forward(self):
        if not self.path.startswith(PREFIX + "/"):
            self.send_error(404)
            return
        inner = self.path[len(PREFIX):]
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        exclude = {"connection", "transfer-encoding", "content-length", "accept-encoding",
                   "x-ingress-path", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-prefix"}
        headers = {k: v for k, v in self.headers.items() if k.lower() not in exclude}
        # Reproduce cloud termination: the internal forwarded authority differs
        # from the browser's HTTPS origin. Keep scheme HTTPS to test Secure cookies.
        headers.update({"X-Ingress-Path": PREFIX, "X-Forwarded-Prefix": PREFIX,
                        "X-Forwarded-Host": "homeassistant.internal:8123", "X-Forwarded-Proto": "https"})
        conn = http.client.HTTPConnection(UPSTREAM, 8099, timeout=20)
        try:
            conn.request(self.command, inner, body=body, headers=headers)
            response = conn.getresponse()
            result = response.read()
            self.send_response(response.status)
            for k, v in response.getheaders():
                if k.lower() not in {"connection", "transfer-encoding", "content-length", "server", "date"}:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(result)
        finally:
            conn.close()

    do_POST = do_PUT = do_HEAD = forward


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Proxy)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/fixture/cert.pem", "/fixture/key.pem")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
