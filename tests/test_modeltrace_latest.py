import hashlib
import json
import unittest
from pathlib import Path

from monitor.scoring import ROOT, Scorer


class LatestModelTraceTests(unittest.TestCase):
    def test_pinned_upstream_scorer_and_bank_are_the_same_verified_release(self):
        bank_path = ROOT / 'vendor' / 'unified_bank.json'
        scorer_path = ROOT / 'vendor' / 'fingerprint-core-v6.mjs'
        provenance = json.loads((ROOT / 'vendor' / 'provenance.json').read_text(encoding='utf-8'))
        bank_bytes = bank_path.read_bytes()
        scorer_bytes = scorer_path.read_bytes()
        bank = json.loads(bank_bytes)

        self.assertEqual(provenance['commit'], '9dfc8ae9e6a162b5a7f27e088bf7db7e2ecca6ab')
        self.assertEqual(provenance['bankSha256'], hashlib.sha256(bank_bytes).hexdigest())
        self.assertEqual(provenance['scorerSha256'], hashlib.sha256(scorer_bytes).hexdigest())
        self.assertEqual(provenance['modelCount'], 23)
        self.assertEqual(bank['built_at'], provenance['bankBuiltAt'])
        self.assertIn('gpt-6.3-astra', {item['id'] for item in bank['models']})

    def test_latest_scorer_runs_local_self_test_with_selective_decision_diagnostics(self):
        scorer = Scorer()
        fixture = json.loads((ROOT / 'vendor' / 'self-test.json').read_text(encoding='utf-8'))
        result = scorer.score_with(scorer.bank, fixture['outputs'])

        self.assertEqual(result['used_outputs'], 3)
        self.assertIn(result['prediction'], scorer.candidates)
        self.assertEqual(set(result['decision_checks']), {'tau_abs', 'dom_rival', 'dom_u'})
        self.assertIn(result['decision'], {'accept', 'reject'})
        self.assertEqual(len(result['results']), 23)


if __name__ == '__main__':
    unittest.main()
