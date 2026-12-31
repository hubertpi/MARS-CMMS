"""Dry-run importer for explicitly supplied exports; no external access."""
import csv
import io
import json
from datetime import date
import re

COLLECTIONS=("assets","inventory","vendors","tasks","pms","prs")
def key(s): return re.sub(r"[^a-z0-9]","",str(s).lower())
def csv_records(content, collection):
    if collection not in COLLECTIONS: raise ValueError("Choose an import collection.")
    rows=list(csv.DictReader(io.StringIO(content.lstrip("\ufeff"))))
    if len(rows)>10000: raise ValueError("Import at most 10,000 rows at once.")
    out=[]
    for row in rows:
        if None in row:raise ValueError("CSV has inconsistent columns.")
        normalized={key(k):v for k,v in row.items()}
        def get(*aliases,default=""):
            return next((str(normalized[key(a)]).strip() for a in aliases if normalized.get(key(a)) not in (None,"")),default)
        title=get("name","asset name","part name","item name","title","task name","work order","description")
        record={"legacyId":get("legacy id","id","asset id","task id","work order id","part id","vendor id","purchase request id","number"),"loc":get("location","building","facility"),"name":title}
        if collection=="assets":
            record.update(number=get("asset number","number"),serial=get("serial number","serial","sn"),make=get("manufacturer","make"),model=get("model"),parent=get("parent","area"),status=get("status",default="Active"),notes=get("notes","description"),docs=[])
        elif collection=="inventory":
            record.update(kind=get("kind","type","category",default="Parts"),pn=get("part number","pn"),unit=get("stock unit","unit",default="each"),purchase=get("purchase unit","order unit",default="each"),pack=int(get("pack","pack size",default="1")),qty=float(get("qty","quantity","on hand","stock",default="0")),min=float(get("minimum","min",default="0")),target=float(get("target","restock to",default="0")),price=float(get("price","unit price",default="0")),vendor=get("vendor"),bin=get("bin","storage location"),moves=[])
        elif collection=="tasks":
            record.update(title=title,asset=get("asset","asset name"),assetLegacyId=get("linked asset id","asset id"),cat=get("category",default="Equipment maintenance"),type=get("work type","type",default="Corrective"),priority=int(get("priority",default="3")),status=get("status",default="Open"),due=get("due","due date"),completed=get("completed","completion date","date completed"),created=get("created","created date"),assigned=get("assigned","assignee",default="All maintenance"),desc=get("description","notes"),steps=[],comments=[])
            record.pop("name",None)
            for field in ("steps","comments","completion","used"):
                if get(field):record[field]=json.loads(get(field))
        elif collection=="pms":
            record.update(asset=get("asset","asset name"),assetLegacyId=get("linked asset id","asset id"),cat=get("category",default="Equipment maintenance"),assigned=get("assigned",default="All maintenance"),priority=int(get("priority",default="6")),trigger=get("trigger",default="Calendar"),schedule=get("schedule","recurrence"),next=get("next","next due"),steps=json.loads(get("steps",default="[]")),enabled=False)
            if get("rule"):record["rule"]=json.loads(get("rule"))
        elif collection=="vendors":
            record.update(email=get("email"),notes=get("notes"))
        elif collection=="prs":
            record.update(status=get("status",default="Draft"),date=get("date","created date"),vendor=get("vendor"),erp=get("reference","erp"),expected=get("expected","expected delivery"),notes=get("notes"),lines=json.loads(get("lines",default="[]")))
            record.pop("name",None)
        record["legacyId"]=record["legacyId"] or get("asset number","part number")
        # Unknown columns are retained as source fields, not silently dropped.
        record["importSourceFields"]={k:v for k,v in row.items() if v not in ("",None)}
        out.append(record)
    return {collection:out}

def prepare(current, payload):
    """Append-only import. Links are mapped by source ID or an unambiguous
    asset name/location; unknown dependencies are errors, not guessed."""
    import copy
    state=copy.deepcopy(current)
    source=payload.get("source","legacy")
    if not isinstance(source,str) or not source.strip() or len(source)>100:raise ValueError("Name the source export.")
    if payload.get("format")=="csv":
        records=csv_records(payload.get("content",""),payload.get("collection"))
    else:
        records=payload.get("records",{})
        if "state" in records:records=records["state"]
    if not isinstance(records,dict) or set(records)-{"settings",*COLLECTIONS}: raise ValueError("Expected collections object or MARS state export.")
    errors=[];warnings=[];counts={k:{"new":0,"duplicate":0} for k in COLLECTIONS}
    remap={k:{} for k in COLLECTIONS};pending=[]
    for k in COLLECTIONS:
        rows=records.get(k,[])
        if not isinstance(rows,list) or len(rows)>10000:raise ValueError("Invalid import collection: "+k)
        index={(r.get("legacySource"),str(r.get("legacyId"))):r["id"] for r in state[k] if r.get("legacyId") is not None}
        for i,raw in enumerate(rows):
            if not isinstance(raw,dict):errors.append(f"{k} row {i+1}: invalid record");continue
            old_id=raw.get("legacyId") or raw.get("id")
            if old_id is None or not str(old_id).strip():errors.append(f"{k} row {i+1}: stable source ID is required");continue
            old_id=str(old_id)
            if (source,old_id) in index:
                counts[k]["duplicate"]+=1;remap[k][old_id]=index[(source,old_id)];continue
            record=copy.deepcopy(raw);record["legacySource"]=source;record["legacyId"]=old_id
            record["id"]=max([0]+[r["id"] for r in state[k]])+1
            remap[k][old_id]=record["id"];index[(source,old_id)]=record["id"]
            if k=="pms":record["enabled"]=False
            if k=="tasks":
                record.setdefault("steps",[]);record.setdefault("comments",[])
                if record.get("status")=="Completed" and not record.get("completion"):
                    record["historicalImport"]=True
                    warnings.append(f"Work order {old_id}: no completion measurements; historical status retained.")
                if record.get("status")=="Completed" and not record.get("completed"):errors.append(f"Work order {old_id}: missing completion date.")
            if record.get("docs") or any(isinstance(s,dict) and s.get("attachment") for s in record.get("steps",[])):
                warnings.append(f"{k} {old_id}: original attachment files require separate upload.")
                for s in record.get("steps",[]):
                    if isinstance(s,dict) and s.get("attachment") and not s["attachment"].get("data"):s["attachment"]=None
            state[k].append(record);pending.append((k,record));counts[k]["new"]+=1
    for k,r in pending:
        if k in {"tasks","pms"}:
            ref=r.pop("assetLegacyId",None) or r.get("assetId")
            if ref not in (None,""):
                mapped=remap["assets"].get(str(ref))
                if mapped is None:errors.append(f"{k} {r['legacyId']}: asset {ref} not mapped")
                r["assetId"]=mapped
            else:
                matches=[a for a in state["assets"] if a.get("name")==r.get("asset") and a.get("loc")==r.get("loc")]
                r["assetId"]=matches[0]["id"] if len(matches)==1 else None
                if r.get("asset") and not matches and r.get("asset")!=r.get("loc"):warnings.append(f"{k} {r['legacyId']}: asset name not linked; review.")
            if k=="tasks" and r.get("completion"):
                r["completion"]["assetId"]=r["assetId"]
                r["completion"]["assetDecision"]="linked" if r["assetId"] is not None else "none"
            for use in r.get("used",[]):
                if use.get("item") is not None:
                    mapped=remap["inventory"].get(str(use["item"]))
                    if mapped is None:errors.append(f"tasks {r['legacyId']}: usage item not mapped")
                    use["item"]=mapped
        if k=="prs":
            for l in r.get("lines",[]):
                if l.get("item") is not None:
                    mapped=remap["inventory"].get(str(l["item"]))
                    if mapped is None:errors.append(f"prs {r['legacyId']}: item {l['item']} not mapped")
                    l["item"]=mapped
        for field in ("due","created","completed","date","expected","next"):
            if r.get(field):
                try:date.fromisoformat(r[field])
                except (ValueError,TypeError):errors.append(f"{k} {r['legacyId']}: {field} must be YYYY-MM-DD")
    existing_locations=state["settings"].get("locations",["Building 1","Building 2","Building 3"])
    existing_categories=state["settings"].get("categories",["Equipment maintenance","Facilities maintenance","Janitorial","Safety & compliance"])
    state["settings"]["locations"]=list(dict.fromkeys([*existing_locations,*[r["loc"] for _,r in pending if r.get("loc")]]))
    state["settings"]["categories"]=list(dict.fromkeys([*existing_categories,*[r["cat"] for _,r in pending if r.get("cat")]]))
    return state,{"counts":counts,"errors":errors[:100],"warnings":warnings[:100],"totalErrors":len(errors),"totalWarnings":len(warnings)}
