"""Include the relevant SDK and vendored licenses in every installation."""
import importlib.metadata
import shutil
import subprocess
import sys
import sysconfig
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
notices = root / 'src-tauri' / 'notices'
notices.mkdir(exist_ok=True)
for name, asset in {
    'ModelTrace': 'vendor/MODELTRACE-LICENSE.txt', 'LM-Detector': 'vendor/lm-detector/LICENSE',
    'EasyUI': 'ui/easyui/LICENSE', 'Lucide': 'web/icons/LICENSE', 'Frontend': 'ui/THIRD-PARTY-NOTICES.txt',
}.items():
    shutil.copyfile(root / asset, notices / (name + '.txt'))


def license_file(product, choices, upstream):
    path = next((p for p in choices if p.is_file()), None)
    if path:
        contents = path.read_bytes()
    else:
        with urllib.request.urlopen(upstream, timeout=40) as response:
            contents = response.read(2_000_000)
    if len(contents) < 500 or b'license' not in contents.lower():
        raise RuntimeError(f'Missing license: {product}')
    (notices / (product+'.txt')).write_bytes(contents)

node = Path(subprocess.check_output(['node','-p','process.execPath'],text=True).strip())
version = subprocess.check_output([node,'--version'],text=True).strip()
license_file('Node', [node.with_name('LICENSE'), node.parent.parent / 'LICENSE'],
             f'https://raw.githubusercontent.com/nodejs/node/{version}/LICENSE')
license_file('Python', [Path(sys.base_prefix)/'LICENSE.txt', Path(sysconfig.get_path('stdlib'))/'LICENSE.txt'],
             'https://raw.githubusercontent.com/python/cpython/v'+sys.version.split()[0]+'/LICENSE')
for name in ['PyInstaller','certifi']:
    package=importlib.metadata.distribution(name)
    for file in package.files or []:
        if '.dist-info/licenses/' in str(file) or file.name == 'LICENSE':
            shutil.copyfile(package.locate_file(file),notices / (name+'-'+file.name))
