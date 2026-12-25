import json
from pathlib import Path
import tempfile
import unittest
from scripts.release_index import HOSTS, INDEX, prepare_index, update_readme
from scripts.release_pack import filenames


class DownloadTableTests(unittest.TestCase):
    def setUp(self):
        self.doc = Path('README.md').read_text('utf8')
        self.doc += '\nSee https://example.org/releases/tag/v0.1.0\n'

    def test_every_link_advances_together_and_retry_is_stable(self):
        tag = 'v324.5.12'
        updated = update_readme(self.doc, tag)
        self.assertEqual(updated, update_readme(updated, tag))
        self.assertIn('https://example.org/releases/tag/v0.1.0', updated)
        for host in HOSTS:
            base = f'https://{host}.com/stickerwu/signal-ledger/releases/'
            self.assertIn(base + 'tag/' + tag, updated)
            for file in [*filenames(tag), 'SHA256SUMS.txt']:
                self.assertIn(base + 'download/' + tag + '/' + file, updated)
        with self.assertRaises(ValueError):
            update_readme(updated, 'v12.0.0')
        with self.assertRaises(ValueError):
            update_readme(self.doc.replace('SHA256SUMS.txt', 'missing.txt', 1), tag)

    def test_mirror_mixup_does_not_change_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'updates').mkdir()
            (root / 'README.md').write_text(self.doc, 'utf8')
            for name in INDEX[1:]:
                (root / name).write_text('{"version":"0.1.0","platforms":{}}', 'utf8')
            data = {'version':'324.0.0', 'platforms':{str(i): {'url':'https://wrong.invalid/', 'signature':'sig'} for i in range(5)}}
            (root / 'github.json').write_text(json.dumps(data), 'utf8')
            with self.assertRaises(ValueError):
                prepare_index(root, 'v324.0.0', root)
            self.assertEqual((root / 'README.md').read_text('utf8'), self.doc)
