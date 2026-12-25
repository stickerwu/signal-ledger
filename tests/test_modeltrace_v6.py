import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

from monitor.scoring import ROOT,Scorer,V6_METHOD,V6_SCHEMA
from monitor.updates import BankUpdater


class ModelTraceV6Tests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scorer=Scorer(self.folder)
        self.updater=BankUpdater(self.scorer,self.folder)
        self.core=(ROOT/'vendor/fingerprint-core-v6.mjs').read_bytes()
        self.bank={'schema':V6_SCHEMA,'method':V6_METHOD,'minimum_valid_numbers':80,'recommended_queries':3,
            'models':[{'id':'gpt-6.3-astra'},{'id':'gpt-6.2-sol'}],
            'v6_portable':{'schema':'absolute_dominance_v6.portable.1','M':2,
                'present_sources':['gpt-6.3-astra','gpt-6.2-sol']}}

    def test_reviewed_pair_tracks_unknown_mass_and_uses_matching_challenge_protocol_after_restart(self):
        # Isolate update state from the large trained artifact. The deployed scorer
        # also runs a real three-response scoring self-test on every downloaded bank.
        result={'used_outputs':3,'prediction':'gpt-6.3-astra','probability':.72,'unknown_probability':.24,
                'results':[{'model':'gpt-6.3-astra','probability':.72},{'model':'gpt-6.2-sol','probability':.04}]}
        original=Scorer.score_with
        def score(scorer,bank,outputs):
            if bank['schema']==V6_SCHEMA and len(bank.get('models',[]))==2:return result
            return original(scorer,bank,outputs)
        old=self.scorer.provenance['commit']
        self.updater.fetch=lambda:(self.bank,{'commit':'a'*40},self.core)
        with patch.object(Scorer,'score_with',score):
            self.assertEqual(self.updater.check()['state'],'updated')
            scorer=Scorer(self.folder)
            running=scorer.for_run()
            self.assertIn('gpt-6.3-astra',scorer.candidates)
            self.assertEqual(BankUpdater(scorer,self.folder).rollback()['state'],'rolled_back')
            self.assertEqual(Scorer(self.folder).provenance['commit'],old)
            self.assertEqual(running.provenance['commit'],'a'*40)
            challenges=running.challenges()
            lengths={q['expected_count'] for q in challenges}
            self.assertEqual(len(lengths),3)
            self.assertTrue(all(308<=n<=342 for n in lengths))
            self.assertEqual(sum('闭区间 [1, 355]' in q['prompt'] for q in challenges),1)
            result['unknown_probability']=.60
            self.assertEqual(self.updater.check()['state'],'error')
            self.assertEqual(Scorer(self.folder).provenance['commit'],old)

    def test_prompt_update_cannot_silently_change_the_reviewed_protocol(self):
        files={'static/fingerprint-core.js':self.core,'static/challenge-browser.js':b'changed',
               'data/unified_bank.json':json.dumps(self.bank).encode()}
        with patch('monitor.updates.github_main',return_value='a'*40),patch(
                'monitor.updates.github_read',side_effect=lambda repo,commit,path,*args:files[path]):
            result=self.updater.check()
        self.assertEqual(result['state'],'error')
        self.assertIn('探针协议',result['message'])
        self.assertFalse((self.folder/'bank-active.json').exists())

    def test_bad_parameter_shape_and_model_mapping_rejected_before_inference(self):
        with patch.object(self.scorer,'score_with') as infer:
            with self.assertRaisesRegex(ValueError,'算法'):
                self.updater.validate(self.bank,b'changed scoring core')
            for change in ({'present_sources':['gpt-6.2-sol','gpt-6.3-astra']},
                           {'vmfs':[{'r':1000000000}]},
                           {'kr_mm':{'n_lm':1000000000}},
                           {'pvs':[{'W1':{'shape':[99999999,100],'data':'AA==','scales':''}}]}):
                bank=copy.deepcopy(self.bank)
                bank['v6_portable'].update(change)
                with self.assertRaisesRegex(ValueError,'参数'):
                    self.updater.validate(bank,self.core)
            infer.assert_not_called()
