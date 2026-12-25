import http.client
import json
import os
import secrets
import socket
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from monitor.aimami import TransportError
from monitor.engine import Engine
from monitor.providers import ProviderRouter, _TLSProbeSocket
from monitor.server import MonitorServer
from monitor.store import Store
from test_engine import FakeAdapter, FakeScorer, until


class OfflineMagpie(FakeAdapter):
    port = 3425

    def close(self):
        pass

    def catalog(self):
        return {'providers': [], 'router_ready': False, 'error': 'offline'}

    def sync_targets(self, store):
        pass


class StreamHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        service = self.server
        if self.path.endswith('/messages'):
            authorized = self.headers['x-api-key'] == service.key and self.headers['anthropic-version'] == '2023-06-01'
            events = [{'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '1,' * 400}},
                      {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}}, {'type': 'message_stop'}]
        else:
            authorized = self.headers['Authorization'] == ('Bearer ' + service.key if service.key else None)
            if self.path.endswith('/responses'):
                events = [{'type': 'response.completed', 'response': {'output': [
                    {'type': 'message', 'content': [{'type': 'output_text', 'text': '1,' * 400}]}]}}]
            else:
                events = [{'choices': [{'delta': {'content': '1,' * 400}, 'finish_reason': 'stop'}]}]
        service.seen.append((self.path, body['model'], authorized))
        if service.redirect:
            self.send_response(307)
            self.send_header('Location', '/unexpected')
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        if getattr(service, 'stalled', None) is not None:
            self.wfile.write(b': stream open\n\n')
            service.stalled.set()
            service.release.wait(10)
            return
        if service.echo:
            events = [{'choices': [{'delta': {'content': service.key}, 'finish_reason': 'stop'}]}]
        for event in events:
            self.wfile.write(('data: ' + json.dumps(event) + '\n\n').encode())


class ProviderTests(unittest.TestCase):
    def start_server(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.path/'monitor.sqlite', FakeScorer.candidates)
        self.addCleanup(self.store.close)
        self.magpie = OfflineMagpie()
        self.router = ProviderRouter(self.magpie, self.path)
        self.engine = Engine(self.store, self.router, FakeScorer())
        self.addCleanup(self.engine.close)
        self.service = ThreadingHTTPServer(('127.0.0.1', 0), StreamHandler)
        self.service.key = secrets.token_urlsafe(24)
        self.service.redirect = self.service.echo = False
        self.service.seen = []
        port = self.start_server(self.service)
        self.model = 'gpt-6-astra'
        self.config = {'name': '本地供应商', 'base_url': f'http://127.0.0.1:{port}/proxy/',
                       'protocol': 'responses', 'models': [self.model], 'api_key': self.service.key}
        self.server = MonitorServer(('127.0.0.1', 0), self.engine)
        self.port = self.start_server(self.server)

    def api(self, path='/api/providers', body=None, status=200, authorized=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            headers = {'Content-Type':'application/json'}
            if authorized:
                headers['X-Monitor-Token'] = self.server.token
            if body is None:
                connection.request('GET', path, headers=headers)
            else:
                connection.request('POST', path, json.dumps(body), headers)
            response = connection.getresponse()
            data = response.read()
            self.assertFalse(self.service.key and self.service.key.encode() in data)
            self.assertEqual(response.status, status)
            return json.loads(data)
        finally:
            connection.close()

    def add(self, **changes):
        self.assertTrue(self.api(body={**self.config, **changes})['ok'])
        return self.api()['providers'][-1]['id']

    def test_read_write_catalog_restart_and_no_secret_in_run_export(self):
        self.api(status=403, authorized=False)
        self.api(body=self.config, status=403, authorized=False)
        self.assertEqual(self.api(), {'providers': [], 'magpie_ready': False, 'magpie_port': 3425})
        key = self.add()
        self.assertTrue(key.startswith('custom:'))
        settings = self.api()['providers'][0]
        self.assertEqual(set(settings), {'id','name','base_url','models','protocol','has_key'})
        self.assertTrue(settings['has_key'])
        self.assertEqual(self.service.seen, [])
        file = self.path/'providers.local.json'
        if os.name == 'nt':
            self.assertFalse(self.service.key.encode() in file.read_bytes())
        else:
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.engine.adapter = ProviderRouter(self.magpie, self.path)
        status = self.api('/api/state')
        self.assertTrue(status['catalog']['router_ready'])
        self.assertFalse(status['catalog']['magpie_ready'])
        self.assertFalse(status['targets'])
        target = self.store.target_id(key, self.model)
        run = self.api('/api/run', {'target_id':'temporary','target_ids':[target]}, 202)['started'][0]
        until(lambda:self.store.run_detail(run['id'])['finished_at'])
        self.assertEqual(self.store.run_detail(run['id'])['state'], 'complete')
        self.assertEqual(self.service.seen, [('/proxy/v1/responses', self.model, True)] * 3)
        self.assertFalse(self.store.get_target(target)['auto_enabled'])
        self.api('/api/export')
        self.api('/api/providers/delete', {'id':key})
        self.assertFalse(self.api()['providers'])
        self.assertEqual(len(self.api('/api/export')['runs']), 1)
        self.assertFalse(self.api('/api/catalog')['router_ready'])
        self.assertEqual(self.magpie.calls, 0)

    def test_protocols_key_retention_versioned_context_and_no_redirect(self):
        key = self.add()
        target = {'provider_id': key, 'model': self.model, 'effort': 'high'}
        first = self.router.probe_context(target)
        for protocol, suffix in [('chat', 'chat/completions'), ('messages', 'messages')]:
            self.api(body={**self.config,'base_url':self.config['base_url']+'v1/', 'id':key,
                           'protocol':protocol, 'api_key':''})
            self.router.request(target, 'sample')
            self.assertEqual(self.service.seen[-1], ('/proxy/v1/'+suffix, self.model, True))
        self.api(body={**self.config,'id':key,'base_url':'https://example.test/v1','api_key':''},status=400)
        self.api(body={**self.config,'id':key,'base_url':self.config['base_url']+'different'})
        self.assertNotEqual(self.router.probe_context(target), first)
        with self.assertRaises(TransportError):
            self.router.request({**target,'_probe_context':first}, 'sample')
        self.service.redirect = True
        with self.assertRaisesRegex(TransportError, '307'):
            self.router.request(target,'sample')
        self.assertEqual(len(self.service.seen), 3)
        self.service.redirect = False
        self.api(body={**self.config,'id':key,'protocol':'chat'})
        self.service.echo = True
        with self.assertRaises(TransportError):
            self.router.request(target,'sample')

    def test_user_added_unkeyed_local_model_and_magpie_are_routed_separately(self):
        self.service.key = ''
        key = self.add(api_key='',models=['org/gpt-6-astra'])
        self.assertFalse(self.api()['providers'][0]['has_key'])
        self.magpie.catalog=lambda:{'providers':[{'id':'magpie:one','models':[]}],'router_ready':True}
        self.assertEqual([p['id'] for p in self.api('/api/catalog')['providers']],['magpie:one',key])
        self.router.request({'provider_id':'magpie:one','model':'x'},'sample')
        self.router.request({'provider_id':key,'model':'org/gpt-6-astra'},'sample')
        self.assertEqual(self.magpie.calls, 1)
        self.assertEqual(self.service.seen,[('/proxy/v1/responses','org/gpt-6-astra',True)])

    def test_provider_removal_and_connection_edit_blocked_during_auto_and_active_runs(self):
        key = self.add()
        target = self.store.target_id(key, self.model)
        self.api('/api/automation', {'target_ids':[target]})
        for stage in ('scheduled','queued','running'):
            if stage == 'queued':
                self.api('/api/automation', {'target_ids':[]})
                run = self.store.begin_run(target,'manual')
            if stage == 'running':
                self.store.mark_running(run['id'])
            self.api('/api/providers/delete',{'id':key},409)
            self.api(body={**self.config,'id':key,'protocol':'chat'},status=409)
            self.assertEqual(self.api()['providers'][0]['protocol'],'responses')
        self.store.finish_run(run['id'],'failed')
        self.api('/api/providers/delete',{'id':key})
        self.assertFalse(self.api()['providers'])

    def test_selected_custom_route_runs_automatically_with_magpie_offline(self):
        key = self.add()
        target = self.store.target_id(key,self.model)
        self.api('/api/automation', {'target_ids':[target],'provider_schedules':{
            key:{'interval_minutes':30,'adaptive':{'alert_minutes':5,'recovery_count':3}}}})
        self.engine.tick()
        until(lambda:self.store.targets()[0]['latest'])
        view = self.api('/api/state')['targets'][0]
        self.assertTrue(view['auto_scheduled'])
        self.assertEqual(view['latest']['source'],'automatic')
        self.assertEqual(view['latest']['state'],'complete')
        self.assertEqual(view['interval_minutes'],5)
        self.assertEqual(len(self.service.seen),3)
        self.assertEqual(self.magpie.calls,0)

    def test_shutdown_interrupts_a_stalled_temporary_stream_without_more_probes(self):
        key = self.add()
        target = self.store.target_id(key, self.model)
        self.service.stalled = threading.Event()
        self.service.release = threading.Event()
        self.addCleanup(self.service.release.set)
        run = self.api('/api/run', {'target_id':'temporary','target_ids':[target]}, 202)['started'][0]
        self.assertTrue(self.service.stalled.wait(3))
        # Let the HTTP/1.0 client release its connection and block on the response stream.
        self.assertFalse(self.service.release.wait(.15))
        self.engine.stop_event.set()
        self.router.close()
        closing = threading.Thread(target=self.engine.close)
        closing.start()
        try:
            closing.join(2)
            self.assertFalse(closing.is_alive(), 'shutdown waited for an unfinished supplier response')
            self.assertEqual(self.store.run_detail(run['id'])['state'], 'interrupted')
            self.assertEqual(len(self.service.seen), 1)
        finally:
            self.service.release.set()
            closing.join(3)

    def test_cancellation_preserves_tls_read_and_does_not_need_a_server_certificate(self):
        tls = ssl.create_default_context()
        tls.sslsocket_class = _TLSProbeSocket
        client, peer = socket.socketpair()
        self.addCleanup(peer.close)
        self.addCleanup(client.close)
        with tls.wrap_socket(client,server_hostname='localhost',do_handshake_on_connect=False) as stream:
            stream.stop = self.router.closed
            # The timeout must be retried inside recv_into, before HTTP's buffered reader sees it.
            with patch.object(ssl.SSLSocket,'read',side_effect=[TimeoutError(),4]) as decrypted:
                self.assertEqual(stream.recv_into(bytearray(4)),4)
                self.router.close()
                with self.assertRaises(OSError):
                    stream.recv_into(bytearray(4))
                self.assertEqual(decrypted.call_count,2)

    def test_invalid_public_input_does_not_make_connections(self):
        for invalid in ['http://example.test','ftp://example.test','https://example.test/path?x=1',
                        'https://name:password@example.test','https://example.test/#frag',
                        'http://localhost.example.test', 'https://example.test:99999', 'https://host/a/../b']:
            self.api(body={**self.config,'base_url':invalid},status=400)
        for invalid in [{'models':[]},{'models':'bad'},{'models':['x::y']},{'api_key':'a\nb'},
                        {'protocol':'other'},{'name':''},{'unknown':'bad'}]:
            self.api(body={**self.config,**invalid},status=400)
        self.assertEqual(self.service.seen, [])
        self.assertFalse(self.api()['providers'])

    def test_failed_persistence_keeps_old_config_in_memory_and_on_disk(self):
        key = self.add()
        with patch('monitor.providers.os.replace',side_effect=OSError()):
            self.api(body={**self.config,'name':'renamed','id':key},status=500)
        self.assertEqual(self.api()['providers'][0]['name'], self.config['name'])
        self.engine.adapter = ProviderRouter(self.magpie,self.path)
        self.assertEqual(self.api()['providers'][0]['name'], self.config['name'])

    def test_unreadable_private_file_does_not_disable_magpie_or_overwrite_data(self):
        file = self.path/'providers.local.json'
        file.write_text('[',encoding='utf-8')
        self.magpie.catalog=lambda:{'providers':[{'id':'magpie:one','models':[]}],'router_ready':True}
        self.engine.adapter=ProviderRouter(self.magpie,self.path)
        self.assertTrue(self.api('/api/catalog')['magpie_ready'])
        self.api(status=500)
        self.api(body=self.config,status=500)
        self.assertEqual(file.read_text(encoding='utf-8'),'[')

    def test_one_character_placeholder_key_for_local_compatible_gateway(self):
        # Local servers sometimes accept a one-character placeholder.
        config={**self.config,'api_key':'x', 'models':['x-large']}
        self.assertTrue(self.api(body=config)['ok'])

    def test_no_credentials_or_undeclared_providers_reachable_from_public_metadata(self):
        key = self.add()
        self.api(body={**self.config,'id':key,'name':self.service.key},status=400)
        self.api(body={**self.config,'id':key,'models':[self.service.key]},status=400)
        self.api(body={**self.config,'id':'magpie:one'},status=404)
        self.api('/api/providers/delete',{'id':'magpie:one'},404)
        self.api('/api/providers/delete',{'id':key},403,authorized=False)
        self.assertEqual(self.api()['providers'][0]['id'],key)
        self.assertEqual(self.service.seen, [])
