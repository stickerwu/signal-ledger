"""Publish a verified desktop build. Never replace local signing inputs with release downloads."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time

if __package__:
    from .release_pack import REPO, local_files, require, version
else:
    from release_pack import REPO, local_files, require, version

CONFLICT = ('Published assets differ from this build. Re-run only the failed publish job '
            'of the original workflow run; do not rebuild or replace release files.')


def gh(*args):
    scope = ['--hostname', 'github.com'] if args[0] == 'api' else ['--repo', f'github.com/{REPO}']
    try:
        result = subprocess.run(['gh', *args, *scope], capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'GitHub {args[0]} timed out') from None
    if result.returncode:
        # gh errors can contain signed download URLs. Report only operation and HTTP status.
        code = re.search(rb'HTTP [0-9]{3}', result.stderr)
        status = code[0].decode() if code else f'exit {result.returncode}'
        operation = args[1] if args[0] == 'release' else 'API'
        raise RuntimeError(f'GitHub {operation} failed ({status})')
    return result.stdout


def api(path, *args):
    return json.loads(gh('api', f'repos/{REPO}/{path}', *args))


def check_tag(tag, commit):
    target = api('git/ref/tags/' + tag)['object']
    if target['type'] == 'tag':  # annotated rather than lightweight tag
        target = api('git/tags/' + target['sha'])['object']
    require(target['type'] == 'commit' and target['sha'] == commit, 'GitHub tag no longer points at this build')


def release(tag, commit):
    # A tag lookup alone can miss a draft. List releases with the job's write token.
    pages = api('releases?per_page=100', '--paginate', '--slurp')
    current = tuple(map(int, version(tag).split('.')))
    selected = None
    for page in pages:
        for item in page:
            other = item['tag_name']
            if other == tag:
                # For a pre-existing tag GitHub can report the default branch here.
                # check_tag resolves the actual (possibly annotated) ref to its commit.
                require(not selected and not item['prerelease'] and item['name'] == 'Signal Ledger ' + tag
                        and item['target_commitish'] in (commit, 'main', 'refs/heads/main'),
                        'Conflicting GitHub release')
                selected = item
            elif not item['draft'] and not item['prerelease']:
                try:
                    number = version(other)
                except ValueError:
                    continue  # A non-version tag does not participate in stable release ordering.
                require(tuple(map(int, number.split('.'))) < current, 'A newer stable release already exists')
    return selected


def remote_files(item, expected):
    files = {}
    for asset in item['assets']:
        name = asset['name']
        require(name in expected and name not in files,
                'Unexpected or duplicate draft asset' if item['draft'] else CONFLICT)
        digest = asset.get('digest') or ''
        if asset['state'] == 'uploaded' and re.fullmatch('sha256:[0-9a-f]{64}', digest):
            files[name] = (asset['size'], digest[7:])
        else:
            require(item['draft'], CONFLICT)
            files[name] = None  # Interrupted uploads may leave a zero-byte starter asset.
    return files


def sync(tag, commit, dist, notes, local):
    check_tag(tag, commit)
    item = release(tag, commit)
    if item is None:
        gh('release', 'create', tag, '--draft', '--verify-tag', '--target', commit,
           '--title', 'Signal Ledger ' + tag, '--notes-file', str(notes))
        item = release(tag, commit)
        if item is None:
            raise RuntimeError('GitHub has not returned the created draft yet')
    remote = remote_files(item, local)
    if not item['draft']:
        # Only the verified local artifacts may flow into the updater signing step.
        require(remote == local, CONFLICT)
        return
    pending = [name for name in local if remote.get(name) != local[name]]
    if pending:
        # Replace stale/partial files only in the checked, unpublished draft.
        flags = ['--clobber'] if any(n in remote for n in pending) else []
        gh('release', 'upload', tag, *flags, *(str(dist / n) for n in pending))
        item = release(tag, commit)
        require(item and item['draft'] and remote_files(item, local) == local,
                'GitHub did not confirm all draft asset sizes and digests')
    check_tag(tag, commit)
    gh('release', 'edit', tag, '--notes-file', str(notes), '--draft=false', '--latest')
    item = release(tag, commit)
    require(item and not item['draft'], 'GitHub did not confirm the published release')
    require(remote_files(item, local) == local, CONFLICT)


def publish(tag, commit, dist, notes):
    version(tag)
    require(re.fullmatch('[0-9a-f]{40}', commit), 'Expected the full commit SHA')
    require(notes.is_file() and not notes.is_symlink() and notes.stat().st_size, 'Missing release notes')
    local = local_files(tag, dist)
    for attempt in range(3):
        try:
            sync(tag, commit, dist, notes, local)
            print(f'Verified https://github.com/{REPO}/releases/tag/{tag}')
            return
        except RuntimeError as error:
            # Re-read state before retrying: the timed-out request may have succeeded.
            if attempt == 2:
                raise
            print(f'{error}; rechecking release state.')
            time.sleep(2 ** (attempt + 1))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('commit')
    parser.add_argument('dist', type=Path)
    parser.add_argument('notes', type=Path)
    args = parser.parse_args()
    try:
        publish(args.tag, args.commit, args.dist, args.notes)
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f'GitHub release: {exc}') from None
