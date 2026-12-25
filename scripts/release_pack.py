"""Stamp a tagged build, then validate and collect the five desktop artifacts."""
import argparse
import gzip
import hashlib
import io
import json
import lzma
from pathlib import Path
import plistlib
import re
import shutil
import struct
import tarfile
import tomllib
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
REPO = 'stickerwu/signal-ledger'
CHECKSUMS = 'SHA256SUMS.txt'
BINARIES = ('signal-ledger', 'ledger-service', 'ledger-node')
NOTICES = ('Node.txt', 'Python.txt', 'PyInstaller-COPYING.txt', 'certifi-LICENSE',
           'ModelTrace.txt', 'LM-Detector.txt', 'EasyUI.txt', 'Lucide.txt', 'Frontend.txt')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version(tag):
    # Windows fixed file version fields are unsigned 16-bit integers.
    part = r'(?:0|[1-9][0-9]{0,4})'
    require(re.fullmatch(rf'v{part}\.{part}\.{part}', tag)
            and max(map(int, tag[1:].split('.'))) <= 65535,
            'Expected a stable vX.Y.Z tag with components from 0 to 65535')
    return tag[1:]


def stamp(tag, root=ROOT):
    value = version(tag)
    changes = {}
    for name in ('package.json', 'package-lock.json', 'src-tauri/tauri.conf.json'):
        path = root / name
        document = json.loads(path.read_bytes())
        document['version'] = value
        if name == 'package-lock.json':
            document['packages']['']['version'] = value
        changes[path] = json.dumps(document, ensure_ascii=False, indent=2) + '\n'
    # tomllib is read-only. Change just the local crate, leaving dependencies locked.
    for name in ('Cargo.toml', 'Cargo.lock'):
        path = root / 'src-tauri' / name
        original = path.read_text(encoding='utf-8')
        packages = tomllib.loads(original)['package']
        if name == 'Cargo.toml':
            packages = [packages]
        app, = (p for p in packages if p['name'] == 'signal-ledger' and 'source' not in p)
        pattern = r'(?m)(^name = "signal-ledger"\nversion = ")' + re.escape(app['version']) + r'"$'
        changes[path], count = re.subn(pattern, rf'\g<1>{value}"', original)
        require(count == 1, f'Cannot identify application version in {name}')
    for path, text in changes.items():
        path.write_text(text, encoding='utf-8', newline='\n')


def layout(tag, updater=False):
    v = version(tag)
    prefix = f'Signal-Ledger-{v}-'
    groups = {'Signal-Ledger-windows-x64': {
        f'Signal Ledger_{v}_x64-setup.exe': prefix + 'windows-x64-setup.exe'}}
    for arch, deb in [('arm64', 'arm64'), ('x64', 'amd64')]:
        mac = f'Signal-Ledger-macos-{arch}'
        groups[mac] = {mac + '.zip': prefix + f'macos-{arch}.zip'}
        if updater:
            groups[mac][mac + '.app.tar.gz'] = prefix + f'macos-{arch}.app.tar.gz'
        groups[f'Signal-Ledger-linux-wslg-{arch}'] = {
            f'Signal Ledger_{v}_{deb}.deb': prefix + f'linux-{deb}.deb',
            f'Signal-Ledger-linux-wslg-{arch}.tar.gz': prefix + f'linux-{arch}.tar.gz'}
    return groups


def filenames(tag):
    return sorted(name for files in layout(tag).values() for name in files.values())


def release_filenames(tag):
    return sorted(name for files in layout(tag, updater=True).values() for name in files.values())


def local_files(tag, directory):
    names = release_filenames(tag)
    require(not directory.is_symlink() and {p.name for p in directory.iterdir()} == {*names, CHECKSUMS},
            'Expected nine release files and SHA256SUMS.txt')
    files = {}
    for name in [*names, CHECKSUMS]:
        path = directory / name
        require(not path.is_symlink() and path.is_file() and path.stat().st_size > 0, f'Invalid file: {name}')
        with path.open('rb') as stream:
            files[name] = (path.stat().st_size, hashlib.file_digest(stream, 'sha256').hexdigest())
    actual = (directory / CHECKSUMS).read_text(encoding='ascii').splitlines()
    require(sorted(actual) == sorted(f'{files[name][1]}  {name}' for name in names),
            'SHA256SUMS.txt does not match the release packages')
    return files


def pe_machine(data):
    require(data[:2] == b'MZ' and len(data) >= 64, 'Invalid Windows binary')
    offset, = struct.unpack_from('<I', data, 60)
    require(data[offset:offset+4] == b'PE\0\0', 'Invalid PE signature')
    return struct.unpack_from('<H', data, offset + 4)[0]


def check_windows(path, v):
    # NSIS itself runs as x86. Check its solid LZMA payload for the x64 app and
    # sidecars instead of inferring the installed architecture from the stub.
    data = path.read_bytes()
    require(pe_machine(data) == 0x14c, 'Unexpected NSIS executable')
    offset = data.index(b'\xef\xbe\xad\xdeNullsoftInst') - 4
    header_size, archive_size = struct.unpack_from('<II', data, offset + 20)
    require(offset + archive_size == len(data) and
            zlib.crc32(memoryview(data)[512:-4]) == int.from_bytes(data[-4:], 'little'),
            'Incomplete NSIS archive or bad CRC')
    require(('ProductVersion\0' + v + '\0').encode('utf-16le') in data[:offset],
            'Unexpected Windows version')
    stream = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=64 * 1024**2)
    # NSIS omits the uncompressed-size field in the LZMA header.
    start = offset + 28
    compressed = data[start:start+5] + b'\xff' * 8 + data[start+5:-4]
    raw = stream.decompress(compressed, max_length=512 * 1024**2)
    require(stream.eof and int.from_bytes(raw[:4], 'little') == header_size, 'Invalid NSIS header')
    header = raw[4:4+header_size].decode('utf-16le', errors='replace')
    for file in [n + '.exe' for n in BINARIES] + list(NOTICES):
        require(file + '\0' in header, f'Windows installer missing {file}')
    pos, x64_count = 4 + header_size, 0
    while pos < len(raw):
        size, = struct.unpack_from('<I', raw, pos)
        block = memoryview(raw)[pos+4:pos+4+size]
        require(len(block) == size, 'Truncated NSIS record')
        if block[:2] == b'MZ' and pe_machine(block) == 0x8664:
            x64_count += 1
        pos += 4 + size
    require(x64_count == len(BINARIES), 'Expected the three x64 Windows binaries')


def check_mac_update(z, update):
    # ditto can include a separate __MACOSX metadata tree. Compare the actual
    # .app, including its signed executables, Info.plist and CodeResources.
    root = 'Signal Ledger.app'
    expected = {p.filename for p in z.infolist() if p.filename.startswith(root + '/') and not p.is_dir()}
    with gzip.open(update, 'rb') as raw, tarfile.open(fileobj=raw, mode='r|') as archive:
        for item in archive:
            name = item.name.removeprefix('./')
            require((name == root or name.startswith(root + '/')) and '..' not in name.split('/'),
                    'Unexpected macOS update path')
            if item.isdir():
                continue
            require(item.isfile() and name in expected, 'Unexpected macOS update file')
            expected.remove(name)
            if name.startswith(root + '/Contents/MacOS/'):
                require(item.mode & 0o111, f'Not executable in macOS update: {name}')
            with archive.extractfile(item) as f, z.open(name) as original:
                require(hashlib.file_digest(f, 'sha256').digest() == hashlib.file_digest(original, 'sha256').digest(),
                        f'macOS ZIP and update differ: {name}')
        while raw.read(1024 * 1024):
            pass
    require(not expected, 'Incomplete macOS update')


def check_mac(path, v, arch, update=None):
    base = 'Signal Ledger.app/Contents/'
    with zipfile.ZipFile(path) as z:
        require(z.testzip() is None and len(z.namelist()) == len(set(z.namelist())), 'Invalid macOS ZIP')
        info = plistlib.loads(z.read(base + 'Info.plist'))
        require(info['CFBundleIdentifier'] == 'io.github.stickerwu.signalledger'
                and info['CFBundleShortVersionString'] == info['CFBundleVersion'] == v
                and info['CFBundleExecutable'] == 'signal-ledger', 'Unexpected macOS app or version')
        require(z.getinfo(base + '_CodeSignature/CodeResources').file_size, 'Missing signature metadata')
        for name in NOTICES:
            require(z.getinfo(base + 'Resources/notices/' + name).file_size, f'Missing {name}')
        for name in BINARIES:
            item = z.getinfo(base + 'MacOS/' + name)
            with z.open(item) as f:
                magic, cpu = struct.unpack('<II', f.read(8))
            require(item.external_attr >> 16 & 0o111 and magic == 0xfeedfacf
                    and cpu == (0x100000c if arch == 'arm64' else 0x1000007),
                    f'Expected executable Mach-O {arch}: {name}')
        if update is not None:
            check_mac_update(z, update)


def linux_files(stream, arch):
    files = {}
    with gzip.GzipFile(fileobj=stream, mode='rb') as raw, tarfile.open(fileobj=raw, mode='r|') as archive:
        for item in archive:
            if item.isdir():
                continue
            name = item.name.removeprefix('./')
            require(item.isfile() and name not in files and name.startswith('usr/')
                    and '..' not in name.split('/'), 'Unexpected entry in Linux package')
            with archive.extractfile(item) as f:
                digest = hashlib.sha256()
                header = f.read(20)
                digest.update(header)
                if name.startswith('usr/bin/'):
                    require(item.mode & 0o111 and header.startswith(b'\x7fELF\x02\x01')
                            and int.from_bytes(header[18:20], 'little') == (183 if arch == 'arm64' else 62),
                            f'Expected executable ELF {arch}: {name}')
                while chunk := f.read(1024 * 1024):
                    digest.update(chunk)
                files[name] = digest.digest()
        # Consume the gzip trailer too, so a truncated archive cannot be published.
        while raw.read(1024 * 1024):
            pass
    for name in BINARIES:
        require('usr/bin/' + name in files, f'Missing binary: {name}')
    for name in NOTICES:
        require(any(p.endswith('/notices/' + name) for p in files), f'Missing {name}')
    return files


def check_linux(deb, tar, v, arch):
    # Tauri emits a standard ar archive with gzipped control and data members.
    members = {}
    with deb.open('rb') as f:
        require(f.read(8) == b'!<arch>\n', 'Invalid Debian package')
        while header := f.read(60):
            name = header[:16].decode('ascii').rstrip(' /')
            size = int(header[48:58])
            require(header[58:] == b'\x60\n' and name not in members, 'Invalid ar header')
            members[name] = f.read(size)
            require(len(members[name]) == size, 'Truncated Debian package')
            if size % 2:
                f.read(1)
    require(members['debian-binary'] == b'2.0\n', 'Unexpected Debian format')
    with tarfile.open(fileobj=io.BytesIO(members['control.tar.gz']), mode='r:gz') as z:
        control = z.extractfile('control').read().decode('utf-8').splitlines()
        platform = 'amd64' if arch == 'x64' else 'arm64'
        require({'Package: signal-ledger', 'Version: ' + v, 'Architecture: ' + platform} <= set(control),
                'Unexpected Debian package, version or architecture')
    deb_files = linux_files(io.BytesIO(members['data.tar.gz']), arch)
    with tar.open('rb') as f:
        require(linux_files(f, arch) == deb_files, 'DEB and tar.gz payloads differ')


def collect(tag, source, output, updater=False):
    v, groups = version(tag), layout(tag, updater)
    source, output = Path(source), Path(output)
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())),
            'Output directory must be empty')
    require({p.name for p in source.iterdir()} == set(groups), 'Expected the five desktop artifacts')
    for group, mapping in groups.items():
        folder = source / group
        require(folder.is_dir() and not folder.is_symlink()
                and {p.name for p in folder.iterdir()} == set(mapping)
                and all((folder / n).is_file() and not (folder / n).is_symlink() for n in mapping),
                f'Unexpected contents in {group}')
        arch = group.rsplit('-', 1)[1]
        paths = [folder / n for n in mapping]
        if '-windows-' in group:
            check_windows(paths[0], v)
        elif '-macos-' in group:
            check_mac(paths[0], v, arch, paths[1] if updater else None)
        else:
            check_linux(*paths, v, arch)
        print(f'Validated {group}')
    output.mkdir(parents=True, exist_ok=True)
    for group, mapping in groups.items():
        for name, target in mapping.items():
            shutil.copyfile(source / group / name, output / target)
    with (output / CHECKSUMS).open('w', encoding='ascii', newline='\n') as sums:
        for name in (release_filenames(tag) if updater else filenames(tag)):
            with (output / name).open('rb') as f:
                sums.write(hashlib.file_digest(f, 'sha256').hexdigest() + '  ' + name + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('version').add_argument('tag')
    collect_cmd = commands.add_parser('collect')
    collect_cmd.add_argument('tag')
    collect_cmd.add_argument('input_dir', type=Path)
    collect_cmd.add_argument('output_dir', type=Path)
    collect_cmd.add_argument('--updater', action='store_true', help='Include both macOS .app.tar.gz updates')
    args = parser.parse_args()
    if args.command == 'version':
        stamp(args.tag)
    else:
        collect(args.tag, args.input_dir, args.output_dir, updater=args.updater)


if __name__ == '__main__':
    main()
