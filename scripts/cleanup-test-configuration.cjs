// User-authorized cleanup through public host APIs; never reads key/chat files.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const apply = process.argv.includes('--apply');
const keptNormal = ['7801d747-f599-453b-a3bc-77e392a12ea9', '7bda437a-5971-4cac-9146-6fc967219577'];
const testSkills = new Set(['ec26571ea10e3f2efdbe5cde','5ff2c5936f670fe44f347c34','83f0d4c56e70af9b68337071','72654605c8cfe43f4714f20b','c44f98cd21d5ef78cab35d91']);
async function call(api, method, route, body) {
  const response = await fetch(api + route, {method, headers:{'content-type':'application/json'}, body:body ? JSON.stringify(body) : undefined});
  const data = await response.json(); assert(response.ok, method + ' ' + route + ' failed'); return data;
}
async function clean(api, demo) {
  const providers = await call(api, 'GET', '/providers');
  const boot = await call(api, 'GET', '/assistant/bootstrap');
  const kept = demo ? providers.filter(p=>['模拟在线图片','模拟文本辅助','模拟 ComfyUI'].includes(p.name)) : providers.filter(p=>keptNormal.includes(p.id) || p.kind === 'comfyui');
  if (!demo) {
    assert(keptNormal.every(id=>kept.some(p=>p.id===id && p.name.startsWith('apizn'))), 'Expected apizn suppliers changed; cleanup stopped');
    assert.equal(kept.filter(p=>p.kind!=='comfyui').length,2);
  }
  const removeProviders = providers.filter(p=>!kept.some(k=>k.id===p.id) && (!demo || p.name==='模拟在线视频' || /^验收图片接口|^验收 DashScope 原生|^供应商完整验收 /.test(p.name)));
  const removeSkills = boot.skills.filter(s=>testSkills.has(s.id) && s.name==='browser-review');
  const defaults = boot.skills.filter(s=>s.name==='storyboard-organizer');
  const text = kept.filter(p=>p.protocol==='openai_chat' && !p.image_protocol);
  assert.equal(text.length,1,'Expected one script supplier');
  const agent = boot.agents.find(a=>a.name==='漫剧创作助手');
  if (apply) {
    for(const p of removeProviders) await call(api,'DELETE','/providers/'+p.id);
    for(const s of removeSkills) await call(api,'DELETE','/assistant/skills/'+s.id);
    if(agent && !agent.connection_id) {
      const form=Object.fromEntries(['name','system_prompt','connection_id','skill_ids','allowed_tools','max_steps'].map(k=>[k,agent[k]]));
      form.connection_id=text[0].id;
      await call(api,'PUT','/assistant/agents/'+agent.id,form);
    }
    const after=await call(api,'GET','/providers'), skills=(await call(api,'GET','/assistant/bootstrap')).skills;
    assert(kept.every(k=>after.some(p=>p.id===k.id && p.has_key===k.has_key && p.model===k.model)));
    assert(defaults.every(k=>skills.some(s=>s.id===k.id)));
    assert(!skills.some(s=>removeSkills.some(r=>r.id===s.id)));
  }
  return {demo,applied:apply,removedProviders:removeProviders.map(p=>({id:p.id,name:p.name})),removedSkills:removeSkills.map(s=>({id:s.id,name:s.name})),defaultSkillsPreserved:defaults.length,keptProviders:kept.map(p=>({id:p.id,name:p.name,model:p.model})),agentSupplier:agent?.connection_id || text[0].id};
}
(async()=>{
  const report=[];
  report.push(await clean('http://127.0.0.1:17651',false));
  report.push(await clean('http://127.0.0.1:17661',true));
  const output=path.resolve(__dirname,'../work/configuration-cleanup.json');
  fs.mkdirSync(path.dirname(output),{recursive:true}); fs.writeFileSync(output,JSON.stringify(report,null,2));
  console.log(JSON.stringify(report,null,2));
})().catch(error=>{console.error(error.message);process.exitCode=1;});
