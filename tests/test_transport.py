import json,socket,tempfile,threading,unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from monitor.aimami import Aimami,TransportError
from monitor.scoring import Scorer

class Handler(BaseHTTPRequestHandler):
    incomplete=False;received=None
    def log_message(self,*args):pass
    def do_POST(self):
        Handler.received=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Connection','close');self.end_headers()
        events=[{'type':'response.output_text.delta','delta':'1,2,3'}]
        events.append({'type':'response.incomplete','response':{'incomplete_details':{'reason':'max_output_tokens'}}} if Handler.incomplete else {'type':'response.completed','response':{'model':'reported','usage':{'output_tokens':3},'output':[{'type':'message','content':[{'type':'output_text','text':'1,2,3'}]}]}})
        for e in events:self.wfile.write(('data: '+json.dumps(e)+'\n\n').encode())

class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.home=Path(self.temp.name);(self.home/'codexmate/relay').mkdir(parents=True)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.state={'providers':[{'id':'p','name':'OneAPI','apiKey':'DO-NOT-EXPOSE','extraHeaders':'PRIVATE','models':[{'model':'gpt-6-astra'}]}], 'activeByIde':{'codex':['p']},'codexRouterEnabled':True,'proxy':{'running':True,'port':self.server.server_port}}
        self.save();Handler.incomplete=False
        self.adapter=Aimami(self.home);self.target={'provider_id':'p','model':'gpt-6-astra','effort':'xhigh'}
    def save(self):(self.home/'codexmate/relay/state.json').write_text(json.dumps(self.state),encoding='utf-8')
    def tearDown(self):self.server.shutdown();self.server.server_close();self.temp.cleanup()
    def test_catalog_never_exposes_credentials_or_private_headers(self):
        text=json.dumps(self.adapter.catalog())
        self.assertNotIn('DO-NOT-EXPOSE',text);self.assertNotIn('PRIVATE',text)
    def test_stale_running_flag_does_not_claim_a_closed_proxy_is_ready(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0));unused=probe.getsockname()[1]
        self.state['proxy']['port']=unused;self.save()
        self.assertFalse(self.adapter.catalog()['router_ready'])
    def test_stream_is_sent_to_selected_provider_and_final_text_extracted(self):
        result=self.adapter.request(self.target,'a prompt')
        self.assertEqual(result['text'],'1,2,3');self.assertEqual(Handler.received['model'],'p::gpt-6-astra')
    def test_inactive_provider_fails_without_fallback(self):
        self.state['activeByIde']['codex']=[];self.save()
        with self.assertRaises(TransportError):self.adapter.request(self.target,'a prompt')
    def test_incomplete_generation_is_not_a_valid_probe(self):
        Handler.incomplete=True
        with self.assertRaises(TransportError):self.adapter.request(self.target,'a prompt')
    def test_original_scorer_matches_saved_real_output(self):
        path=Path(__file__).parents[1]/'tests/fixtures/fingerprint.json'
        fixture=json.loads(path.read_text('utf-8'))
        result=Scorer().score(fixture['outputs'])
        self.assertEqual(result['prediction'],fixture['prediction'])
        self.assertAlmostEqual(result['probability'],0.9992010961338267,places=10)

if __name__=='__main__':unittest.main()
