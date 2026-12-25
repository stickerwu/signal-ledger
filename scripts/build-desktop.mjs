import {execFileSync} from 'node:child_process';
import {existsSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const win = process.platform === 'win32';
const venv = join(root,'.venv',win?'Scripts/python.exe':'bin/python');
const python = process.env.SIGNAL_LEDGER_PYTHON || (existsSync(venv) ? venv : win ? 'python' : 'python3');
const run = (bin, ...args) => execFileSync(bin, args, {cwd:root, stdio:'inherit'});
run(process.execPath, 'ui/build.mjs');
run(python, 'scripts/notices.py');
run(python, 'scripts/prepare-desktop.py');
run(python, 'scripts/smoke-desktop.py');
