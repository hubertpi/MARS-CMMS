"""MARS local development server (Python standard library + SQLite)."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import html
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
COLLECTIONS = {"assets": "assets", "tasks": "work_orders", "pms": "scheduled_tasks", "inventory": "inventory_items", "prs": "purchase_requests", "vendors": "vendors"}
BROWSER_PREFS = {"theme", "role", "showOverview", "sidebarCollapsed", "sortPreferences", "hiddenColumns", "compact"}
MAX_BYTES = 32 * 1024 * 1024
SESSION_SECONDS = 12 * 60 * 60
LOGIN_CHALLENGE_SECONDS = 15 * 60
VERSION = "0.13.1"
INGRESS_SUPERVISOR = "172.30.32.2"
INGRESS_PREFIX = re.compile(r"/api/hassio_ingress/[A-Za-z0-9_-]{1,256}")


def valid_authority(value):
    """Strict external Host authority, including an optional port or IPv6."""
    if not value or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,300}", value):
        return None
    try:
        parsed = urlsplit("//" + value)
        if not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
            return None
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return None
        return value.lower()
    except ValueError:
        return None


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def empty_state():
    return {"settings": {"company": "Your Company", "logo": "", "warning": 3, "priorityCount": 7, "priorityNames": ["High Priority", "High Priority", "Medium Priority", "Medium Priority", "Low Priority", "PM", "On Hold"]}, **{k: [] for k in COLLECTIONS}}


def demo_state(today=None):
    fixture = json.loads((ROOT / "server/demo-data.json").read_text(encoding="utf-8"))
    state = fixture["state"]
    delta = (today or date.today()) - date.fromisoformat(fixture["seedDate"])
    for key, fields in (("tasks", ("due", "completed")), ("pms", ("next",)), ("prs", ("date", "expected"))):
        for row in state[key]:
            for field in fields:
                if row.get(field):
                    try:
                        row[field] = (date.fromisoformat(row[field]) + delta).isoformat()
                    except ValueError:
                        pass
    # Original UI prototype seed links by name; initialize stable IDs before validation.
    assets = {(a["name"], a["loc"]): a["id"] for a in state["assets"]}
    for k in ("tasks", "pms"):
        for r in state[k]:
            r["assetId"] = assets.get((r.get("asset"), r.get("loc")))
    return state


class Conflict(Exception):
    def __init__(self, revision):
        self.revision = revision
        super().__init__("Shared records changed in another browser. Reload before saving.")


class InvalidState(ValueError):
    pass


def number(value, name, *, minimum=0, integer=False):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < minimum or (integer and int(value) != value):
        raise InvalidState(f"Invalid {name}.")
    return value


def validate_state(state):
    if not isinstance(state, dict) or set(state) != {"settings", *COLLECTIONS} or not isinstance(state["settings"], dict):
        raise InvalidState("Invalid state structure.")
    # Canonicalize on a separate object and reject non-finite numbers.
    try:
        state = json.loads(json_text(state))
    except (ValueError, TypeError, OverflowError, RecursionError) as ex:
        raise InvalidState("State contains invalid JSON values.") from ex
    for k in BROWSER_PREFS:
        state["settings"].pop(k, None)
    if not isinstance(state["settings"].get("company", ""), str):
        raise InvalidState("Company name must be text.")
    number(state["settings"].get("priorityCount", 7), "priority count", minimum=1, integer=True)
    if state["settings"].get("priorityCount", 7) > 20:
        raise InvalidState("Priority count exceeds 20.")
    ids = {}
    for k in COLLECTIONS:
        if not isinstance(state[k], list):
            raise InvalidState(f"{k} must be a list.")
        ids[k] = set()
        for r in state[k]:
            if not isinstance(r, dict):
                raise InvalidState(f"Invalid {k} record.")
            rid = r.get("id")
            if type(rid) is not int or not 1 <= rid <= 2**53-1 or rid in ids[k]:
                raise InvalidState(f"Invalid or duplicate ID in {k}.")
            ids[k].add(rid)
            if k != "prs":
                field = "title" if k == "tasks" else "name"
                if not isinstance(r.get(field), str) or not r[field].strip():
                    raise InvalidState(f"Missing {field} in {k} #{rid}.")
    for k in ("tasks", "pms"):
        for r in state[k]:
            linked = r.get("assetId")
            if linked is not None and (type(linked) is not int or linked not in ids["assets"]):
                raise InvalidState(f"Unknown asset in {k} #{r['id']}.")
            if not isinstance(r.get("steps", []), list):
                raise InvalidState("Instructions must be a list.")
    for r in state["inventory"]:
        qty = number(r.get("qty"), "stock quantity")
        minimum = number(r.get("min", 0), "minimum")
        target = number(r.get("target", 0), "restock target")
        if minimum and target < minimum:
            raise InvalidState("Restock target must be at least the minimum.")
        number(r.get("pack", 1), "purchase pack", minimum=1, integer=True)
        number(r.get("price", 0), "price")
        if not isinstance(r.get("moves", []), list):
            raise InvalidState("Stock movements must be a list.")
        if r.get("kind") not in {"Parts", "Supplies"} or not isinstance(r.get("unit"), str) or not r["unit"].strip():
            raise InvalidState("Inventory requires type and stock unit.")
    for r in state["prs"]:
        if not isinstance(r.get("lines"), list) or not r["lines"]:
            raise InvalidState("Purchase request requires at least one line.")
        for line in r["lines"]:
            if not isinstance(line, dict):
                raise InvalidState("Invalid purchase request line.")
            qty = number(line.get("qty"), "purchase quantity", minimum=1, integer=True)
            received = number(line.get("received", 0), "received quantity", integer=True)
            number(line.get("pack", 1), "purchase pack", minimum=1, integer=True)
            if received > qty:
                raise InvalidState("Received quantity exceeds requested quantity.")
            item = line.get("item")
            if item is not None and (type(item) is not int or item not in ids["inventory"]):
                raise InvalidState("Unknown inventory item in purchase request.")
    for asset in state["assets"]:
        hours, since = asset.get("weeklyOperatingHours"), asset.get("statsSince", "")
        if hours is not None:
            number(hours, "expected operating hours per week", minimum=0.01)
            if hours > 168:
                raise InvalidState("Expected operating hours cannot exceed 168 per week.")
            try:
                if not isinstance(since, str) or date.fromisoformat(since).isoformat() != since:
                    raise ValueError()
            except ValueError as exc:
                raise InvalidState("A valid reliability tracking start date is required.") from exc
        elif since:
            raise InvalidState("Expected operating hours must be set with the tracking start date.")
    for k in ("assets", "inventory"):
        for r in state[k]:
            fields = r.get("customFields", [])
            if not isinstance(fields, list):
                raise InvalidState("Custom fields must be a list.")
            seen = set()
            for f in fields:
                if not isinstance(f, dict) or not isinstance(f.get("label"), str) or not f["label"].strip() or f.get("type") not in {"text", "number", "date", "yesno", "multiline"}:
                    raise InvalidState("Invalid custom field.")
                fid = f.get("id")
                if not isinstance(fid, str) or not fid or fid in seen:
                    raise InvalidState("Missing or duplicate custom field ID.")
                seen.add(fid)
    return state


def configured_timezone():
    name = os.getenv("MARS_TIME_ZONE") or os.getenv("TZ") or "America/Chicago"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("MARS_TIME_ZONE must be a valid IANA timezone, e.g. America/Chicago.") from exc


def task_held(record, settings):
    if record.get("status") == "Completed":
        return False
    if str(record.get("status", "")).strip().lower() in {"on hold", "waiting"}:
        return True
    names = settings.get("priorityNames", [])
    level = record.get("priority")
    return (type(level) is int and isinstance(names, list) and 0 < level <= len(names)
            and str(names[level - 1]).strip().lower() == "on hold")


def missing_required_steps(record):
    missing = []
    for step in record.get("steps", []):
        if not isinstance(step, dict):
            continue
        kind = step.get("type", "checkbox")
        if step.get("required") is False or kind == "note":
            continue
        if kind == "attachment":
            complete = bool(step.get("attachment"))
        elif kind in {"checkbox", "assignPM", "startWO", "approval", "reassign", "location"}:
            complete = bool(step.get("done"))
        else:
            complete = isinstance(step.get("value"), str) and bool(step["value"].strip())
        if not complete:
            missing.append(str(step.get("text", "Instruction")))
    return missing


def validate_completion(record, assets, previous=None):
    completion = record.get("completion")
    if not isinstance(completion, dict):
        raise InvalidState("Complete the work order acknowledgement before closing it.")
    number(completion.get("laborMinutes"), "labor minutes", integer=True)
    downtime = completion.get("unplannedDowntime")
    if type(downtime) is not bool:
        raise InvalidState("Confirm whether there was unplanned downtime.")
    minutes = number(completion.get("downtimeMinutes"), "downtime minutes", integer=True)
    if (downtime and (minutes <= 0 or record.get("assetId") is None)) or (not downtime and minutes != 0):
        raise InvalidState("Unplanned downtime requires an asset and a positive duration.")
    decision = completion.get("assetDecision")
    asset_id = record.get("assetId")
    if completion.get("assetId") != asset_id or decision != ("linked" if asset_id is not None else "none"):
        raise InvalidState("Confirm the work order's asset association.")
    if asset_id is not None and (previous is None or previous.get("assetId") != asset_id) and assets[asset_id].get("loc") != record.get("loc"):
        raise InvalidState("Select an asset in the work order's building.")
    if not isinstance(completion.get("notes"), str) or len(completion["notes"]) > 20000:
        raise InvalidState("Completion notes must be text (up to 20,000 characters).")
    if type(completion.get("acknowledgedIncomplete")) is not bool:
        raise InvalidState("Confirm the instruction acknowledgement.")
    missing = missing_required_steps(record)
    if missing and not completion["acknowledgedIncomplete"]:
        raise InvalidState("Acknowledge any incomplete required instructions.")
    completion["skippedRequiredSteps"] = missing
    if not isinstance(completion.get("acknowledgedAt"), str) or not completion["acknowledgedAt"]:
        raise InvalidState("Completion acknowledgement date is required.")


class Store:
    """Versioned record documents; intermediate bridge to record-level domain APIs."""
    def __init__(self, path, demo=False, today_fn=None):
        self.zone = configured_timezone()
        self.today = today_fn or (lambda: datetime.now(self.zone).date())
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), schema_version INTEGER NOT NULL, revision INTEGER NOT NULL, settings TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS record_history (event_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, entity TEXT NOT NULL, record_id INTEGER, operation TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, before_json TEXT, after_json TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS history_lookup ON record_history(entity, record_id, revision)")
            db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")
            for table in COLLECTIONS.values():
                db.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY, ordinal INTEGER NOT NULL, payload TEXT NOT NULL)")
            row = db.execute("SELECT schema_version FROM meta WHERE id=1").fetchone()
            if row is None:
                initial = validate_state(demo_state(self.today()) if demo else empty_state())
                for record in initial["tasks"]:
                    if task_held(record, initial["settings"]):
                        record["due"] = ""
                db.execute("INSERT INTO meta VALUES (1,1,0,?)", (json_text(initial["settings"]),))
                for key, table in COLLECTIONS.items():
                    db.executemany(f"INSERT INTO {table}(id,ordinal,payload) VALUES(?,?,?)", [(record["id"], n, json_text(record)) for n, record in enumerate(initial[key])])
            elif row[0] != 1:
                raise RuntimeError("Unsupported database schema version; do not downgrade MARS.")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    def read(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rev, settings = db.execute("SELECT revision,settings FROM meta WHERE id=1").fetchone()
            out = {"settings": json.loads(settings)}
            for key, table in COLLECTIONS.items():
                out[key] = [json.loads(row[0]) for row in db.execute(f"SELECT payload FROM {table} ORDER BY ordinal,id")]
            today = self.today().isoformat()
            # Held work has a virtual due date of today; never persist daily
            # date churn or generate history events simply because time passed.
            for record in out["tasks"]:
                if task_held(record, out["settings"]):
                    record["due"] = today
            return {"revision": rev, "state": out, "today": today, "timeZone": self.zone.key}

    def replace(self, expected, state, *, details=False):
        if type(expected) is not int or expected < 0:
            raise InvalidState("A valid revision is required.")
        state = validate_state(state)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rev, old_settings = db.execute("SELECT revision,settings FROM meta WHERE id=1").fetchone()
            if expected != rev:
                raise Conflict(rev)
            today = self.today().isoformat()
            old_config = json.loads(old_settings)
            old_tasks = {rid: json.loads(payload) for rid, payload in db.execute("SELECT id,payload FROM work_orders")}
            assets = {a["id"]: a for a in state["assets"]}
            corrections = []
            for record in state["tasks"]:
                previous = old_tasks.get(record["id"])
                held = task_held(record, state["settings"])
                was_held = previous is not None and task_held(previous, old_config)
                if record.get("status") == "Completed" and (previous is None or previous.get("status") != "Completed"):
                    validate_completion(record, assets, previous)
                effective_due = today if held or was_held else record.get("due")
                if effective_due != record.get("due"):
                    corrections.append({"id": record["id"], "due": effective_due})
                if held:
                    record["due"] = ""
                elif was_held:
                    record["due"] = today
            changed = False
            new_settings = json_text(state["settings"])
            if old_settings != new_settings:
                changed = True
                self.history(db, rev + 1, "settings", None, "update", old_settings, new_settings)
            for key, table in COLLECTIONS.items():
                old = {rid: (ordinal, payload) for rid, ordinal, payload in db.execute(f"SELECT id,ordinal,payload FROM {table}")}
                proposed_ids = {r["id"] for r in state[key]}
                if old.keys() - proposed_ids:
                    raise InvalidState(f"Record deletion is disabled in this development bridge ({key}). Retain records or retire them.")
                for n, record in enumerate(state[key]):
                    rid, payload = record["id"], json_text(record)
                    previous = old.get(rid)
                    if previous == (n, payload):
                        continue
                    changed = True
                    db.execute(f"INSERT INTO {table}(id,ordinal,payload) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET ordinal=excluded.ordinal,payload=excluded.payload", (rid, n, payload))
                    if previous is None or previous[1] != payload:
                        self.history(db, rev + 1, key, rid, "create" if previous is None else "update", previous[1] if previous else None, payload)
            if changed:
                rev += 1
                db.execute("UPDATE meta SET revision=?,settings=? WHERE id=1", (rev, new_settings))
            return {"revision": rev, "today": today, "dueChanges": corrections} if details else rev

    @staticmethod
    def history(db, revision, entity, record_id, operation, before, after):
        db.execute("INSERT INTO record_history(revision,entity,record_id,operation,before_json,after_json) VALUES(?,?,?,?,?,?)", (revision, entity, record_id, operation, before, after))

    def create_session(self):
        token = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (int(time.time()),))
            db.execute("INSERT INTO sessions VALUES(?,?)", (self.hash_token(token), int(time.time()) + SESSION_SECONDS))
        return token

    @staticmethod
    def hash_token(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def session_valid(self, token):
        if not token or len(token) > 128:
            return False
        with closing(self.connect()) as db:
            row = db.execute("SELECT expires_at FROM sessions WHERE token_hash=?", (self.hash_token(token),)).fetchone()
            return bool(row and row[0] > time.time())

    def revoke(self, token):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (self.hash_token(token),))

    def backup(self, destination):
        target = Path(destination)
        if target.resolve() == self.path.resolve():
            raise ValueError("Backup destination must be different from the live database.")
        target.parent.mkdir(parents=True, exist_ok=True)
        # Refuse to overwrite an existing snapshot. SQLite's online backup includes WAL state.
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(self.connect()) as source, closing(sqlite3.connect(target)) as dest:
                source.backup(dest)
                dest.execute("DELETE FROM sessions")
                dest.commit()
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Backup integrity check failed.")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target


class AdminAuth:
    """One local admin gate for development; actual role enforcement follows."""
    def __init__(self, password):
        self.salt = secrets.token_bytes(16)
        self.csrf_key = secrets.token_bytes(32)
        self.digest = self._digest(password)
        self.lock = threading.Lock()
        self.attempts = {}

    def _digest(self, password):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), self.salt, 240_000)

    def verify(self, password, ip):
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.attempts.get(ip, []) if now - t < 60]
            if len(recent) >= 6:
                return None
            self.attempts[ip] = recent + [now]
        if len(password) <= 1024 and hmac.compare_digest(self.digest, self._digest(password)):
            with self.lock:
                self.attempts.pop(ip, None)
            return True
        return False


LOGIN_PAGE = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>MARS — Sign in</title><link rel="icon" type="image/png" sizes="32x32" href="MARS_BASE/favicon.png?v=1"><link rel="apple-touch-icon" sizes="180x180" href="MARS_BASE/apple-touch-icon.png?v=1"><link rel="stylesheet" href="MARS_BASE/styles.css"><body><main class="local-login"><section><div class="login-brand"><img src="MARS_BASE/mars-icon.png?v=1" alt="" width="52" height="52"><h1>MARS</h1></div><p>Local development instance</p>MESSAGE<form method="post" action="MARS_BASE/login">CHALLENGE<label>Administrator password<input type="password" name="password" autocomplete="current-password" required autofocus></label><button type="submit" class="btn primary">Sign in</button></form></section></main></body></html>'''


class Handler(BaseHTTPRequestHandler):
    server_version = "MARS/0.13.1"
    timeout = 15

    def ingress_context(self):
        """Use proxy metadata only on the private listener, from Supervisor."""
        if not getattr(self.server, "ingress_only", False) or self.client_address[0] != INGRESS_SUPERVISOR:
            return None
        # Core overwrites the prefix, host and protocol before Supervisor
        # forwards them. Reject duplicate or malformed forwarding metadata.
        def single(name):
            values = self.headers.get_all(name, [])
            return values[0] if len(values) == 1 else ""

        prefix = single("X-Ingress-Path")
        host = valid_authority(single("X-Forwarded-Host"))
        scheme = single("X-Forwarded-Proto").lower()
        if not INGRESS_PREFIX.fullmatch(prefix) or not host or scheme not in {"http", "https"}:
            return None
        return prefix, host, scheme

    def base_path(self):
        context = self.ingress_context()
        return context[0] if context else ""

    def session_name(self):
        return "mars_ingress_session" if self.ingress_context() else "mars_session"

    def security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        ingress = self.ingress_context() is not None
        self.send_header("X-Frame-Options", "SAMEORIGIN" if ingress else "DENY")
        # no-referrer can cause a normal HTML form POST to send Origin: null.
        # same-origin preserves the login's own origin but never shares the
        # referrer with external sites.
        self.send_header("Referrer-Policy", "same-origin")
        ancestors = "'self'" if ingress else "'none'"
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors {ancestors}; form-action 'self'")

    def reply(self, status, data, content_type="application/json; charset=utf-8", extra=()):
        body = data if isinstance(data, bytes) else (json_text(data).encode() if content_type.startswith("application/json") else str(data).encode())
        self.send_response(status)
        self.security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, location, extra=()):
        self.reply(HTTPStatus.SEE_OTHER, b"", "text/plain", (("Location", self.base_path() + location), *extra))

    def reject(self, status, message):
        self.reply(status, {"error": message})

    def allowed_host(self):
        if getattr(self.server, "ingress_only", False):
            return self.ingress_context() is not None
        try:
            host = urlsplit("//" + self.headers.get("Host", "")).hostname
        except ValueError:
            return False
        return host is not None and host.lower() in self.server.allowed_hosts

    def same_origin(self, *, login=False):
        origin = self.headers.get("Origin")
        # Older browsers can omit Origin on same-site form submissions.
        # A present but null or foreign Origin is never accepted.
        from_referrer = origin is None and login
        source = self.headers.get("Referer") if from_referrer else origin
        if not source or source == "null" or self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        try:
            u = urlsplit(source)
            authority = valid_authority(self.headers.get("Host", ""))
            same_host = u.scheme in {"http", "https"} and authority and valid_authority(u.netloc) == authority
            return bool(same_host and (from_referrer or (not u.path and not u.query and not u.fragment)))
        except ValueError:
            return False

    def cookie_value(self, name):
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return c[name].value if name in c else ""
        except Exception:
            return ""

    def session_token(self):
        return self.cookie_value(self.session_name())

    def ingress_csrf(self, purpose, binding, supplied=None):
        """Sign browser-specific credentials, not the proxy's rewritten host."""
        if not self.ingress_context() or not self.server.auth or not binding:
            return None if supplied is None else False
        # Domain separation also prevents reusing a token across ingress paths.
        message = f"{purpose}:{self.base_path()}:{binding}".encode()
        expected = hmac.new(self.server.auth.csrf_key, message, hashlib.sha256).hexdigest()
        if supplied is None:
            return expected
        # Fetch Metadata is browser-controlled. A missing header (older browser
        # or proxy) is safe only with the valid, browser-bound signed challenge.
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site.lower() != "same-origin":
            return False
        return bool(re.fullmatch(r"[0-9a-f]{64}", supplied) and hmac.compare_digest(expected, supplied))

    def valid_ingress_login(self, token):
        challenge = self.cookie_value("mars_ingress_login")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}\.[0-9]{1,12}", challenge):
            self.log_message("Ingress sign-in verification: missing or malformed challenge cookie")
            return False
        expires = int(challenge.rsplit(".", 1)[1])
        if not 0 < expires - time.time() <= LOGIN_CHALLENGE_SECONDS:
            self.log_message("Ingress sign-in verification: challenge expired")
            return False
        verified = self.ingress_csrf("login", challenge, token)
        if not verified:
            # Never log cookies, tokens, password, external URLs or ingress path.
            self.log_message("Ingress sign-in verification: %s",
                             "non-same-origin browser context" if self.headers.get("Sec-Fetch-Site", "same-origin").lower() != "same-origin"
                             else "missing or invalid proof")
        return verified

    def valid_ingress_write(self):
        return self.authorized() and self.ingress_csrf(
            "session", self.session_token(), self.headers.get("X-MARS-CSRF", ""))

    def authorized(self):
        return self.server.auth is None or self.server.store.session_valid(self.session_token())

    def require_auth(self, api=False):
        if self.authorized():
            return True
        if api:
            self.reject(HTTPStatus.UNAUTHORIZED, "Sign in required.")
        else:
            self.redirect("/login")
        return False

    def cookie(self, value, age, name=None):
        context = self.ingress_context()
        sources = (self.headers.get("Origin", ""), self.headers.get("Referer", ""))
        secure = "; Secure" if self.server.secure_cookie or (context and (context[2] == "https" or any(s.startswith("https://") for s in sources))) else ""
        return f"{name or self.session_name()}={value}; Path={self.base_path()}/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"

    def request_body(self, limit):
        raw_len = self.headers.get("Content-Length")
        try:
            size = int(raw_len or "-1")
        except ValueError:
            size = -1
        if size < 0 or size > limit:
            raise InvalidState("Missing or excessive request size.")
        return self.rfile.read(size)

    def login_page(self, message="", status=200):
        err = f'<div role="alert" class="warning-callout">{html.escape(message)}</div>' if message else ""
        extra = ()
        hidden = ""
        if self.ingress_context():
            challenge = f"{secrets.token_urlsafe(32)}.{int(time.time()) + LOGIN_CHALLENGE_SECONDS}"
            signed = self.ingress_csrf("login", challenge)
            hidden = f'<input type="hidden" name="csrf" value="{signed}">'
            extra = (("Set-Cookie", self.cookie(challenge, LOGIN_CHALLENGE_SECONDS, "mars_ingress_login")),)
        self.reply(status, LOGIN_PAGE.replace("MARS_BASE", self.base_path()).replace("MESSAGE", err).replace("CHALLENGE", hidden),
                   "text/html; charset=utf-8", extra)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if getattr(self.server, "ingress_only", False) and not self.allowed_host():
            return self.reject(403, "Ingress is restricted to Home Assistant Supervisor.")
        # Supervisor watchdog uses the container's current IP as Host. The
        # public health endpoint never returns private data or session info.
        if path == "/healthz":
            return self.reply(200, {"status": "ok", "version": VERSION})
        if not self.allowed_host():
            return self.reject(400, "Unrecognized host. Configure allowed_hosts (Home Assistant) or MARS_ALLOWED_HOSTS (Docker).")
        if path == "/login":
            return self.redirect("/") if self.authorized() else self.login_page()
        # Fixed, public brand assets for the login page and browser favicon.
        # These routes expose only packaged static files, never company uploads.
        icons = {"/mars-icon.png": "image/png", "/favicon.png": "image/png",
                 "/apple-touch-icon.png": "image/png", "/favicon.ico": "image/x-icon"}
        if path in icons:
            return self.reply(200, (ROOT / "web" / path[1:]).read_bytes(), icons[path])
        if path == "/styles.css":
            return self.reply(200, (ROOT / "web/styles.css").read_bytes(), "text/css; charset=utf-8")
        if not self.require_auth(path.startswith("/api/")):
            return
        if path == "/api/v1/state":
            return self.reply(200, self.server.store.read())
        if path in ("/", "/index.html"):
            csrf = self.ingress_csrf("session", self.session_token()) or ""
            page = (ROOT / "web/index.html").read_text(encoding="utf-8").replace("</head>", f'<meta name="mars-runtime" content="server"><meta name="mars-base-path" content="{self.base_path()}"><meta name="mars-csrf" content="{csrf}"></head>')
            return self.reply(200, page, "text/html; charset=utf-8")
        if path in ("/app.js", "/metrics.js"):
            return self.reply(200, (ROOT / "web" / path[1:]).read_bytes(), "text/javascript; charset=utf-8")
        return self.reject(404, "Not found.")

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self.allowed_host():
            return self.reject(403, "Same-origin requests only.")
        ingress = self.ingress_context()
        if not ingress and not self.same_origin(login=path == "/login"):
            return self.reject(403, "Same-origin requests only.")
        if path == "/login":
            if self.server.auth is None:
                return self.redirect("/")
            try:
                fields = parse_qs(self.request_body(4096).decode("utf-8"))
            except (ValueError, UnicodeError):
                return self.login_page("Invalid sign-in request.", 400)
            if ingress and not self.valid_ingress_login(fields.get("csrf", [""])[0]):
                return self.login_page("Sign-in verification expired or was blocked. Please try again.", 403)
            result = self.server.auth.verify(fields.get("password", [""])[0], self.client_address[0])
            if result is None:
                return self.login_page("Too many attempts. Wait one minute.", 429)
            if not result:
                return self.login_page("Incorrect administrator password.", 401)
            token = self.server.store.create_session()
            return self.redirect("/", (("Set-Cookie", self.cookie(token, SESSION_SECONDS)),))
        if path == "/api/v1/logout":
            if ingress and not self.valid_ingress_write():
                return self.reject(403, "Session verification failed. Reload MARS and sign in again.")
            self.server.store.revoke(self.session_token())
            return self.reply(200, {"ok": True}, extra=(("Set-Cookie", self.cookie("", 0)),))
        return self.reject(404, "Not found.")

    def do_PUT(self):
        if not self.allowed_host() or self.headers.get("X-MARS-Request") != "1":
            return self.reject(403, "Same-origin write requests only.")
        ingress = self.ingress_context()
        if not ingress and not self.same_origin():
            return self.reject(403, "Same-origin write requests only.")
        if not self.require_auth(True):
            return
        if ingress and not self.valid_ingress_write():
            return self.reject(403, "Session verification failed. Reload MARS and sign in again.")
        if urlsplit(self.path).path != "/api/v1/state":
            return self.reject(404, "Not found.")
        if self.headers.get_content_type() != "application/json":
            return self.reject(415, "JSON required.")
        try:
            packet = json.loads(self.request_body(MAX_BYTES))
            if not isinstance(packet, dict) or set(packet) != {"revision", "state"}:
                raise InvalidState("Revision and state required.")
            result = self.server.store.replace(packet["revision"], packet["state"], details=True)
            return self.reply(200, result)
        except Conflict as ex:
            return self.reply(409, {"error": str(ex), "revision": ex.revision})
        except (InvalidState, ValueError, UnicodeError, RecursionError) as ex:
            return self.reject(400, str(ex))
        except sqlite3.Error:
            return self.reject(503, "Database write failed. Changes were not confirmed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=os.getenv("MARS_DATA_DIR", str(ROOT.parent / "data")))
    parser.add_argument("--host", default=os.getenv("MARS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MARS_PORT", "8787")))
    parser.add_argument("--ingress-port", type=int, default=int(os.getenv("MARS_INGRESS_PORT", "0")), help=argparse.SUPPRESS)
    parser.add_argument("--demo", action="store_true", default=os.getenv("MARS_DEMO_DATA", "0") == "1")
    parser.add_argument("--dev-no-auth", action="store_true", help="Explicitly disable login for loopback-only development.")
    parser.add_argument("--backup", type=Path, help="Write a new SQLite backup and exit.")
    args = parser.parse_args(argv)
    db_path = Path(args.data_dir) / "mars.sqlite3"
    if args.backup:
        if not db_path.is_file():
            parser.error("No existing MARS database to back up.")
        print(Store(db_path).backup(args.backup))
        return
    password_file = os.getenv("MARS_ADMIN_PASSWORD_FILE")
    password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n") if password_file else os.getenv("MARS_ADMIN_PASSWORD", "")
    if args.dev_no_auth and args.host != "127.0.0.1":
        parser.error("--dev-no-auth requires --host 127.0.0.1.")
    if args.ingress_port and (args.dev_no_auth or args.ingress_port == args.port):
        parser.error("Home Assistant Ingress requires authentication and a separate port.")
    if not args.dev_no_auth and len(password) < 12:
        parser.error("Set MARS_ADMIN_PASSWORD (at least 12 characters) or MARS_ADMIN_PASSWORD_FILE; use --dev-no-auth only for local development.")
    auth = None if args.dev_no_auth else AdminAuth(password)
    store = Store(db_path, args.demo)
    # A restarted server invalidates old sessions, including after admin password changes.
    with closing(store.connect()) as db, db:
        db.execute("DELETE FROM sessions")
    allowed_hosts = {v.strip().lower() for v in os.getenv("MARS_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if v.strip()}

    def listener(port, ingress=False):
        httpd = ThreadingHTTPServer((args.host, port), Handler)
        httpd.store, httpd.auth = store, auth
        httpd.allowed_hosts = allowed_hosts
        httpd.secure_cookie = os.getenv("MARS_SECURE_COOKIE", "0") == "1"
        httpd.ingress_only = ingress
        httpd.daemon_threads = False
        return httpd

    server = listener(args.port)
    ingress_server = None
    ingress_thread = None
    if args.ingress_port:
        try:
            ingress_server = listener(args.ingress_port, ingress=True)
        except OSError:
            server.server_close()
            raise
        ingress_thread = threading.Thread(target=ingress_server.serve_forever, name="ha-ingress")
        ingress_thread.start()
        print(f"MARS Home Assistant Ingress on private port {args.ingress_port}; Supervisor peer required.", flush=True)
    print(f"MARS {VERSION} listening on {args.host}:{args.port}. Database: {db_path}", flush=True)
    # Stop accepting requests before a container stop/HA cold backup.
    # shutdown() must run outside the serve_forever thread.
    def stop_server(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop_server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if ingress_server:
            ingress_server.shutdown()
            ingress_thread.join()
            ingress_server.server_close()
        server.server_close()


if __name__ == "__main__":
    main()
