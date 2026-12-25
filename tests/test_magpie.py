import json,tempfile,threading,unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from monitor.magpie import Magpie,bootstrap_magpie
from monitor.aimami import TransportError
from monitor.store import Store
from monitor.engine import Engine
from test_engine import FakeScorer

class Handler(BaseHTTPRequestHandler):
    received=[];incomplete=False;available=True
    def log_message(self,*args):pass
    def do_GET(self):
        self.send_response(200);self.end_headers()
        models=[{'id':'oneapi-res/gpt-6-astra','display_name':'Astra','magpie_label':'Astra · 测试渠道','owned_by':'oneapi-res','native_endpoints':['/v1/responses'],'reasoning_levels':['low','high','xhigh']},
                {'id':'oneapi-res/gpt-6.1-sol','owned_by':'oneapi-res','native_endpoints':['/v1/responses']},
                {'id':'oneapi/gpt-6-astra','owned_by':'oneapi','native_endpoints':['/v1/messages'],'reasoning_levels':['low','high']},
                {'id':'oneapi-com/gpt-6-astra','native_endpoints':['/v1/chat/completions'],'reasoning_levels':['low','high','xhigh']},
                {'id':'auto/gpt-6-astra','owned_by':'oneapi','reasoning_levels':['low','high']},
                {'id':'unknown/test','native_endpoints':['/other']},
                {'id':'unnamed/test'}]
        self.wfile.write(json.dumps({'data':models if Handler.available else []}).encode())
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Handler.received.append((self.path,body))
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
        if self.path=='/v1/messages':
            events=[{'type':'content_block_delta','delta':{'type':'text_delta','text':'4,8,15'}},
                {'type':'message_delta','delta':{'stop_reason':'max_tokens' if Handler.incomplete else 'end_turn'},'usage':{'output_tokens':5}},
                {'type':'message_stop'}]
        elif self.path=='/v1/chat/completions':
            events=[{'choices':[{'index':0,'delta':{'content':'4,8,15'},'finish_reason':'length' if Handler.incomplete else 'stop'}]},'[DONE]']
        else:
            events=[{'type':'response.incomplete' if Handler.incomplete else 'response.completed','response':{'output':[{'type':'message','content':[{'type':'output_text','text':'4,8,15'}]}],'usage':{'output_tokens':5}}}]
        for event in events:self.wfile.write(('data: '+(event if isinstance(event,str) else json.dumps(event))+'\n\n').encode())

class MagpieTests(unittest.TestCase):
    def setUp(self):
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        Handler.received=[];Handler.incomplete=False;Handler.available=True
        self.adapter=Magpie(port=self.server.server_port)
        self.target={'provider_id':'magpie:oneapi-res','model':'gpt-6-astra','effort':'xhigh'}
    def tearDown(self):self.server.shutdown();self.server.server_close()
    def test_responses_uses_exact_configured_route_and_no_aimami_prefix(self):
        self.assertEqual(self.adapter.request(self.target,'test')['text'],'4,8,15')
        path,body=Handler.received[0]
        self.assertEqual(path,'/v1/responses');self.assertEqual(body['model'],'oneapi-res/gpt-6-astra')
        self.assertEqual(body['reasoning']['effort'],'xhigh')
    def test_missing_route_does_not_fall_back_or_send_request(self):
        Handler.available=False
        with self.assertRaises(TransportError):self.adapter.request(self.target,'test')
        self.assertEqual(Handler.received,[])
    def test_incomplete_stream_cannot_pass_as_valid_probe(self):
        Handler.incomplete=True
        with self.assertRaises(TransportError):self.adapter.request(self.target,'test')
    def test_catalog_lists_supported_protocols_and_marks_auto_as_dynamic(self):
        catalog=self.adapter.catalog()
        self.assertEqual([p['id'] for p in catalog['providers']],['magpie:oneapi-res','magpie:oneapi','magpie:oneapi-com','magpie:auto'])
        self.assertTrue(catalog['providers'][-1]['dynamic'])
        self.assertEqual(catalog['providers'][-1]['models'][0]['protocol'],'chat')
        self.assertTrue(catalog['router_ready'])
        self.assertEqual(catalog['providers'][0]['name'],'测试渠道')
    def test_saved_plan_cannot_be_extended_by_late_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.db',{'gpt-6-astra'})
            try:
                chosen=store.upsert_target({'provider_id':'magpie:oneapi','provider_name':'One','model':'gpt-6-astra'})
                store.save_automation([chosen['id']],[],{})
                bootstrap_magpie(store,self.adapter)
                self.assertEqual([t['id'] for t in store.targets() if t['auto_enabled']],[chosen['id']])
            finally:store.close()
    def test_messages_chat_and_auto_keep_exact_route_and_supported_effort(self):
        for provider,endpoint in [('oneapi','/v1/messages'),('oneapi-com','/v1/chat/completions'),('auto','/v1/chat/completions')]:
            with self.subTest(provider=provider):
                result=self.adapter.request({**self.target,'provider_id':'magpie:'+provider},'test')
                self.assertEqual(result['text'],'4,8,15')
                path,body=Handler.received[-1]
                self.assertEqual(path,endpoint);self.assertEqual(body['model'],provider+'/gpt-6-astra')
                self.assertEqual(body['messages'],[{'role':'user','content':'test'}])
                if provider=='oneapi':self.assertEqual(body['thinking']['budget_tokens'],4096)
                if provider=='oneapi-com':self.assertEqual(body['reasoning_effort'],'xhigh')
                if provider=='auto':self.assertEqual(body['reasoning_effort'],'high')
    def test_actual_effort_is_recorded_and_frozen_context_rejects_catalog_drift(self):
        target={**self.target,'provider_id':'magpie:oneapi'}
        context=self.adapter.probe_context(target)
        self.assertEqual(context,{'protocol':'messages','requested_effort':'xhigh','effective_effort':'high'})
        result=self.adapter.request({**target,'_probe_context':context},'test')
        self.assertEqual(result['request_context'],context)
        with self.assertRaises(TransportError):
            self.adapter.request({**target,'_probe_context':{**context,'effective_effort':'low'}},'test')
        self.assertEqual(len(Handler.received),1)
    def test_migration_keeps_old_history_separate_and_runs_once(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.db',{'gpt-6-astra'})
            try:
                old=store.upsert_target({'provider_id':'aimami_old','provider_name':'OneApi百度','model':'gpt-6-astra'})
                run=store.begin_run(old['id'],'manual');store.finish_run(run['id'],'failed')
                bootstrap_magpie(store,self.adapter)
                self.assertFalse(store.get_target(old['id'])['enabled'])
                self.assertEqual(len(store.history(old['id'])),1)
                self.assertEqual(len([t for t in store.targets() if t['enabled']]),2)
                new=store.get_target('magpie:oneapi-res::gpt-6-astra')
                store.upsert_target({**new,'enabled':False})
                bootstrap_magpie(store,self.adapter)
                self.assertFalse(store.get_target(new['id'])['enabled'])
                self.assertEqual(len(store.targets()),3)
            finally:store.close()
    def test_late_magpie_start_discovers_targets_without_monitor_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.db',{'gpt-6-astra'});engine=Engine(store,self.adapter,FakeScorer())
            try:
                store.set_settings({'auto_enabled':False});Handler.available=False
                bootstrap_magpie(store,self.adapter);self.assertEqual(store.targets(),[])
                Handler.available=True;self.adapter.cached_at=0
                engine.tick()
                self.assertEqual(len(store.targets()),2);self.assertEqual(Handler.received,[])
            finally:engine.close();store.close()
    def test_partial_catalog_later_completes_migration_without_reenabling_paused_target(self):
        class Catalog:
            models=['gpt-6-astra']
            def catalog(self):return {'providers':[{'id':'magpie:oneapi-res','name':'oneapi-res','models':[{'model':m} for m in self.models]}]}
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.db',{'gpt-6-astra'});adapter=Catalog()
            try:
                bootstrap_magpie(store,adapter)
                first=store.targets()[0];store.upsert_target({**first,'enabled':False})
                adapter.models.append('gpt-6.1-sol');bootstrap_magpie(store,adapter)
                self.assertEqual(len(store.targets()),2)
                self.assertFalse(store.get_target(first['id'])['enabled'])
                self.assertTrue(store.settings()['magpie_migrated'])
            finally:store.close()

if __name__=='__main__':unittest.main()
