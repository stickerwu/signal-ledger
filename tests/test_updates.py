import copy,json,tempfile,unittest,io
from types import SimpleNamespace
from unittest.mock import patch
from subprocess import run as real_process_run
from pathlib import Path
from monitor.scoring import Scorer,ROOT
from monitor.updates import BankUpdater

class UpdateTests(unittest.TestCase):
    def test_desktop_without_git_reads_only_a_valid_main_revision(self):
        from monitor.updates import github_main
        with patch('monitor.updates.subprocess.run',side_effect=FileNotFoundError()), \
             patch('monitor.updates.urllib.request.urlopen',side_effect=[io.BytesIO(b'a'*40),io.BytesIO(b'not-a-revision')]) as read:
            self.assertEqual(github_main('example/ledger'),'a'*40)
            self.assertEqual(read.call_args.args[0].full_url,'https://api.github.com/repos/example/ledger/commits/main')
            with self.assertRaises(ValueError):github_main('example/ledger')

    def test_remote_version_probe_works_when_git_v2_is_rejected(self):
        scorer=Scorer();up=BankUpdater(scorer,Path(self.enterContext(tempfile.TemporaryDirectory())))
        commit='a'*40
        def run(args,**kwargs):
            if args[0]!='git':return real_process_run(args,**kwargs)
            if 'protocol.version=0' not in args:return SimpleNamespace(returncode=128,stdout='',stderr='could not read Username')
            return SimpleNamespace(returncode=0,stdout=commit+'\trefs/heads/main\n',stderr='')
        def read(req,**kwargs):
            if req.full_url.endswith('fingerprint-core.js'):
                content=(ROOT/'vendor/fingerprint-core-v6.mjs').read_bytes()
            elif req.full_url.endswith('challenge-browser.js'):
                content=(ROOT/'vendor/challenges-v6.mjs').read_bytes()
            else:
                content=json.dumps(scorer.bank).encode()
            return io.BytesIO(content)
        with patch('monitor.updates.subprocess.run',side_effect=run),patch('monitor.updates.urllib.request.urlopen',side_effect=read):
            result=up.check()
        self.assertEqual(result['state'],'current');self.assertEqual(result['upstream_commit'],commit)
    def test_remote_auth_failure_reports_update_scope_without_raw_stderr(self):
        up=BankUpdater(Scorer(),Path(self.enterContext(tempfile.TemporaryDirectory())))
        with patch('monitor.updates.subprocess.run',return_value=SimpleNamespace(returncode=128,stdout='',stderr='could not read Username private-diagnostic')):
            result=up.check()
        self.assertIn('鉴权',result['message']);self.assertIn('当前指纹库继续可用',result['message']);self.assertNotIn('private-diagnostic',result['message'])
    def test_valid_data_activates_persists_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            scorer=Scorer(Path(folder));up=BankUpdater(scorer,Path(folder))
            old=scorer.provenance['commit'];bank=copy.deepcopy(scorer.bank);bank['built_at']='new'
            up.fetch=lambda:(bank,{'commit':'a'*40},up.local_core(bank))
            self.assertEqual(up.check()['state'],'updated');self.assertEqual(Scorer(Path(folder)).provenance['commit'],'a'*40)
            up.rollback();self.assertEqual(scorer.provenance['commit'],old)
    def test_invalid_bank_or_algorithm_change_keeps_current_version(self):
        with tempfile.TemporaryDirectory() as folder:
            scorer=Scorer(Path(folder));up=BankUpdater(scorer,Path(folder));old=scorer.provenance.copy()
            up.fetch=lambda:({'models':[]},{'commit':'b'*40},b'incompatible')
            self.assertEqual(up.check()['state'],'error');self.assertEqual(scorer.provenance,old)
    def test_failed_activation_does_not_replace_previous_version(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        scorer=Scorer(folder);up=BankUpdater(scorer,folder)
        initial=scorer.provenance['commit']
        for commit in ['a'*40,'b'*40]:
            bank={**scorer.bank,'built_at':commit}
            up.fetch=lambda:(bank,{'commit':commit},up.local_core())
            if commit.startswith('a'):self.assertEqual(up.check()['state'],'updated')
            else:
                write=up._write
                def blocked(name,value):
                    if name=='active':raise OSError('simulated active-file write failure')
                    write(name,value)
                with patch.object(up,'_write',side_effect=blocked):
                    self.assertEqual(up.check()['state'],'error')
        restarted=Scorer(folder);self.assertEqual(restarted.provenance['commit'],'a'*40)
        self.assertTrue(BankUpdater(restarted,folder).snapshot()['rollback_available'])
        BankUpdater(restarted,folder).rollback()
        self.assertEqual(Scorer(folder).provenance['commit'],initial)
    def test_score_records_version_and_uses_frozen_bank(self):
        scorer=Scorer();fixture=json.loads((ROOT/'tests/fixtures/fingerprint.json').read_text())
        result=scorer.score(fixture['outputs'])
        self.assertEqual(result['bank_version']['commit'],scorer.provenance['commit'])
        self.assertEqual(result['prediction'],fixture['prediction'])
