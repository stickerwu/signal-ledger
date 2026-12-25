import {build} from 'esbuild';
import {execFileSync} from 'node:child_process';
import {mkdirSync,readFileSync,writeFileSync} from 'node:fs';
mkdirSync('web/assets',{recursive:true});
await build({entryPoints:['ui/main.tsx'],bundle:true,minify:true,format:'iife',outfile:'web/assets/easyui.js',
 jsx:'automatic',define:{'process.env.NODE_ENV':'"production"'},legalComments:'eof'});
execFileSync(process.execPath,['node_modules/@tailwindcss/cli/dist/index.mjs','-i','ui/tailwind.css','-o','web/assets/easyui.css','--minify'],{stdio:'inherit'});
// Serve one ordered stylesheet so critical layout rules arrive together.
const styles=['assets/easyui','style','redesign','assets/focus-timeline','assets/observation-readability',
 'assets/modal','assets/plan-workflow','assets/compare-header','assets/comparison-cards',
 'assets/compare-brush','assets/compare-changes','assets/comparison','assets/compare-matches','assets/providers','assets/app-update'];
writeFileSync('web/assets/dashboard.css',styles.map(name=>readFileSync('web/'+name+'.css','utf8').replaceAll('\r\n','\n').trimEnd()).join('\n')+'\n');
