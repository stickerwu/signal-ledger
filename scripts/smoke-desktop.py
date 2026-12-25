"""Offline end-to-end check of the two prepared native sidecars."""
import http.client
import json
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from desktop_paths import ROOT, binary, host_triple

sys.path.insert(0, str(ROOT))
from monitor.lm_detector import bundle


def seed_test_banks(data):
    # An active bank is accepted only after its JS engine passes the offline
    # fixture. Marker versions distinguish success from a silent seed fallback.
    vendor = ROOT / 'vendor'
    lm = vendor / 'lm-detector'
    bank = json.loads((vendor / 'unified_bank.json').read_bytes())
    detector = bundle(json.loads((lm / 'bank.json').read_bytes()), (lm / 'shared_detector.bin').read_bytes())
    for prefix, folder, payload in [('bank', vendor, bank), ('lm-bank', lm, detector)]:
        version = json.loads((folder / 'provenance.json').read_bytes())
        version['commit'] = 'smoke-' + prefix
        (data / f'{prefix}-active.json').write_text(json.dumps({'bank':payload, 'provenance':version}), 'utf-8')
        # Suppress the initial daily GitHub check without changing user settings.
        (data / f'{prefix}-update-status.json').write_text(json.dumps({'state':'current', 'last_checked':time.time()}), 'utf-8')


def check_assets(page, get):
    # The component styles are also concatenated into dashboard.css.
    for asset in ('/assets/dashboard.css', '/assets/beui.js'):
        if asset.encode('ascii') not in page:
            raise RuntimeError(f'Dashboard does not reference {asset}')
    styles = {}
    for asset in ('/assets/dashboard.css', '/app.js', '/assets/beui.js', '/assets/beui.css'):
        content = get(asset).strip()
        if not content:
            raise RuntimeError(f'Empty asset: {asset}')
        if asset.endswith('.css'):
            styles[asset] = content.replace(b'\r\n', b'\n')
    if styles['/assets/beui.css'] not in styles['/assets/dashboard.css']:
        raise RuntimeError('Packaged dashboard.css is missing the current BeUI styles.')


def check_page(port):
    def get(path, token=None):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=12)
        try:
            connection.request('GET', path, headers={'X-Monitor-Token':token} if token else {})
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f'{path} returned {response.status}.')
            return response.read()
        finally:
            connection.close()

    if json.loads(get('/health'))['service'] != 'modeltrace-local':
        raise RuntimeError('Unexpected dashboard service.')
    page = get('/')
    token = re.search(rb'name="monitor-token" content="([a-zA-Z0-9_-]+)"', page)
    if not token or b'__PAGE_TOKEN__' in page:
        raise RuntimeError('Missing desktop dashboard bootstrap metadata.')
    check_assets(page, get)
    state = json.loads(get('/api/state', token[1].decode('ascii')))
    if state['targets'] or state['running_count'] or state['settings']['auto_enabled'] or state['catalog']['router_ready']:
        raise RuntimeError('Expected an isolated, empty offline dashboard.')
    for name, prefix in [('modeltrace','bank'), ('lm-detector','lm-bank')]:
        bank = state['banks'][name]
        if not bank['models'] or bank['commit'] != 'smoke-' + prefix:
            raise RuntimeError(f'{name} failed the packaged offline scoring self-test.')


def main():
    triple = host_triple()
    service, node = binary('service', triple), binary('node', triple)
    if not service.is_file() or not node.is_file():
        raise SystemExit('Run prepare-desktop.py before the smoke test.')
    with tempfile.TemporaryDirectory(prefix='ledger-smoke-') as temp, socket.socket() as gateway:
        data = Path(temp) / '独立 测试'
        data.mkdir()
        seed_test_banks(data)
        # Hold a non-listening port for the whole run. This cannot route a model request.
        gateway.bind(('127.0.0.1', 0))
        command = [service, '--desktop', '--port', '0', '--data-dir', data,
                   '--magpie-port', str(gateway.getsockname()[1])]
        passthrough = ('SYSTEMROOT','WINDIR','USERPROFILE','HOME','TEMP','TMP','TMPDIR','LANG','LC_ALL')
        env = {k:os.environ[k] for k in passthrough if k in os.environ}
        # Require the bundled Node executable even on machines with Node on PATH.
        env.update(PATH=temp, SIGNAL_LEDGER_NODE=str(node), PYTHONUTF8='1')
        with subprocess.Popen(command, cwd=temp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
            try:
                ready = queue.Queue(maxsize=1)
                threading.Thread(target=lambda:ready.put(child.stdout.readline(128)), daemon=True).start()
                line = ready.get(timeout=110)
                match = re.fullmatch(rb'SIGNAL_LEDGER_READY=(\d{1,5})', line.strip())
                if not match:
                    raise RuntimeError('Packaged service did not announce a port.')
                check_page(int(match[1]))
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill()
                    raise RuntimeError('Desktop service did not exit after stdin closed.') from None
            if child.returncode != 0 or (data/'runtime.json').exists():
                raise RuntimeError('Desktop service did not shut down cleanly.')
    print(f'Desktop smoke passed on {triple}: ready, UI, both offline scorers, empty plan, shutdown.')


if __name__ == '__main__':
    main()
