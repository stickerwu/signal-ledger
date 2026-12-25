import json,sqlite3,subprocess,sys,tempfile,time,unittest
from pathlib import Path

class InstanceTests(unittest.TestCase):
    def test_second_process_cannot_unlock_the_first_process_jobs(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            args=[sys.executable,'-X','utf8',str(root/'run.py'),'--port','0','--data-dir',folder,'--adapter','aimami','--aimami-home',folder+'/missing']
            first=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));second=None
            db=None
            try:
                deadline=time.monotonic()+8
                while not (Path(folder)/'runtime.json').exists() and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue((Path(folder)/'runtime.json').exists())
                db=sqlite3.connect(Path(folder)/'monitor.sqlite')
                db.execute("INSERT INTO targets(id,provider_id,provider_name,model,expected_model,enabled,effort,created_at) VALUES ('t','p','P','m','m',0,'xhigh',1)")
                db.execute("INSERT INTO runs(id,target_id,source,state,started_at) VALUES ('active','t','manual','running',1)");db.commit()
                second=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                try:second.wait(timeout=2)
                except subprocess.TimeoutExpired:pass
                self.assertEqual(db.execute("SELECT state FROM runs WHERE id='active'").fetchone()[0],'running')
                self.assertEqual(second.poll(),1)
            finally:
                if db is not None:db.close()
                for process in [second,first]:
                    if process is not None:
                        if process.poll() is None:process.terminate()
                        process.wait(timeout=5)

if __name__=='__main__':unittest.main()
