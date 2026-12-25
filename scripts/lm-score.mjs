import fs from 'node:fs';
import { webcrypto } from 'node:crypto';
import { generateChallenges } from '../vendor/lm-detector/challenge-browser.mjs';
import { decodeDetector } from '../vendor/lm-detector/detector-codec.mjs';
import { validateReferences } from '../vendor/lm-detector/rerank.mjs';
import { analyzeSharedOutputs, supportsSharedDetector } from '../vendor/lm-detector/shared-detector.mjs';

globalThis.crypto ??= webcrypto;
const input = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
const shortlist = input.profile === 'shortlist';
if (process.argv[2] === 'challenges') {
  process.stdout.write(JSON.stringify(generateChallenges(3, [], shortlist)));
} else {
  if (typeof input.detector !== 'string' || input.detector.length > 21_333_336) throw Error('Invalid detector size');
  const binary = Buffer.from(input.detector, 'base64');
  if (binary.length < 8 || binary.length > 16_000_000) throw Error('Invalid detector size');
  const header = binary.readUInt32LE();
  const start = Math.ceil((4 + header) / 4) * 4;
  if (header > 1_000_000 || start >= binary.length || (binary.length - start) % 4) throw Error('Invalid detector header');
  const floatCount = (binary.length - start) / 4;
  let expanded = 0;
  JSON.parse(binary.toString('utf8', 4, 4 + header), (_, value) => {
    if (value && typeof value === 'object' && Object.hasOwn(value, '$f32')) {
      const { $f32: offset, n } = value;
      if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(n) || offset < 0 || n < 1 ||
          offset + n > floatCount || (expanded += n) > floatCount) throw Error('Invalid detector vector');
    }
    return value;
  });
  const artifact = decodeDetector(binary);
  if (!supportsSharedDetector(input.metadata, artifact) ||
      input.metadata.reference_sha256 !== artifact.source_reference_sha256) throw Error('Unpaired LM Detector files');
  if (shortlist !== !!artifact.rerank || (shortlist && ![1, 2].includes(artifact.rerank_version ?? 1))) throw Error('Unpaired shortlist version');
  if (shortlist) validateReferences(artifact.rerank, artifact.model_ids.length);
  const options = { nearbyPairGate: shortlist || input.profile === 'nearby' };
  process.stdout.write(JSON.stringify(analyzeSharedOutputs(input.outputs, input.metadata, artifact, options)));
}
