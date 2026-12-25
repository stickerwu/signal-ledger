// Only publish desktop outputs from the pinned Tauri icon generator.
import {execFileSync} from 'node:child_process';
import {existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const cli = join(root, 'node_modules/@tauri-apps/cli/tauri.js');
const output = join(root, 'src-tauri', 'icons');
const scratch = mkdtempSync(join(tmpdir(), 'ledger-icons-'));

function generate(source, platform) {
  const folder = join(scratch, platform);
  execFileSync(process.execPath, [cli, 'icon', join(root, 'desktop', source), '--output', folder],
    {cwd:root, stdio:'pipe'});
  return name => readFileSync(join(folder, name));
}

function windowIcon(ico) {
  // Tauri decodes the first ICO entry for the live window. Put the largest
  // entry first, retaining every original pixel payload and its file offset.
  if (ico.readUInt32LE(0) !== 0x10000) throw new Error('Invalid Windows icon');
  const entries = Array.from({length:ico.readUInt16LE(4)}, (_, i) =>
    ico.subarray(6 + i * 16, 6 + (i + 1) * 16));
  const width = entry => entry[0] || 256;
  if (![16, 24, 32, 48, 64, 256].every(size => entries.some(e => width(e) === size))) {
    throw new Error('Missing Windows icon sizes');
  }
  Buffer.concat(entries.sort((a,b) => width(b) - width(a))).copy(ico, 6);
  return ico;
}

try {
  const common = generate('icon.svg', 'common');
  const mac = generate('icon-macos.svg', 'mac');
  const icons = new Map([['icon.ico', windowIcon(common('icon.ico'))], ['icon.icns', mac('icon.icns')]]);
  for (const [name, size] of [['32x32.png',32], ['64x64.png',64], ['128x128.png',128],
                             ['128x128@2x.png',256], ['icon.png',512]]) {
    const png = common(name);
    if (png.readUInt32BE(16) !== size || png.readUInt32BE(20) !== size || png[25] !== 6) {
      throw new Error('Unexpected dimensions or missing alpha channel in ' + name);
    }
    icons.set(name, png);
  }
  // A plain 256px hicolor icon is separate from GTK's 128px @2x variant.
  icons.set('256x256.png', icons.get('128x128@2x.png'));
  mkdirSync(output, {recursive:true});
  for (const [name, bytes] of icons) {
    const path = join(output, name);
    if (!existsSync(path) || !readFileSync(path).equals(bytes)) writeFileSync(path, bytes);
  }
  console.log('Prepared Windows ICO, macOS ICNS and Linux PNG icons (32–512 px).');
} finally {
  rmSync(scratch, {recursive:true, force:true});
}
