import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_github as github
from scripts.release_pack import release_filenames


TAG = 'v1.2.3'
COMMIT = 'a' * 40


def binaries(prefix):
    files = {name: prefix + name.encode() for name in release_filenames(TAG)}
    files['SHA256SUMS.txt'] = ''.join(
        f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in sorted(files.items())
    ).encode()
    return files


class GitHubReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name) / 'packages'
        self.dist.mkdir()
        self.notes = Path(tmp.name) / 'release.md'
        self.notes.write_text('Signal Ledger', encoding='utf-8')
        self.local = binaries(b'local-')
        for name, data in self.local.items():
            (self.dist / name).write_bytes(data)
        self.remote = {}
        self.draft = None
        self.ops = []
        self.tag_target = COMMIT
        self.other_releases = []
        self.commitish = COMMIT
        self.enterContext(patch('sys.stdout', new_callable=io.StringIO))
        self.enterContext(patch.object(github, 'api', side_effect=self.api))
        self.enterContext(patch.object(github, 'gh', side_effect=self.gh))

    def api(self, path, *args):
        if path == 'git/ref/tags/' + TAG:
            return {'object': {'type': 'tag', 'sha': 'b' * 40}}
        if path == 'git/tags/' + 'b' * 40:
            return {'object': {'type': 'commit', 'sha': self.tag_target}}
        self.assertTrue(path.startswith('releases?'))
        page = list(self.other_releases)
        if self.draft is not None:
            page.append({'tag_name': TAG, 'name': 'Signal Ledger ' + TAG, 'draft': self.draft,
                         'target_commitish': self.commitish, 'prerelease': False, 'assets': [
                {'name': name, 'size': len(value), 'state': 'uploaded',
                 'digest': 'sha256:' + hashlib.sha256(value).hexdigest()}
                for name, value in self.remote.items()]})
        return [page]

    def gh(self, command, action, tag, *args):
        self.assertEqual((command, tag), ('release', TAG))
        self.ops.append(action)
        if action == 'create':
            self.assertIsNone(self.draft)
            self.assertIn('--draft', args)
            self.draft = True
        elif action == 'upload':
            self.assertIs(self.draft, True)
            for path in map(Path, args):
                if path.name in self.local:
                    self.remote[path.name] = path.read_bytes()
        elif action == 'edit':
            self.assertIs(self.draft, True)
            self.assertEqual(self.remote, self.local)
            self.assertIn('--draft=false', args)
            self.draft = False
        else:
            self.fail('unexpected command')

    def publish(self):
        github.publish(TAG, COMMIT, self.dist, self.notes)

    def test_new_release_checks_staged_files_before_publishing_and_reruns_are_no_ops(self):
        self.publish()
        self.assertEqual(self.ops, ['create', 'upload', 'edit'])
        self.ops.clear()
        self.publish()
        self.assertEqual(self.ops, [])

    def test_incomplete_draft_from_previous_build_is_resumed(self):
        self.draft = True
        self.remote = dict(list(binaries(b'previous-').items())[:2])
        self.publish()
        self.assertEqual(self.ops, ['upload', 'edit'])

    def test_lost_upload_response_is_reconciled_without_uploading_again(self):
        def lost_response(*args):
            self.gh(*args)
            if args[1] == 'upload':
                raise RuntimeError('timeout')

        github.gh.side_effect = lost_response
        with patch.object(github.time, 'sleep'):
            self.publish()
        self.assertEqual(self.ops, ['create', 'upload', 'edit'])

    def test_bad_remote_digest_keeps_release_in_draft(self):
        def damaged_upload(*args):
            self.gh(*args)
            if args[1] == 'upload':
                name = next(n for n in self.remote if n.endswith('.app.tar.gz'))
                self.remote[name] = b'X' + self.remote[name][1:]

        github.gh.side_effect = damaged_upload
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.publish()
        self.assertEqual(self.ops, ['create', 'upload'])
        self.assertIs(self.draft, True)

    def test_replaced_public_files_and_matching_checksum_must_not_be_resigned(self):
        self.draft = False
        self.remote = binaries(b'other-')  # Same sizes and a valid new checksum manifest.
        self.assertNotEqual(self.remote['SHA256SUMS.txt'], self.local['SHA256SUMS.txt'])
        with self.assertRaisesRegex(ValueError, 'failed publish job'):
            self.publish()
        self.assertEqual(self.ops, [])
        self.assertEqual({p.name: p.read_bytes() for p in self.dist.iterdir()}, self.local)

    def test_main_commitish_is_accepted_only_when_real_tag_matches(self):
        self.draft = False
        self.remote = self.local.copy()
        self.commitish = 'main'
        self.publish()
        self.tag_target = 'c' * 40
        with self.assertRaisesRegex(ValueError, 'tag'):
            self.publish()
        self.tag_target = COMMIT
        self.commitish = 'd' * 40
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            self.publish()
        self.assertEqual(self.ops, [])

    def test_partial_public_release_is_not_overwritten(self):
        self.draft = False
        self.remote = binaries(b'published-')
        self.remote.pop('SHA256SUMS.txt')
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.ops, [])

    def test_moved_tag_or_newer_version_stops_before_writes(self):
        self.tag_target = 'c' * 40
        with self.assertRaises(ValueError):
            self.publish()
        self.tag_target = COMMIT
        self.other_releases.append({'tag_name': 'v1.10.1', 'draft': False, 'prerelease': False})
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.ops, [])

    def test_one_extra_file_or_bad_checksum_stops_before_writes(self):
        extra = self.dist / 'private.txt'
        extra.write_text('internal test')
        with self.assertRaises(ValueError):
            self.publish()
        extra.unlink()
        (self.dist / 'SHA256SUMS.txt').write_bytes(self.local['SHA256SUMS.txt'] * 2)
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.ops, [])


class GitHubCommandTests(unittest.TestCase):
    def test_subprocess_failure_does_not_echo_sensitive_urls(self):
        outcome = subprocess.CompletedProcess([], 1, b'', b'https://example.invalid/private-link')
        with patch.object(subprocess, 'run', return_value=outcome), self.assertRaises(RuntimeError) as err:
            github.gh('api', 'dummy')
        self.assertNotIn('private-link', str(err.exception))
