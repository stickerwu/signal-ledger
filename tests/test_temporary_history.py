import http.client
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from monitor.server import MonitorServer
from monitor.store import Store


class TemporaryHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / 'test.sqlite', {'gpt-6-astra'})
        self.addCleanup(self.store.close)
        self.server = MonitorServer(('127.0.0.1', 0), SimpleNamespace(store=self.store))
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def get(self, query='', headers=None):
        if headers is None:
            headers = {'X-Monitor-Token': self.server.token}
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            conn.request('GET', '/api/temporary/history' + query, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def begin(self, provider, stamp, source='temporary', bank='modeltrace'):
        target = self.store.upsert_target({'provider_id': provider, 'provider_name': '渠道 ' + provider,
                                           'model': 'gpt-6-astra', 'fingerprint_source': bank})
        return self.store.begin_run(target['id'], source, stamp, {'extra': 'not-for-history'})['id']

    def test_source_filter_and_live_progress_without_raw_details(self):
        for source in ('automatic', 'manual', 'import'):
            other = self.begin('a', 100, source)
            self.store.finish_run(other, 'failed', finished_at=101)
        completed = self.begin('a', 10, bank='lm-detector')
        self.store.mark_running(completed)
        for ordinal in range(1, 4):
            self.store.add_probe(completed, {'ordinal': ordinal, 'prompt': 'private prompt', 'text': 'raw output'})
        self.store.finish_run(completed, 'complete', {
            'prediction': 'gpt-6-astra', 'prediction_name': 'Astra / Sol', 'probability': .95,
            'bank_version': {'source': 'lm-detector'}, 'used_outputs': 3, 'details': ['private score'],
        }, finished_at=50)
        running = self.begin('b', 20)
        self.store.mark_running(running)
        self.store.add_probe(running, {'ordinal': 1, 'text': 'raw output'})
        queued = self.begin('c', 30)
        version = self.store.version
        status, page = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(self.store.version, version)
        self.assertEqual(page['total'], 3)
        self.assertEqual([(r['id'], r['state'], r['progress']) for r in page['items']],
                         [(queued, 'queued', 0), (running, 'running', 1), (completed, 'complete', 3)])
        self.assertIsNone(page['items'][0]['probability'])
        self.assertIsNone(page['items'][1]['finished_at'])
        expected = {'id': completed, 'target_id': 'a::gpt-6-astra', 'provider_id': 'a',
                    'provider_name': '渠道 a', 'model': 'gpt-6-astra', 'state': 'complete',
                    'signal': 'consistent', 'started_at': 10, 'finished_at': 50, 'progress': 3,
                    'candidate': 'gpt-6-astra', 'candidate_label': 'Astra / Sol', 'probability': .95,
                    'bank_source': 'lm-detector', 'error': None}
        self.assertEqual(page['items'][2], expected)
        for item in page['items']:
            self.assertEqual(set(item), set(expected))

    def test_pagination_breaks_ties_and_preserves_total(self):
        self.assertEqual(self.get(), (200, {'total': 0, 'items': []}))
        ids = [self.begin(provider, 20) for provider in ('a', 'b', 'c')]
        for run_id in ids:
            self.store.finish_run(run_id, 'failed', error='请求超时', finished_at=22)
        first = self.get('?limit=2&offset=0')[1]
        last = self.get('?limit=2&offset=2')[1]
        self.assertEqual([first['total'], last['total']], [3, 3])
        self.assertEqual([r['id'] for r in first['items'] + last['items']], sorted(ids, reverse=True))
        self.assertEqual(last['items'][0]['error'], '请求超时')
        self.assertEqual(last['items'][0]['bank_source'], 'modeltrace')
        self.assertEqual(self.get('?offset=3'), (200, {'total': 3, 'items': []}))
        self.assertEqual(self.get('?limit=0&offset=-1')[1]['items'], first['items'][:1])

    def test_existing_access_and_argument_checks_apply(self):
        self.assertEqual(self.get(headers={})[0], 403)
        self.assertEqual(self.get(headers={'X-Monitor-Token': self.server.token, 'Origin': 'https://outside.test'})[0], 403)
        for query in ('?limit=abc', '?offset=1.5'):
            self.assertEqual(self.get(query)[0], 400)
