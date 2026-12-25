import json,tempfile,threading,time,unittest
from pathlib import Path
from monitor.store import Store
from monitor.engine import Engine

def until(check):
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if check():return
        time.sleep(.01)
    raise AssertionError('condition not reached')

class FakeScorer:
    candidates={'gpt-6-astra','gpt-5.6-luna'};provenance={'commit':'test'}
    def score(self,outputs):return {'prediction':'gpt-5.6-luna','probability':.99,'used_outputs':len(outputs),'results':[],'diagnostics':[]}

class FakeAdapter:
    def __init__(self):self.gate=threading.Event();self.gate.set();self.short=False;self.calls=0;self.active=0;self.peak=0;self.lock=threading.Lock()
    def catalog(self):return {'providers':[],'router_ready':True,'error':None}
    def request(self,target,prompt):
        with self.lock:self.calls+=1;self.active+=1;self.peak=max(self.peak,self.active)
        self.gate.wait(4)
        with self.lock:self.active-=1
        return {'text':'7,'*(10 if self.short else 333),'usage':{},'elapsed':.01}

class EngineTests(unittest.TestCase):
    def test_one_scorer_snapshot_for_the_entire_round(self):
        class Updating(FakeScorer):
            def for_run(self):return FakeScorer()
            def score(self,outputs):raise AssertionError('used a different fingerprint revision')
        self.engine.scorers['modeltrace']=Updating()
        run=self.engine.start(self.target['id'])
        until(lambda:self.store.run_detail(run['id'])['finished_at'])
        self.assertEqual(self.store.run_detail(run['id'])['state'],'complete')
    def test_unclaimed_update_expires_and_scheduling_resumes(self):
        from unittest.mock import patch
        self.engine.set_settings({'auto_enabled':True})
        with patch('monitor.engine.time.monotonic',return_value=100):
            self.assertTrue(self.engine.prepare_update())
            self.engine.tick()
            self.assertFalse(self.engine.futures)
            with self.assertRaises(ValueError):self.engine.start(self.target['id'])
        with patch('monitor.engine.time.monotonic',return_value=111):
            self.engine.tick()
        until(lambda:self.adapter.calls==3)

    def test_target_auto_selection_does_not_block_manual_and_cancels_queued_auto(self):
        self.engine.set_settings({'parallel_targets':1})
        self.adapter.gate.clear()
        first=self.engine.start(self.target['id'])
        second=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'second'})
        queued=self.engine.start(second['id'],'automatic')
        self.store.upsert_target({**second,'auto_enabled':False})
        self.engine.set_settings({})
        self.assertEqual(self.store.run_detail(queued['id'])['state'],'interrupted')
        self.assertFalse(Engine.schedule(self.store.get_target(second['id']),self.store.settings())[1])
        self.adapter.gate.set()
        until(lambda:self.store.run_detail(first['id'])['state']=='complete')
        manual=self.engine.start(second['id'])
        until(lambda:self.store.run_detail(manual['id'])['state']=='complete')
        self.assertEqual(self.adapter.calls,6)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'db',FakeScorer.candidates)
        self.adapter=FakeAdapter();self.engine=Engine(self.store,self.adapter,FakeScorer())
        self.target=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
    def tearDown(self):self.adapter.gate.set();self.engine.close();self.store.close();self.temp.cleanup()
    def test_same_target_cannot_be_charged_twice_concurrently(self):
        self.adapter.gate.clear();run=self.engine.start(self.target['id'])
        with self.assertRaises(ValueError):self.engine.start(self.target['id'])
        self.adapter.gate.set();until(lambda:self.store.run_detail(run['id'])['state']=='complete')
        self.assertEqual(self.adapter.calls,3)
    def test_concurrency_limit_is_two_targets(self):
        self.adapter.gate.clear()
        for i in range(3):
            t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':str(i)})
            self.engine.start(t['id'])
        until(lambda:self.adapter.active==2)
        self.assertEqual(self.adapter.peak,2)
    def test_live_parallel_limit_admits_queued_targets_without_interrupting_running(self):
        self.adapter.gate.clear()
        runs=[]
        for i in range(4):
            t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':str(i)})
            runs.append(self.engine.start(t['id']))
        until(lambda:self.adapter.active==2)
        self.engine.set_settings({'parallel_targets':3})
        until(lambda:self.adapter.active==3)
        self.engine.set_settings({'parallel_targets':1})
        self.assertEqual(self.adapter.active,3)
        self.assertEqual(self.store.run_detail(runs[-1]['id'])['state'],'queued')
        self.adapter.gate.set()
        until(lambda:all(self.store.run_detail(r['id'])['state']=='complete' for r in runs))
        self.assertEqual(self.adapter.calls,12)
        self.assertEqual(self.store.settings()['parallel_targets'],1)
    def test_source_selection_is_frozen_when_a_run_is_queued(self):
        class Secondary(FakeScorer):
            def score(self,outputs):return {**super().score(outputs),'prediction':'gpt-6-astra','bank_version':{'source':'lm-detector','commit':'lm-test'}}
        self.engine.scorers['lm-detector']=Secondary()
        self.engine.set_settings({'parallel_targets':1})
        self.adapter.gate.clear()
        self.engine.start(self.target['id'])
        other=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'second','fingerprint_source':'lm-detector'})
        queued=self.engine.start(other['id'])
        self.store.upsert_target({**other,'fingerprint_source':'modeltrace'})
        self.adapter.gate.set()
        until(lambda:self.store.run_detail(queued['id'])['state']=='complete')
        run=self.store.run_detail(queued['id'])
        self.assertEqual(run['fingerprint_source'],'lm-detector')
        self.assertEqual(run['result']['bank_version']['source'],'lm-detector')
        self.assertEqual(self.store.get_target(other['id'])['config_revision'],2)
    def test_probe_conditions_are_frozen_on_admission_and_retained_in_history(self):
        conditions={'protocol':'chat','requested_effort':'xhigh','effective_effort':'high'}
        self.adapter.probe_context=lambda t:conditions.copy()
        original=self.adapter.request;seen=[]
        def request(target,prompt):
            seen.append(target['_probe_context'])
            return original(target,prompt)
        self.adapter.request=request
        run=self.engine.start(self.target['id'])
        until(lambda:self.store.run_detail(run['id'])['state']=='complete')
        detail=self.store.run_detail(run['id'])
        self.assertEqual(detail['probe_context'],conditions)
        self.assertEqual(seen,[conditions]*3)
        conditions['effective_effort']='low'
        self.assertEqual(self.engine.snapshot()['targets'][0]['signal'],'pending')
    def test_paused_scheduler_does_not_send_requests(self):
        self.store.set_settings({'auto_enabled':False});self.engine.tick()
        self.assertEqual(self.adapter.calls,0)
    def test_pause_discards_queued_automatic_work_but_keeps_manual_and_executing_runs(self):
        self.engine.set_settings({'parallel_targets':1})
        self.adapter.gate.clear()
        running=self.engine.start(self.target['id'],'automatic')
        until(lambda:self.adapter.active==1)
        other=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'second'})
        waiting=self.engine.start(other['id'],'automatic')
        third=self.store.upsert_target({'provider_id':'q','provider_name':'Q','model':'third'})
        manual=self.engine.start(third['id'])
        self.engine.set_settings({'provider_schedules':{'p':{'auto_enabled':False}}})
        self.assertEqual(self.store.run_detail(waiting['id'])['state'],'interrupted')
        with self.assertRaises(ValueError):self.engine.start(other['id'],'automatic')
        self.adapter.gate.set()
        until(lambda:all(self.store.run_detail(r['id'])['state']=='complete' for r in [running,manual]))
        self.assertEqual(self.adapter.calls,6)
    def test_automatic_admission_rechecks_global_pause_after_scheduler_read(self):
        self.engine.set_settings({'auto_enabled':False})
        with self.assertRaises(ValueError):self.engine.start(self.target['id'],'automatic')
        self.assertEqual(self.store.history(self.target['id']),[])
    def test_changed_expectation_does_not_show_old_consistent_badge(self):
        run=self.store.begin_run(self.target['id'],'manual')
        self.store.finish_run(run['id'],'complete',{'prediction':'gpt-6-astra','probability':.99,'used_outputs':3})
        self.store.upsert_target({**self.target,'expected_model':'gpt-5.6-luna'})
        self.assertEqual(self.engine.snapshot()['targets'][0]['signal'],'pending')
    def test_new_bank_version_waits_for_new_observation(self):
        run=self.store.begin_run(self.target['id'],'manual')
        self.store.finish_run(run['id'],'complete',{'prediction':'gpt-6-astra','probability':.99,'used_outputs':3,'bank_version':{'commit':'old'}})
        self.assertEqual(self.engine.snapshot()['targets'][0]['signal'],'pending')
        self.assertEqual(self.store.run_detail(run['id'])['signal'],'consistent')
    def test_shutdown_does_not_start_queued_chargeable_requests(self):
        self.adapter.gate.clear()
        for i in range(4):
            t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':str(i)})
            self.engine.start(t['id'])
        until(lambda:self.adapter.active==2)
        closing=threading.Thread(target=self.engine.close);closing.start()
        until(lambda:self.engine.stop_event.is_set());self.adapter.gate.set();closing.join(5)
        self.assertEqual(self.adapter.calls,2)
    def test_short_outputs_are_insufficient_and_never_trigger_mismatch(self):
        self.adapter.short=True;run=self.engine.start(self.target['id'])
        until(lambda:self.store.run_detail(run['id'])['finished_at'] is not None)
        result=self.store.run_detail(run['id'])
        self.assertEqual(result['signal'],'insufficient');self.assertEqual(len(self.store.events()),0)
    def test_progress_and_unlisted_model_remain_honest(self):
        target=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6.1-sol'})
        run=self.engine.start(target['id']);until(lambda:self.store.run_detail(run['id'])['finished_at'] is not None)
        result=self.store.run_detail(run['id']);self.assertEqual(result['progress'],3);self.assertEqual(result['signal'],'unlisted')
    def test_provider_intervals_control_due_time_and_staleness(self):
        second=self.store.upsert_target({'provider_id':'q','provider_name':'Q','model':'gpt-6-astra'})
        stamp=time.time()-2000
        for target in [self.target,second]:
            run=self.store.begin_run(target['id'],'manual',stamp-10)
            self.store.finish_run(run['id'],'complete',{'prediction':'gpt-6-astra','probability':.99,'used_outputs':3},finished_at=stamp)
        self.store.set_settings({'interval_minutes':15,'provider_schedules':{'q':{'interval_minutes':60,'auto_enabled':True}}})
        rows={t['provider_id']:t for t in self.engine.snapshot()['targets']}
        self.assertEqual(rows['p']['interval_minutes'],15);self.assertEqual(rows['q']['interval_minutes'],60)
        self.assertEqual(rows['q']['next_at'],stamp+3600)
        self.assertEqual(rows['p']['signal'],'stale');self.assertEqual(rows['q']['signal'],'consistent')
        started=[];self.engine.start=lambda key,source:started.append(key)
        self.engine.tick();self.assertEqual(started,[self.target['id']])
    def test_provider_pause_keeps_manual_target_and_global_pause_wins(self):
        self.store.set_settings({'provider_schedules':{'p':{'auto_enabled':False,'interval_minutes':30}}})
        self.engine.tick();self.assertEqual(self.adapter.calls,0)
        target=self.engine.snapshot()['targets'][0]
        self.assertTrue(target['enabled']);self.assertIsNone(target['next_at']);self.assertFalse(target['auto_scheduled'])
        run=self.engine.start(self.target['id']);until(lambda:self.store.run_detail(run['id'])['finished_at'] is not None)
        self.assertEqual(self.adapter.calls,3)
        self.store.set_settings({'auto_enabled':False,'provider_schedules':{'p':{'auto_enabled':True,'interval_minutes':5}}})
        self.engine.tick(now=time.time()+10000);self.assertEqual(self.adapter.calls,3)
    def test_five_minute_channel_result_expires_after_ten_minutes(self):
        stamp=time.time()-660
        run=self.store.begin_run(self.target['id'],'manual',stamp-10)
        self.store.finish_run(run['id'],'complete',{'prediction':'gpt-6-astra','probability':.99,'used_outputs':3},finished_at=stamp)
        self.store.set_settings({'provider_schedules':{'p':{'interval_minutes':5}}})
        self.assertEqual(self.engine.snapshot()['targets'][0]['signal'],'stale')

if __name__=='__main__':unittest.main()
