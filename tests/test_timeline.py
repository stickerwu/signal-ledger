import tempfile,time,unittest
from pathlib import Path
from monitor.store import Store

class TimelineTests(unittest.TestCase):
    def test_changes_preserve_gaps_and_do_not_cross_configuration_revisions(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'db',{'gpt-6-astra','gpt-5.6-luna'})
            try:
                t=store.upsert_target({'provider_id':'p','provider_name':'P','model':'gpt-6-astra'})
                stamp=time.time()-1000
                for i,(candidate,state,prob) in enumerate([('gpt-6-astra','complete',.99),('', 'failed',0),('gpt-5.6-luna','complete',.98),('gpt-6-astra','complete',.55),('gpt-5.6-luna','complete',.99)]):
                    run=store.begin_run(t['id'],'manual',stamp+i*60)
                    store.finish_run(run['id'],state,{'prediction':candidate,'probability':prob,'used_outputs':3} if candidate else None,finished_at=stamp+i*60+10)
                store.upsert_target({**t,'effort':'high'})
                run=store.begin_run(t['id'],'manual',stamp+300)
                store.finish_run(run['id'],'complete',{'prediction':'gpt-6-astra','probability':.99,'used_outputs':3},finished_at=stamp+310)
                timeline=store.timeline(t['id'],7)
                self.assertEqual(len(timeline['observations']),6)
                self.assertEqual(len(timeline['changes']),1)
                change=timeline['changes'][0]
                self.assertEqual(change['from_model'],'gpt-6-astra');self.assertEqual(change['to_model'],'gpt-5.6-luna')
                self.assertEqual(change['gap_count'],1)
                self.assertEqual(timeline['summary']['failed'],1)
                self.assertEqual(timeline['summary']['uncertain'],1)
            finally:store.close()

if __name__=='__main__':unittest.main()
