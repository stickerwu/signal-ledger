import copy,json,random,subprocess,tempfile,unittest
from unittest.mock import patch
from pathlib import Path

from monitor.lm_detector import LMScorer,LMUpdater,SEED,SHORTLIST_CORE


class LMDetectorTests(unittest.TestCase):
    def test_shortlist_does_not_accept_partial_upgrades_or_mixed_parameters(self):
        scorer=LMScorer();before=scorer.for_run()
        core={**scorer.seed_provenance['code_sha256'],**SHORTLIST_CORE}
        for key in ('shared/rerank.ts','shared/rerank-wasm.ts','shared/challenge-browser.js'):
            with self.assertRaises(ValueError):scorer.profile({**core,key:'0'*64})
        with self.assertRaises(ValueError):scorer.verify(scorer.bank,core)
        scorer.activate(scorer.bank,{**scorer.provenance,'code_sha256':core,'commit':'2'*40})
        self.assertEqual(scorer.profile(scorer.provenance['code_sha256']),'shortlist')
        self.assertEqual(before.profile(before.provenance['code_sha256']),'baseline')
        self.assertEqual(before.score(before.fixture)['bank_version'],before.seed_provenance)

    def test_saved_bank_timeout_keeps_bootable_bundled_detector(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        seed=LMScorer()
        (folder/'lm-bank-active.json').write_text(json.dumps({'provenance':{**seed.provenance,'commit':'1'*40},'bank':{}}),'utf-8')
        with patch.object(LMScorer,'verify',side_effect=subprocess.TimeoutExpired('node',45)):
            self.assertEqual(LMScorer(folder).provenance,seed.provenance)

    def test_bundled_bank_scores_real_fixture_and_preserves_group_identity(self):
        scorer=LMScorer()
        outputs=json.loads((SEED/'self-test.json').read_text('utf-8'))['outputs']
        result=scorer.score(outputs)
        self.assertEqual(result['decision'],'scored')
        self.assertIn(result['prediction'],scorer.candidates)
        self.assertTrue(0<=result['probability']<=1)
        self.assertEqual(result['bank_version']['source'],'lm-detector')
        self.assertEqual(result['bank_aliases']['gpt-6.1-sol'],'gpt-6-astra')
        self.assertEqual(scorer.model_labels['gpt-6-astra'],'gpt-6-astra/6.1-sol')
        self.assertEqual(len(set(x['expected_count'] for x in scorer.challenges())),3)

    def test_updates_are_independent_and_reject_mismatched_pair_or_code(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder/'bank-update-status.json').write_text('{"state":"modeltrace-sentinel"}')
        scorer=LMScorer(folder);up=LMUpdater(scorer,folder,automatic=lambda:False)
        self.assertFalse(up.snapshot()['auto_enabled'])
        before=scorer.provenance['commit']
        bank=copy.deepcopy(scorer.bank);bank['metadata']['models'][0]['response_count']+=1
        up.fetch=lambda:(bank,{**scorer.provenance,'commit':'b'*40},up.local_core())
        self.assertEqual(up.check()['state'],'error')
        self.assertEqual(scorer.provenance['commit'],before)
        up.fetch=lambda:(scorer.bank,{**scorer.provenance,'commit':'c'*40},{})
        self.assertEqual(up.check()['state'],'error')
        self.assertEqual(scorer.provenance['commit'],before)
        self.assertFalse((folder/'lm-bank-active.json').exists())
        self.assertEqual(json.loads((folder/'bank-update-status.json').read_text())['state'],'modeltrace-sentinel')

    def test_valid_data_update_persists_and_rollback_restores_independently(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        scorer=LMScorer(folder);up=LMUpdater(scorer,folder)
        old=scorer.provenance['commit'];bank=copy.deepcopy(scorer.bank)
        bank['metadata']['models'][0]['display_name']+=' test'
        up.fetch=lambda:(bank,{**scorer.provenance,'commit':'d'*40},up.local_core())
        self.assertEqual(up.check()['state'],'updated')
        self.assertEqual(LMScorer(folder).provenance['commit'],'d'*40)
        self.assertEqual(up.rollback()['state'],'rolled_back')
        self.assertEqual(LMScorer(folder).provenance['commit'],old)

    def test_reviewed_scoring_update_activates_and_rolls_back_with_its_rule(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        scorer=LMScorer(folder);up=LMUpdater(scorer,folder)
        numbers=random.Random(279).sample(range(1,356),128)
        outputs=[{'text':','.join(map(str,numbers)),'expected_count':128}]*3
        self.assertEqual(scorer.score(outputs)['decision'],'not_model')
        old=scorer.provenance['commit']
        new='33fb43f26670be0ed7817ab13e5c4c4731ccb76a'
        core={**scorer.seed_provenance['code_sha256'],
              'shared/shared-detector.ts':'f7b198f040f598a7f95ac245fd3b004ebe3dd3150200f6e4e822bfcc665a0ccc'}
        up.fetch=lambda:(scorer.bank,{**scorer.provenance,'commit':new,'code_sha256':core},core)
        self.assertEqual(up.check()['state'],'updated')
        scorer=LMScorer(folder);up=LMUpdater(scorer,folder)
        ranked=scorer.score(outputs)
        self.assertEqual(ranked['bank_version']['commit'],new)
        self.assertEqual(ranked['decision'],'scored')
        self.assertEqual(up.rollback()['state'],'rolled_back')
        scorer=LMScorer(folder)
        self.assertEqual(scorer.provenance['commit'],old)
        self.assertEqual(scorer.score(outputs)['decision'],'not_model')

    def test_group_membership_survives_display_formatting_but_rejects_ambiguous_change(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        scorer=LMScorer(folder);up=LMUpdater(scorer,folder)
        bank=copy.deepcopy(scorer.bank)
        astra=next(m for m in bank['metadata']['models'] if m['id']=='gpt-6-astra')
        astra['display_name']='GPT-6 Astra / GPT-6.1 Sol'
        up.fetch=lambda:(bank,{**scorer.provenance,'commit':'e'*40},up.local_core())
        self.assertEqual(up.check()['state'],'updated')
        self.assertEqual(scorer.aliases,{'gpt-6.1-sol':'gpt-6-astra'})
        ambiguous=copy.deepcopy(bank)
        next(m for m in ambiguous['metadata']['models'] if m['id']=='gpt-6-astra')['display_name']='GPT-6 Astra'
        up.fetch=lambda:(ambiguous,{**scorer.provenance,'commit':'f'*40},up.local_core())
        self.assertEqual(up.check()['state'],'error')
        self.assertEqual(scorer.provenance['commit'],'e'*40)
