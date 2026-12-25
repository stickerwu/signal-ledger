"""Freeze the Python service and copy the native Node.js executable for Tauri."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from desktop_paths import BIN_DIR, EXE, ROOT, binary, host_triple


# Only runtime resources belong in the sidecar. User databases, credentials,
# developer configuration, previous histories and downloaded updates stay out.
RESOURCE_PATTERNS = (
    'web/index.html', 'web/favicon.svg', 'web/app.js', 'web/*.css',
    'web/assets/*.js', 'web/assets/*.css', 'web/icons/*.svg', 'web/icons/LICENSE',
    'scripts/score.mjs', 'scripts/lm-score.mjs',
    'vendor/MODELTRACE-LICENSE.txt', 'vendor/*.mjs', 'vendor/unified_bank.json',
    'vendor/provenance.json', 'vendor/self-test.json',
    'vendor/lm-detector/LICENSE', 'vendor/lm-detector/*.mjs',
    'vendor/lm-detector/rerank.wasm', 'vendor/lm-detector/shared_detector.bin',
    'vendor/lm-detector/bank.json', 'vendor/lm-detector/self-test.json',
    'vendor/lm-detector/provenance.json', 'ui/BeUI-LICENSE.txt', 'ui/THIRD-PARTY-NOTICES.txt',
)


def runtime_files():
    for name in ('beui.js', 'beui.css', 'dashboard.css'):
        asset = ROOT / 'web' / 'assets' / name
        if not asset.is_file() or not asset.stat().st_size:
            raise SystemExit(f'Missing or empty {name}. Run npm run build to generate the dashboard assets first.')
    provenance = json.loads((ROOT / 'vendor/provenance.json').read_bytes())
    for name, key in (('unified_bank.json', 'bankSha256'), ('fingerprint-core-v6.mjs', 'scorerSha256')):
        if hashlib.sha256((ROOT / 'vendor' / name).read_bytes()).hexdigest() != provenance[key]:
            raise SystemExit(f'Pinned ModelTrace file changed: {name}. Check the file and line endings.')
    for pattern in RESOURCE_PATTERNS:
        matches = sorted(ROOT.glob(pattern))
        if not matches:
            raise SystemExit(f'Missing runtime resource: {pattern}')
        for path in matches:
            if path.name in ('easyui.js', 'easyui.css'):
                continue  # Ignore stale bundles from pre-Vue builds.
            if not path.is_file() or path.resolve() != path or path.name.startswith('.'):
                raise SystemExit(f'Unexpected resource: {path.relative_to(ROOT)}')
            yield path.relative_to(ROOT)


def native_node(triple):
    # PATH can point at a version-manager shim. Ask the selected Node process
    # for its real executable. Release jobs use the official setup-node toolcache.
    query = ('JSON.stringify({exe:process.execPath,version:process.versions.node,'
             'platform:process.platform,arch:process.arch,shared:process.config.variables.node_shared,'
             'release:process.release.name})')
    info = json.loads(subprocess.check_output(['node', '-p', query], cwd=ROOT))
    arch = 'arm64' if triple.startswith('aarch64') else 'x64'
    if (info['release'] != 'node' or int(info['version'].split('.')[0]) < 20 or info['shared']
            or info['platform'] != sys.platform or info['arch'] != arch):
        raise SystemExit(f'Use the official standalone Node.js 20+ binary for {triple}.')
    return Path(info['exe']).resolve(strict=True), info['version']


def freeze(folder):
    from PyInstaller.archive.readers import CArchiveReader

    files = list(runtime_files())
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--console',
               '--noupx', '--name', 'ledger-service', '--log-level', 'WARN',
               '--specpath', str(folder), '--distpath', str(folder / 'dist'),
               '--workpath', str(folder / 'build')]
    for file in files:
        command.extend(['--add-data', f'{ROOT / file}:{file.parent.as_posix()}'])
    subprocess.run([*command, str(ROOT / 'run.py')], cwd=ROOT, check=True)
    service = folder / 'dist' / ('ledger-service' + EXE)
    archive = CArchiveReader(service)
    for file in files:
        if archive.extract(str(file)) != (ROOT / file).read_bytes():
            raise SystemExit(f'Frozen runtime resource differs from source: {file}')
    return service


def main():
    triple = host_triple()
    node, version = native_node(triple)
    print(f'Preparing {triple} with Node.js {version}', flush=True)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ledger-build-') as work, \
            tempfile.TemporaryDirectory(dir=BIN_DIR) as staging:
        service = freeze(Path(work))
        runtime = Path(staging) / ('ledger-node' + EXE)
        shutil.copy2(node, runtime)
        if subprocess.check_output([runtime, '--version'], text=True).strip() != 'v' + version:
            raise SystemExit('The copied Node.js executable did not pass the version check.')
        frozen = Path(staging) / service.name
        shutil.copy2(service, frozen)
        os.replace(runtime, binary('node', triple))
        os.replace(frozen, binary('service', triple))
    print(f'Prepared ledger-service and ledger-node for {triple}.')


if __name__ == '__main__':
    main()
