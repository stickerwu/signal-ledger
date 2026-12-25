"""No credentials, downloads, or live release endpoints are used here."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from scripts import release_gitee as mirror
from scripts.release_pack import release_filenames


TAG = 'v2.3.4'
COMMIT = 'a' * 40
API = '/api/v5/repos/stickerwu/signal-ledger/releases'
FILES = '/42/attach_files'


class Reply(io.BytesIO):
    def __init__(self, status, data=b'', location=None):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status
        self.location = location

    def getheader(self, key, default=None):
        return self.location if key.lower() == 'location' else default


class GiteeMirrorTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dist = root / 'dist'
        self.dist.mkdir()
        self.notes = root / 'notes.md'
        self.notes.write_text('发版说明', encoding='utf8')
        self.files = {name: name.encode() for name in release_filenames(TAG)}
        self.files['SHA256SUMS.txt'] = ''.join(
            f'{hashlib.sha256(content).hexdigest()}  {name}\n'
            for name, content in self.files.items()
        ).encode()
        for name, content in self.files.items():
            (self.dist / name).write_bytes(content)
        self.release = None
        self.remote = {}
        self.calls = []
        self.uploads = []
        self.lose_create = False
        self.lose_upload = False
        self.token = 'offline-fixture'
        self.enterContext(patch.dict(mirror.os.environ, {'GITEE_ACCESS_TOKEN': self.token}))
        self.enterContext(patch.object(mirror.time, 'sleep'))
        self.enterContext(patch('builtins.print'))
        self.enterContext(patch.object(mirror.http.client, 'HTTPSConnection', self.connection))

    def connection(self, host, **kwargs):
        test = self

        class Connection:
            def request(self, method, path, body=None, headers=None):
                self.response = test.handle(host, method, path, headers or {}, body)

            def getresponse(self):
                return self.response

            def close(self):
                pass

        return Connection()

    def handle(self, host, method, url, headers, body):
        self.calls.append((method, host, url))
        if not url.startswith(API):
            self.assertNotIn('Authorization', headers)
            self.assertEqual(method, 'GET')
            if host == 'gitee.com':
                return Reply(302, location='https://storage.example.test' + url + '?temporary=1')
            self.assertEqual(host, 'storage.example.test')
            name = url.split('?')[0].split('/')[-1]
            return Reply(200, self.remote[name])
        self.assertEqual(host, 'gitee.com')
        self.assertEqual(headers['Authorization'], 'token ' + self.token)
        path = url[len(API):].split('?')[0]
        if (method, path) == ('GET', '/tags/' + TAG):
            return Reply(200, self.release) if self.release else Reply(404, {})
        if (method, path) == ('GET', FILES):
            return Reply(200, [dict(name=n, size=len(content), id=j,
                                    browser_download_url=f'https://gitee.com/stickerwu/signal-ledger/releases/download/{TAG}/{n}')
                               for j, (n, content) in enumerate(self.remote.items(), 1)])
        if (method, path) == ('POST', FILES):
            payload = b''.join(body)
            self.assertEqual(int(headers['Content-Length']), len(payload))
            name = payload.split(b'filename="')[1].split(b'"')[0].decode()
            content = payload.split(b'\r\n\r\n', 1)[1].rsplit(b'\r\n--', 1)[0]
            self.assertNotIn(name, self.remote)
            self.assertEqual(content, self.files[name])
            self.remote[name] = content
            self.uploads.append(name)
            if self.lose_upload:
                self.lose_upload = False
                raise TimeoutError('lost after upload')
            return Reply(201, {'name': name, 'size': len(content)})
        data = {k: v[0] for k, v in parse_qs(body.decode()).items()}
        self.assertEqual(data['tag_name'], TAG)
        if (method, path) == ('POST', ''):
            self.assertEqual(data['target_commitish'], COMMIT)
            self.release = dict(data, id=42)
            if self.lose_create:
                self.lose_create = False
                raise TimeoutError('lost after create')
            return Reply(201, self.release)
        self.assertEqual((method, path), ('PATCH', '/42'))
        self.assertEqual(self.remote, self.files)
        self.release.update(data)
        return Reply(200, self.release)

    def publish(self):
        mirror.publish(TAG, COMMIT, self.dist, self.notes)

    def test_lost_responses_and_rerun_do_not_duplicate_assets_or_send_auth_to_storage(self):
        self.lose_create = self.lose_upload = True
        self.publish()
        self.publish()
        self.assertEqual(self.release['body'], '发版说明')
        self.assertEqual(self.calls.count(('POST', 'gitee.com', API)), 1)
        self.assertEqual(self.calls.count(('PATCH', 'gitee.com', API + '/42')), 1)
        self.assertCountEqual(self.uploads, self.files)
        self.assertEqual(len(self.uploads), 10)
        for chip in ('arm64', 'x64'):
            self.assertIn(f'Signal-Ledger-2.3.4-macos-{chip}.app.tar.gz', self.uploads)
        self.assertEqual(self.uploads[-1], 'SHA256SUMS.txt')
        self.assertGreaterEqual(sum(host == 'storage.example.test' for _, host, _ in self.calls), len(self.files))

    def test_partial_release_resumes_but_finished_release_preserves_edited_notes(self):
        self.release = dict(id=42, tag_name=TAG, target_commitish=COMMIT, name='Signal Ledger ' + TAG)
        self.remote = dict(list(self.files.items())[:3])
        self.publish()
        self.assertEqual(self.uploads, list(self.files)[3:])
        self.assertEqual(self.release['body'], '发版说明')
        self.release['body'] = 'Maintainer update'
        self.calls.clear()
        self.publish()
        self.assertFalse(any(method != 'GET' for method, _, _ in self.calls))

    def test_bad_redirect_or_signed_link_error_does_not_reveal_url_or_credentials(self):
        self.release = dict(id=42, tag_name=TAG, target_commitish=COMMIT, name='Signal Ledger ' + TAG)
        self.remote = self.files.copy()
        handle = self.handle

        def fail(host, method, url, headers, body):
            if host == 'storage.example.test':
                raise TimeoutError(url)
            return handle(host, method, url, headers, body)

        with patch.object(self, 'handle', fail), self.assertRaises(mirror.ReleaseError) as caught:
            self.publish()
        self.assertNotIn('temporary=', str(caught.exception))
        self.assertNotIn(self.token, str(caught.exception))
        self.assertEqual(self.uploads, [])
        with self.assertRaises(mirror.ReleaseError):
            mirror.verify_download('http://example.test', 1, '')

    def test_same_size_but_wrong_content_stops_before_modifying_release(self):
        self.release = dict(id=42, tag_name=TAG, target_commitish=COMMIT, name='Signal Ledger ' + TAG)
        name = list(self.files)[-2]
        self.remote[name] = b'x' * len(self.files[name])
        with self.assertRaises(mirror.ReleaseError):
            self.publish()
        self.assertFalse(any(method != 'GET' for method, _, _ in self.calls))

    def test_reject_unexpected_or_corrupt_local_assets_before_network(self):
        extra = self.dist / 'extra.log'
        extra.write_bytes(b'private')
        with self.assertRaises(mirror.ReleaseError):
            self.publish()
        extra.unlink()
        (self.dist / next(iter(self.files))).write_bytes(b'corrupt')
        with self.assertRaises(mirror.ReleaseError):
            self.publish()
        self.assertEqual(self.calls, [])

    def test_reject_other_tag_or_commit(self):
        for tag, sha in [('v3.4.5', COMMIT), (TAG, 'b' * 40)]:
            self.release = dict(id=42, tag_name=tag, target_commitish=sha, name='Signal Ledger ' + TAG)
            with self.assertRaises(mirror.ReleaseError):
                self.publish()
        self.assertFalse(any(method != 'GET' for method, _, _ in self.calls))
