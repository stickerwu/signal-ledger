"""Version gate and publication of the two repositories' shared download index."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

if __package__:
    from .release_pack import REPO, filenames, require, version
else:
    from release_pack import REPO, filenames, require, version

MIRROR = f'https://gitee.com/{REPO}.git'
HOSTS = ('github', 'gitee')
INDEX = ('README.md', 'updates/github.json', 'updates/gitee.json')


def git(*args, mirror=False, cwd=None):
    env = os.environ.copy()
    token = env.pop('GITEE_ACCESS_TOKEN', '')
    env['GIT_TERMINAL_PROMPT'] = '0'
    if mirror:
        require(token, 'GITEE_ACCESS_TOKEN is missing')
        auth = base64.b64encode(('stickerwu:' + token).encode()).decode()
        env.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='http.https://gitee.com/.extraHeader',
                   GIT_CONFIG_VALUE_0='Authorization: Basic ' + auth)
    run = subprocess.run(['git', *args], cwd=cwd, env=env, capture_output=True, timeout=180)
    if run.returncode:
        site = 'Gitee' if mirror else 'repository'
        raise RuntimeError(f'{site}: git {args[0]} failed, check permissions and branch history')
    return run.stdout.decode().strip()


def number(tag):
    return tuple(map(int, version(tag).split('.')))


def source_check(tag, commit):
    version(tag)
    require(re.fullmatch('[a-f0-9]{40}', commit), 'Invalid source revision')
    require(git('rev-parse', f'refs/tags/{tag}^{{commit}}') == commit, 'Unexpected tag target')
    git('fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main')
    git('merge-base', '--is-ancestor', commit, 'origin/main')
    old = json.loads(git('show', 'origin/main:updates/github.json'))['version']
    require(number(tag) >= number('v' + old), 'A newer version is already live')


def sync_tag(tag, commit):
    source_check(tag, commit)
    ref = 'refs/tags/' + tag
    git('push', MIRROR, f'{ref}:{ref}', mirror=True)
    heads = {line.split()[1]: line.split()[0] for line in
             git('ls-remote', MIRROR, ref, ref + '^{}', mirror=True).splitlines()}
    require(heads.get(ref + '^{}', heads.get(ref)) == commit, 'Gitee tag verification failed')


def update_readme(text, tag):
    """Only edit this project's release links, not examples, screenshots or dependencies."""
    new_version = version(tag)
    heading = re.compile(r'(?m)^## 下载与安装 · (v[0-9.]+)$')
    old, = heading.findall(text)
    require(number(tag) >= number(old), 'Refusing to move the download table backwards')
    # Gitee's v0.1.2 quota fit every installer, but not the optional ARM64 tarball.
    # Expand its explicit table marker before validating/advancing ordinary links.
    archive = f'https://gitee.com/{REPO}/releases/download/v0.1.2/Signal-Ledger-0.1.2-linux-arm64.tar.gz'
    mirror_link = f'[tar.gz]({archive})'
    marker = '免安装版见 GitHub'
    if old == 'v0.1.2' and marker in text:
        require(text.count(marker) == 1 and archive not in text, 'Ambiguous Gitee portable link')
        text = text.replace(marker, mirror_link)
    old_files = [*filenames(old), 'SHA256SUMS.txt']
    for host in HOSTS:
        prefix = f'https://{host}.com/{REPO}/releases/'
        page = prefix + 'tag/' + old
        require(text.count(page) == 1, f'Expected a single {host} release page')
        text = text.replace(page, prefix + 'tag/' + tag)
        for filename in old_files:
            source = f'{prefix}download/{old}/{filename}'
            require(text.count(source) == 1, f'Missing or duplicate link: {source}')
            target = filename.replace('Signal-Ledger-' + version(old) + '-', 'Signal-Ledger-' + new_version + '-')
            text = text.replace(source, f'{prefix}download/{tag}/{target}')
    if tag == 'v0.1.2':
        require(text.count(mirror_link) == 1, 'Missing Gitee portable entry')
        text = text.replace(mirror_link, marker)
    return heading.sub('## 下载与安装 · ' + tag, text)


def prepare_index(root, tag, feeds):
    for item in (*INDEX, 'updates'):
        require(not (root / item).is_symlink(), 'Invalid release index path')
    readme = root / 'README.md'
    changed = update_readme(readme.read_text('utf8'), tag)
    for host in HOSTS:
        name = host + '.json'
        src, dst = feeds / name, root / 'updates' / name
        data = json.loads(src.read_bytes())
        old = json.loads(dst.read_bytes())
        require(data['version'] == version(tag) and number(tag) >= number('v' + old['version']),
                'Feed version mismatch or downgrade')
        require(len(data['platforms']) == 5 and all(
            entry['url'].startswith(f'https://{host}.com/{REPO}/releases/download/{tag}/') and entry['signature']
            for entry in data['platforms'].values()), 'Invalid updater metadata')
        # Signatures have timestamps. A retry must keep the first published feed.
        if old['version'] != data['version'] or not old.get('platforms'):
            shutil.copyfile(src, dst)
    readme.write_text(changed, 'utf8', newline='\n')


def publish_index(tag, commit, feeds):
    source_check(tag, commit)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / 'index'
        git('worktree', 'add', '--detach', str(root), 'origin/main')
        try:
            prepare_index(root, tag, feeds)
            if git('status', '--porcelain', cwd=root):
                git('add', '--', *INDEX, cwd=root)
                git('-c', 'user.name=github-actions[bot]', '-c',
                    'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                    'commit', '-m', f'Publish {tag} downloads and signed update feeds', cwd=root)
            head = git('rev-parse', 'HEAD', cwd=root)
            # A concurrent main update is a safe failure. Re-running reads the latest tree.
            git('push', '--dry-run', MIRROR, head + ':refs/heads/main', mirror=True)
            git('push', 'origin', head + ':refs/heads/main')
            git('push', MIRROR, head + ':refs/heads/main', mirror=True)
            for remote in ('origin', MIRROR):
                require(git('ls-remote', remote, 'refs/heads/main', mirror=remote == MIRROR).split()[0] == head,
                        'Mirror moved while publishing; re-run the tag job')
            print('Published download index', head)
        finally:
            git('worktree', 'remove', '--force', str(root))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('operation', choices=['metadata', 'check', 'mirror-tag', 'index'])
    args = cli.parse_args()
    if args.operation == 'metadata':
        publish = (os.environ['GITHUB_EVENT_NAME'] == 'push' and os.environ['GITHUB_REF_TYPE'] == 'tag'
                   and os.environ['GITHUB_REPOSITORY'] == REPO)
        tag = os.environ['GITHUB_REF_NAME'] if publish else 'v' + json.loads(Path('package.json').read_bytes())['version']
        version(tag)
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as output:
            print('tag=' + tag, file=output)
            print('publish=' + str(publish).lower(), file=output)
        return
    tag, commit = os.environ['TAG'], os.environ['GITHUB_SHA']
    if args.operation == 'check':
        source_check(tag, commit)
    elif args.operation == 'mirror-tag':
        sync_tag(tag, commit)
    else:
        publish_index(tag, commit, Path('feeds'))


if __name__ == '__main__':
    main()
