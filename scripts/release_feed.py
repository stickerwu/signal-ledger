"""Generate both static Tauri update manifests from the same verified release bytes."""
import argparse
import base64
import hashlib
import json
from os import environ
from pathlib import Path
import shutil
import subprocess
import tempfile

if __package__:
    from .release_pack import REPO, ROOT, local_files, version
else:
    from release_pack import REPO, ROOT, local_files, version


PLATFORMS = {
    'windows-x86_64': 'windows-x64-setup.exe',
    'darwin-aarch64': 'macos-arm64.app.tar.gz',
    'darwin-x86_64': 'macos-x64.app.tar.gz',
    'linux-x86_64': 'linux-amd64.deb',
    'linux-aarch64': 'linux-arm64.deb',
}


class FeedError(Exception):
    """Messages safe to display in public release job logs."""


def run_tool(args, folder, *, sign=False):
    env = {name: environ[name] for name in ('PATH', 'SystemRoot', 'WINDIR', 'TEMP', 'TMP') if name in environ}
    if sign:
        key = environ.get('TAURI_SIGNING_PRIVATE_KEY', '').strip()
        if not key or environ.get('TAURI_SIGNING_PRIVATE_KEY_PASSWORD'):
            raise FeedError('An unencrypted Tauri signing key is required')
        env.update(TAURI_SIGNING_PRIVATE_KEY=key, TAURI_SIGNING_PRIVATE_KEY_PASSWORD='')
    try:
        subprocess.run(args, env=env, cwd=folder, check=True, timeout=180, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        # Neither an external tool's command line nor its error output belongs in CI logs.
        raise FeedError('Tauri signing failed' if sign else 'Minisign verification failed') from None


def sign_file(source, digest, number, public_key):
    # The Tauri CLI always writes <filename>.sig alongside the input file.
    target = public_key.parent / source.name
    shutil.copyfile(source, target)
    with target.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
            raise FeedError('Release package changed before signing')
    cli = ROOT / 'node_modules/@tauri-apps/cli/tauri.js'
    run_tool(['node', cli, 'signer', 'sign', '--app-version', number, target], target.parent, sign=True)
    signature = Path(str(target) + '.sig').read_text(encoding='ascii').strip()
    # Tauri wraps both the minisign public key and the detached signature in base64.
    decoded = base64.b64decode(signature, validate=True)
    detached = Path(str(target) + '.minisig')
    detached.write_bytes(decoded)
    run_tool(['minisign', '-V', '-m', target, '-p', public_key, '-x', detached], target.parent)
    lines = decoded.decode('utf-8').splitlines()
    prefix = 'trusted comment: '
    if len(lines) != 4 or not lines[2].startswith(prefix):
        raise FeedError('Invalid trusted signature comment')
    fields = lines[2][len(prefix):].split('\t')
    for field, expected in [('version:', number), ('file:', target.name)]:
        if [v for v in fields if v.startswith(field)] != [field + expected]:
            raise FeedError('Signature is not bound to this release version and filename')
    return signature


def generate(tag, dist, output):
    number = version(tag)
    files = local_files(tag, dist)  # Validates all nine artifacts and SHA256SUMS.txt before signing.
    if output.resolve().is_relative_to(dist.resolve()):
        raise FeedError('Update manifests must be outside the release directory')
    config = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_bytes())['plugins']['updater']
    if config.get('requireSignedVersion') is not True:
        raise FeedError('The desktop updater must require signed versions')
    packages = {}
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / 'updater.pub'
        key.write_bytes(base64.b64decode(config['pubkey'], validate=True))
        for platform, suffix in PLATFORMS.items():
            name = f'Signal-Ledger-{number}-{suffix}'
            packages[platform] = (name, sign_file(dist / name, files[name][1], number, key))

    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        for site in ('github', 'gitee'):
            base = f'https://{site}.com/{REPO}/releases/download/{tag}/'
            manifest = {
                'version': number,
                'notes': f'Signal Ledger {tag} 已发布。更新后可继续使用本机的检测计划和历史记录。',
                'platforms': {platform: {'url': base + name, 'signature': signature}
                              for platform, (name, signature) in packages.items()},
            }
            path = Path(temp) / f'{site}.json'
            path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
        for path in Path(temp).glob('*.json'):
            path.replace(output / path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('dist_dir', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    try:
        generate(args.tag, args.dist_dir, args.output_dir)
    except FeedError as error:
        raise SystemExit(str(error)) from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise SystemExit('Check release checksums, updater configuration and file permissions') from None


if __name__ == '__main__':
    main()
