import fs from 'node:fs';
// Both implementations are pinned locally. Never import a URL or path from a downloaded bank.
if (process.argv[2] === 'challenges-v6') {
  const {generateChallenges}=await import('../vendor/challenges-v6.mjs');
  process.stdout.write(JSON.stringify(generateChallenges(3)));
} else {
  const input=JSON.parse(fs.readFileSync(0,'utf8'));
  const bank=input.bank||JSON.parse(fs.readFileSync(new URL('../vendor/unified_bank.json',import.meta.url),'utf8'));
  if (!['absolute-dominance-v6-bank','robust-number-fingerprint-bank'].includes(bank.schema)) {
    throw Error('Unsupported ModelTrace schema');
  }
  const {analyzeGlobalOutputs}=bank.schema==='absolute-dominance-v6-bank'
    ? await import('../vendor/fingerprint-core-v6.mjs')
    : await import('../vendor/fingerprint-core.mjs');
  process.stdout.write(JSON.stringify(analyzeGlobalOutputs(input.outputs,bank)));
}
