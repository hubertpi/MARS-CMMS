"""Local operational services. No third-party dependencies or cloud services."""
from __future__ import annotations
import calendar
import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import math
import re
import secrets

ROLES = ("Manager", "Technician", "Janitorial", "Purchaser", "Requester")
ADMIN = {"id": 0, "username": "admin", "name": "Administrator", "role": "Manager", "groups": []}
JANITORIAL = "Janitorial"

class Forbidden(ValueError):
    pass

def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt, hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()

def verify_password(password, salt, digest):
    return len(password) <= 1024 and hmac.compare_digest(password_hash(password, salt)[1], digest)

def user_from_row(row):
    import json
    return dict(id=row[0], username=row[1], name=row[2], role=row[3], groups=json.loads(row[4]), active=bool(row[5]))

def allowed_task(task, actor):
    role = actor["role"]
    if role == "Manager":
        return True
    if role == "Requester":
        return task.get("requesterId") == actor["id"]
    if role == "Janitorial":
        return task.get("cat") == JANITORIAL and task.get("assigned") in {actor["name"], "Janitorial staff", "All maintenance", *actor["groups"]}
    if role == "Technician":
        return task.get("cat") != JANITORIAL and task.get("assigned") in {actor["name"], "Technician", "All maintenance", *actor["groups"]}
    return False

def project_state(state, actor):
    """Only return collections relevant to the signed-in role."""
    role = actor["role"]
    if role == "Manager":
        return state
    result = copy.deepcopy(state)
    result["tasks"] = [t for t in result["tasks"] if allowed_task(t, actor)]
    result["pms"] = []
    if role != "Purchaser":
        result["prs"] = []
        result["vendors"] = []
    if role == "Requester":
        result["inventory"] = []
        # Asset names and buildings are enough for submissions; do not expose
        # equipment metadata, documents, meter histories or costs.
        result["assets"] = [{k: a[k] for k in ("id", "name", "loc", "status") if k in a} for a in result["assets"]]
        result["tasks"] = [{k: t[k] for k in ("id","title","loc","asset","assetId","desc","cat","type","status","due","priority","created","requester","requesterId","requestReview") if k in t} | {"steps": [], "comments": [], "assigned": ""} for t in result["tasks"]]
    elif role == "Purchaser":
        result["assets"] = []
    elif role == "Janitorial":
        result["inventory"] = [i for i in result["inventory"] if i.get("kind") == "Supplies"]
    return result

def merge_scope(old, incoming, actor):
    """Validate a restricted user's visible snapshot before merging it into
    the full state. Hidden documents can neither be read nor overwritten."""
    role = actor["role"]
    if role == "Manager":
        return incoming
    visible = project_state(old, actor)
    result = copy.deepcopy(old)
    if incoming["settings"] != visible["settings"]:
        raise Forbidden("Only managers may change company settings.")
    for key in ("assets", "pms", "vendors"):
        if incoming[key] != visible[key]:
            raise Forbidden("Only managers may edit " + key + ".")
    if role != "Purchaser" and incoming["prs"] != visible["prs"]:
        raise Forbidden("Purchase requests are restricted.")
    if role == "Requester":
        if incoming["inventory"] != []:
            raise Forbidden("Inventory is restricted.")
        before = {t["id"]: t for t in visible["tasks"]}
        for proposed in incoming["tasks"]:
            rid = proposed["id"]
            if rid in before:
                if proposed != before[rid]:
                    raise Forbidden("Submitted requests are read-only.")
            else:
                if any(t["id"] == rid for t in old["tasks"]):
                    raise Forbidden("Request ID already exists. Refresh.")
                if proposed.get("type") != "Work request":
                    raise Forbidden("Submit a work request instead.")
                clean = {k: proposed.get(k) for k in ("id","title","loc","asset","assetId","desc","cat")}
                clean.update(type="Work request", status="Open", requestReview="Pending", assigned="All maintenance", requester=actor["name"], requesterId=actor["id"], priority=3, due="", created=date.today().isoformat(), steps=[], comments=[])
                result["tasks"].append(clean)
        if set(before) - {t["id"] for t in incoming["tasks"]}:
            raise Forbidden("Requests cannot be deleted.")
        return result
    if role == "Purchaser":
        if incoming["tasks"] != []:
            raise Forbidden("Work orders are restricted.")
        old_prs = {p["id"]:p for p in old["prs"]}
        for p in incoming["prs"]:
            original = old_prs.get(p["id"])
            if original is None:
                raise Forbidden("Purchasers acknowledge existing requests; managers create them.")
            if any(p.get(k) != original.get(k) for k in set(p) | set(original) if k not in {"status","erp","expected","lines"}):
                raise Forbidden("Purchasers may only acknowledge order and receipt.")
            if len(p["lines"]) != len(original["lines"]):
                raise Forbidden("Purchase lines cannot be changed.")
            for l, previous in zip(p["lines"], original["lines"]):
                if {k:v for k,v in l.items() if k!="received"} != {k:v for k,v in previous.items() if k!="received"}:
                    raise Forbidden("Purchase lines cannot be changed.")
            if p.get("status") not in {original.get("status"),"Ordered","Partially received","Received"}:
                raise Forbidden("Invalid purchase acknowledgement.")
        result["prs"] = incoming["prs"]
    else:
        before = {t["id"]: t for t in visible["tasks"]}
        after = {t["id"]: t for t in incoming["tasks"]}
        if set(before) - set(after):
            raise Forbidden("Work orders cannot be deleted.")
        mutable = {"status","steps","comments","deletedComments","completion","completionHistory","completed","due","used","asset","assetId","laborEntries","returns"}
        for rid, t in after.items():
            if rid not in before:
                if any(x["id"] == rid for x in old["tasks"]) or t.get("type") != "Work request":
                    raise Forbidden("Only managers create work orders; submit a request.")
                t = {k: t.get(k) for k in ("id","title","loc","asset","assetId","desc","cat")}
                t.update(type="Work request",status="Open",requestReview="Pending",requester=actor["name"],requesterId=actor["id"],assigned=actor["name"],priority=3,due="",created=date.today().isoformat(),steps=[],comments=[])
                result["tasks"].append(t)
                continue
            previous = before[rid]
            if any(t.get(k) != previous.get(k) for k in set(t)|set(previous) if k not in mutable):
                raise Forbidden("Only managers can change work order details or assignment.")
            # A technician may complete or reopen assigned work and respond to
            # instructions, but cannot rewrite the procedure definition.
            old_steps, new_steps = previous.get("steps", []), t.get("steps", [])
            response = {"value","done","attachment"}
            if len(old_steps) != len(new_steps) or any({k:v for k,v in a.items() if k not in response} != {k:v for k,v in b.items() if k not in response} for a,b in zip(old_steps,new_steps)):
                raise Forbidden("Only managers may change instructions.")
            if previous.get("status") == "Completed" and t.get("status") == "Completed" and previous.get("completion") != t.get("completion"):
                raise Forbidden("Reopen work before changing a completion.")
            if previous.get("used",[]) != t.get("used",[])[:len(previous.get("used",[]))]:
                raise Forbidden("Recorded usage cannot be rewritten.")
            result["tasks"] = [t if x["id"] == rid else x for x in result["tasks"]]
    # Inventory stock-only mutation; cannot alter other fields or prior moves.
    before = {i["id"]: i for i in visible["inventory"]}
    after = {i["id"]: i for i in incoming["inventory"]}
    if set(before) != set(after):
        raise Forbidden("Only managers may create or archive inventory.")
    for rid, item in after.items():
        previous = before[rid]
        if any(item.get(k) != previous.get(k) for k in set(item)|set(previous) if k not in {"qty","moves"}):
            raise Forbidden("Only managers may edit inventory details.")
        result["inventory"] = [item if x["id"]==rid else x for x in result["inventory"]]
    # Stock can only be reduced through assigned WO usage, or increased
    # through received purchase units; all other adjustments are managerial.
    expected = {}
    if role == "Purchaser":
        for p in result["prs"]:
            original = old_prs[p["id"]]
            for l, prev in zip(p["lines"], original["lines"]):
                if l.get("received",0)<prev.get("received",0):
                    raise Forbidden("Receipt history cannot be reversed.")
                if l.get("item"):
                    expected[l["item"]] = expected.get(l["item"],0)+(l.get("received",0)-prev.get("received",0))*l.get("pack",1)
    else:
        old_tasks = {t["id"]:t for t in old["tasks"]}
        for t in result["tasks"]:
            for field,sign in (("used",-1),("returns",1)):
                for use in t.get(field,[])[len(old_tasks.get(t["id"],{}).get(field,[])):]:
                    q = use.get("qty")
                    if type(q) not in (int,float) or not math.isfinite(q) or q<=0 or use.get("item") not in before or before[use["item"]].get("loc")!=t.get("loc"):
                        raise Forbidden("Invalid inventory transaction.")
                    expected[use["item"]] = expected.get(use["item"],0)+sign*q
    for rid, item in after.items():
        if abs(item["qty"]-before[rid]["qty"]-expected.get(rid,0))>1e-6:
            raise Forbidden("Inventory change must correspond to recorded work usage or receipt.")
    return result

def rule_for(p):
    return p.get("rule") if isinstance(p.get("rule"),dict) else None

def next_date(current, rule):
    n = int(rule.get("every",1))
    if not 1<=n<=365:
        raise ValueError("Invalid recurrence interval.")
    unit = rule.get("unit","Days")
    if unit == "Days": return current+timedelta(days=n)
    if unit == "Weeks":
        days = rule.get("days",[])
        if not days: return current+timedelta(weeks=n)
        anchor = date.fromisoformat(rule.get("first") or current.isoformat())
        monday = anchor-timedelta(days=anchor.weekday())
        for i in range(1,n*7+8):
            d = current+timedelta(days=i)
            if ((d-monday).days//7)%n==0 and calendar.day_name[d.weekday()] in days: return d
        raise ValueError("Invalid weekday selection.")
    if unit not in {"Months","Years"}: raise ValueError("Invalid recurrence unit.")
    anchor = date.fromisoformat(rule.get("first") or current.isoformat())
    index=current.year*12+current.month-1+n*(12 if unit=="Years" else 1)
    year, month=divmod(index,12); month+=1
    last=calendar.monthrange(year,month)[1]
    if rule.get("monthPattern")=="Nth weekday":
        wanted=list(calendar.day_name).index(rule.get("weekday","Monday"))
        matching=[day for day in range(1,last+1) if date(year,month,day).weekday()==wanted]
        ordinal=["First","Second","Third","Fourth","Last"].index(rule.get("ordinal","First")) if rule.get("ordinal","First")!="Last" else -1
        return date(year,month,matching[ordinal])
    return date(year,month,min(anchor.day,last))

def generate_task(state, p, due, occurrence, instant):
    t = dict(id=max([0]+[t["id"] for t in state["tasks"]])+1, title=p["name"], asset=p.get("asset",""), assetId=p.get("assetId"), loc=p.get("loc",""), cat=p.get("cat","Equipment maintenance"), type="Routine" if p.get("cat")==JANITORIAL else "Inspection" if p.get("cat")=="Safety & compliance" else "Preventive", priority=p.get("priority") or 6, status="Open", due=due, assigned=p.get("assigned","All maintenance"), desc="Created from scheduled task #"+str(p["id"]), steps=copy.deepcopy(p.get("steps",[])), comments=[], scheduleId=p["id"], occurrenceDue=occurrence, created=instant.date().isoformat(), createdAt=instant.astimezone(timezone.utc).isoformat(), plannedParts=copy.deepcopy(p.get("plannedParts",[])), tools=p.get("tools",""), estimatedMinutes=p.get("estimatedMinutes",0))
    for s in t["steps"]:
        s.update(done=False,value="",attachment=None)
    state["tasks"].append(t)
    return t

def run_schedules(state, instant):
    """Mutate a snapshot; caller commits with revision CAS. Repeated checks
    cannot create duplicates, including across restarts and competing clients."""
    today=instant.date()
    generated=0
    for p in state["pms"]:
        r=rule_for(p)
        # Legacy free-text schedules are not activated without review.
        if not r or not p.get("enabled",False): continue
        trigger=r.get("trigger","Calendar")
        open_work=any(t.get("scheduleId")==p["id"] and t.get("status")!="Completed" for t in state["tasks"])
        calendar_mode=trigger.startswith("Calendar")
        relative=r.get("basis")=="Completion"
        due=None; occurrence=None
        if calendar_mode:
            if relative and p.get("waitingForCompletion"):
                linked=next((t for t in state["tasks"] if t["id"]==p["waitingForCompletion"]),None)
                if linked and linked.get("status")=="Completed" and linked.get("completed"):
                    p["next"]=next_date(date.fromisoformat(linked["completed"]),{**r,"first":linked["completed"]}).isoformat()
                    p.pop("waitingForCompletion",None)
            if p.get("next") and not p.get("waitingForCompletion"):
                planned=date.fromisoformat(p["next"])
                start=planned-timedelta(days=int(r.get("leadDays",0)))
                if today>=start and (today>start or not r.get("time") or instant.strftime("%H:%M")>=r["time"]):
                    due=planned.isoformat(); occurrence="calendar:"+due
        asset=next((a for a in state["assets"] if a["id"]==p.get("assetId")),None)
        readings=[x for x in (asset or {}).get("meterReadings",[]) if x.get("name")==r.get("meter")]
        if readings and not due:
            value=readings[-1]["value"]
            if "Runtime" in trigger or "runtime" in trigger:
                if "meterBaseline" not in p: p["meterBaseline"]=value
                # A counter reset starts a new baseline.
                if value<p["meterBaseline"]: p["meterBaseline"]=value
                if value-p["meterBaseline"]>=r.get("meterInterval",500) and not open_work:
                    due=today.isoformat(); occurrence="meter:"+str(readings[-1]["id"])
            if "Threshold" in trigger or "threshold" in trigger:
                limit=r.get("thresholdValue",0)
                active={"Above":value>limit,"Below":value<limit,"At or above":value>=limit,"At or below":value<=limit}.get(r.get("thresholdOp"),False)
                if not active: p["thresholdLatched"]=False
                elif not p.get("thresholdLatched") and not open_work:
                    due=today.isoformat(); occurrence="threshold:"+str(readings[-1]["id"])
        if not due: continue
        if open_work: continue # no duplicate open PMs; due occurrence remains queued
        if any(t.get("scheduleId")==p["id"] and t.get("occurrenceDue") in {occurrence,due} for t in state["tasks"]):
            if occurrence.startswith("calendar:"): p["next"]=next_date(date.fromisoformat(due),r).isoformat()
            continue
        t=generate_task(state,p,due,occurrence,instant); generated+=1
        p["lastGeneratedAt"]=utcnow()
        if readings:
            if "runtime" in trigger.lower(): p["meterBaseline"]=readings[-1]["value"]
            if "threshold" in trigger.lower(): p["thresholdLatched"]=True
        if calendar_mode:
            if relative:
                p["waitingForCompletion"]=t["id"]; p["next"]=""
            else:
                cursor=date.fromisoformat(due)
                # One catch-up occurrence, then advance to first future date.
                if not occurrence.startswith("calendar:"): cursor=today
                cursor=next_date(cursor,r)
                for _ in range(10000):
                    if cursor>today: break
                    cursor=next_date(cursor,r)
                p["next"]=cursor.isoformat()
    return generated

def run_replenishment(state,today):
    """Opt-in stock alerts. Supplies stay in their replenishment queue; auto
    drafts calculate full purchase packs and account for incoming stock."""
    for i in state["inventory"]:
        if i.get("min",0)<=0 or i["qty"]>=i["min"]:continue
        incoming=sum((l["qty"]-l.get("received",0))*l.get("pack",1) for p in state["prs"] if p.get("status") not in {"Received","Cancelled"} for l in p["lines"] if l.get("item")==i["id"])
        needed=max(0,i.get("target",0)-i["qty"]-incoming)
        pack=i.get("pack",1);q=math.ceil(needed/pack)
        if not q: continue
        mode=i.get("reorderMode","Queue only")
        if mode=="Draft purchase request":
            state["prs"].append({"id":max([0]+[p["id"] for p in state["prs"]])+1,"date":today.isoformat(),"status":"Draft","vendor":i.get("vendor",""),"loc":i.get("loc",""),"erp":"","expected":"","notes":"Low stock replenishment","requestedBy":"MARS replenishment","lines":[{"item":i["id"],"name":i["name"],"pn":i.get("pn",""),"qty":q,"purchase":i.get("purchase",i["unit"]),"unit":i["unit"],"pack":pack,"received":0,"price":i.get("price",0)}]})
        elif mode=="Work order" and i.get("kind")!="Supplies":
            if any(t.get("replenishItem")==i["id"] and t.get("status")!="Completed" for t in state["tasks"]):continue
            state["tasks"].append({"id":max([0]+[t["id"] for t in state["tasks"]])+1,"title":"Restock "+i["name"],"loc":i.get("loc",""),"asset":"","assetId":None,"cat":"Equipment maintenance","type":"Corrective","status":"Open","priority":5,"assigned":"All maintenance","due":today.isoformat(),"created":today.isoformat(),"desc":f"Stock is {i['qty']} {i['unit']}. Suggested purchase: {q} {i.get('purchase',i['unit'])} of {pack}.","steps":[],"comments":[],"replenishItem":i["id"]})
