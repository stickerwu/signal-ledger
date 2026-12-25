import http.client,json,tempfile,threading,time,unittest
from types import SimpleNamespace
from pathlib import Path
from monitor.store import Store
from monitor.engine import Engine
from monitor.server import MonitorServer
from test_engine import FakeAdapter,FakeScorer

class HttpTests(unittest.TestCase):
    def test_temporary_batch_requires_live_explicit_routes_and_preserves_plan(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.engine.adapter.catalog=lambda:{'providers':[
            {'id':'magpie:keep','name':'keep','active':True,'models':[{'model':'gpt-6-astra','efforts':['high'],'protocol':'responses'}]},
            {'id':'magpie:temp','name':'temp','active':True,'models':[{'model':'gpt-5.6-luna','efforts':['high'],'protocol':'responses'}]},
        ]}
        saved=self.store.upsert_target({'provider_id':'magpie:keep','provider_name':'keep','model':'gpt-6-astra','auto_enabled':True})
        self.store.set_settings({'provider_schedules':{'magpie:keep':{'auto_enabled':True,'interval_minutes':30}}})
        self.engine.adapter.gate.clear()
        status,data=self.request('/api/run','POST',headers,{'target_id':'temporary','target_ids':['magpie:temp::gpt-5.6-luna']})
        self.assertEqual(status,202,data)
        payload=json.loads(data);self.assertEqual(len(payload['started']),1);self.assertEqual(payload['skipped'],[])
        temporary=self.store.get_target('magpie:temp::gpt-5.6-luna')
        self.assertTrue(temporary['enabled']);self.assertFalse(temporary['auto_enabled'])
        self.assertTrue(self.store.get_target(saved['id'])['auto_enabled'])
        run_id=payload['started'][0]['id'];self.assertEqual(self.store.run_detail(run_id)['source'],'temporary')
        status,_=self.request('/api/run','POST',headers,{'target_id':'temporary','target_ids':['magpie:temp::gpt-5.6-luna']})
        self.assertEqual(status,202);self.assertEqual(json.loads(_),{'started':[],'skipped':['magpie:temp::gpt-5.6-luna']})
        self.engine.adapter.gate.set()
        deadline=time.monotonic()+5
        while time.monotonic()<deadline and self.store.run_detail(run_id)['state'] in {'queued','running'}:time.sleep(.01)
        self.assertEqual(self.store.run_detail(run_id)['source'],'temporary')
        self.assertEqual(self.store.history('magpie:temp::gpt-5.6-luna')[0]['source'],'temporary')

    def test_temporary_detection_does_not_reenable_a_paused_auto_target(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':True,'models':[{'model':'gpt-6-astra','protocol':'responses'}]}]}
        target=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra','enabled':False,'auto_enabled':True})
        status,data=self.request('/api/run','POST',headers,{'target_id':'temporary','target_ids':[target['id']]})
        self.assertEqual(status,202)
        run=json.loads(data)['started'][0]['id']
        from test_engine import until
        until(lambda:self.store.run_detail(run)['finished_at'])
        self.assertEqual(self.store.run_detail(run)['state'],'complete')
        self.assertEqual(self.store.get_target(target['id']),target)
        self.assertFalse(self.engine.snapshot()['targets'][0]['auto_scheduled'])

    def test_temporary_batch_rejects_stale_catalog_without_creating_targets(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'magpie:temp','name':'temp','active':True,'models':[{'model':'gpt-5.6-luna','protocol':'responses'}]}]}
        for body in ({'target_id':'temporary'}, {'target_id':'temporary','target_ids':['magpie:missing::gpt-6-astra']}, {'target_id':'temporary','target_ids':['magpie:temp::gpt-5.6-luna']*2}):
            status,_=self.request('/api/run','POST',headers,body)
            self.assertIn(status,(400,409))
        self.assertEqual(self.store.targets(),[])

    def test_manual_batch_cannot_expand_beyond_confirmed_plan(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.store.set_settings({'auto_enabled':False,'provider_schedules':{'off':{'auto_enabled':False}}})
        for provider in ('chosen','off','manual','offline'):
            self.store.upsert_target({'provider_id':provider,'provider_name':provider,'model':'astra','auto_enabled':provider!='manual'})
        self.engine.adapter.catalog=lambda:{'providers':[{'id':p,'active':True,'models':[{'model':'astra'}]} for p in ('chosen','off','manual')]}
        for ids in (['manual::astra'],['chosen::astra','off::astra'],[],['chosen::astra']*2):
            status,_=self.request('/api/run','POST',headers,{'target_id':'plan','target_ids':ids})
            self.assertIn(status,(400,409))
        self.assertEqual(self.engine.adapter.calls,0)
        self.engine.adapter.gate.clear()
        try:
            status,data=self.request('/api/run','POST',headers,{'target_id':'plan','target_ids':['chosen::astra']})
            self.assertEqual(status,202)
            self.assertEqual([r['target_id'] for r in json.loads(data)['started']],['chosen::astra'])
            status,data=self.request('/api/run','POST',headers,{'target_id':'plan','target_ids':['chosen::astra']})
            self.assertEqual(status,202)
            self.assertEqual(json.loads(data),{'started':[],'skipped':['chosen::astra']})
            self.assertEqual(self.request('/api/run','POST',headers,{'target_id':'all'})[0],409)
        finally:self.engine.adapter.gate.set()
        self.assertEqual(self.request('/api/run','POST',headers,{'target_id':'manual::astra'})[0],202)
    def test_stale_page_cannot_enable_or_overwrite_a_different_plan(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.store.set_settings({'auto_enabled':False})
        for model in ('a','b'):self.store.upsert_target({'provider_id':'p','provider_name':'P','model':model})
        for path,body in [('/api/settings',{'auto_enabled':True}),('/api/automation',{'target_ids':[]})]:
            status,_=self.request(path,'POST',headers,{**body,'expected_plan':['p::a']})
            self.assertEqual(status,409)
            self.assertFalse(self.store.settings()['auto_enabled'])
            self.assertEqual(len([t for t in self.store.targets() if t['auto_enabled']]),2)
        self.assertEqual(self.request('/api/settings','POST',headers,{'auto_enabled':True,'expected_plan':['p::b','p::a']})[0],200)
    def test_schedule_conflict_blocks_both_saves_even_with_identical_selection(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        old={'p':{'interval_minutes':30,'adaptive':{'alert_minutes':5,'recovery_count':3}}}
        current={'p':{'interval_minutes':30,'adaptive':{'alert_minutes':5,'recovery_count':4}}}
        self.store.set_settings({'provider_schedules':current})
        before=self.store.settings()
        for path,body in [('/api/settings',{'auto_enabled':False}),('/api/automation',{'target_ids':[]})]:
            for guard in ({},{'expected_plan':[t['id']]}):
                status,_=self.request(path,'POST',headers,{**body,**guard,'expected_schedules':old})
                self.assertEqual(status,409)
            self.assertEqual(self.request(path,'POST',headers,{**body,'expected_schedules':[]})[0],400)
            self.assertEqual(self.store.settings(),before)
            self.assertTrue(self.store.get_target(t['id'])['auto_enabled'])

    def test_concurrent_schedule_writes_allow_only_one_revision(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':True,'models':[{'model':t['model']}]}]}
        plans={'settings':{'p':{'interval_minutes':60}},
               'automation':{'p':{'interval_minutes':30,'adaptive':{'alert_minutes':5,'recovery_count':3}}}}
        gate=threading.Barrier(2);statuses={}
        def save(key):
            body={'expected_schedules':{},'expected_plan':[t['id']],'provider_schedules':plans[key]}
            if key=='automation':body['target_ids']=[t['id']]
            gate.wait(timeout=3)
            statuses[key]=self.request('/api/'+key,'POST',headers,body)[0]
        workers=[threading.Thread(target=save,args=(key,)) for key in plans]
        for worker in workers:worker.start()
        for worker in workers:worker.join(5)
        self.assertCountEqual(statuses.values(),[200,409])
        winner=next(key for key,status in statuses.items() if status==200)
        self.assertEqual(self.store.settings()['provider_schedules'],plans[winner])

    def test_adaptive_schedule_validation_is_atomic_on_both_routes(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        before=self.store.settings()
        policy={'alert_minutes':5,'recovery_count':3}
        invalid=[{'adaptive':policy},{'adaptive':policy,'interval_minutes':None},
                 {'adaptive':policy,'interval_minutes':5},{'adaptive':policy,'interval_minutes':1441},
                 {'adaptive':policy,'interval_minutes':30.0}]
        invalid.extend({'interval_minutes':30,'adaptive':v} for v in [False,[],{},
            {'alert_minutes':5},{'recovery_count':3},{**policy,'unknown':1},
            *({**policy,'alert_minutes':m} for m in [True,4,30,31,5.0,'5']),
            *({**policy,'recovery_count':n} for n in [True,0,21,3.0,'3'])])
        for path,body in [('/api/settings',{'auto_enabled':False}),('/api/automation',{'target_ids':[]})]:
            for config in invalid:
                with self.subTest(path=path,config=config):
                    status,_=self.request(path,'POST',headers,{**body,'provider_schedules':{'p':config}})
                    self.assertEqual(status,400)
            self.assertEqual(self.store.settings(),before)
            self.assertTrue(self.store.get_target(t['id'])['auto_enabled'])
        self.assertEqual(self.engine.adapter.calls,0)

    def test_adaptive_schedules_survive_legacy_saves_and_switch_back_explicitly(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':True,'models':[{'model':'gpt-6-astra','efforts':[]}]}]}
        archived={'auto_enabled':False,'interval_minutes':60}
        self.store.set_settings({'provider_schedules':{'archived':archived}})
        routes=[('/api/automation',{'target_ids':['p::gpt-6-astra']}),('/api/settings',{})]
        for path,body in routes:
            for normal,alert,recovery in [(6,5,1),(1440,1439,20),(30,5,3)]:
                supplied={'interval_minutes':normal,'adaptive':{'alert_minutes':alert,'recovery_count':recovery}}
                saved=self.store.settings()['provider_schedules']
                status,data=self.request(path,'POST',headers,{**body,'expected_schedules':saved,'provider_schedules':{'p':supplied}})
                self.assertEqual(status,200,data)
                self.assertEqual(json.loads(data)['provider_schedules']['p']['adaptive'],supplied['adaptive'])
            # Old clients know nothing about adaptive schedules. Updating a switch
            # must not disable the policy or drop other offline providers.
            status,data=self.request(path,'POST',headers,{**body,'provider_schedules':{'p':{'auto_enabled':False,'interval_minutes':30}}})
            self.assertEqual(status,200,data)
            self.assertEqual(json.loads(data)['provider_schedules'],{'archived':archived,'p':{**supplied,'auto_enabled':False}})
            old_page={**body,'provider_schedules':{'p':{'auto_enabled':True,'interval_minutes':15}}}
            self.assertEqual(self.request(path,'POST',headers,old_page)[0],409)
            self.assertEqual(self.store.settings()['provider_schedules'],json.loads(data)['provider_schedules'])
            status,data=self.request(path,'POST',headers,{**body,'provider_schedules':{'p':{'adaptive':None,'interval_minutes':60}}})
            self.assertEqual(status,200,data)
            result=json.loads(data)['provider_schedules']
            self.assertIsNone(result['p'].get('adaptive'));self.assertEqual(result['p']['interval_minutes'],60)
            self.assertFalse(result['p']['auto_enabled']);self.assertEqual(result['archived'],archived)

    def test_settings_validates_prospective_plan_only_when_starting_auto(self):
        self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        self.store.set_settings({'auto_enabled':False,'provider_schedules':{'p':{'auto_enabled':False}}})
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        status,_=self.request('/api/settings','POST',headers,{'auto_enabled':True,'provider_schedules':{'p':{'auto_enabled':True}}})
        self.assertEqual(status,200)
        self.request('/api/automation','POST',headers,{'target_ids':[]})
        status,_=self.request('/api/settings','POST',headers,{'auto_enabled':True,'interval_minutes':47})
        self.assertEqual(status,200)
        self.assertEqual(self.store.settings()['interval_minutes'],47)
    def test_target_edit_cannot_restore_stale_automatic_selection(self):
        entered=threading.Event();release=threading.Event()
        class Candidates(set):
            def __contains__(self,key):
                entered.set();release.wait(3)
                return super().__contains__(key)
        self.engine.scorer.candidates=Candidates({'gpt-6-astra','gpt-5.6-luna'})
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        results={}
        edit=threading.Thread(target=lambda:results.update(edit=self.request('/api/targets/'+t['id'],'POST',headers,{'expected_model':'gpt-5.6-luna'})))
        plan=threading.Thread(target=lambda:results.update(plan=self.request('/api/automation','POST',headers,{'target_ids':[]})))
        try:
            edit.start();self.assertTrue(entered.wait(2));plan.start()
            plan.join(.15)
        finally:
            release.set();edit.join(3)
            if plan.ident:plan.join(3)
        self.assertEqual(results['edit'][0],200);self.assertEqual(results['plan'][0],200)
        self.assertFalse(self.store.get_target(t['id'])['auto_enabled'])
    def test_automation_selection_is_independent_and_atomic(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':True,'models':[
            {'model':'gpt-6-astra','efforts':['high'],'protocol':'responses'},
            {'model':'gpt-5.6-luna','efforts':[],'protocol':'chat'}]}]}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        self.store.set_settings({'auto_enabled':False,'parallel_targets':4})
        payload={'target_ids':['p::gpt-5.6-luna'],'provider_schedules':{'p':{'auto_enabled':True,'interval_minutes':27}}}
        status,data=self.request('/api/automation','POST',headers,payload)
        self.assertEqual(status,200,data)
        self.assertFalse(self.store.get_target(t['id'])['auto_enabled'])
        self.assertTrue(self.store.get_target(t['id'])['enabled'])
        self.assertEqual(self.store.get_target(t['id'])['config_revision'],1)
        self.assertTrue(self.store.get_target('p::gpt-5.6-luna')['auto_enabled'])
        self.assertFalse(self.store.settings()['auto_enabled'])
        self.assertEqual(self.store.settings()['parallel_targets'],4)
        before=self.store.settings().copy()
        for ids in [['p::missing'],['p::gpt-6-astra',42],['p::gpt-6-astra']*2]:
            status,_=self.request('/api/automation','POST',headers,{**payload,'target_ids':ids})
            self.assertEqual(status,400)
            self.assertEqual(self.store.settings(),before)
            self.assertFalse(self.store.get_target(t['id'])['auto_enabled'])
        status,_=self.request('/api/automation','POST',headers,{'target_ids':[]})
        self.assertEqual(status,200)
        self.assertFalse(any(t['auto_enabled'] for t in self.store.targets()))
        self.assertEqual(self.request('/api/settings','POST',headers,{'auto_enabled':True})[0],400)
    def test_unavailable_routes_cannot_be_selected(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':False,'models':[{'model':'gpt-6-astra'}]}]}
        self.assertEqual(self.request('/api/automation','POST',headers,{'target_ids':[t['id']]})[0],400)
    def test_new_routes_get_supported_effort_and_enrolled_bank_without_touching_existing(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.store.set_settings({'auto_enabled':False})
        self.engine.scorers['lm-detector']=SimpleNamespace(
            candidates={'gpt-6-astra','gemini-4-carbon'},aliases={'gpt-6.1-sol':'gpt-6-astra'},
            model_labels={'gemini-4-carbon':'Gemini 4 Carbon'})
        self.engine.adapter.catalog=lambda:{'providers':[{'id':'p','name':'P','active':True,'models':[
            {'model':'gpt-6.1-sol','efforts':['low','high']},
            {'model':'Gemini 4 Carbon','efforts':['low','medium','high']},
            {'model':'unknown','efforts':[]},
        ]}]}
        for model,expected in [('gpt-6.1-sol','gpt-6.1-sol'),('Gemini 4 Carbon','gemini-4-carbon'),('unknown','unknown')]:
            status,data=self.request('/api/targets','POST',headers,{'provider_id':'p','model':model})
            self.assertEqual(status,201)
            row=json.loads(data)
            self.assertFalse(row['auto_enabled'],'adding a target outside the plan must not schedule probes')
            self.assertEqual(row['fingerprint_source'],'lm-detector')
            self.assertEqual(row['expected_model'],expected)
            if model!='unknown':self.assertEqual(row['effort'],'high')
        first=self.store.get_target('p::gpt-6.1-sol')
        self.store.upsert_target({**first,'enabled':False})
        self.assertEqual(self.request('/api/targets','POST',headers,{'provider_id':'p','model':'gpt-6.1-sol'})[0],409)
        self.assertFalse(self.store.get_target(first['id'])['enabled'])
        self.assertFalse(self.store.settings()['auto_enabled']);self.assertEqual(self.engine.adapter.calls,0)
    def test_parallel_setting_is_bounded_and_persisted(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        for bad in [0,9,True,2.5,'4']:
            self.assertEqual(self.request('/api/settings','POST',headers,{'parallel_targets':bad})[0],400)
        status,data=self.request('/api/settings','POST',headers,{'parallel_targets':4})
        self.assertEqual(status,200);self.assertEqual(json.loads(data)['parallel_targets'],4)
        self.assertEqual(self.store.settings()['parallel_targets'],4)
    def test_independent_bank_auto_switches_and_manual_check(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        self.assertEqual(self.request('/api/settings','POST',headers,{'bank_auto':{'lm-detector':0}})[0],400)
        self.request('/api/settings','POST',headers,{'bank_auto':{'modeltrace':False}})
        self.request('/api/settings','POST',headers,{'bank_auto':{'lm-detector':False}})
        self.assertEqual(self.store.settings()['bank_auto'],{'modeltrace':False,'lm-detector':False})
        primary,secondary=threading.Event(),threading.Event()
        self.engine.updaters={'modeltrace':SimpleNamespace(check=primary.set,close=lambda:None),
            'lm-detector':SimpleNamespace(check=secondary.set,close=lambda:None)}
        self.assertEqual(self.request('/api/bank/check','POST',headers,{'source':'lm-detector'})[0],202)
        self.assertTrue(secondary.wait(1));self.assertFalse(primary.is_set())
        self.assertEqual(self.request('/api/bank/check','POST',headers,{'source':'unknown'})[0],400)
    def test_target_uses_its_selected_banks_candidates(self):
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        t=self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6.1-sol'})
        self.engine.scorers['lm-detector']=SimpleNamespace(candidates={'gemini-4-carbon'},provenance={'commit':'secondary'})
        path='/api/targets/'+t['id']
        self.assertEqual(self.request(path,'POST',headers,{'expected_model':'gemini-4-carbon'})[0],400)
        status,body=self.request(path,'POST',headers,{'fingerprint_source':'lm-detector','expected_model':'gemini-4-carbon'})
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)['fingerprint_source'],'lm-detector')
        self.assertEqual(self.store.get_target(t['id'])['config_revision'],2)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'db',FakeScorer.candidates)
        self.engine=Engine(self.store,FakeAdapter(),FakeScorer());self.server=MonitorServer(('127.0.0.1',0),self.engine)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.engine.close();self.store.close();self.temp.cleanup()
    def request(self,path,method='GET',headers=None,body=None):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        c.request(method,path,body=json.dumps(body) if body is not None else None,headers=headers or {})
        r=c.getresponse();data=r.read();c.close();return r.status,data
    def test_api_requires_page_token(self):
        self.assertEqual(self.request('/api/state')[0],403)
        self.assertEqual(self.request('/api/state',headers={'X-Monitor-Token':self.server.token})[0],200)
    def test_external_origin_cannot_trigger_a_probe_even_with_a_token(self):
        status,_=self.request('/api/run','POST',{'Origin':'https://evil.test','Content-Type':'application/json','X-Monitor-Token':self.server.token},{'target_id':'all'})
        self.assertEqual(status,403)
    def test_host_rebinding_and_file_traversal_are_rejected(self):
        self.assertEqual(self.request('/api/state',headers={'Host':'evil.test','X-Monitor-Token':self.server.token})[0],403)
        self.assertEqual(self.request('/../monitor/store.py')[0],404)
    def test_non_json_mutations_are_rejected(self):
        status,_=self.request('/api/settings','POST',{'X-Monitor-Token':self.server.token},{'auto_enabled':False})
        self.assertEqual(status,415)
    def test_channel_schedule_validation_and_persistence(self):
        self.store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
        headers={'Content-Type':'application/json','X-Monitor-Token':self.server.token}
        for schedules in [[],{'unknown':{}},{'p':{'auto_enabled':1}},{'p':{'interval_minutes':True}},{'p':{'interval_minutes':4}},{'p':{'interval_minutes':1441}},{'p':{'secret':'x'}}]:
            status,_=self.request('/api/settings','POST',headers,{'provider_schedules':schedules,'auto_enabled':False})
            self.assertEqual(status,400);self.assertTrue(self.store.settings()['auto_enabled'])
        schedules={'p':{'auto_enabled':False,'interval_minutes':27}}
        status,data=self.request('/api/settings','POST',headers,{'provider_schedules':schedules})
        self.assertEqual(status,200);self.assertEqual(json.loads(data)['provider_schedules'],schedules)
        self.assertEqual(json.loads(self.store.db.execute("SELECT value FROM settings WHERE key='provider_schedules'").fetchone()[0]),schedules)
        self.request('/api/settings','POST',headers,{'interval_minutes':60})
        self.assertEqual(self.store.settings()['provider_schedules'],schedules)
        self.assertEqual(self.store.get_target('p::gpt-6-astra')['config_revision'],1)

if __name__=='__main__':unittest.main()
