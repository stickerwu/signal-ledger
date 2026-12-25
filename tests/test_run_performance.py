import json
from pathlib import Path
import tempfile
import threading
import unittest

from monitor.engine import Engine
from monitor.store import Store


class LocalScorer:
    candidates = {'a'}
    provenance = {'commit': 'local'}

    def challenges(self):
        return [{'prompt': str(n), 'expected_count': 120} for n in range(3)]

    def score(self, outputs):
        return {'prediction': 'a', 'probability': .98, 'used_outputs': len(outputs)}


def sample(ttft, speed, estimated=False):
    return {'ttft_ms': ttft, 'tokens_per_second': speed, 'estimated': estimated}


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'isolated.sqlite'
        self.store = Store(self.path, LocalScorer.candidates)
        self.addCleanup(lambda: self.store.close())
        self.key = self.add_route('A')

    def add_route(self, provider):
        return self.store.upsert_target({'provider_id': provider, 'provider_name': provider, 'model': 'a'})['id']

    def test_database_without_metrics_keeps_legacy_history_and_accepts_new_measurements(self):
        old = self.store.begin_run(self.key, 'temporary')['id']
        self.store.add_probe(old, {'ordinal': 1, 'text': 'old', 'elapsed': 70, 'usage': {'output_tokens': 120}})
        self.store.finish_run(old, 'insufficient')
        # Recreate the previous schema with populated rows in the isolated fixture.
        with self.store.db:
            self.store.db.execute('ALTER TABLE probes DROP COLUMN performance_json')
            self.store.db.execute('ALTER TABLE runs DROP COLUMN performance_json')
        self.store.close()
        self.store = Store(self.path, LocalScorer.candidates)
        detail = self.store.run_detail(old)
        self.assertEqual(detail['probes'][0]['text'], 'old')
        self.assertIsNone(detail['probes'][0].get('performance'))
        self.assertIsNone(self.store.temporary_history()['items'][0].get('performance'))
        new = self.store.begin_run(self.key, 'manual')['id']
        self.store.add_probe(new, {'ordinal': 1, 'performance': sample(250, 17)})
        self.store.add_probe(new, {'ordinal': 1, 'performance': sample(175, 20)})
        current = self.store.run_detail(new)
        self.assertEqual(current['progress'], 1)
        self.assertEqual(current['performance'], {**sample(175, 20), 'samples': 1})

    def test_per_probe_values_and_independent_round_medians_survive_restart(self):
        run_id = self.store.begin_run(self.key, 'temporary')['id']
        values = [sample(100, 45), sample(9000, 15, True), sample(80, None)]
        for n, perf in enumerate(values, 1):
            self.store.add_probe(run_id, {'ordinal': n, 'valid': True, 'performance': perf, 'usage': {'output_tokens': 99}})
        self.store.finish_run(run_id, 'complete', LocalScorer().score([1, 2, 3]))
        self.store.close()
        self.store = Store(self.path, LocalScorer.candidates)
        detail = self.store.run_detail(run_id)
        self.assertEqual([p['performance'] for p in detail['probes']], values)
        self.assertEqual(detail['probes'][0]['usage'], {'output_tokens': 99})
        target = self.store.targets()[0]
        for row in (detail, target['latest'], target['last_success'], target['recent_observations'][-1],
                    self.store.history(self.key)[0], self.store.temporary_history()['items'][0],
                    self.store.timeline(self.key)['observations'][0]):
            self.assertEqual(row['performance'], {**sample(100, 30, True), 'samples': 3})
            self.assertNotIn('performance_json', row)

    def test_missing_and_invalid_metrics_do_not_create_zeroes_or_change_score(self):
        run_id = self.store.begin_run(self.key, 'manual')['id']
        for n, perf in enumerate([None, sample(True, float('inf')), sample(-1, float('nan'))], 1):
            self.store.add_probe(run_id, {'ordinal': n, 'valid': True, 'performance': perf})
        self.store.finish_run(run_id, 'complete', LocalScorer().score([1, 2, 3]))
        detail = self.store.run_detail(run_id)
        self.assertEqual(detail['signal'], 'consistent')
        self.assertIsNone(detail.get('performance'))
        self.assertTrue(all(p.get('performance') is None for p in detail['probes']))
        json.dumps(detail, allow_nan=False)

    def test_next_probe_waits_for_its_own_first_token_before_showing_live_metrics(self):
        callbacks = []
        waiting, release = threading.Event(), threading.Event()
        values = [sample(120, 30), sample(70, 50), sample(200, 60)]

        class Streams:
            def catalog(self):
                return {'providers': []}

            def request(self, target, prompt):
                callbacks.append(target['_on_performance'])
                if prompt == '1':
                    waiting.set()
                    release.wait(5)
                return {'text': '8,' * 120, 'performance': values[int(prompt)]}

        engine = Engine(self.store, Streams(), LocalScorer())
        self.addCleanup(engine.close)
        self.addCleanup(release.set)
        run = engine.start(self.key)
        self.assertTrue(waiting.wait(5))
        future = engine.futures[run['id']]
        callbacks[0](sample(900, 999))  # A late update from the previous probe.
        current = engine.snapshot()['targets'][0]['active_run']
        self.assertEqual(current['progress'], 1)
        self.assertIsNone(current['performance'])
        callbacks[1](sample(70, None))
        current = engine.snapshot()['targets'][0]['active_run']
        self.assertEqual(current['performance'], {**sample(70, None), 'live': True})
        release.set()
        future.result(timeout=5)
        latest = engine.snapshot()['targets'][0]['latest']
        self.assertEqual(latest['performance'], {**sample(120, 50), 'samples': 3})

    def test_concurrent_stream_updates_are_ephemeral_and_isolated(self):
        callbacks = {}
        ready, release = threading.Barrier(3), threading.Event()

        class Streams:
            def catalog(self):
                return {'providers': []}

            def request(self, target, prompt):
                key = target['provider_id']
                if prompt == '0':
                    callbacks[key] = target.get('_on_performance')
                    ready.wait(5)
                    release.wait(5)
                return {'text': '8,' * 120, 'performance': sample(150, 50)}

        other = self.add_route('B')
        engine = Engine(self.store, Streams(), LocalScorer())
        self.addCleanup(engine.close)
        self.addCleanup(release.set)
        runs = [engine.start(key)['id'] for key in (self.key, other)]
        ready.wait(5)
        before = self.store.version
        for i in range(1, 11):
            callbacks['A']({**sample(70, i, True), 'text': 'private'})
        callbacks['B'](sample(190, None))
        active = {t['provider_id']:t['active_run'] for t in engine.snapshot()['targets']}
        self.assertEqual(active['A']['performance'], {**sample(70, 10, True), 'live': True})
        self.assertEqual(active['B']['performance'], {**sample(190, None), 'live': True})
        self.assertEqual(self.store.version, before)
        self.assertIsNone(self.store.run_detail(runs[0]).get('performance'))
        futures = list(engine.futures.values())
        release.set()
        for future in futures:
            future.result(timeout=5)
        callbacks['B'](sample(999, 999))
        for target in engine.snapshot()['targets']:
            self.assertIsNone(target['active_run'])
            self.assertEqual(target['latest']['performance'], {**sample(150, 50), 'samples': 3})
