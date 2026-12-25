"""Exercise the signing pipeline without invoking a production signer or reading its key."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_feed as feed
from scripts.release_pack import release_filenames


TAG = 'v1.2.3'
PREFIX = 'Signal-Ledger-1.2.3-'
PLATFORMS = {
    'windows-x86_64': 'windows-x64-setup.exe',
    'darwin-aarch64': 'macos-arm64.app.tar.gz',
    'darwin-x86_64': 'macos-x64.app.tar.gz',
    'linux-x86_64': 'linux-amd64.deb',
    'linux-aarch64': 'linux-arm64.deb',
}


class ReleaseFeedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dist = self.root / 'dist'
        self.output = self.root / 'updates'
        self.dist.mkdir()
        self.files = {name: name.encode() for name in release_filenames(TAG)}
        self.files['SHA256SUMS.txt'] = ''.join(
            f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in self.files.items()
        ).encode()
        for name, data in self.files.items():
            (self.dist / name).write_bytes(data)
        self.public = b'public-key-fixture'
        config = self.root / 'src-tauri/tauri.conf.json'
        config.parent.mkdir()
        config.write_text(json.dumps({'plugins': {'updater': {
            'pubkey': base64.b64encode(self.public).decode(), 'requireSignedVersion': True}}}), encoding='utf-8')
        self.environment = {'PATH': 'test', 'TAURI_SIGNING_PRIVATE_KEY': 'offline-fixture',
                            'TAURI_SIGNING_PRIVATE_KEY_PASSWORD': '', 'UNRELATED': 'ignored'}
        self.enterContext(patch.object(feed, 'ROOT', self.root))
        self.enterContext(patch.object(feed, 'environ', self.environment))
        self.enterContext(patch.object(feed.subprocess, 'run', side_effect=self.command))
        self.signatures = {}
        self.verified = []
        self.version = '1.2.3'
        self.reject = None

    def command(self, command, **kwargs):
        args = list(map(str, command))
        self.assertNotIn('offline-fixture', ' '.join(args))
        self.assertNotIn('UNRELATED', kwargs['env'])
        self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
        if args[0] == 'node':
            self.assertEqual(Path(args[1]), self.root / 'node_modules/@tauri-apps/cli/tauri.js')
            self.assertEqual(args[2:6], ['signer', 'sign', '--app-version', '1.2.3'])
            self.assertEqual(kwargs['env']['TAURI_SIGNING_PRIVATE_KEY'], 'offline-fixture')
            self.assertEqual(kwargs['env']['TAURI_SIGNING_PRIVATE_KEY_PASSWORD'], '')
            path = Path(args[-1])
            self.assertFalse(path.is_relative_to(self.dist))
            self.assertEqual(path.read_bytes(), self.files[path.name])
            comment = 'timestamp:1\tfile:' + path.name
            if self.version:
                comment += '\tversion:' + self.version
            data = f'untrusted comment: test\nsig\ntrusted comment: {comment}\nproof\n'.encode()
            self.signatures[path.name] = base64.b64encode(data).decode()
            Path(str(path) + '.sig').write_text(self.signatures[path.name], encoding='ascii')
        else:
            self.assertEqual(args[0], 'minisign')
            self.assertIn('-V', args)
            self.assertNotIn('TAURI_SIGNING_PRIVATE_KEY', kwargs['env'])
            path = Path(args[args.index('-m') + 1])
            self.assertEqual(Path(args[args.index('-p') + 1]).read_bytes(), self.public)
            sig = Path(args[args.index('-x') + 1])
            self.assertEqual(sig.read_bytes(), base64.b64decode(self.signatures[path.name]))
            self.verified.append(path.name)
        if self.reject == args[0]:
            raise subprocess.CalledProcessError(1, ['offline-fixture'])
        return subprocess.CompletedProcess(args, 0)

    def test_sign_once_and_reuse_only_the_verified_signatures_for_both_hosts(self):
        feed.generate(TAG, self.dist, self.output)
        self.assertEqual(sorted(self.verified), sorted(PREFIX + n for n in PLATFORMS.values()))
        self.assertEqual({p.name: p.read_bytes() for p in self.dist.iterdir()}, self.files)
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), ['gitee.json', 'github.json'])
        for site in ('github', 'gitee'):
            text = (self.output / (site + '.json')).read_text(encoding='utf-8')
            self.assertNotIn('offline-fixture', text)
            manifest = json.loads(text)
            self.assertEqual(manifest['version'], '1.2.3')
            self.assertTrue(manifest['notes'])
            expected = {}
            for platform, suffix in PLATFORMS.items():
                filename = PREFIX + suffix
                expected[platform] = {
                    'url': f'https://{site}.com/stickerwu/signal-ledger/releases/download/{TAG}/{filename}',
                    'signature': self.signatures[filename],
                }
            self.assertEqual(manifest['platforms'], expected)

    def test_bad_checksum_even_on_a_manual_zip_blocks_signing(self):
        (self.dist / (PREFIX + 'macos-arm64.zip')).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            feed.generate(TAG, self.dist, self.output)
        self.assertFalse(self.signatures)
        self.assertFalse(self.output.exists())

    def test_never_writes_signatures_or_manifests_in_the_distribution(self):
        with self.assertRaises(feed.FeedError):
            feed.generate(TAG, self.dist, self.dist / 'feeds')
        self.assertFalse(self.signatures)
        self.assertEqual({p.name: p.read_bytes() for p in self.dist.iterdir()}, self.files)

    def test_change_after_checksum_validation_is_rejected_before_signing(self):
        def changed(source, target):
            target.write_bytes(source.read_bytes() + b'changed after digest calculation')
        with patch.object(feed.shutil, 'copyfile', changed), self.assertRaises(feed.FeedError):
            feed.generate(TAG, self.dist, self.output)
        self.assertFalse(self.signatures)
        self.assertFalse(self.output.exists())

    def test_reject_mismatched_unsigned_or_duplicate_version_even_after_signature_verification(self):
        for wrong in ('1.2.30', '', '1.2.3\tversion:1.2.4'):
            self.version = wrong
            with self.subTest(version=wrong), self.assertRaises(feed.FeedError):
                feed.generate(TAG, self.dist, self.output)
            self.assertFalse(self.output.exists())

    def test_key_required_and_external_failures_never_publish_or_echo_private_data(self):
        for command in ('node', 'minisign', 'missing-key'):
            self.reject = command
            if command == 'missing-key':
                self.environment.pop('TAURI_SIGNING_PRIVATE_KEY')
            with self.subTest(command=command), self.assertRaises(feed.FeedError) as err:
                feed.generate(TAG, self.dist, self.output)
            self.assertNotIn('offline-fixture', str(err.exception))
            self.assertFalse(self.output.exists())
