"""Native Tauri binary names shared by the packager and its smoke test."""
import platform
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = ROOT / 'src-tauri' / 'binaries'
EXE = '.exe' if sys.platform == 'win32' else ''


def host_triple():
    details = subprocess.check_output(['rustc', '-vV'], text=True, encoding='utf-8')
    host = re.search(r'^host: (\S+)$', details, re.MULTILINE)
    cpu = platform.machine().lower()
    arch = {'amd64': 'x86_64', 'arm64': 'aarch64'}.get(cpu, cpu)
    os = {'win32': 'pc-windows-msvc', 'darwin': 'apple-darwin', 'linux': 'unknown-linux-gnu'}.get(sys.platform)
    if not host or not os or arch not in ('x86_64', 'aarch64') or host[1] != f'{arch}-{os}' or sys.maxsize <= 2**32:
        raise SystemExit('Use a native x64 or arm64 build machine with matching Python and Rust toolchains.')
    return host[1]


def binary(name, triple):
    return BIN_DIR / f'ledger-{name}-{triple}{EXE}'
