"""Optimistic saves by different pages share the same scheduler lock."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from monitor.engine import Engine
from monitor.server import MonitorServer
from monitor.store import Store
from test_engine import FakeAdapter, FakeScorer


class SettingsConflictTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'db', FakeScorer.candidates)
        self.addCleanup(self.store.close)
        self.target = self.store.upsert_target({'provider_id':'p', 'provider_name':'P', 'model':'gpt-6-astra'})
        self.path = '/api/targets/' + self.target['id']
        adapter = FakeAdapter()
        adapter.catalog = lambda: {'providers':[{'id':'p', 'name':'P', 'active':True, 'models':[{'model':self.target['model']}]}]}
        self.engine = Engine(self.store, adapter, FakeScorer(), FakeScorer())
        self.addCleanup(self.engine.close)
        self.server = MonitorServer(('127.0.0.1', 0), self.engine)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def post(self, path, **body):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('POST', path, json.dumps(body), {'Content-Type':'application/json', 'X-Monitor-Token':self.server.token})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_stale_fields_block_entire_save_on_both_pages(self):
        before = self.store.version
        for path, patch in [('/api/settings', {'auto_enabled':False}), ('/api/automation', {'target_ids':[]})]:
            for old in ({'auto_enabled':False}, {'interval_minutes':60}, {'parallel_targets':4},
                        {'bank_auto':{'lm-detector':False}}):
                with self.subTest(path=path, old=old):
                    self.assertEqual(self.post(path, expected_settings=old, **patch)[0], 409)
            for bad in (None, [], {'auto_enabled':1}, {'parallel_targets':2.0}, {'unknown':True},
                        {'bank_auto':{'modeltrace':1}}, {'bank_auto':{'other':True}}):
                self.assertEqual(self.post(path, expected_settings=bad, **patch)[0], 400)
        self.assertEqual(self.store.version, before)

    def test_click_sound_saves_independently_and_rejects_invalid_or_outdated_values(self):
        settings = self.store.settings()
        self.assertIs(settings['sound_enabled'], True)
        for invalid in (1, None, 'false'):
            self.assertEqual(self.post('/api/settings', sound_enabled=invalid)[0], 400)
        status, saved = self.post('/api/settings', expected_settings={'sound_enabled':True}, sound_enabled=False)
        self.assertEqual(status, 200)
        self.assertEqual(saved, {**settings,'sound_enabled':False})
        self.assertEqual(self.post('/api/settings', expected_settings={'sound_enabled':True}, sound_enabled=True)[0], 409)
        self.assertIs(self.engine.snapshot()['settings']['sound_enabled'], False)

    def test_unrelated_changes_and_default_bank_flags_do_not_conflict(self):
        self.assertEqual(self.post('/api/settings', bank_auto={'modeltrace':False}, interval_minutes=55)[0], 200)
        status, saved = self.post('/api/settings', expected_settings={'bank_auto':{'lm-detector':True}},
                                  bank_auto={'lm-detector':False})
        self.assertEqual(status, 200)
        self.assertEqual(saved['bank_auto'], {'modeltrace':False, 'lm-detector':False})
        self.assertEqual(saved['interval_minutes'], 55)
        self.assertEqual(self.post('/api/automation', target_ids=[self.target['id']],
                                   expected_settings={'parallel_targets':2}, parallel_targets=3)[0], 200)
        self.assertEqual(self.store.settings()['interval_minutes'], 55)

    def test_target_guard_is_partial_and_preserves_the_latest_other_values(self):
        old = {k:self.target[k] for k in ('enabled', 'effort', 'expected_model', 'fingerprint_source')}
        status, saved = self.post(self.path, expected_target=old, effort='high', expected_model='gpt-5.6-luna',
                                  enabled=False, fingerprint_source='lm-detector')
        self.assertEqual(status, 200)
        for key, value in old.items():
            self.assertEqual(self.post(self.path, expected_target={key:value}, effort='low')[0], 409)
        for bad in (None, [], {'enabled':0}, {'auto_enabled':True}, {'expected_model':None}):
            self.assertEqual(self.post(self.path, expected_target=bad, effort='low')[0], 400)
        self.assertEqual(self.store.get_target(saved['id']), saved)
        status, patched = self.post(self.path, expected_target={'effort':'high'}, effort='medium')
        self.assertEqual(status, 200)
        self.assertEqual(patched, {**saved, 'effort':'medium', 'config_revision':saved['config_revision']+1})

    def test_concurrent_saves_only_accept_one_previous_value(self):
        def race(first, second):
            barrier = threading.Barrier(2)
            def save(item):
                path, body = item
                barrier.wait(timeout=3)
                return self.post(path, **body)[0]
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses = list(pool.map(save, (first, second)))
            self.assertCountEqual(statuses, [200, 409])
            return statuses.index(200)
        old = {'interval_minutes':30}
        winner = race(('/api/settings', {'interval_minutes':40, 'expected_settings':old}),
                      ('/api/automation', {'interval_minutes':50, 'expected_settings':old, 'target_ids':[self.target['id']]}))
        self.assertEqual(self.store.settings()['interval_minutes'], (40, 50)[winner])
        winner = race(*[(self.path, {'effort':effort, 'expected_target':{'effort':'xhigh'}}) for effort in ('low', 'high')])
        self.assertEqual(self.store.get_target(self.target['id'])['effort'], ('low', 'high')[winner])
