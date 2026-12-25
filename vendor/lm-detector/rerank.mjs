// Adapted from the MIT-licensed shared/rerank.ts at Ikaleio/dubias 567fb2b.
// The kernel is vendored, never loaded from an update payload or a network URL.
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

function kernel() {
  const bytes = readFileSync(new URL('./rerank.wasm', import.meta.url));
  if (createHash('sha256').update(bytes).digest('hex') !== 'cd6eed00ebec2dcfd67e8259f2fbd7609b84fc06a639ac90fd0c0368924d1d34') {
    throw Error('Unexpected shortlist kernel');
  }
  const module = new WebAssembly.Module(bytes);
  if (WebAssembly.Module.imports(module).length) throw Error('Unexpected kernel imports');
  return new WebAssembly.Instance(module).exports;
}

// Each candidate has a count, then that many triples of length-prefixed answers.
export function validateReferences(rows, count) {
  if (!Array.isArray(rows) || rows.length !== count || count < 2) throw Error('Unpaired references');
  for (const row of rows) {
    if (!Array.isArray(row) || !Number.isInteger(row[0]) || row[0] < 1 || row[0] > 256) throw Error('Invalid groups');
    let pos = 1;
    for (let i = 0; i < row[0] * 3; i++) {
      const length = row[pos++];
      if (!Number.isInteger(length) || length < 80 || length > 4096 || pos + length > row.length) throw Error('Invalid length');
      for (const end = pos + length; pos < end; pos++) {
        if (!Number.isInteger(row[pos]) || row[pos] < 1 || row[pos] > 355) throw Error('Invalid number');
      }
    }
    if (pos !== row.length) throw Error('Invalid reference triple');
  }
}

export function rerank(scores, answers, references, version) {
  if (answers.length !== 3 || answers.some(a => a.length < 80)) return scores;
  if (![1, 2].includes(version)) throw Error('Unsupported shortlist version');
  const top = scores.map((_, i) => i).sort((a, b) => scores[b] - scores[a]).slice(0, 4);
  const query = answers.flatMap(a => [a.length, ...a]);
  const size = 1 + top.reduce((n, i) => n + references[i].length, 0) + query.length;
  const api = kernel();
  const offset = api.allocate(size);
  const input = new Uint32Array(api.memory.buffer, offset, size);
  input[0] = top.length;
  let pos = 1;
  for (const i of top) {
    input.set(references[i], pos);
    pos += references[i].length;
  }
  input.set(query, pos);
  const output = version === 2 ? api.adjust_v2() : api.adjust();
  if (!output) throw Error('Invalid shortlist input');
  const delta = new Float64Array(api.memory.buffer, output, top.length);
  const ranking = scores.slice();
  top.forEach((i, j) => { ranking[i] += delta[j]; });
  if (!ranking.every(Number.isFinite)) throw Error('Invalid shortlist output');
  return ranking;
}
