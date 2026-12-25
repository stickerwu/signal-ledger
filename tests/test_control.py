import errno,io,json,os,socket,tempfile,threading,unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
import control,run
from monitor.process_identity import identity


class PortSelectionTests(unittest.TestCase):
    def test_reserved_default_uses_backup_but_explicit_port_does_not(self):
        blocked=PermissionError(errno.EACCES,'reserved')
        second=object()
        with patch.object(run,'DashboardServer',side_effect=[blocked,second]) as bind:
            self.assertIs(run.bind_dashboard(None,None),second)
            self.assertEqual([c.args[0] for c in bind.call_args_list],
                             [('127.0.0.1',7861),('127.0.0.1',8861)])
        with patch.object(run,'DashboardServer',side_effect=blocked) as bind:
            with self.assertRaises(PermissionError):run.bind_dashboard(None,7861)
            bind.assert_called_once_with(('127.0.0.1',7861),None)

    def test_occupied_ports_fall_back_without_taking_ownership(self):
        with socket.socket() as first,socket.socket() as second:
            for listener in (first,second):
                listener.bind(('127.0.0.1',0));listener.listen()
            ports=(first.getsockname()[1],second.getsockname()[1])
            with patch.object(run,'DEFAULT_PORTS',ports),run.bind_dashboard(None,None) as server:
                self.assertNotIn(server.server_port,(*ports,0))
                self.assertEqual(server.server_address[0],'127.0.0.1')
                # SO_ACCEPTCONN is not readable on Darwin. Check that both
                # original listeners still receive connections on their ports.
                for listener in (first,second):
                    listener.settimeout(2)
                    with socket.create_connection(listener.getsockname(),timeout=2) as client:
                        accepted,address=listener.accept()
                        with accepted:self.assertEqual(address,client.getsockname())

    def test_loopback_startup_never_waits_for_reverse_dns(self):
        with patch.object(socket,'getfqdn',side_effect=AssertionError('Unexpected DNS lookup')):
            with run.bind_dashboard(None,0) as server:
                self.assertEqual((server.server_name,server.server_port),server.server_address)

    def test_os_selected_port_skips_the_magpie_plugin(self):
        reserved=MagicMock(server_port=8761)
        usable=MagicMock(server_port=9123)
        with patch.object(run,'DEFAULT_PORTS',()),patch.object(run,'DashboardServer',side_effect=[reserved,usable]):
            self.assertIs(run.bind_dashboard(None,None),usable)
            reserved.server_close.assert_called_once()

    def test_unrelated_bind_failure_is_not_hidden(self):
        with patch.object(run,'DashboardServer',side_effect=OSError(errno.EMFILE,'resource limit')) as bind:
            with self.assertRaises(OSError) as raised:run.bind_dashboard(None,None)
            self.assertEqual(raised.exception.errno,errno.EMFILE)
            self.assertEqual(bind.call_count,1)


class StartupTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        # Match control.ROOT even when TEMP uses a symlink or a Windows 8.3 alias.
        self.root=Path(folder.name).resolve();(self.root/'data').mkdir()
        self.enterContext(patch.object(control,'ROOT',self.root))
        self.spawn=self.enterContext(patch.object(control.subprocess,'Popen'))
        self.enterContext(patch.object(control.shutil,'which',return_value='node'))
        self.output=self.enterContext(redirect_stdout(io.StringIO()))

    def publish(self,port,**overrides):
        runtime={'port':port,'pid':os.getpid(),'project_id':control.PROJECT_ID,
                 'entrypoint':str(self.root/'run.py')}
        if os.name=='nt':runtime['process_identity']=identity(os.getpid())
        (self.root/'data/runtime.json').write_text(json.dumps({**runtime,**overrides}),encoding='utf8')

    def test_default_reopens_verified_instance_and_explicit_conflict_fails(self):
        with run.bind_dashboard(SimpleNamespace(store=None),0) as server:
            t=threading.Thread(target=server.serve_forever,args=(.02,),daemon=True);t.start()
            try:
                self.publish(server.server_port)
                control.start()
                self.assertEqual(self.output.getvalue().strip(),f'http://127.0.0.1:{server.server_port}')
                with self.assertRaisesRegex(RuntimeError,'already running'):control.start(1)
                self.spawn.assert_not_called()
            finally:server.shutdown();t.join(timeout=2)

    def test_slow_scoring_self_check_is_not_reported_as_a_failed_launch(self):
        self.spawn.return_value.poll.return_value=None
        with patch.object(control,'running_port',side_effect=[None]*60+[8861]),patch.object(control.time,'sleep'):
            control.start()
        self.assertEqual(self.output.getvalue().strip(),'http://127.0.0.1:8861')
    def test_stale_record_and_foreign_health_cannot_supply_start_address(self):
        self.publish(8888,project_id='foreign')
        with patch.object(control,'health') as check:
            self.assertIsNone(control.running_port());check.assert_not_called()
            self.publish(8888)
            check.side_effect=RuntimeError('Port belongs to another application or project')
            self.assertIsNone(control.running_port())

    def test_launcher_uses_actual_published_port_and_only_forwards_explicit_port(self):
        for requested in (None,9060):
            with self.subTest(port=requested),patch.object(control,'health',return_value=True):
                expected=requested or 49001
                self.spawn.side_effect=lambda *a,**kw:self.publish(expected)
                control.start(requested)
                args=self.spawn.call_args.args[0]
                if requested is None:self.assertNotIn('--port',args)
                else:self.assertEqual(args[-2:],['--port',str(requested)])
                self.assertEqual(self.output.getvalue().splitlines()[-1],f'http://127.0.0.1:{expected}')
                (self.root/'data/runtime.json').unlink()
