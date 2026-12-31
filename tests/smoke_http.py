"""Run against a disposable MARS server with fictional data."""
import argparse
import http.cookiejar
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8787")
parser.add_argument("--verify-persisted", action="store_true")
parser.add_argument("--verify-ingress-save", action="store_true")
args = parser.parse_args()
base = args.url.rstrip("/")
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def request(path, method="GET", body=None, headers=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    return client.open(req, timeout=4)

for n in range(45):
    try:
        with request("/healthz") as response:
            assert json.load(response)["version"] == "0.13.0"
        break
    except (OSError, urllib.error.URLError):
        if n == 44:
            raise
        time.sleep(1)
# Brand images must be accessible before login and correctly sized.
for path, size in (("/favicon.png?v=1", 32), ("/mars-icon.png", 192), ("/apple-touch-icon.png", 180)):
    with request(path) as response:
        icon = response.read()
        assert response.headers.get_content_type() == "image/png"
        assert icon[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", icon[16:24]) == (size, size)
with request("/favicon.ico") as response:
    assert response.read(4) == b"\x00\x00\x01\x00"
with request("/login") as response:
    page = response.read()
    assert b'/mars-icon.png?v=1' in page and b'/favicon.png?v=1' in page
try:
    request("/api/v1/state")
except urllib.error.HTTPError as exc:
    assert exc.code == 401
else:
    raise AssertionError("Unauthenticated API was accessible")
body = urllib.parse.urlencode({"password": os.environ["MARS_SMOKE_PASSWORD"]}).encode()
with request("/login", "POST", body, {"Origin": base, "Content-Type": "application/x-www-form-urlencoded"}) as response:
    assert b'mars-runtime' in response.read()
with request("/api/v1/state") as response:
    packet = json.load(response)
assert packet["state"]["assets"], "Expected fictional demo assets."
expected = "Container persistence test"
if args.verify_persisted:
    assert packet["state"]["settings"]["company"] == expected
    assert packet["revision"] > 0
    if args.verify_ingress_save:
        task = next(t for t in packet["state"]["tasks"] if t["id"] == 107)
        assert task["status"] == "Completed" and task["completion"]["downtimeMinutes"] == 10
        assert task["assetId"] == 204
else:
    packet["state"]["settings"]["company"] = expected
    with request("/api/v1/state", "PUT", json.dumps({"revision": packet["revision"], "state": packet["state"]}).encode(),
                 {"Origin": base, "X-MARS-Request": "1", "Content-Type": "application/json"}) as response:
        assert json.load(response)["revision"] == packet["revision"] + 1
print("HTTP container smoke test passed.")
