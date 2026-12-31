import copy
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mars' / 'server'))
from mars import Store, Conflict, InvalidState, AdminAuth, demo_state, validate_state


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'mars.sqlite3'
        self.store = Store(self.path, demo=True)

    def test_persistence_and_history(self):
        packet = self.store.read()
        packet['state']['tasks'][0]['title'] = 'Saved maintenance work'
        packet['state']['settings']['theme'] = 'dark'
        rev = self.store.replace(packet['revision'], packet['state'])
        self.assertEqual(rev, 1)
        second = Store(self.path).read()
        self.assertEqual(second['state']['tasks'][0]['title'], 'Saved maintenance work')
        self.assertNotIn('theme', second['state']['settings'])
        with sqlite3.connect(self.path) as db:
            before, after = db.execute("SELECT before_json,after_json FROM record_history WHERE entity='tasks' AND record_id=101").fetchone()
            self.assertIn('Oil leak', before)
            self.assertIn('Saved maintenance work', after)
        self.assertEqual(self.store.replace(1, second['state']), 1)

    def test_simultaneous_browsers(self):
        a, b = self.store.read(), self.store.read()
        a['state']['tasks'][0]['title'] = 'First edit'
        self.store.replace(a['revision'], a['state'])
        b['state']['tasks'][0]['title'] = 'Stale edit'
        with self.assertRaises(Conflict):
            self.store.replace(b['revision'], b['state'])
        self.assertEqual(self.store.read()['state']['tasks'][0]['title'], 'First edit')

    def test_stock_and_purchase_validation_rolls_back(self):
        a = self.store.read()
        a['state']['inventory'][0]['qty'] = -1
        with self.assertRaises(InvalidState):
            self.store.replace(a['revision'], a['state'])
        self.assertEqual(self.store.read()['revision'], 0)
        a = self.store.read()
        a['state']['prs'][0]['lines'][0]['received'] = 999
        with self.assertRaises(InvalidState):
            self.store.replace(a['revision'], a['state'])
        self.assertEqual(self.store.read()['revision'], 0)

    def test_record_removal_transaction_rolls_back(self):
        a = self.store.read()
        a['state']['settings']['company'] = 'Not committed'
        a['state']['tasks'].pop()
        with self.assertRaises(InvalidState):
            self.store.replace(a['revision'], a['state'])
        self.assertEqual(self.store.read()['revision'], 0)
        self.assertNotEqual(self.store.read()['state']['settings']['company'], 'Not committed')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM record_history').fetchone()[0], 0)

    def test_custom_fields_are_record_local(self):
        a = self.store.read()
        a['state']['assets'][0]['customFields'] = [{'id':'test-1','label':'Holding pressure','type':'number','value':'150','unit':'psi'}]
        self.store.replace(a['revision'], a['state'])
        assets = self.store.read()['state']['assets']
        self.assertEqual(assets[0]['customFields'][0]['value'], '150')
        self.assertTrue(all(not a.get('customFields') for a in assets[1:]))

    def test_backup_and_sessions(self):
        token = self.store.create_session()
        self.assertTrue(self.store.session_valid(token))
        backup = Path(self.tmp.name) / 'backup.sqlite3'
        self.store.backup(backup)
        restored = Store(backup)
        self.assertFalse(restored.session_valid(token))
        self.assertEqual(restored.read(), self.store.read())
        self.store.revoke(token)
        self.assertFalse(self.store.session_valid(token))
        with self.assertRaises(FileExistsError):
            self.store.backup(backup)

    def test_empty_database(self):
        other = Store(Path(self.tmp.name)/'empty.sqlite3')
        self.assertEqual(other.read()['state']['tasks'], [])
        self.assertEqual(other.read()['state']['assets'], [])

    def test_password_gate(self):
        a = AdminAuth('development-passphrase')
        self.assertFalse(a.verify('incorrect', 'test-ip'))
        self.assertTrue(a.verify('development-passphrase', 'test-ip'))
        for _ in range(6):
            self.assertFalse(a.verify('incorrect', 'another-ip'))
        self.assertIsNone(a.verify('development-passphrase', 'another-ip'))


if __name__ == '__main__':
    unittest.main()
