import {spawnSync} from 'node:child_process';
import {cpSync,existsSync,mkdirSync,mkdtempSync,symlinkSync,writeFileSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {assertNoLiveWorkbench} from './next-build-guard.mjs';

const frontendRoot=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const repoRoot=path.resolve(frontendRoot,'..');
const dataRoot=path.resolve(process.env.SCRIPT_TOOLBOX_DATA_DIR||path.join(repoRoot,'runtime'));
const requestedDist=process.env.SCRIPT_TOOLBOX_NEXT_DIST_DIR;
let buildRoot=frontendRoot;
const buildEnv={...process.env,NEXT_TELEMETRY_DISABLED:'1'};

if(!requestedDist){
  // A non-isolated build writes into frontend/.next, which the live dev server owns.
  assertNoLiveWorkbench({
    sessionFile:path.join(dataRoot,'workbench-session.json'),
    projectRoot:repoRoot,
  });
}

if(requestedDist){
  const workRoot=path.resolve(frontendRoot,'..','work');
  const outputRoot=path.resolve(frontendRoot,requestedDist);
  const relativeOutput=path.relative(workRoot,outputRoot);
  if(relativeOutput===''||relativeOutput==='..'||relativeOutput.startsWith(`..${path.sep}`)||path.isAbsolute(relativeOutput)){
    throw new Error('An isolated build output must be a subdirectory of this project\'s work directory');
  }
  const buildsRoot=path.join(workRoot,'frontend-builds');
  mkdirSync(buildsRoot,{recursive:true});
  buildRoot=mkdtempSync(path.join(buildsRoot,'run-'));
  // Next 15 static export uses distDir for final files but always compiles into
  // .next. Stage only source/config/public assets so that internal cache is also
  // isolated. Do not copy dotenv files, user data or existing build artifacts.
  for(const name of ['src','public','messages','next.config.mjs','next-env.d.ts',
    'postcss.config.mjs','tailwind.config.ts','tsconfig.json','.eslintrc.json',
    'package.json','package-lock.json']){
    const source=path.join(frontendRoot,name);
    if(existsSync(source))cpSync(source,path.join(buildRoot,name),{recursive:true});
  }
  const sourceModules=path.join(frontendRoot,'node_modules'),stagedModules=path.join(buildRoot,'node_modules');
  try{
    symlinkSync(sourceModules,stagedModules,'junction');
  }catch(cause){
    if(!['EPERM','EACCES','ENOTSUP'].includes(cause.code))throw cause;
    // Sandboxed Windows sessions can deny junctions. A plain dependency copy
    // keeps Node, TypeScript and Webpack resolution identical without relaxing
    // the sandbox or falling back to shared build caches.
    process.stdout.write('Directory links unavailable; copying installed dependencies into the isolated build.\n');
    cpSync(sourceModules,stagedModules,{recursive:true,filter:source=>!['.cache','.vite','.vite-temp'].includes(path.basename(source))});
  }
  const tempRoot=path.join(buildRoot,'tmp');mkdirSync(tempRoot);
  buildEnv.TEMP=tempRoot;buildEnv.TMP=tempRoot;
  buildEnv.SCRIPT_TOOLBOX_NEXT_DIST_DIR=path.relative(buildRoot,outputRoot);
  writeFileSync(path.join(buildRoot,'build-isolation.json'),JSON.stringify({source:frontendRoot,stage:buildRoot,output:outputRoot},null,2));
  process.stdout.write(`Isolated Next build: ${buildRoot}\nExport target: ${outputRoot}\n`);
}

// Use the staged CLI too: launching the original Next package with copied
// dependencies would load two React instances while prerendering.
const nextEntry=path.join(buildRoot,'node_modules','next','dist','bin','next');
const result=spawnSync(process.execPath,[nextEntry,'build',...process.argv.slice(2)],{
  cwd:buildRoot,env:buildEnv,stdio:'inherit',
});
if(result.error)throw result.error;
process.exitCode=result.status??1;
