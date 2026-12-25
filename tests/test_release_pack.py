import io
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import zipfile

from scripts import release_pack as pack

ROOT = Path(__file__).resolve().parents[1]


class ReleasePackTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)

    def test_stable_tags_only(self):
        self.assertEqual(pack.version('v1.10.23'), '1.10.23')
        for tag in ('', 'v', '1.0.0', 'v1.0', 'v1.02.0', 'v1.2.3-rc.1', 'v1.2.3+build',
                    'v1.2.3\n', 'v0.0.1/../', 'v1.2.٣', 'v65536.0.0'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                pack.version(tag)

    def test_version_command_only_changes_application_versions(self):
        (self.root / 'src-tauri').mkdir()
        (self.root / 'scripts').mkdir()
        script = self.root / 'scripts/release_pack.py'
        shutil.copyfile(pack.__file__, script)
        files = ['package.json', 'package-lock.json', 'src-tauri/tauri.conf.json',
                 'src-tauri/Cargo.toml', 'src-tauri/Cargo.lock']
        for name in files:
            shutil.copyfile(ROOT / name, self.root / name)
        subprocess.run([sys.executable, str(script), 'version', 'v1.10.23'], cwd=self.root, check=True)
        for name in files:
            read = json.loads if name.endswith('.json') else tomllib.loads
            expected = read((ROOT / name).read_text(encoding='utf-8'))
            if name.endswith('Cargo.lock'):
                app, = (p for p in expected['package'] if p['name'] == 'signal-ledger')
                app['version'] = '1.10.23'
            elif name.endswith('Cargo.toml'):
                expected['package']['version'] = '1.10.23'
            else:
                expected['version'] = '1.10.23'
                if name == 'package-lock.json':
                    expected['packages']['']['version'] = '1.10.23'
            self.assertEqual(read((self.root / name).read_text(encoding='utf-8')), expected, name)

    def test_names_match_published_download_scheme(self):
        self.assertEqual(sorted(pack.filenames('v0.1.0')), sorted('Signal-Ledger-0.1.0-' + tail for tail in (
            'windows-x64-setup.exe', 'macos-arm64.zip', 'macos-x64.zip',
            'linux-x64.tar.gz', 'linux-arm64.tar.gz', 'linux-amd64.deb', 'linux-arm64.deb')))

    def test_updater_adds_only_the_two_native_mac_archives(self):
        self.assertEqual(pack.release_filenames('v1.2.3'), sorted(pack.filenames('v1.2.3') + [
            'Signal-Ledger-1.2.3-macos-arm64.app.tar.gz', 'Signal-Ledger-1.2.3-macos-x64.app.tar.gz']))

    def test_updater_must_match_mac_zip_and_retain_executable_bits(self):
        archive, update = self.root / 'app.zip', self.root / 'app.tar.gz'
        base = 'Signal Ledger.app/Contents/'
        files = {base + name: name.encode() for name in (
            'MacOS/signal-ledger', 'MacOS/ledger-node', 'MacOS/ledger-service',
            '_CodeSignature/CodeResources', 'Info.plist', 'Resources/icon.icns')}
        with zipfile.ZipFile(archive, 'w') as z:
            for name, data in files.items():
                z.writestr(name, data)
        for case in ('valid', 'no-exec', 'missing', 'extra', *files):
            with tarfile.open(update, mode='w:gz') as tar:
                current = files.copy()
                if case == 'extra':
                    current[base + 'Resources/untracked'] = b'extra'
                if case == 'missing':
                    del current[base + '_CodeSignature/CodeResources']
                for name, data in current.items():
                    if name == case:
                        data = b'changed'
                    item = tarfile.TarInfo(name)
                    item.mode = 0o755 if '/MacOS/' in name and case != 'no-exec' else 0o644
                    item.size = len(data)
                    tar.addfile(item, io.BytesIO(data))
            with zipfile.ZipFile(archive) as z, self.subTest(case=case):
                if case == 'valid':
                    pack.check_mac_update(z, update)
                else:
                    with self.assertRaises(ValueError):
                        pack.check_mac_update(z, update)

    def test_missing_matrix_job_produces_no_publishable_files(self):
        src = self.root / 'builds'
        src.mkdir()
        (src / 'Signal-Ledger-windows-x64').mkdir()
        out = self.root / 'release'
        with self.assertRaises(ValueError):
            pack.collect('v1.2.3', src, out)
        self.assertFalse(out.exists())

    def test_linux_rejects_truncated_tarball_and_wrong_architecture(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w:gz') as tar:
            for name in ('signal-ledger', 'ledger-service', 'ledger-node'):
                data = b'\x7fELF\x02\x01' + bytes(12) + b'\x3e\x00'
                item = tarfile.TarInfo('usr/bin/' + name)
                item.mode, item.size = 0o755, len(data)
                tar.addfile(item, io.BytesIO(data))
            for name in pack.NOTICES:
                item = tarfile.TarInfo('usr/lib/Signal Ledger/notices/' + name)
                item.size = 7
                tar.addfile(item, io.BytesIO(b'license'))
        payload = archive.getvalue()
        self.assertIn('usr/bin/signal-ledger', pack.linux_files(io.BytesIO(payload), 'x64'))
        with self.assertRaises(EOFError):
            pack.linux_files(io.BytesIO(payload[:-4]), 'x64')
        with self.assertRaises(ValueError):
            pack.linux_files(io.BytesIO(payload), 'arm64')

    def test_collect_will_not_merge_existing_release_files(self):
        target = self.root / 'release'
        target.mkdir()
        (target / 'SHA256SUMS.txt').write_bytes(b'previous release')
        with self.assertRaisesRegex(ValueError, 'must be empty'):
            pack.collect('v1.2.3', self.root, target)
        self.assertEqual((target / 'SHA256SUMS.txt').read_bytes(), b'previous release')

    def test_mac_sidecars_must_be_executable_and_match_the_selected_chip(self):
        app = self.root / 'app.zip'
        base = 'Signal Ledger.app/Contents/'
        for case in ('valid', 'wrong-chip', 'no-exec', 'old-version'):
            with zipfile.ZipFile(app, 'w') as z:
                z.writestr(base + 'Info.plist', plistlib.dumps({
                    'CFBundleIdentifier': 'io.github.stickerwu.signalledger',
                    'CFBundleExecutable': 'signal-ledger', 'CFBundleVersion': '1.0.1',
                    'CFBundleShortVersionString': '1.0.0' if case == 'old-version' else '1.0.1'}))
                z.writestr(base + '_CodeSignature/CodeResources', b'codesign metadata')
                for n in pack.NOTICES:
                    z.writestr(base + 'Resources/notices/' + n, b'license')
                for exe in ('signal-ledger', 'ledger-service', 'ledger-node'):
                    item = zipfile.ZipInfo(base + 'MacOS/' + exe)
                    item.external_attr = (0o100644 if case == 'no-exec' and exe == 'ledger-node' else 0o100755) << 16
                    cpu = 0x1000007 if case == 'wrong-chip' and exe == 'ledger-service' else 0x100000c
                    z.writestr(item, b'\xcf\xfa\xed\xfe' + cpu.to_bytes(4, 'little') + bytes(128))
            if case == 'valid':
                pack.check_mac(app, '1.0.1', 'arm64')
            else:
                with self.subTest(case=case), self.assertRaises(ValueError):
                    pack.check_mac(app, '1.0.1', 'arm64')
