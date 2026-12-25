import json,tempfile,unittest
from pathlib import Path
from monitor.store import Store
from monitor.bootstrap import bootstrap
from test_engine import FakeScorer

class Catalog:
    def catalog(self):return {'providers':[{'id':'p','name':'OneApi百度','active':True,'models':[{'model':'gpt-6-astra'},{'model':'gpt-6.1-sol'}]},{'id':'other','name':'Other','active':True,'models':[{'model':'gpt-6-astra'}]}]}

class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'db',FakeScorer.candidates)
        self.seed=Path(self.temp.name)/'seed.json'
    def tearDown(self):self.store.close();self.temp.cleanup()
    def test_bootstrap_only_enables_oneapi_targets(self):
        bootstrap(self.store,Catalog(),self.seed)
        self.assertEqual(len(self.store.targets()),2);self.assertEqual({t['provider_id'] for t in self.store.targets()},{'p'})
    def test_import_is_idempotent_preserves_time_and_skips_different_provider(self):
        self.seed.write_text(json.dumps({'provider_id':'p','runs':[{'model':'gpt-6-astra','key':'real','started_at':100,'finished_at':120,'result':{'prediction':'gpt-5.6-luna','probability':.99,'used_outputs':3},'probes':[]}]}),encoding='utf-8')
        bootstrap(self.store,Catalog(),self.seed);bootstrap(self.store,Catalog(),self.seed)
        target=next(t for t in self.store.targets() if t['model']=='gpt-6-astra')
        self.assertEqual(target['attempt_count'],1);self.assertEqual(target['last_success']['finished_at'],120)
        data=json.loads(self.seed.read_text());data['provider_id']='other';data['runs'][0]['key']='different';self.seed.write_text(json.dumps(data))
        bootstrap(self.store,Catalog(),self.seed);self.assertEqual(self.store.targets()[0]['attempt_count'],1)

if __name__=='__main__':unittest.main()
