"""Run against a disposable MARS server with fictional data."""
import argparse
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8787")
parser.add_argument("--verify-persisted", action="store_true")
args = parser.parse_args()
base = args.url.rstrip("/")
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def request(path, method="GET", body=None, headers=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    return client.open(req, timeout=4)

for n in range(45):
    try:
        with request("/healthz") as response:
            assert json.load(response)["version"] == "0.12.0"
        break
    except (OSError, urllib.error.URLError):
        if n == 44:
            raise
        time.sleep(1)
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
else:
    packet["state"]["settings"]["company"] = expected
    with request("/api/v1/state", "PUT", json.dumps({"revision": packet["revision"], "state": packet["state"]}).encode(),
                 {"Origin": base, "X-MARS-Request": "1", "Content-Type": "application/json"}) as response:
        assert json.load(response)["revision"] == packet["revision"] + 1
print("HTTP container smoke test passed.")
