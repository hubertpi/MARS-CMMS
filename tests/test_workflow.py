import json
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mars" / "server"))
from mars import Store, InvalidState, task_held


class WorkOrderWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mars.sqlite3"
        self.today = date(2026, 12, 31)
        self.store = Store(self.path, demo=True, today_fn=lambda: self.today)

    def packet(self, id=107):
        packet = self.store.read()
        task = next(t for t in packet["state"]["tasks"] if t["id"] == id)
        return packet, task

    def save(self, packet):
        return self.store.replace(packet["revision"], packet["state"], details=True)

    def test_hold_does_not_churn_history_and_resumes_today(self):
        packet, task = self.packet()
        task["priority"] = 7
        self.assertTrue(task_held(task, packet["state"]["settings"]))
        rev = self.save(packet)["revision"]
        packet, task = self.packet()
        self.assertEqual(task["due"], self.today.isoformat())
        with sqlite3.connect(self.path) as db:
            persisted = json.loads(db.execute("SELECT payload FROM work_orders WHERE id=107").fetchone()[0])
        self.assertEqual(persisted["due"], "")
        self.today += timedelta(days=15)
        # Restarting the store does not change the revision or write daily history.
        self.store = Store(self.path, today_fn=lambda: self.today)
        packet, task = self.packet()
        self.assertEqual(packet["revision"], rev)
        self.assertEqual(task["due"], self.today.isoformat())
        self.assertEqual(self.save(packet)["revision"], rev)
        task["priority"] = 4
        task["due"] = "2000-01-01"
        result = self.save(packet)
        self.assertEqual(result["dueChanges"], [{"id":107,"due":self.today.isoformat()}])
        self.assertEqual(self.packet()[1]["due"], self.today.isoformat())

    def test_status_hold_and_priority_hold_both_apply(self):
        packet, task = self.packet()
        task.update(status="On hold", priority=7)
        self.save(packet)
        packet, task = self.packet()
        task["status"] = "Open"
        self.today += timedelta(days=1)
        self.save(packet)
        self.assertTrue(task_held(self.packet()[1], self.packet()[0]["state"]["settings"]))
        packet, task = self.packet()
        task["priority"] = 5
        self.save(packet)
        self.assertEqual(self.packet()[1]["due"], self.today.isoformat())

    def test_priority_rename_releases_hold(self):
        packet, task = self.packet()
        task["priority"] = 7
        self.save(packet)
        self.today += timedelta(days=2)
        packet, task = self.packet()
        packet["state"]["settings"]["priorityNames"][6] = "Deferred planning"
        self.save(packet)
        self.assertEqual(self.packet()[1]["due"], self.today.isoformat())

    def completion(self, task, **changes):
        task["status"] = "Completed"
        task["completed"] = self.today.isoformat()
        task["completion"] = dict(laborMinutes=0, unplannedDowntime=False, downtimeMinutes=0,
                                  notes="Test only", assetId=task.get("assetId"),
                                  assetName=task.get("asset", ""),
                                  assetDecision="linked" if task.get("assetId") is not None else "none",
                                  acknowledgedIncomplete=False, acknowledgedAt="2026-12-31T17:30:00Z",
                                  skippedRequiredSteps=[], **{})
        task["completion"].update(changes)

    def test_direct_completion_without_ack_rejected(self):
        packet, task = self.packet()
        task["status"] = "Completed"
        with self.assertRaises(InvalidState):
            self.save(packet)
        self.assertEqual(self.packet()[1]["status"], "Open")

    def test_zero_labor_and_no_equipment_allowed(self):
        packet, task = self.packet()
        self.completion(task)
        self.save(packet)
        _, saved = self.packet()
        self.assertEqual(saved["status"], "Completed")
        self.assertEqual(saved["completion"]["laborMinutes"], 0)
        self.assertEqual(saved["completion"]["assetDecision"], "none")
        self.assertEqual(saved["asset"], "Building 2")

    def test_downtime_requires_asset_and_duration(self):
        packet, task = self.packet()
        self.completion(task, unplannedDowntime=True, downtimeMinutes=7)
        with self.assertRaises(InvalidState):
            self.save(packet)
        # Link a fixture asset in the same building and explicitly record downtime.
        task.update(assetId=204, asset="Shop Crane 01")
        self.completion(task, laborMinutes=17, unplannedDowntime=True, downtimeMinutes=7)
        self.save(packet)
        self.assertEqual(self.packet()[1]["completion"]["downtimeMinutes"], 7)

    def test_optional_asset_reliability_settings(self):
        packet = self.store.read()
        asset = packet["state"]["assets"][0]
        asset["weeklyOperatingHours"] = 169
        asset["statsSince"] = "2026-12-01"
        with self.assertRaises(InvalidState):
            self.save(packet)
        asset["weeklyOperatingHours"] = 116
        asset["statsSince"] = ""
        with self.assertRaises(InvalidState):
            self.save(packet)
        asset["statsSince"] = "2026-12-01"
        self.save(packet)
        saved = self.store.read()["state"]["assets"][0]
        self.assertEqual(saved["weeklyOperatingHours"], 116)
        self.assertEqual(saved["statsSince"], "2026-12-01")

    def test_incomplete_instructions_acknowledged(self):
        packet, task = self.packet(101)
        self.completion(task)
        with self.assertRaises(InvalidState):
            self.save(packet)
        task["completion"]["acknowledgedIncomplete"] = True
        self.save(packet)
        self.assertGreater(len(self.packet(101)[1]["completion"]["skippedRequiredSteps"]), 0)


if __name__ == "__main__":
    unittest.main()
