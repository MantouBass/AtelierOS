const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {createBoundedWriter} = require('../bounded-log.cjs');

test('bounded logs rotate with intact UTF-8 and retain only named backups', () => {
  const root=path.resolve(__dirname,'../../work/global-review-20261105');
  fs.mkdirSync(root,{recursive:true});
  const dir=fs.mkdtempSync(path.join(root,'log-test-'));
  const file=path.join(dir,'synthetic.log'),write=createBoundedWriter(file,12,2);
  write('一二三四五六七八九十');
  const files=fs.readdirSync(dir);
  assert.equal(files.length,3);
  const content=['.2','.1',''].map(suffix=>fs.readFileSync(file+suffix));
  assert.ok(content.every(bytes=>bytes.length<=12));
  assert.ok(content.every(bytes=>!bytes.toString('utf8').includes('\uFFFD')));
  assert.equal(Buffer.concat(content).toString('utf8'),'一二三四五六七八九十');
  write('abcdefghijklmno');
  assert.equal(fs.readdirSync(dir).length,3);
  assert.ok(fs.readdirSync(dir).every(name=>fs.statSync(path.join(dir,name)).size<=12));
});

test('a failed log write warns once and does not throw into the launcher',()=>{
  const dir=path.resolve(__dirname,'../../work/global-review-round2-20261105');fs.mkdirSync(dir,{recursive:true});
  const file=path.join(dir,'not-a-directory');fs.writeFileSync(file,'synthetic');let warnings=0;
  const write=createBoundedWriter(path.join(file,'child.log'),12,2,()=>warnings++);
  assert.equal(write('first'),false);assert.equal(write('second'),false);assert.equal(warnings,1);
});
