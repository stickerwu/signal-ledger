"""Offline end-to-end tests for the desktop host and scoring runtime."""
import http.client
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from monitor.lm_detector import LMScorer
from monitor.scoring import Scorer


ROOT = Path(__file__).resolve().parents[1]


class LocalCatalog(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        if self.path != '/v1/models':
            self.send_error(404)
            return
        models = [{'id':'oneapi-res/' + model, 'native_endpoints':['/v1/responses']}
                  for model in ('gpt-6-astra', 'gpt-6.1-sol')]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'data':models}).encode())

    def do_POST(self):
        self.server.calls += 1
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(b': stream open\n\n')
        self.server.in_flight.set()
        self.server.release.wait(15)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name) / '用户 数据'
        self.data.mkdir()
        # Keep the automatic bank updater offline without changing detection settings.
        for prefix in ('bank', 'lm-bank'):
            (self.data/(prefix+'-update-status.json')).write_text(
                json.dumps({'state':'current', 'last_checked':time.time()}), encoding='utf-8')
        self.gateway = ThreadingHTTPServer(('127.0.0.1',0), LocalCatalog)
        self.gateway.calls = 0
        self.gateway.in_flight = threading.Event()
        self.gateway.release = threading.Event()
        self.addCleanup(self.gateway.server_close)
        self.addCleanup(self.gateway.shutdown)
        self.addCleanup(self.gateway.release.set)
        threading.Thread(target=self.gateway.serve_forever, args=(.03,), daemon=True).start()
        self.command = [sys.executable, str(ROOT/'run.py'), '--desktop', '--port', '0',
                        '--magpie-port', str(self.gateway.server_port), '--data-dir', str(self.data)]

    def start(self):
        self.proc = subprocess.Popen(self.command, cwd=self.data, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def cleanup(proc=self.proc):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            proc.stdin.close();proc.stdout.close();proc.stderr.close()
        self.addCleanup(cleanup)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(self.proc.stdout.readline()), daemon=True).start()
        try:
            line = lines.get(timeout=15).strip()
        except queue.Empty:
            files = sorted(f.name for f in self.data.iterdir())
            self.fail(f'Desktop service did not report readiness: status={self.proc.poll()}, profile files={files}')
        self.assertRegex(line, rb'^SIGNAL_LEDGER_READY=\d+$')
        self.port = int(line.split(b'=')[1])
        self.assertNotIn(self.port, (0, self.gateway.server_port, 8761))
        self.assertEqual(self.call('/health')['service'], 'modeltrace-local')
        html = self.call('/')
        self.token = re.search(b'name="monitor-token" content="([^"]+)"', html)[1].decode()

    def call(self, path, body=None, expected=None):
        conn = http.client.HTTPConnection('127.0.0.1',self.port,timeout=4)
        try:
            headers = {'Content-Type':'application/json'}
            if path.startswith('/api/'):
                headers['X-Monitor-Token'] = self.token
            conn.request('GET' if body is None else 'POST', path,
                         body=None if body is None else json.dumps(body), headers=headers)
            response = conn.getresponse()
            self.assertEqual(response.status, expected or (200 if path!='/api/run' else 202))
            return response.read() if path=='/' else json.load(response)
        finally:
            conn.close()

    def stop(self, line=None):
        if line:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        else:
            self.proc.stdin.close()
        self.assertEqual(self.proc.wait(timeout=6), 0)
        self.assertEqual(self.proc.stdout.read(), b'')
        self.assertFalse((self.data/'runtime.json').exists())

    def prepare_update(self, number):
        self.proc.stdin.write(f'PREPARE_UPDATE {number}\n'.encode())
        self.proc.stdin.flush()
        replies = queue.Queue()
        threading.Thread(target=lambda: replies.put(self.proc.stdout.readline()), daemon=True).start()
        return replies.get(timeout=4).strip()

    def test_preparing_update_blocks_all_new_probes_without_editing_the_plan(self):
        self.start()
        key='magpie:oneapi-res::gpt-6-astra'
        self.call('/api/automation',{'target_ids':[key]})
        self.assertEqual(self.prepare_update(952), b'SIGNAL_LEDGER_UPDATE=952:READY')
        self.call('/api/run',{'target_id':key},expected=409)
        self.call('/api/run',{'target_id':'temporary','target_ids':[key]},expected=409)
        self.assertFalse(self.call('/api/state')['settings']['auto_enabled'])
        self.stop()
        self.assertEqual(self.gateway.calls,0)

    def test_no_desktop_defaults_or_duplicate_workers_and_explicit_plan_persists(self):
        self.start()
        state = self.call('/api/state')
        self.assertEqual(state['targets'], [])
        self.assertFalse(state['settings']['auto_enabled'])
        self.assertTrue(state['settings']['magpie_migrated'])
        self.assertTrue(state['catalog']['router_ready'])
        duplicate = subprocess.run(self.command, cwd=self.data, capture_output=True, input=b'', timeout=10)
        self.assertEqual(duplicate.returncode, 1)
        self.assertEqual(duplicate.stdout, b'')
        self.assertIn(b'already in use',duplicate.stderr)
        key = 'magpie:oneapi-res::gpt-6-astra'
        self.call('/api/automation',{'target_ids':[key]})
        self.stop(b'quit\n')
        self.start()
        state = self.call('/api/state')
        self.assertEqual([t['id'] for t in state['targets']], [key])
        self.assertFalse(state['settings']['auto_enabled'])
        self.stop()
        self.assertEqual(self.gateway.calls,0)

    def test_eof_interrupts_stalled_probe_and_records_shutdown(self):
        self.start()
        self.call('/api/automation',{'target_ids':['magpie:oneapi-res::gpt-6-astra']})
        self.assertFalse(self.call('/api/state')['targets'][0]['auto_scheduled'])
        self.call('/api/settings',{'auto_enabled':True})
        self.assertTrue(self.gateway.in_flight.wait(12))
        run = self.call('/api/state')['targets'][0]['active_run']
        self.assertEqual(run['source'],'automatic')
        self.assertEqual(self.prepare_update(2), b'SIGNAL_LEDGER_UPDATE=2:BUSY')
        self.assertEqual(self.call('/api/state')['targets'][0]['active_run']['id'],run['id'])
        self.stop()
        self.start()
        self.assertTrue(self.call('/api/state')['targets'][0]['auto_scheduled'])
        self.assertEqual(self.call('/api/runs/'+run['id'])['state'],'interrupted')
        self.stop()
        self.assertEqual(self.gateway.calls,1)

    def test_invalid_runtime_fails_before_started_signal(self):
        for node in ('relative-node', str(self.data/'missing-node')):
            proc = subprocess.run(self.command, env={**os.environ,'SIGNAL_LEDGER_NODE':node},
                                  capture_output=True,input=b'',timeout=8)
            self.assertEqual(proc.returncode,1)
            self.assertEqual(proc.stdout,b'')
            self.assertIn(b'SIGNAL_LEDGER_NODE', proc.stderr)
            self.assertFalse((self.data/'monitor.sqlite').exists())


class RuntimeTests(unittest.TestCase):
    def test_both_protocols_run_without_system_node_on_path(self):
        node = shutil.which('node')
        self.assertIsNotNone(node)
        with patch.dict(os.environ,{'SIGNAL_LEDGER_NODE':str(Path(node).resolve()),'PATH':''}):
            self.assertEqual(len(Scorer().challenges()),3)
            self.assertEqual(len(LMScorer().challenges()),3)
