import base64
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"mars/server"))
from mars import Store, InvalidState, Conflict, AdminAuth
from operations import ADMIN, Forbidden, run_schedules, next_date, run_replenishment
from purchasing import email_message
import test_deployment

class OperationalTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"mars.sqlite3"
        self.store=Store(self.path,demo=True)
    def account(self, role, name="Example user", username="example"):
        self.store.save_user({"username":username,"name":name,"role":role,"password":"example-passphrase","groups":[]})
        user=self.store.users()[-1]
        return self.store.session_actor(self.store.create_session(user["id"]))
    def test_credentials_roles_and_preferences(self):
        tech=self.account("Technician")
        self.assertEqual(self.store.named_login("example","example-passphrase"),tech["id"])
        self.assertIsNone(self.store.named_login("example","wrong"))
        packet=self.store.read(tech)
        self.assertTrue(packet["state"]["tasks"])
        self.assertFalse(packet["state"]["prs"])
        self.assertTrue(all(t["assigned"] in {"Technician","All maintenance",tech["name"]} for t in packet["state"]["tasks"]))
        t=packet["state"]["tasks"][0];t["status"]="In progress"
        result=self.store.patch_records(tech,{"revision":packet["revision"],"changes":{"tasks":[t]}})
        self.assertEqual(result["revision"],1)
        self.assertTrue(result["state"]["tasks"][0]["statusEvents"])
        packet=self.store.read(tech);t=packet["state"]["tasks"][0];t["assigned"]="Manager"
        with self.assertRaises(Forbidden):self.store.patch_records(tech,{"revision":packet["revision"],"changes":{"tasks":[t]}})
        packet=self.store.read(tech);i=packet["state"]["inventory"][0];i["qty"]+=1;i["moves"].append({"delta":1,"reason":"tamper"})
        with self.assertRaises(Forbidden):self.store.patch_records(tech,{"revision":packet["revision"],"changes":{"inventory":[i]}})
        self.store.save_preferences(tech,{"theme":"dark","role":"Manager"})
        self.assertEqual(self.store.read(tech)["preferences"],{"theme":"dark"})
        self.assertEqual(self.store.read(tech)["user"]["role"],"Technician")
    def test_requester_hidden_records_and_owned_request(self):
        actor=self.account("Requester")
        packet=self.store.read(actor);self.assertFalse(packet["state"]["tasks"]);self.assertFalse(packet["state"]["inventory"])
        t={"id":packet["maxIds"]["tasks"]+1,"title":"Test light","loc":"Building 1","asset":"","assetId":None,"cat":"Facilities maintenance","type":"Work request","desc":"Test"}
        saved=self.store.patch_records(actor,{"revision":packet["revision"],"changes":{"tasks":[t]}})
        own=saved["state"]["tasks"][0];self.assertEqual(own["requestReview"],"Pending")
        self.assertEqual(own["requesterId"],actor["id"])
        own["title"]="Changed"
        with self.assertRaises(Forbidden):self.store.patch_records(actor,{"revision":saved["revision"],"changes":{"tasks":[own]}})
    def test_attachment_backup_and_role(self):
        a=self.store.read()["state"]["assets"][0]
        raw=b"\x89PNG\r\n\x1a\n"+b"fictional test"
        row=self.store.upload(ADMIN,{"entity":"assets","recordId":a["id"],"name":"nameplate.png","mime":"image/png","content":base64.b64encode(raw).decode()})
        self.assertEqual(self.store.attachment(ADMIN,row["id"])[2],raw)
        requester=self.account("Requester")
        with self.assertRaises(Forbidden):self.store.attachment(requester,row["id"])
        dest=self.path.parent/"backup.sqlite3";self.store.backup(dest)
        restored=Store(dest)
        self.assertEqual(restored.attachment(ADMIN,row["id"])[2],raw)
        self.assertEqual(restored.named_login("example","example-passphrase"),requester["id"])
    def test_scheduler_calendar_restart_and_meter_threshold(self):
        packet=self.store.read()
        state=packet["state"]
        p=state["pms"][0];today=self.store.today()
        p.update(enabled=True,rule={"trigger":"Calendar","every":1,"unit":"Months","first":today.isoformat(),"leadDays":0},next=today.isoformat())
        self.store.replace(packet["revision"],state)
        self.assertEqual(self.store.schedule_check(),1)
        self.assertEqual(self.store.schedule_check(),0)
        self.assertEqual(Store(self.path).schedule_check(),0)
        self.assertEqual(next_date(date(2026,2,28),{"every":1,"unit":"Months","first":"2026-01-31"}),date(2026,3,31))
        packet=self.store.read();p=packet["state"]["pms"][1]
        p.update(enabled=True,rule={"trigger":"Runtime","meter":"Hours","meterInterval":500},next="")
        self.store.replace(packet["revision"],packet["state"])
        self.store.meter_reading({"assetId":p["assetId"],"name":"Hours","value":1000,"id":"meter-1","at":"2026-12-31T12:00:00+00:00"})
        self.assertEqual(self.store.schedule_check(),0)
        self.store.meter_reading({"assetId":p["assetId"],"name":"Hours","value":1500,"id":"meter-2","at":"2026-12-31T13:00:00+00:00"})
        self.assertEqual(self.store.schedule_check(),1)
        self.assertEqual(self.store.schedule_check(),0)
        self.assertTrue(self.store.meter_reading({"assetId":p["assetId"],"name":"Hours","value":1500,"id":"meter-2"})["duplicate"])
    def test_replenishment_packs_and_no_duplicate(self):
        packet=self.store.read();s=packet["state"];i=s["inventory"][0]
        i.update(qty=1,min=2,target=24,unit="roll",purchase="case",pack=6,reorderMode="Draft purchase request")
        s["prs"]=[]
        run_replenishment(s,self.store.today())
        self.assertEqual(s["prs"][0]["lines"][0]["qty"],4)
        self.assertEqual(s["prs"][0]["lines"][0]["purchase"],"case")
        run_replenishment(s,self.store.today());self.assertEqual(len(s["prs"]),1)
    def test_receipt_atomic_and_replay_safe(self):
        packet=self.store.read();p=next(p for p in packet["state"]["prs"] if p["status"]=="Ordered");line=p["lines"][0];item=next(i for i in packet["state"]["inventory"] if i["id"]==line["item"])
        token="a"*43
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO purchase_tokens VALUES(?,?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),p["id"],"receive",9999999999))
        _,_,rev,done=self.store.acknowledgement(token)
        self.assertFalse(done);self.assertEqual(self.store.read()["revision"],rev)
        self.store.acknowledgement(token,{"revision":[str(rev)],"line0":["1"]})
        with self.assertRaises(Conflict):self.store.acknowledgement(token,{"revision":[str(rev)],"line0":["1"]})
        saved=self.store.read();i=next(x for x in saved["state"]["inventory"] if x["id"]==item["id"])
        self.assertEqual(i["qty"],item["qty"]+line["pack"])
        with sqlite3.connect(self.path) as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM stock_events WHERE item_id=?",(item["id"],)).fetchone()[0],1)
        p=next(x for x in saved["state"]["prs"] if x["id"]==p["id"]);self.assertEqual(p["lines"][0]["received"],1)
        self.assertEqual(p["receiptHistory"][0]["purchaseQty"],1)
    def test_import_dry_run_commit_and_dedupe(self):
        form={"source":"example-export","format":"csv","collection":"assets","content":"id,name,location,serial number\na01,Test drill,Building 1,98765\n"}
        report=self.store.import_records(ADMIN,form);self.assertEqual(report["counts"]["assets"]["new"],1)
        self.assertEqual(self.store.read()["revision"],0)
        self.store.import_records(ADMIN,{**form,"commit":True,"revision":report["revision"]})
        follow=self.store.import_records(ADMIN,form);self.assertEqual(follow["counts"]["assets"]["duplicate"],1)
        self.assertEqual(follow["counts"]["assets"]["new"],0)
        bad=self.store.import_records(ADMIN,{"source":"test","format":"json","records":{"tasks":[{"id":1,"title":"Bad reference","assetId":999}]}})
        self.assertGreater(bad["totalErrors"],0)
    def test_public_request_and_smtp_pack_wording(self):
        with self.assertRaises(Forbidden):self.store.public_request({})
        packet=self.store.read();packet["state"]["settings"]["publicRequests"]=True
        self.store.replace(packet["revision"],packet["state"])
        result=self.store.public_request({"loc":"Building 1","title":"Test request","name":"A requester","desc":"Test only"})
        t=next(t for t in self.store.read()["state"]["tasks"] if t["id"]==result["id"])
        self.assertEqual(t["requestReview"],"Pending")
        p={"id":1,"lines":[{"name":"Paper towels","pn":"P1","qty":4,"pack":6,"purchase":"case","unit":"roll"}]}
        with patch.dict(os.environ,{"MARS_SMTP_FROM":"mars@example.invalid"}):
            msg=email_message(p,"Example","buyer@example.invalid",{"order":"https://example.invalid/order","receive":"https://example.invalid/receive"})
        self.assertIn("4 CASES",msg.get_content());self.assertIn("24 rolls",msg.get_content())

# HTTP test implementation is inherited for its transport only.
class OperationsHTTPTests(unittest.TestCase):
    setUp=test_deployment.HTTPTests.setUp
    request=test_deployment.HTTPTests.request
    def test_user_login_and_manager_endpoint_denial(self):
        self.server.store.save_user({"username":"worker","name":"Worker","role":"Technician","password":"another-test-password","groups":[]})
        status,hdr,_=self.request("POST","/login",b"username=worker&password=another-test-password",{"Origin":"http://mars.local:8787","Content-Type":"application/x-www-form-urlencoded"})
        self.assertEqual(status,303)
        cookie={"Cookie":hdr["Set-Cookie"].split(";")[0]}
        self.assertEqual(self.request("GET","/api/v1/users",headers=cookie)[0],403)
        status,_,body=self.request("GET","/api/v1/state",headers=cookie);self.assertEqual(status,200)
        packet=json.loads(body);self.assertEqual(packet["user"]["role"],"Technician")
        write={**cookie,"Origin":"http://mars.local:8787","X-MARS-Request":"1","Content-Type":"application/json"}
        self.assertEqual(self.request("POST","/api/v1/records",json.dumps({"revision":packet["revision"],"changes":{"settings":{**packet["state"]["settings"],"company":"tampered"}}}).encode(),write)[0],403)
        t=packet["state"]["tasks"][0];t["status"]="In progress"
        self.assertEqual(self.request("POST","/api/v1/records",json.dumps({"revision":packet["revision"],"changes":{"tasks":[t]}}).encode(),write)[0],200)

if __name__=="__main__":unittest.main()
