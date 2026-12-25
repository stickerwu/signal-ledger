import {build} from 'vite';
import vue from '@vitejs/plugin-vue';
import {readFileSync,writeFileSync} from 'node:fs';

// Compile the templates ahead of time: the local webview has a self-only script policy.
await build({
  configFile:false,publicDir:false,plugins:[vue()],
  define:{'process.env.NODE_ENV':JSON.stringify('production')},
  build:{target:'es2022',outDir:'web/assets',emptyOutDir:false,
    lib:{entry:'ui/main.ts',name:'LedgerUI',formats:['iife'],fileName:()=> 'beui.js',cssFileName:'beui'},
    cssCodeSplit:false,reportCompressedSize:false}
});
// One ordered sheet keeps the native title bar and the page in sync on first paint.
const styles=['assets/reset','style','redesign','assets/focus-timeline','assets/observation-readability',
 'assets/plan-workflow','assets/compare-header','assets/comparison-cards','assets/compare-brush',
 'assets/compare-changes','assets/comparison','assets/compare-matches','assets/app-update',
 'assets/beui','assets/workspace','assets/live-cards','assets/automation-page','assets/temporary-page',
 'assets/providers-page','assets/settings-page'];
writeFileSync('web/assets/dashboard.css',styles.map(name=>readFileSync('web/'+name+'.css','utf8').replaceAll('\r\n','\n').trimEnd()).join('\n')+'\n');
