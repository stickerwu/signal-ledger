import tempfile,time,unittest
from pathlib import Path
from monitor.domain import classify
from monitor.store import Store
from monitor.domain import classify

class MultiBankSignalTests(unittest.TestCase):
    def test_explicit_abstention_cannot_generate_a_change_or_an_alarm(self):
        rejected={**score(),'decision':'reject'}
        self.assertEqual(classify(rejected,'gpt-6-astra',{'gpt-6-astra'}),'uncertain')
        self.assertFalse(Store.observation({'state':'complete','result':rejected})['reliable'])
    def test_grouped_expectation_and_missing_calibration(self):
        group={'prediction':'gpt-6-astra','used_outputs':3,'probability':.98,'bank_aliases':{'gpt-6.1-sol':'gpt-6-astra'}}
        self.assertEqual(classify(group,'gpt-6.1-sol',{'gpt-6-astra'}),'consistent')
        uncalibrated={**group,'probability':None}
        self.assertEqual(classify(uncalibrated,'gpt-6.1-sol',{'gpt-6-astra'}),'uncertain')
        observation=Store.observation({'state':'complete','result':uncalibrated})
        self.assertFalse(observation['reliable'])

def score(model='gpt-5.6-luna',probability=.99,used=3):
    return {'prediction':model,'probability':probability,'used_outputs':used,'results':[]}

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'test.sqlite',{'gpt-6-astra','gpt-5.6-luna'})
        self.target=self.store.upsert_target({'provider_id':'p','provider_name':'OneAPI','model':'gpt-6-astra','enabled':True})
    def tearDown(self):self.store.close();self.temp.cleanup()
    def finish(self,result=None,state='complete',stamp=None):
        run=self.store.begin_run(self.target['id'],'manual',started_at=stamp)
        self.store.finish_run(run['id'],state,result or score(),finished_at=stamp)
        return run
    def test_classifier_does_not_accuse_missing_candidates_or_partial_results(self):
        self.assertEqual(classify(score(),'gpt-6.1-sol',{'gpt-6-astra'}),'unlisted')
        self.assertEqual(classify(score(used=2),'gpt-6-astra',{'gpt-6-astra'}),'insufficient')
        self.assertEqual(classify(score(probability=.6),'gpt-6-astra',{'gpt-6-astra'}),'uncertain')
    def test_duplicate_run_is_rejected_atomically(self):
        self.store.begin_run(self.target['id'],'manual')
        with self.assertRaises(ValueError):self.store.begin_run(self.target['id'],'automatic')
    def test_two_mismatches_emit_once_and_consistency_recovers(self):
        self.finish();self.assertEqual(len(self.store.events()),0)
        self.finish();self.finish();self.assertEqual(len(self.store.events()),1)
        self.finish(score('gpt-6-astra'));self.assertEqual(self.store.events()[0]['kind'],'recovery')
    def test_failure_rate_uses_last_twenty_attempts(self):
        for i in range(22):self.finish(state='failed' if i>=20 else 'complete')
        target=self.store.targets()[0]
        self.assertAlmostEqual(target['failure_rate'],.1)
    def test_import_key_is_idempotent_and_preserves_time(self):
        self.assertTrue(self.store.import_run(self.target['id'],'sample',1000,1010,score(),[]))
        self.assertFalse(self.store.import_run(self.target['id'],'sample',1000,1010,score(),[]))
        self.assertEqual(self.store.history(self.target['id'])[0]['finished_at'],1010)
    def test_probe_condition_changes_break_candidate_switch_and_anomaly_streak(self):
        for i,candidate in enumerate(['gpt-6-astra','gpt-5.6-luna','gpt-5.6-luna']):
            context={'protocol':'responses','requested_effort':'xhigh','effective_effort':['xhigh','high','low'][i]}
            run=self.store.begin_run(self.target['id'],'manual',probe_context=context)
            self.store.finish_run(run['id'],'complete',score(candidate))
        timeline=self.store.timeline(self.target['id'])
        self.assertEqual(timeline['summary']['changes'],0)
        self.assertEqual(self.store.events(),[])
        self.assertEqual(timeline['observations'][-1]['probe_context']['effective_effort'],'low')
    def test_legacy_import_keeps_modeltrace_source_after_target_switch(self):
        self.store.upsert_target({**self.target,'fingerprint_source':'lm-detector'})
        self.assertTrue(self.store.import_run(self.target['id'],'legacy',1000,1010,score(),[]))
        row=self.store.history(self.target['id'])[0]
        self.assertEqual(row['fingerprint_source'],'modeltrace')
        self.assertEqual(self.store.observation(row)['bank_source'],'modeltrace')
        self.assertLess(row['config_revision'],self.store.get_target(self.target['id'])['config_revision'])
    def test_reopening_marks_inflight_work_interrupted(self):
        run=self.store.begin_run(self.target['id'],'manual');self.store.close()
        self.store=Store(Path(self.temp.name)/'test.sqlite',{'gpt-6-astra','gpt-5.6-luna'})
        self.assertEqual(self.store.run_detail(run['id'])['state'],'interrupted')
    def test_interrupted_latest_is_visible_and_counts_as_unfinished(self):
        self.finish(score('gpt-6-astra'));run=self.store.begin_run(self.target['id'],'manual')
        self.store.close();self.store=Store(Path(self.temp.name)/'test.sqlite',{'gpt-6-astra','gpt-5.6-luna'})
        target=self.store.targets()[0]
        self.assertEqual(target['latest']['state'],'interrupted')
        self.assertEqual(target['last_success']['signal'],'consistent')
        self.assertEqual(target['failure_rate'],.5)
        self.assertIsNone(target['latest']['finished_at'])
        self.assertIsNotNone(target['latest']['recovered_at'])
    def test_run_keeps_original_expectation_when_settings_change_midflight(self):
        run=self.store.begin_run(self.target['id'],'manual')
        self.store.upsert_target({**self.target,'expected_model':'gpt-5.6-luna'})
        self.store.finish_run(run['id'],'complete',score('gpt-6-astra'))
        detail=self.store.run_detail(run['id'])
        self.assertEqual(detail['expected_model'],'gpt-6-astra');self.assertEqual(detail['signal'],'consistent')
    def test_mismatch_streak_does_not_cross_expectation_versions(self):
        self.finish()
        self.store.upsert_target({**self.target,'expected_model':'gpt-5.6-luna'})
        self.finish(score('gpt-6-astra'))
        self.assertEqual(self.store.events(),[])
    def test_export_does_not_silently_drop_older_runs(self):
        with self.store.lock,self.store.db:
            self.store.db.executemany("INSERT INTO runs(id,target_id,source,state,signal,started_at,finished_at) VALUES (?,?,'manual','failed','failed',?,?)",[(str(i),self.target['id'],i,i+1) for i in range(1002)])
        self.assertEqual(len(self.store.export()['runs']),1002)
    def test_updated_bank_switch_preserves_unscored_gap_and_bank_boundaries(self):
        def observed(candidate,commit):self.finish({**score(candidate),'bank_version':{'commit':commit}})
        observed('gpt-6-astra','b'*40)
        self.finish(state='failed')
        observed('gpt-5.6-luna','b'*40)
        change=self.store.timeline(self.target['id'])['changes']
        self.assertEqual(len(change),1);self.assertEqual(change[0]['gap_count'],1)
        observed('gpt-6-astra','c'*40)
        self.assertEqual(len(self.store.timeline(self.target['id'])['changes']),1)
    def test_abnormal_streak_and_recovery_stay_with_same_bank(self):
        def observed(candidate,commit):self.finish({**score(candidate),'bank_version':{'commit':commit}})
        observed('gpt-5.6-luna','a'*40);observed('gpt-5.6-luna','b'*40)
        self.assertEqual(self.store.events(),[])
        observed('gpt-5.6-luna','b'*40)
        self.assertEqual(len(self.store.events()),1)
        observed('gpt-6-astra','c'*40)
        self.assertEqual(len(self.store.events()),1)

if __name__=='__main__':unittest.main()
