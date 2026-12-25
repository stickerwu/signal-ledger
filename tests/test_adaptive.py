import tempfile, time, unittest
from pathlib import Path
from monitor.engine import Engine
from monitor.store import Store
from test_engine import FakeAdapter, FakeScorer, until


class AdaptiveTimingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'monitor.sqlite'
        self.scorer = FakeScorer()
        self.scorer.provenance = {'commit':'v1'}
        self.context = {'protocol':'responses'}
        self.adapter = FakeAdapter()
        self.adapter.probe_context = lambda target: self.context
        self.started = []
        self.open_db()
        self.key = self.add('p')
        self.policies = {'p':{'interval_minutes':30,'adaptive':{'alert_minutes':5,'recovery_count':3}},
                         'chat':{'interval_minutes':60}}
        self.engine.set_settings({'interval_minutes':5,'provider_schedules':self.policies})
        self.stamp = time.time() - 300

    def open_db(self):
        self.store = Store(self.path,self.scorer.candidates)
        self.engine = Engine(self.store,self.adapter,self.scorer)
        self.engine.start = lambda key,source:self.started.append((key,source))

    def restart(self):
        self.engine.close();self.store.close();self.open_db()

    def tearDown(self):
        self.engine.close();self.store.close();self.tmp.cleanup()

    def add(self, provider, model='gpt-6-astra'):
        return self.store.upsert_target({'provider_id':provider,'provider_name':provider,
            'model':model,'expected_model':'gpt-6-astra'})['id']

    def finish(self, signal, source='automatic', key=None):
        self.stamp += 5
        run = self.store.begin_run(key or self.key,source,self.stamp-2,self.context)
        self.store.mark_running(run['id'])
        if signal in ('failed','insufficient','interrupted'):
            self.store.finish_run(run['id'],signal,finished_at=self.stamp)
        else:
            score = {'prediction':'gpt-6-astra' if signal=='consistent' else 'gpt-5.6-luna',
                     'used_outputs':3,'probability':.89 if signal=='uncertain' else .99,
                     'bank_version':self.scorer.provenance}
            if signal=='rejected':score['decision']='reject'
            self.store.finish_run(run['id'],'complete',score,finished_at=self.stamp)

    def view(self,key=None):
        return next(t for t in self.engine.snapshot()['targets'] if t['id']==(key or self.key))

    def check_due(self,minutes,streak=0):
        row=self.view()
        self.assertEqual(row['interval_minutes'],minutes)
        self.assertEqual(row['adaptive_status']['accelerated'],minutes==5)
        self.assertEqual(row['adaptive_status']['streak'],streak)
        due=self.stamp+minutes*60
        self.assertEqual(row['next_at'],due)
        self.started.clear();self.engine.tick(due-.01)
        self.assertFalse(self.started)
        self.engine.tick(due)
        self.assertEqual(self.started,[(self.key,'automatic')])

    def test_exact_cadence_recovery_and_sustained_event(self):
        for signal in ['consistent','uncertain','rejected','insufficient','failed']:
            self.finish(signal);self.check_due(30)
        self.finish('mismatch');self.check_due(5)
        self.assertFalse(self.store.events())
        self.finish('mismatch');self.check_due(5)
        for n in (1,2):
            self.finish('consistent');self.check_due(5,n)
            self.assertEqual(self.store.events()[0]['kind'],'mismatch')
        self.finish('consistent');self.check_due(30)
        self.assertEqual(self.store.events()[0]['kind'],'recovery')
        self.finish('mismatch');self.check_due(5)

    def test_partial_or_failed_round_breaks_streak_without_ending_fast_mode(self):
        self.finish('mismatch')
        for signal in ['uncertain','rejected','failed','interrupted','insufficient','mismatch']:
            self.finish('consistent');self.check_due(5,1)
            self.finish(signal);self.check_due(5)

    def test_routes_and_manual_samples_cannot_change_other_timers(self):
        self.finish('mismatch','manual');self.assertEqual(self.view()['interval_minutes'],30)
        self.finish('mismatch');self.finish('consistent');due=self.view()['next_at']
        for source in ('manual','temporary','import'):
            self.finish('consistent',source)
            self.assertEqual(self.view()['adaptive_status']['streak'],1)
            self.assertEqual(self.view()['next_at'],due)
        other=self.add('p','other');chat=self.add('chat')
        self.finish('mismatch',key=chat)
        self.assertEqual(self.view(other)['interval_minutes'],30)
        self.assertIsNone(self.view(chat)['adaptive_status'])
        self.assertEqual(self.view(chat)['next_at'],self.stamp+3600)

    def test_restart_pause_and_crash(self):
        self.finish('mismatch');self.finish('consistent');self.restart();self.check_due(5,1)
        self.engine.set_settings({'auto_enabled':False});self.assertIsNone(self.view()['next_at'])
        self.engine.set_settings({'auto_enabled':True});self.check_due(5,1)
        running=self.store.begin_run(self.key,'automatic',self.stamp+1,self.context)
        self.store.mark_running(running['id']);self.restart()
        row=self.view();self.assertEqual(row['adaptive_status']['streak'],0)
        self.assertEqual(row['next_at'],row['latest']['recovered_at']+300)

    def test_edit_or_pause_during_queue_cannot_bill_early_or_erase_progress(self):
        del self.engine.start
        self.stamp=time.time()-400
        self.finish('mismatch');self.finish('consistent');self.finish('consistent')
        blocker=self.add('chat');self.engine.set_settings({'parallel_targets':1})
        self.adapter.gate.clear()
        try:
            self.engine.start(blocker);until(lambda:self.adapter.active==1)
            self.engine.tick();self.assertEqual(self.view()['active_run']['state'],'queued')
            self.engine.set_settings({'auto_enabled':False})
            self.assertEqual(self.view()['adaptive_status']['streak'],2)
            self.engine.set_settings({'auto_enabled':True});self.engine.tick()
            self.assertEqual(self.view()['active_run']['state'],'queued')
            self.engine.set_settings({'provider_schedules':{'p':{'interval_minutes':60}}})
            self.assertIsNone(self.view()['active_run'])
            self.assertEqual(self.view()['attempt_count'],3)
            self.assertEqual(self.view()['next_at'],self.stamp+3600)
        finally:self.adapter.gate.set()
        until(lambda:not self.engine.futures)
        self.assertEqual(self.adapter.calls,3)

    def test_restart_with_unsent_queue_preserves_last_real_round(self):
        self.finish('mismatch');self.finish('consistent')
        self.store.begin_run(self.key,'automatic',self.stamp+1,self.context);self.restart()
        self.check_due(5,1)
        self.assertEqual(self.view()['attempt_count'],2)

    def test_new_comparison_does_not_inherit_acceleration(self):
        self.finish('mismatch');self.finish('consistent');self.scorer.provenance={'commit':'v2'}
        self.check_due(30);self.finish('consistent');self.check_due(30)
        self.finish('mismatch');self.context={'protocol':'chat'};self.check_due(30)
        self.finish('mismatch');self.check_due(5)
        self.store.upsert_target({**self.store.get_target(self.key),'effort':'low'});self.check_due(30)

    def test_settings_and_automation_reconcile_existing_streak(self):
        self.finish('mismatch');self.finish('consistent')
        self.policies['p']['interval_minutes']=40
        self.engine.set_settings({'provider_schedules':self.policies});self.check_due(5,1)
        self.policies['p']['adaptive']['recovery_count']=1
        self.engine.set_settings({'provider_schedules':self.policies});self.check_due(40)
        self.finish('mismatch');self.check_due(5)
        self.store.save_automation([self.key],[],{'provider_schedules':{'p':{'interval_minutes':40}}})
        self.assertIsNone(self.view()['adaptive_status'])
        self.engine.set_settings({'provider_schedules':self.policies});self.check_due(40)
