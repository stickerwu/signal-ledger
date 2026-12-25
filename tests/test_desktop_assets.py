"""Offline packaging checks; no native build or model requests required."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_pack


ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, 'path', [str(ROOT / 'scripts'), *sys.path]):
        spec.loader.exec_module(module)
    return module


class DesktopAssetsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def test_vue_assets_required_and_previous_bundles_excluded(self):
        prepare = script('prepare-desktop')
        prepare.ROOT = self.root
        for pattern in prepare.RESOURCE_PATTERNS:
            path = self.root / pattern.replace('*', 'fixture')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'asset')
        vendor = self.root / 'vendor'
        for name in ('unified_bank.json', 'fingerprint-core-v6.mjs', 'provenance.json'):
            (vendor / name).write_bytes((ROOT / 'vendor' / name).read_bytes())
        assets = self.root / 'web/assets'
        for name in ('beui.js', 'beui.css', 'dashboard.css', 'easyui.js', 'easyui.css'):
            (assets / name).write_bytes(b'asset')
        files = {file.as_posix() for file in prepare.runtime_files()}
        self.assertTrue({'web/assets/beui.js', 'web/assets/beui.css', 'web/assets/dashboard.css',
                         'ui/BeUI-LICENSE.txt', 'ui/THIRD-PARTY-NOTICES.txt'} <= files)
        self.assertFalse(any('easyui' in file.lower() for file in files))
        for name in ('beui.js', 'beui.css', 'dashboard.css'):
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, name):
                (assets / name).write_bytes(b'')
                list(prepare.runtime_files())
            (assets / name).write_bytes(b'asset')

    def test_installer_notices_cover_vue_and_remove_obsolete_generated_notice(self):
        from scripts import notices
        output = self.root / 'notices'
        output.mkdir()
        (output / 'EasyUI.txt').write_text('old')
        notices.copy_notices(ROOT, output)
        self.assertFalse((output / 'EasyUI.txt').exists())
        self.assertNotIn('EasyUI.txt', release_pack.NOTICES)
        for name in ('BeUI.txt', 'Lucide.txt', 'Frontend.txt'):
            self.assertIn(name, release_pack.NOTICES)
            self.assertTrue((output / name).stat().st_size)
        self.assertIn('Saurabh Chauhan', (output / 'BeUI.txt').read_text(encoding='utf-8'))
        text = (output / 'Frontend.txt').read_text(encoding='utf-8')
        packages = json.loads((ROOT / 'package-lock.json').read_bytes())['packages']
        for name in ('vue', 'beui-vue', 'lucide-vue-next', '@vue/runtime-dom', 'motion-v', '@vueuse/core'):
            self.assertIn(name + '@' + packages['node_modules/' + name]['version'], text)
        self.assertIn('Lucide Contributors', text)
        self.assertNotIn('Meta Platforms', text)

    def test_smoke_rejects_an_old_dashboard_or_missing_stylesheet(self):
        smoke = script('smoke-desktop')
        page = b'<link href="/assets/dashboard.css"><script src="/assets/beui.js"></script>'
        with self.assertRaises(RuntimeError):
            smoke.check_assets(page.replace(b'beui.js', b'easyui.js'), lambda path: b'stale bundle')
        with self.assertRaisesRegex(RuntimeError, 'beui.css'):
            smoke.check_assets(page, lambda path: b'' if path == '/assets/beui.css' else b'asset')
        with self.assertRaisesRegex(RuntimeError, 'dashboard.css'):
            smoke.check_assets(page, lambda path: b'old' if path == '/assets/dashboard.css' else b'asset')
        styles = {'/assets/beui.css': b'.beui{}\r\n', '/assets/dashboard.css': b'.base{}\n.beui{}\n'}
        smoke.check_assets(page, lambda path: styles.get(path, b'asset'))
