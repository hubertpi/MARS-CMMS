"""MARS local development server (Python standard library + SQLite)."""
from __future__ import annotations

import argparse
import base64
import binascii
import copy
from import_data import prepare as prepare_import
from purchasing import public_base, recipients, email_message, deliver, pack_label
from operations import ADMIN, ROLES, Forbidden, utcnow, password_hash, verify_password, user_from_row, project_state, merge_scope, run_schedules, run_replenishment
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
VERSION = "0.14.0"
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
    if "publicRequests" in state["settings"] and type(state["settings"]["publicRequests"]) is not bool: raise InvalidState("Invalid request portal setting.")
    if not isinstance(state["settings"].get("company", ""), str):
        raise InvalidState("Company name must be text.")
    number(state["settings"].get("priorityCount", 7), "priority count", minimum=1, integer=True)
    if state["settings"].get("priorityCount", 7) > 20:
        raise InvalidState("Priority count exceeds 20.")
    if state["settings"].get("purchaseAckBase"): public_base(state["settings"]["purchaseAckBase"])
    if state["settings"].get("purchaseEmail"): recipients(state["settings"]["purchaseEmail"])
    for name in ("locations","categories"):
        if name in state["settings"] and (not isinstance(state["settings"][name],list) or not state["settings"][name] or any(not isinstance(x,str) or not x.strip() or len(x)>100 for x in state["settings"][name])):
            raise InvalidState("Invalid "+name+".")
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
    for p in state["pms"]:
        if p.get("enabled") and not isinstance(p.get("rule"),dict): raise InvalidState("Enabled schedule needs a recurrence rule.")
        if not p.get("enabled"): continue
        rule=p["rule"]
        trigger=rule.get("trigger")
        if trigger not in {"Calendar","Runtime","Threshold","Calendar or runtime","Calendar or threshold"}: raise InvalidState("Invalid schedule trigger.")
        if trigger.startswith("Calendar"):
            from operations import next_date
            try:
                anchor=date.fromisoformat(rule["first"])
                next_date(anchor,rule)
                if p.get("next"): date.fromisoformat(p["next"])
                if rule.get("time"): datetime.strptime(rule["time"],"%H:%M")
                number(rule.get("leadDays",0),"lead days",integer=True)
                if rule.get("leadDays",0)>365: raise ValueError()
            except (ValueError,KeyError,TypeError,OverflowError) as exc: raise InvalidState("Invalid calendar recurrence.") from exc
        if "runtime" in trigger.lower(): number(rule.get("meterInterval"),"meter interval",minimum=0.001)
        if "threshold" in trigger.lower():
            value=rule.get("thresholdValue")
            if type(value) not in (int,float) or not math.isfinite(value): raise InvalidState("Invalid meter threshold.")
        if not trigger=="Calendar" and (p.get("assetId") is None or not rule.get("meter")): raise InvalidState("Meter-driven schedules require an asset and meter name.")
    for a in state["assets"]:
        readings=a.get("meterReadings",[])
        if not isinstance(readings,list) or any(not isinstance(x,dict) or not isinstance(x.get("name"),str) or type(x.get("value")) not in (int,float) or not math.isfinite(x["value"]) or not x.get("id") for x in readings):
            raise InvalidState("Invalid meter reading.")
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
        if r.get("kind") not in {"Parts", "Supplies", "Lubricants"} or not isinstance(r.get("unit"), str) or not r["unit"].strip():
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
    start,end=completion.get("downtimeStart"),completion.get("downtimeEnd")
    if start or end:
        try:
            a=datetime.fromisoformat(start.replace("Z","+00:00")); b=datetime.fromisoformat(end.replace("Z","+00:00"))
            if not downtime or a.tzinfo is None or b.tzinfo is None or b<=a or abs((b-a).total_seconds()/60-minutes)>1: raise ValueError()
        except (ValueError,AttributeError,TypeError) as exc:raise InvalidState("Downtime start/end must match the recorded minutes.") from exc
    number(completion.get("externalCost",0),"external service cost")
    number(completion.get("laborRate",0),"hourly labor cost")
    labor_entries=record.get("laborEntries",[])
    if not isinstance(labor_entries,list):raise InvalidState("Invalid labor entries.")
    logged=sum(number(e.get("minutes"),"logged labor",integer=True) for e in labor_entries)
    if logged>completion["laborMinutes"]:raise InvalidState("Completion time must include previously logged labor.")
    completion["laborEntries"]=copy.deepcopy(labor_entries)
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
            # Additive migration keeps existing records, IDs and passwords.
            for table, column, decl in (
                ("sessions", "user_id", "INTEGER NOT NULL DEFAULT 0"),
                ("record_history", "actor", "TEXT NOT NULL DEFAULT 'legacy'"),
            ):
                if column not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT UNIQUE NOT NULL, role TEXT NOT NULL, groups_json TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, salt TEXT NOT NULL, digest TEXT NOT NULL, prefs TEXT NOT NULL DEFAULT '{}')")
            db.execute("CREATE TABLE IF NOT EXISTS attachments (id TEXT PRIMARY KEY, entity TEXT NOT NULL, record_id INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL, content BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS stock_events (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, delta REAL NOT NULL, balance REAL NOT NULL, reason TEXT NOT NULL, unit_cost REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS purchase_tokens (token_hash TEXT PRIMARY KEY, request_id INTEGER NOT NULL, action TEXT NOT NULL, expires_at INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS mail_attempts (id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, status TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS admin_preferences (id INTEGER PRIMARY KEY CHECK(id=1), prefs TEXT NOT NULL)")
            for table in COLLECTIONS.values():
                db.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY, ordinal INTEGER NOT NULL, payload TEXT NOT NULL)")
            row = db.execute("SELECT schema_version FROM meta WHERE id=1").fetchone()
            if row is None:
                initial = validate_state(demo_state(self.today()) if demo else empty_state())
                for record in initial["tasks"]:
                    if task_held(record, initial["settings"]):
                        record["due"] = ""
                db.execute("INSERT INTO meta VALUES (1,2,0,?)", (json_text(initial["settings"]),))
                for key, table in COLLECTIONS.items():
                    db.executemany(f"INSERT INTO {table}(id,ordinal,payload) VALUES(?,?,?)", [(record["id"], n, json_text(record)) for n, record in enumerate(initial[key])])
            elif row[0] not in (1,2):
                raise RuntimeError("Unsupported database schema version; do not downgrade MARS.")
            db.execute("UPDATE meta SET schema_version=2 WHERE id=1")
            # Normalize the historical prototype's string/partial steps once.
            for table in ("work_orders","scheduled_tasks"):
                for rid,payload in db.execute(f"SELECT id,payload FROM {table}").fetchall():
                    record=json.loads(payload)
                    normalized=[]
                    for step in record.get("steps",[]):
                        if isinstance(step,str): step={"text":step}
                        normalized.append({"type":"checkbox","text":"","required":True,"options":[],"unit":"","min":"","max":"","done":False,"value":"",**step})
                    migrated=False
                    if table=="work_orders":
                        for step in normalized:
                            att=step.get("attachment")
                            if not isinstance(att,dict) or not isinstance(att.get("data"),str):continue
                            match=re.fullmatch(r"data:(image/(?:png|jpeg|webp)|application/pdf);base64,([A-Za-z0-9+/=]+)",att["data"])
                            if not match:continue
                            try:raw=base64.b64decode(match[2],validate=True)
                            except ValueError:continue
                            if len(raw)>1024*1024:continue
                            ident=secrets.token_urlsafe(24)
                            db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",(ident,"tasks",rid,str(att.get("name","Legacy attachment"))[:200],match[1],len(raw),"legacy",utcnow(),raw))
                            step["attachment"]={"id":ident,"name":att.get("name","Legacy attachment"),"mime":match[1]}
                            migrated=True
                    if migrated or normalized!=record.get("steps",[]):
                        record["steps"]=normalized
                        db.execute(f"UPDATE {table} SET payload=? WHERE id=?",(json_text(record),rid))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    def read(self, actor=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            packet = self.read_db(db)
            if actor is not None:
                packet["maxIds"] = {k:max([0]+[r["id"] for r in packet["state"][k]]) for k in COLLECTIONS}
                packet["state"] = project_state(packet["state"], actor)
                packet["user"] = actor
                packet["preferences"] = self.preferences(db, actor)
                packet["attachments"] = self.attachment_list(db, packet["state"], actor)
                packet["people"] = self.assignees(db)
            return packet

    def read_db(self, db):
        if True:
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

    def replace(self, expected, state, *, details=False, actor=None, connection=None, importing=False):
        if type(expected) is not int or expected < 0:
            raise InvalidState("A valid revision is required.")
        if connection is None:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                return self.replace(expected,state,details=details,actor=actor,connection=db,importing=importing)
        db=connection
        if True:
            rev, old_settings = db.execute("SELECT revision,settings FROM meta WHERE id=1").fetchone()
            if expected != rev:
                raise Conflict(rev)
            previous_state = self.read_db(db)["state"]
            # Validate scoped snapshot *after* merging, since hidden records
            # can contain referenced entities.
            if actor is not None and actor["role"] != "Manager":
                if not isinstance(state, dict) or set(state) != {"settings", *COLLECTIONS}:
                    raise InvalidState("Invalid state structure.")
                state = merge_scope(previous_state, state, actor)
            state = validate_state(state)
            who = (actor or ADMIN)["username"]
            today = self.today().isoformat()
            old_config = json.loads(old_settings)
            old_tasks = {rid: json.loads(payload) for rid, payload in db.execute("SELECT id,payload FROM work_orders")}
            assets = {a["id"]: a for a in state["assets"]}
            inventory_items={i["id"]:i for i in state["inventory"]}
            work_inventory_events={}
            corrections = []
            for record in state["tasks"]:
                previous = old_tasks.get(record["id"])
                if record.get("assetId") is not None and (previous is None or previous.get("assetId")!=record["assetId"] or previous.get("loc")!=record.get("loc")) and assets[record["assetId"]].get("loc")!=record.get("loc"):
                    raise InvalidState("Asset must be in the selected building.")
                held = task_held(record, state["settings"])
                was_held = previous is not None and task_held(previous, old_config)
                if record.get("status") == "Completed" and (previous is None or previous.get("status") != "Completed") and not (importing and previous is None):
                    validate_completion(record, assets, previous)
                    record["completion"]["performedBy"] = who
                    record["completion"]["serverCompletedAt"] = utcnow()
                    record["completion"]["reportContext"] = {k:record.get(k,"") for k in ("loc","cat","type","assigned","due","created")}
                if previous is None:
                    if not importing:
                        record.setdefault("createdAt",utcnow())
                        record["created"]=today
                    if record.get("type")=="Work request":
                        record.setdefault("requesterId",(actor or ADMIN)["id"])
                        record.setdefault("requestReview","Pending")
                if not importing and (previous is None or record.get("status")!=previous.get("status")):
                    at=utcnow()
                    record["statusChangedAt"]=at
                    record["statusEvents"]=list((previous or {}).get("statusEvents",[]))+[{"at":at,"from":(previous or {}).get("status"),"to":record.get("status"),"actor":who}]
                elif previous is not None and previous.get("statusEvents") is not None:
                    record["statusEvents"]=previous["statusEvents"]
                if previous is not None and not importing:
                    past=previous.get("laborEntries",[])
                    if record.get("laborEntries",[])[:len(past)]!=past and not (previous.get("status")=="Completed" and record.get("status")!="Completed" and record.get("laborEntries",[])==[]):
                        raise InvalidState("Previously logged time cannot be rewritten.")
                    for entry in record.get("laborEntries",[])[len(past):]:
                        number(entry.get("minutes"),"labor minutes",integer=True,minimum=1)
                        number(entry.get("rate",0),"hourly labor cost")
                        entry.update(actor=who,at=utcnow())
                if record.get("status")=="Completed" and (previous is None or previous.get("status")!="Completed") and record.get("completion"):
                    record["completion"]["laborEntries"]=copy.deepcopy(record.get("laborEntries",[]))
                if not importing:
                    for field,sign,prefix in (("used",-1,"Used on work order #"),("returns",1,"Returned from work order #")):
                        past=(previous or {}).get(field,[])
                        entries=record.get(field,[])
                        if not isinstance(entries,list) or entries[:len(past)]!=past:raise InvalidState("Existing inventory usage and returns cannot be rewritten.")
                        for entry in entries[len(past):]:
                            item=inventory_items.get(entry.get("item"))
                            qty=number(entry.get("qty"),"inventory transaction",minimum=0.000001)
                            if item is None or item.get("loc")!=record.get("loc"):raise InvalidState("Select an inventory item in the same building.")
                            entry.update(actor=who,at=utcnow(),usedDate=today,unitCost=item.get("price",0)/item.get("pack",1),unit=item["unit"],name=item["name"])
                            event_key=(item["id"],prefix+str(record["id"]))
                            work_inventory_events[event_key]=work_inventory_events.get(event_key,0)+sign*qty
                    if record.get("returns"):
                        for item_id in {r.get("item") for r in record["returns"]}:
                            used=sum(u.get("qty",0) for u in record.get("used",[]) if u.get("item")==item_id)
                            returned=sum(u.get("qty",0) for u in record["returns"] if u.get("item")==item_id)
                            if returned>used+1e-6:raise InvalidState("Returned stock exceeds recorded usage.")
                old_comments={c.get("id"):c for c in (previous or {}).get("comments",[])}
                for comment in record.get("comments",[]):
                    prev=old_comments.get(comment.get("id"))
                    if prev is None:
                        comment.update(author=(actor or ADMIN)["name"],authorId=(actor or ADMIN)["id"],createdAt=utcnow())
                    elif comment.get("text")!=prev.get("text"):
                        comment.update(edited=True,editedAt=utcnow(),editedBy=who)
                effective_due = today if held or was_held else record.get("due")
                if effective_due != record.get("due"):
                    corrections.append({"id": record["id"], "due": effective_due})
                if held:
                    record["due"] = ""
                elif was_held:
                    record["due"] = today
            # Stock events are independently persisted; prior ledger rows are
            # never supplied by the browser. Verify receipt changes match stock
            # movement and prevent modifying or re-receiving historical lines.
            previous_items={i["id"]:i for i in previous_state["inventory"]}
            previous_prs={p["id"]:p for p in previous_state["prs"]}
            for asset in state["assets"]:
                previous=next((a for a in previous_state["assets"] if a["id"]==asset["id"]),None)
                old_readings=(previous or {}).get("meterReadings",[])
                new_readings=asset.get("meterReadings",[])
                if new_readings[:len(old_readings)]!=old_readings:raise InvalidState("Meter reading history cannot be edited.")
                for r in new_readings[len(old_readings):]:
                    r.setdefault("actor",who)
            receipt_deltas={}
            for p in state["prs"]:
                old=previous_prs.get(p["id"])
                if old and any(l.get("received",0) for l in old["lines"]) and len(p["lines"])!=len(old["lines"]):
                    raise InvalidState("Received purchase lines cannot be removed.")
                receipt_history=list((old or {}).get("receiptHistory",[]))
                for n,l in enumerate(p["lines"]):
                    before=old["lines"][n] if old and n<len(old["lines"]) else {}
                    received=l.get("received",0)
                    prior=before.get("received",0)
                    if received<prior or prior and any(l.get(k)!=before.get(k) for k in ("item","pack","unit","purchase","qty")):
                        raise InvalidState("Received purchase history cannot be changed.")
                    if received>prior and not (importing and old is None):
                        if old and old.get("status") in {"Received","Cancelled"}:raise InvalidState("A closed request cannot receive stock.")
                        if p.get("status") not in {"Received","Partially received"}:raise InvalidState("Receipt status must match received quantities.")
                        receipt_history.append({"at":utcnow(),"actor":who,"line":n,"purchaseQty":received-prior,"purchaseUnit":l.get("purchase"),"stockQty":(received-prior)*l.get("pack",1),"item":l.get("item"),"unitCost":l.get("price",0)})
                    if received>prior and l.get("item") and not (importing and old is None):
                        receipt_deltas[l["item"]]=receipt_deltas.get(l["item"],0)+(received-prior)*l.get("pack",1)
                if receipt_history: p["receiptHistory"]=receipt_history
                if old is None and not importing:p.setdefault("requestedBy",(actor or ADMIN)["name"])
                if p.get("status")=="Received" and any(l.get("received",0)!=l["qty"] for l in p["lines"]):
                    raise InvalidState("All lines must be received before closing a request.")
            for i in state["inventory"]:
                old=previous_items.get(i["id"])
                if old is None:
                    if i["qty"]:
                        db.execute("INSERT INTO stock_events(item_id,at,actor,delta,balance,reason,unit_cost) VALUES(?,?,?,?,?,?,?)",(i["id"],utcnow(),who,i["qty"],i["qty"],"Opening balance",i.get("price",0)/i.get("pack",1)))
                    continue
                delta=i["qty"]-old["qty"]
                past=old.get("moves",[])
                moves=i.get("moves",[])
                if moves[:len(past)]!=past:
                    raise InvalidState("Existing stock movement history cannot be edited.")
                appended=moves[len(past):]
                if abs(sum(number(abs(m.get("delta",0)),"stock movement")*(1 if m.get("delta",0)>=0 else -1) for m in appended)-delta)>1e-6:
                    raise InvalidState("Stock adjustments require matching movements.")
                if receipt_deltas.get(i["id"],0) and sum(m.get("delta",0) for m in appended if str(m.get("reason","")).startswith("Received PR-"))!=receipt_deltas[i["id"]]:
                    raise InvalidState("Receipt must match the stock movement.")
                for key,expected_delta in work_inventory_events.items():
                    if key[0]==i["id"] and abs(sum(m.get("delta",0) for m in appended if m.get("reason")==key[1])-expected_delta)>1e-6:
                        raise InvalidState("Work inventory transaction must match stock movement.")
                balance=old["qty"]
                for m in appended:
                    balance+=m["delta"]
                    if balance < -1e-6:
                        raise InvalidState("A stock movement would make stock negative.")
                    m.update(actor=who,at=utcnow(),unitCost=old.get("price",0)/old.get("pack",1))
                    db.execute("INSERT INTO stock_events(item_id,at,actor,delta,balance,reason,unit_cost) VALUES(?,?,?,?,?,?,?)",(i["id"],m["at"],who,m["delta"],balance,str(m.get("reason","Adjustment")),m["unitCost"]))
            changed = False
            new_settings = json_text(state["settings"])
            if old_settings != new_settings:
                changed = True
                self.history(db, rev + 1, "settings", None, "update", old_settings, new_settings, who)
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
                        self.history(db, rev + 1, key, rid, "create" if previous is None else ("status:"+str(record.get("status")) if key=="tasks" and json.loads(previous[1]).get("status")!=record.get("status") else "update"), previous[1] if previous else None, payload, who)
            if changed:
                rev += 1
                db.execute("UPDATE meta SET revision=?,settings=? WHERE id=1", (rev, new_settings))
            result={"revision": rev, "today": today, "dueChanges": corrections}
            if actor is not None:
                canonical=self.read_db(db)["state"]
                result["state"]=project_state(canonical,actor)
            return result if details else rev

    @staticmethod
    def history(db, revision, entity, record_id, operation, before, after, actor="admin"):
        db.execute("INSERT INTO record_history(revision,entity,record_id,operation,before_json,after_json,actor) VALUES(?,?,?,?,?,?,?)", (revision, entity, record_id, operation, before, after, actor))

    def create_session(self, user_id=0):
        token = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (int(time.time()),))
            db.execute("INSERT INTO sessions(token_hash,expires_at,user_id) VALUES(?,?,?)", (self.hash_token(token), int(time.time()) + SESSION_SECONDS,user_id))
        return token

    @staticmethod
    def hash_token(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def session_actor(self, token):
        if not token or len(token)>128: return None
        with closing(self.connect()) as db:
            row=db.execute("SELECT user_id FROM sessions WHERE token_hash=? AND expires_at>?",(self.hash_token(token),time.time())).fetchone()
            if not row: return None
            if row[0]==0: return dict(ADMIN)
            user=db.execute("SELECT id,username,name,role,groups_json,active FROM users WHERE id=? AND active=1",(row[0],)).fetchone()
            return user_from_row(user) if user else None

    def session_valid(self, token):
        return self.session_actor(token) is not None

    def named_login(self, username, password):
        with closing(self.connect()) as db:
            row=db.execute("SELECT id,salt,digest FROM users WHERE username=? AND active=1",(username.lower(),)).fetchone()
            if row and verify_password(password,row[1],row[2]): return row[0]
        return None

    @staticmethod
    def assignees(db):
        return sorted({name for row in db.execute("SELECT name,groups_json FROM users WHERE active=1 AND role IN ('Manager','Technician','Janitorial')") for name in [row[0],*json.loads(row[1])]})

    def users(self):
        with closing(self.connect()) as db:
            return [user_from_row(r) for r in db.execute("SELECT id,username,name,role,groups_json,active FROM users ORDER BY name")]

    def save_user(self, form):
        username=str(form.get("username","")).strip().lower()
        name=str(form.get("name","")).strip()
        role=form.get("role")
        groups=form.get("groups",[])
        password=form.get("password","")
        rid=form.get("id")
        active=form.get("active",True)
        if not re.fullmatch("[a-z0-9][a-z0-9._-]{1,63}",username) or username=="admin" or not name or len(name)>100 or role not in ROLES or type(active) is not bool or not isinstance(groups,list) or any(not isinstance(g,str) or not g.strip() or len(g)>100 for g in groups):
            raise InvalidState("Valid unique username, display name and role required.")
        if not isinstance(password,str) or (password and not 12<=len(password)<=1024) or (not rid and not password):
            raise InvalidState("New passwords require at least 12 characters.")
        with closing(self.connect()) as db, db:
            try:
                if rid:
                    if not db.execute("SELECT 1 FROM users WHERE id=?",(rid,)).fetchone(): raise InvalidState("Unknown account.")
                    # Stable display name for existing assignments; group and role can change.
                    if db.execute("SELECT name FROM users WHERE id=?",(rid,)).fetchone()[0]!=name:
                        raise InvalidState("Account display names are stable; create a replacement account if needed.")
                    db.execute("UPDATE users SET username=?,role=?,groups_json=?,active=? WHERE id=?",(username,role,json_text(groups),int(active),rid))
                    if password: db.execute("UPDATE users SET salt=?,digest=? WHERE id=?",(*password_hash(password),rid))
                    db.execute("DELETE FROM sessions WHERE user_id=?",(rid,))
                else:
                    db.execute("INSERT INTO users(username,name,role,groups_json,active,salt,digest) VALUES(?,?,?,?,?,?,?)",(username,name,role,json_text(groups),int(active),*password_hash(password)))
            except sqlite3.IntegrityError as exc:
                raise InvalidState("Username or display name already exists.") from exc
        return self.users()

    def preferences(self, db, actor):
        row=db.execute("SELECT prefs FROM users WHERE id=?",(actor["id"],)).fetchone() if actor["id"] else db.execute("SELECT prefs FROM admin_preferences WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    def save_preferences(self, actor, prefs):
        if not isinstance(prefs,dict) or set(prefs)-BROWSER_PREFS or len(json_text(prefs))>40000:
            raise InvalidState("Invalid UI preferences.")
        prefs.pop("role",None)
        with closing(self.connect()) as db, db:
            if actor["id"]: db.execute("UPDATE users SET prefs=? WHERE id=?",(json_text(prefs),actor["id"]))
            else: db.execute("INSERT INTO admin_preferences VALUES(1,?) ON CONFLICT(id) DO UPDATE SET prefs=excluded.prefs",(json_text(prefs),))

    @staticmethod
    def attachment_list(db,state,actor):
        if actor["role"]=="Requester": entities={"tasks"}
        else: entities={"assets","inventory","tasks","prs"}
        visible={(k,r["id"]) for k in entities for r in state[k]}
        return [dict(id=r[0],entity=r[1],recordId=r[2],name=r[3],mime=r[4],size=r[5],actor=r[6],at=r[7]) for r in db.execute("SELECT id,entity,record_id,name,mime,size,actor,at FROM attachments ORDER BY at") if (r[1],r[2]) in visible]

    def upload(self, actor, form):
        entity=form.get("entity"); rid=form.get("recordId")
        name=str(form.get("name","")).replace(chr(92),"/").split("/")[-1]
        mime=form.get("mime")
        if entity not in {"assets","inventory","tasks","prs"} or type(rid) is not int or not name or len(name)>200 or any(ord(c)<32 for c in name):
            raise InvalidState("Invalid attachment reference.")
        try: raw=base64.b64decode(form.get("content",""),validate=True)
        except (ValueError,TypeError,binascii.Error): raise InvalidState("Invalid attachment.")
        allowed={"image/png":b"\x89PNG\r\n\x1a\n","image/jpeg":b"\xff\xd8\xff","image/webp":b"RIFF","application/pdf":b"%PDF-"}
        if mime not in allowed or not raw.startswith(allowed[mime]) or mime=="image/webp" and raw[8:12]!=b"WEBP" or not 0<len(raw)<=10*1024*1024:
            raise InvalidState("Choose a PNG, JPEG, WebP or PDF file up to 10 MB.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            visible=project_state(self.read_db(db)["state"],actor)
            if not any(r["id"]==rid for r in visible[entity]) or actor["role"]!="Manager" and entity!="tasks":
                raise Forbidden("Attachment access denied.")
            ident=secrets.token_urlsafe(24)
            at=utcnow()
            db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",(ident,entity,rid,name,mime,len(raw),actor["username"],at,raw))
            return dict(id=ident,entity=entity,recordId=rid,name=name,mime=mime,size=len(raw),actor=actor["username"],at=at)

    def attachment(self, actor, ident):
        with closing(self.connect()) as db:
            state=project_state(self.read_db(db)["state"],actor)
            row=db.execute("SELECT entity,record_id,name,mime,content FROM attachments WHERE id=?",(ident,)).fetchone()
            if not row or not any(r["id"]==row[1] for r in state[row[0]]) or actor["role"]=="Requester" and row[0]!="tasks":
                raise Forbidden("Attachment not available.")
            return row[2:]

    def public_request(self, form):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            packet=self.read_db(db)
            state=packet["state"]
            if not state["settings"].get("publicRequests"):raise Forbidden("Request portal is disabled.")
            loc=str(form.get("loc","")).strip()
            locations=state["settings"].get("locations",["Building 1","Building 2","Building 3"])
            title=str(form.get("title","")).strip()
            desc=str(form.get("desc","")).strip()
            contact=str(form.get("contact","")).strip()
            name=str(form.get("name","")).strip()
            if loc not in locations or not 1<=len(title)<=200 or not 1<=len(desc)<=10000 or not 1<=len(name)<=100 or len(contact)>200:raise InvalidState("Complete the title, description, name and building.")
            rid=max([0]+[t["id"] for t in state["tasks"]])+1
            record={"id":rid,"title":title,"desc":desc,"requester":name,"requesterContact":contact,"loc":loc,"asset":str(form.get("asset",""))[:200],"assetId":None,"cat":"Facilities maintenance","type":"Work request","priority":3,"status":"Open","requestReview":"Pending","assigned":"All maintenance","due":"","created":self.today().isoformat(),"steps":[],"comments":[]}
            # The form does not expose assets. Resolve exact name in chosen location if unique.
            matches=[a for a in state["assets"] if a.get("name")==record["asset"] and a.get("loc")==loc and a.get("status")!="Retired"]
            if len(matches)==1:record["assetId"]=matches[0]["id"]
            state["tasks"].append(record)
            self.replace(packet["revision"],state,connection=db,actor={**ADMIN,"username":"public-request","name":"Public requester"})
            # Attach an optional photo in the same transaction, or roll back.
            if form.get("photo"):
                photo=form["photo"]
                try: raw=base64.b64decode(photo["content"],validate=True)
                except (TypeError,ValueError,KeyError): raise InvalidState("Invalid photo.")
                mime=photo.get("mime")
                valid={"image/png":b"\x89PNG\r\n\x1a\n","image/jpeg":b"\xff\xd8\xff","image/webp":b"RIFF"}
                if mime not in valid or not raw.startswith(valid[mime]) or mime=="image/webp" and raw[8:12]!=b"WEBP" or not 0<len(raw)<=5*1024*1024: raise InvalidState("Choose an image up to 5 MB.")
                db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",(secrets.token_urlsafe(24),"tasks",rid,"Request photo",mime,len(raw),"public-request",utcnow(),raw))
            return {"id":rid}

    def meter_reading(self, form):
        aid=form.get("assetId"); name=str(form.get("name","")).strip(); value=form.get("value")
        reading_id=str(form.get("id","")).strip()
        if type(aid) is not int or not name or len(name)>100 or type(value) not in (int,float) or not math.isfinite(value) or not reading_id or len(reading_id)>100:raise InvalidState("Asset ID, meter name, numeric value and unique reading ID are required.")
        at=form.get("at") or utcnow()
        try:
            parsed=datetime.fromisoformat(at.replace("Z","+00:00"))
            if parsed.tzinfo is None:raise ValueError()
        except (ValueError,AttributeError) as exc:raise InvalidState("Use an ISO timestamp with timezone.") from exc
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            packet=self.read_db(db)
            a=next((a for a in packet["state"]["assets"] if a["id"]==aid),None)
            if not a:raise InvalidState("Unknown asset.")
            readings=a.setdefault("meterReadings",[])
            if any(r.get("id")==reading_id for r in readings):return {"ok":True,"duplicate":True}
            normalized=parsed.astimezone(__import__("datetime").timezone.utc).isoformat()
            if any(r.get("name")==name and r.get("at","")>normalized for r in readings):raise InvalidState("Reading is older than the latest reading for this meter.")
            readings.append({"id":reading_id,"name":name,"value":value,"unit":str(form.get("unit",""))[:50],"at":normalized,"actor":"meter-integration"})
            self.replace(packet["revision"],packet["state"],connection=db,actor={**ADMIN,"username":"meter-integration","name":"Meter integration"})
            return {"ok":True,"duplicate":False}

    def patch_records(self, actor, packet):
        expected=packet.get("revision")
        changes=packet.get("changes")
        if not isinstance(changes,dict) or set(changes)-{"settings",*COLLECTIONS}: raise InvalidState("Invalid record changes.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current=self.read_db(db)
            if expected!=current["revision"]: raise Conflict(current["revision"])
            state=project_state(current["state"],actor)
            for k,value in changes.items():
                if k=="settings":
                    if not isinstance(value,dict):raise InvalidState("Invalid settings.")
                    state[k]=value
                    continue
                if not isinstance(value,list) or len(value)>10000:raise InvalidState("Invalid record updates.")
                ids=set()
                for record in value:
                    if not isinstance(record,dict) or type(record.get("id")) is not int or record["id"] in ids:raise InvalidState("Invalid or duplicate record update.")
                    rid=record["id"];ids.add(rid)
                    index=next((i for i,r in enumerate(state[k]) if r["id"]==rid),None)
                    if index is None:state[k].append(record)
                    else:state[k][index]=record
            return self.replace(expected,state,actor=actor,details=True,connection=db)

    def import_records(self,actor,form):
        if actor["role"]!="Manager":raise Forbidden("Manager access required.")
        commit=form.get("commit") is True
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if commit else "BEGIN")
            current=self.read_db(db)
            if commit and form.get("revision")!=current["revision"]:raise Conflict(current["revision"])
            state,report=prepare_import(current["state"],form)
            try: validate_state(state)
            except ValueError as exc:
                report["errors"].append(str(exc));report["totalErrors"]+=1
            report["revision"]=current["revision"]
            report["committed"]=False
            if commit:
                if report["totalErrors"]:raise InvalidState("Resolve all import errors before committing.")
                self.replace(current["revision"],state,actor=actor,connection=db,importing=True)
                report["committed"]=True
            return report

    def purchase_email(self, actor, rid):
        # Generate opaque scoped credentials before SMTP. Failed/ambiguous
        # sends revoke the new links, and do not pretend an email was sent.
        if actor["role"]!="Manager": raise Forbidden("Manager access required.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            packet=self.read_db(db);state=packet["state"]
            p=next((p for p in state["prs"] if p["id"]==rid),None)
            if not p or p.get("status") in {"Received","Cancelled"}: raise InvalidState("Purchase request is closed or missing.")
            address=state["settings"].get("purchaseEmail","")
            recipients(address)
            base=public_base(state["settings"].get("purchaseAckBase"))
            if not os.getenv("MARS_SMTP_HOST"): raise InvalidState("Configure SMTP first in the add-on or Docker settings.")
            if db.execute("SELECT 1 FROM mail_attempts WHERE request_id=? AND status='Sending' AND at>?",(rid,(datetime.now(__import__("datetime").timezone.utc)-timedelta(minutes=2)).isoformat())).fetchone():
                raise InvalidState("A delivery attempt is already in progress.")
            links={}; hashes=[]
            for action in ("order","receive"):
                token=secrets.token_urlsafe(32);hashed=self.hash_token(token);hashes.append(hashed)
                db.execute("INSERT INTO purchase_tokens VALUES(?,?,?,?)",(hashed,rid,action,int(time.time())+30*86400))
                links[action]=base+"/ack/"+token
            photos=[]
            for l in p["lines"]:
                if l.get("item"):
                    row=db.execute("SELECT name,mime,content FROM attachments WHERE entity='inventory' AND record_id=? AND mime LIKE 'image/%' ORDER BY at DESC LIMIT 1",(l["item"],)).fetchone()
                    if row and sum(len(x[2]) for x in photos)+len(row[2])<=5*1024*1024: photos.append(row)
            msg=email_message(p,state["settings"].get("company","MARS"),address,links,photos)
            attempt=db.execute("INSERT INTO mail_attempts(request_id,at,actor,status) VALUES(?,?,?,'Sending')",(rid,utcnow(),actor["username"])).lastrowid
        try:
            deliver(msg)
        except Exception:
            with closing(self.connect()) as db, db:
                db.executemany("DELETE FROM purchase_tokens WHERE token_hash=?",[(x,) for x in hashes])
                db.execute("UPDATE mail_attempts SET status='Unconfirmed' WHERE id=?",(attempt,))
            raise InvalidState("SMTP delivery was not confirmed. Check your mail configuration before retrying.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            packet=self.read_db(db)
            p=next(p for p in packet["state"]["prs"] if p["id"]==rid)
            if p.get("status")=="Draft": p["status"]="Submitted"
            p["emailSentAt"]=utcnow()
            self.replace(packet["revision"],packet["state"],actor=actor,connection=db)
            db.execute("UPDATE mail_attempts SET status='Sent' WHERE id=?",(attempt,))
        return {"ok":True}

    def acknowledgement(self, token, form=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",token): raise Forbidden("Link is invalid or expired.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if form is not None else "BEGIN")
            row=db.execute("SELECT request_id,action FROM purchase_tokens WHERE token_hash=? AND expires_at>?",(self.hash_token(token),int(time.time()))).fetchone()
            if not row: raise Forbidden("Link is invalid or expired.")
            rid,action=row
            packet=self.read_db(db)
            p=next((p for p in packet["state"]["prs"] if p["id"]==rid),None)
            if not p: raise Forbidden("Request is unavailable.")
            done=p.get("status") in {"Received","Cancelled"} or action=="order" and p.get("status") in {"Ordered","Partially received"}
            if form is None: return p,action,packet["revision"],done
            if done: return p,action,packet["revision"],True
            # The secret link authorizes only this action. A revision-bound
            # confirmation prevents a repeated POST from re-receiving stock.
            if form.get("revision",[""])[0]!=str(packet["revision"]): raise Conflict(packet["revision"])
            if action=="order":
                p.update(status="Ordered",erp=str(form.get("reference",[""])[0])[:200],expected=str(form.get("expected",[""])[0])[:10])
                if p["expected"]: date.fromisoformat(p["expected"])
            else:
                quantities=[]
                for n,l in enumerate(p["lines"]):
                    q=int(form.get("line"+str(n),["0"])[0])
                    if not 0<=q<=l["qty"]-l.get("received",0): raise InvalidState("Invalid received purchase quantity.")
                    quantities.append(q)
                if not any(quantities): raise InvalidState("Enter a received quantity.")
                items={i["id"]:i for i in packet["state"]["inventory"]}
                for l,q in zip(p["lines"],quantities):
                    if not q: continue
                    l["received"]=l.get("received",0)+q
                    if l.get("item"):
                        i=items[l["item"]];delta=q*l.get("pack",1)
                        i["qty"]+=delta
                        i.setdefault("moves",[]).append({"delta":delta,"reason":"Received PR-"+str(rid),"date":utcnow()})
                p["status"]="Received" if all(l.get("received",0)==l["qty"] for l in p["lines"]) else "Partially received"
            self.replace(packet["revision"],packet["state"],actor={**ADMIN,"username":"purchase-link","name":"Purchase acknowledgement"},connection=db)
            return p,action,packet["revision"]+1,True

    def schedule_check(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            packet=self.read_db(db)
            count=run_schedules(packet["state"],datetime.now(self.zone))
            run_replenishment(packet["state"],self.today())
            self.replace(packet["revision"],packet["state"],connection=db,actor={**ADMIN,"username":"scheduler","name":"Scheduler"})
            return count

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
                dest.execute("DELETE FROM purchase_tokens")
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

    def verify(self, password, ip, named=None):
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.attempts.get(ip, []) if now - t < 60]
            if len(recent) >= 6:
                return None
            self.attempts[ip] = recent + [now]
        if (named() is not None if named is not None else len(password) <= 1024 and hmac.compare_digest(self.digest, self._digest(password))):
            with self.lock:
                self.attempts.pop(ip, None)
            return True
        return False


LOGIN_PAGE = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>MARS — Sign in</title><link rel="icon" type="image/png" sizes="32x32" href="MARS_BASE/favicon.png?v=1"><link rel="apple-touch-icon" sizes="180x180" href="MARS_BASE/apple-touch-icon.png?v=1"><link rel="stylesheet" href="MARS_BASE/styles.css"><body><main class="local-login"><section><div class="login-brand"><img src="MARS_BASE/mars-icon.png?v=1" alt="" width="52" height="52"><h1>MARS</h1></div><p>Local maintenance system</p>MESSAGE<form method="post" action="MARS_BASE/login">CHALLENGE<label>Username<input name="username" autocomplete="username" value="admin" required></label><label>Password<input type="password" name="password" autocomplete="current-password" required autofocus></label><button type="submit" class="btn primary">Sign in</button></form></section></main></body></html>'''


class Handler(BaseHTTPRequestHandler):
    server_version = "MARS/0.14.0"
    timeout = 15

    def public_portal(self):
        state=self.server.store.read()["state"]
        if not state["settings"].get("publicRequests"):return self.reject(404,"Not found.")
        locations=state["settings"].get("locations",["Building 1","Building 2","Building 3"])
        options="".join('<option>'+html.escape(l)+'</option>' for l in locations)
        page='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MARS — Request maintenance</title><link rel="stylesheet" href="/styles.css"><script src="/request.js" defer></script><body><main class="local-login"><section><h1>Request maintenance</h1><form id="publicRequest"><label>Title<input name="title" required maxlength="200"></label><label>Building<select name="loc">'+options+'</select></label><label>Asset or area (optional)<input name="asset" maxlength="200"></label><label>Description<textarea name="desc" rows="4" maxlength="10000" required></textarea></label><label>Your name<input name="name" required maxlength="100"></label><label>Contact (optional)<input name="contact" maxlength="200"></label><label>Photo (optional)<input name="photo" type="file" accept="image/png,image/jpeg,image/webp"></label><button type="submit" class="btn primary">Submit request</button></form><p id="publicResult" role="status"></p></section></main></body></html>'
        return self.reply(200,page,"text/html; charset=utf-8")

    def log_request(self, code="-", size="-"):
        if "/ack/" in self.path:
            self.log_message("%s /ack/[redacted] %s",self.command,code)
        else: super().log_request(code,size)

    def ack_page(self,token,form=None):
        try:
            p,action,revision,done=self.server.store.acknowledgement(token,form)
            heading=f"Purchase request PR-{p['id']}"
            body=f"<h1>{heading}</h1><p>Status: {html.escape(p.get('status',''))}</p>"
            if done:
                body+="<p>Acknowledgement saved or already completed. You may close this page.</p>"
                if action=="receive" and p.get("status")=="Partially received": body+="<p>For a later delivery, reopen the original receipt link.</p>"
            else:
                body+=f'<form method="post" action="/ack/{token}"><input type="hidden" name="revision" value="{revision}">'
                for n,l in enumerate(p["lines"]):
                    qty=l["qty"]; remaining=qty-l.get("received",0)
                    body+=f'<h3>{html.escape(str(l.get("name","Item")))}</h3><p>PN: {html.escape(str(l.get("pn","") or "Not specified"))}<br>Requested: <strong>{qty} {html.escape(pack_label(l.get("purchase"),qty).upper())}</strong> · {l.get("pack",1)} {html.escape(pack_label(l.get("unit"),l.get("pack",1)))} per purchase unit</p>'
                    if action=="receive": body+=f'<label>Purchase units received ({remaining} remaining)<input type="number" name="line{n}" min="0" max="{remaining}" value="{remaining}" required></label>'
                if action=="order": body+='<label>External order reference (optional)<input name="reference"></label><label>Expected delivery (optional)<input type="date" name="expected"></label>'
                body+='<button class="btn primary" type="submit">Confirm '+("order placed" if action=="order" else "receipt")+'</button></form>'
            status=200
        except Conflict:
            body="<h1>Request changed</h1><p>Reopen the original email link to review the latest quantities. No stock change was made.</p>";status=409
        except (Forbidden,ValueError,TypeError,KeyError) as exc:
            body="<h1>Unable to acknowledge</h1><p>"+html.escape(str(exc))+"</p>";status=400
        return self.reply(status,'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MARS purchase acknowledgement</title><link rel="stylesheet" href="/styles.css"><body><main class="local-login"><section>'+body+'</section></main></body></html>',"text/html; charset=utf-8")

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

    def actor(self):
        if hasattr(self,"request_actor"): return self.request_actor
        return dict(ADMIN) if self.server.auth is None else self.server.store.session_actor(self.session_token())

    def authorized(self):
        return self.actor() is not None

    def require_auth(self, api=False):
        self.request_actor=self.actor()
        if self.request_actor is not None:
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
        self.__dict__.pop("request_actor",None)
        path = urlsplit(self.path).path
        if getattr(self.server, "ingress_only", False) and not self.allowed_host():
            return self.reject(403, "Ingress is restricted to Home Assistant Supervisor.")
        # Supervisor watchdog uses the container's current IP as Host. The
        # public health endpoint never returns private data or session info.
        if path == "/healthz":
            return self.reply(200, {"status": "ok", "version": VERSION})
        if not self.allowed_host():
            return self.reject(400, "Unrecognized host. Configure allowed_hosts (Home Assistant) or MARS_ALLOWED_HOSTS (Docker).")
        if path=="/request" and not self.ingress_context():return self.public_portal()
        if path=="/request.js" and not self.ingress_context():return self.reply(200,(ROOT/"web/request.js").read_bytes(),"text/javascript; charset=utf-8")
        if path.startswith("/ack/") and not self.ingress_context():
            return self.ack_page(path.rsplit("/",1)[1])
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
            return self.reply(200, self.server.store.read(self.actor()))
        if path == "/api/v1/users":
            if self.actor()["role"]!="Manager": return self.reject(403,"Manager access required.")
            return self.reply(200,self.server.store.users())
        if path.startswith("/api/v1/attachments/"):
            try: name,mime,content=self.server.store.attachment(self.actor(),path.rsplit("/",1)[1])
            except Forbidden: return self.reject(404,"Attachment not available.")
            from urllib.parse import quote
            return self.reply(200,content,mime,(("Content-Disposition","inline; filename*=UTF-8''"+quote(name)),))
        if path in ("/", "/index.html"):
            csrf = self.ingress_csrf("session", self.session_token()) or ""
            page = (ROOT / "web/index.html").read_text(encoding="utf-8").replace("</head>", f'<meta name="mars-runtime" content="server"><meta name="mars-base-path" content="{self.base_path()}"><meta name="mars-csrf" content="{csrf}"></head>')
            return self.reply(200, page, "text/html; charset=utf-8")
        if path in ("/app.js", "/metrics.js"):
            return self.reply(200, (ROOT / "web" / path[1:]).read_bytes(), "text/javascript; charset=utf-8")
        return self.reject(404, "Not found.")

    def do_POST(self):
        self.__dict__.pop("request_actor",None)
        path = urlsplit(self.path).path
        if not self.allowed_host():
            return self.reject(403, "Same-origin requests only.")
        ingress = self.ingress_context()
        if path=="/api/v1/meter-readings" and not ingress:
            secret=os.getenv("MARS_METER_TOKEN","")
            if len(secret)<24 or not hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+secret):return self.reject(403,"Meter integration disabled or unauthorized.")
            try:return self.reply(200,self.server.store.meter_reading(json.loads(self.request_body(100000))))
            except (ValueError,TypeError,KeyError,AttributeError) as ex:return self.reject(400,str(ex))
        if not ingress and not self.same_origin(login=path == "/login"):
            return self.reject(403, "Same-origin requests only.")
        if path=="/api/v1/public-request" and not ingress:
            if self.headers.get("X-MARS-Request")!="1" or self.headers.get_content_type()!="application/json":return self.reject(403,"Invalid submission.")
            # Small per-peer limit; not intended as an internet-facing anti-abuse gateway.
            with self.server.auth.lock if self.server.auth else threading.Lock():
                if not hasattr(self.server,"public_attempts"):self.server.public_attempts={}
                now=time.monotonic()
                attempts=[x for x in self.server.public_attempts.get(self.client_address[0],[]) if now-x<3600]
                if len(attempts)>=10:return self.reject(429,"Too many requests. Contact maintenance.")
                self.server.public_attempts[self.client_address[0]]=attempts+[now]
            try:return self.reply(200,self.server.store.public_request(json.loads(self.request_body(8*1024*1024))))
            except Forbidden as ex:return self.reject(403,str(ex))
            except (ValueError,TypeError,KeyError,AttributeError) as ex:return self.reject(400,str(ex))
        if path.startswith("/ack/") and not ingress:
            try: form=parse_qs(self.request_body(16000).decode(),keep_blank_values=True)
            except (ValueError,UnicodeError): return self.reject(400,"Invalid acknowledgement.")
            return self.ack_page(path.rsplit("/",1)[1],form)
        if path == "/login":
            if self.server.auth is None:
                return self.redirect("/")
            try:
                fields = parse_qs(self.request_body(4096).decode("utf-8"))
            except (ValueError, UnicodeError):
                return self.login_page("Invalid sign-in request.", 400)
            if ingress and not self.valid_ingress_login(fields.get("csrf", [""])[0]):
                return self.login_page("Sign-in verification expired or was blocked. Please try again.", 403)
            username=fields.get("username",["admin"])[0].strip().lower()
            password=fields.get("password",[""])[0]
            user_id=0
            def named():
                nonlocal user_id
                user_id=self.server.store.named_login(username,password)
                return user_id
            result = self.server.auth.verify(password, self.client_address[0], None if username=="admin" else named)
            if result is None:
                return self.login_page("Too many attempts. Wait one minute.", 429)
            if not result:
                return self.login_page("Incorrect username or password.", 401)
            token = self.server.store.create_session(user_id)
            return self.redirect("/", (("Set-Cookie", self.cookie(token, SESSION_SECONDS)),))
        if path == "/api/v1/logout":
            if ingress and not self.valid_ingress_write():
                return self.reject(403, "Session verification failed. Reload MARS and sign in again.")
            self.server.store.revoke(self.session_token())
            return self.reply(200, {"ok": True}, extra=(("Set-Cookie", self.cookie("", 0)),))
        if path in {"/api/v1/users","/api/v1/preferences","/api/v1/attachments","/api/v1/schedule-check","/api/v1/purchase-email","/api/v1/records","/api/v1/import"}:
            if not self.require_auth(True): return
            if self.headers.get("X-MARS-Request")!="1" or ingress and not self.valid_ingress_write(): return self.reject(403,"Session verification failed.")
            actor=self.actor()
            try:
                if path in {"/api/v1/users","/api/v1/schedule-check","/api/v1/purchase-email","/api/v1/import"} and actor["role"]!="Manager":
                    raise Forbidden("Manager access required.")
                if self.headers.get_content_type()!="application/json": return self.reject(415,"JSON required.")
                form=json.loads(self.request_body(MAX_BYTES if path.endswith(("attachments","records","import")) else 100000))
                if not isinstance(form,dict): raise InvalidState("JSON object required.")
                if path.endswith("users"): return self.reply(200,self.server.store.save_user(form))
                if path.endswith("preferences"):
                    self.server.store.save_preferences(actor,form)
                    return self.reply(200,{"ok":True})
                if path.endswith("records"): return self.reply(200,self.server.store.patch_records(actor,form))
                if path.endswith("import"): return self.reply(200,self.server.store.import_records(actor,form))
                if path.endswith("purchase-email"): return self.reply(200,self.server.store.purchase_email(actor,form.get("id")))
                if path.endswith("schedule-check"): return self.reply(200,{"generated":self.server.store.schedule_check()})
                return self.reply(200,self.server.store.upload(actor,form))
            except Conflict as ex: return self.reply(409,{"error":str(ex),"revision":ex.revision})
            except Forbidden as ex: return self.reject(403,str(ex))
            except (ValueError,TypeError,KeyError,UnicodeError) as ex: return self.reject(400,str(ex))
            except sqlite3.Error: return self.reject(503,"Database write failed.")
        return self.reject(404, "Not found.")

    def do_PUT(self):
        self.__dict__.pop("request_actor",None)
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
            result = self.server.store.replace(packet["revision"], packet["state"], details=True, actor=self.actor())
            return self.reply(200, result)
        except Conflict as ex:
            return self.reply(409, {"error": str(ex), "revision": ex.revision})
        except Forbidden as ex:
            return self.reject(403,str(ex))
        except (InvalidState, ValueError, TypeError, KeyError, UnicodeError, RecursionError) as ex:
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

    scheduler_stop=threading.Event()
    def scheduler_loop():
        while not scheduler_stop.wait(30):
            try: store.schedule_check()
            except (ValueError,TypeError,KeyError,sqlite3.Error) as exc:
                print(f"Schedule check failed: {type(exc).__name__}",flush=True)
    scheduler_thread=threading.Thread(target=scheduler_loop,name="mars-scheduler",daemon=True)
    scheduler_thread.start()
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
        scheduler_stop.set()
        scheduler_thread.join()
        if ingress_server:
            ingress_server.shutdown()
            ingress_thread.join()
            ingress_server.server_close()
        server.server_close()


if __name__ == "__main__":
    main()
