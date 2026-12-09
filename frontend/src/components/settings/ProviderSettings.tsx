'use client';

import {useCallback, useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {rovingKeyDown} from '@/lib/a11y';
import {Plus, X} from 'lucide-react';
import {creationError, type Connection} from '@/lib/creationApi';
import {providerApi, providerForm, type ModelInfo, type ProviderForm, type ProviderPreset} from '@/lib/providerApi';
import ModelSelect from '@/components/shared/ModelSelect';
import GlobalNetworkSettings,{NetworkPolicySummary} from './GlobalNetworkSettings';
import './providers.css';

const onlineFormats: Record<string,string> = {
  openai_chat: 'OpenAI 兼容（OpenAI / DeepSeek / Grok）/v1/chat/completions',
  codex_responses: 'Codex /v1/responses',
  gemini: 'Gemini /v1beta/models/模型名:streamGenerateContent',
  claude: 'Claude /v1/messages',
};
const localFormats: Record<string,string> = {
  ollama: 'Ollama（/v1/chat/completions）',
  lm_studio: 'LM Studio（/v1/chat/completions）',
  llama_cpp: 'llama.cpp（/v1/chat/completions）',
  unsloth: 'Unsloth（/v1/chat/completions）',
  openai_chat: 'OpenAI 兼容本地端口（/v1/chat/completions）',
};
const labels: Record<string,string> = {
  moss_audio:'MOSS声音（已退役）',
  openai_chat:'OpenAI 兼容',
  codex_responses:'Codex',
  gemini:'Gemini',
  claude:'Claude',
  ollama:'Ollama',
  lm_studio:'LM Studio',
  llama_cpp:'llama.cpp',
  unsloth:'Unsloth',
  comfyui:'ComfyUI',
};

const fallback='选择上方任一模板可自动填好 URL 与请求格式；也可以直接手填下面的字段。';

export default function ProviderSettings() {
  const [rows,setRows]=useState<Connection[]>([]), [presets,setPresets]=useState<ProviderPreset[]>([]);
  const [kind,setKind]=useState<'online'|'local'|'comfyui'>(()=>typeof window!=='undefined'&&window.location.hash==='#/settings/providers/comfyui'?'comfyui':'online');
  useEffect(()=>{const change=()=>{if(window.location.hash==='#/settings/providers/comfyui')setKind('comfyui');};change();window.addEventListener('hashchange',change);return()=>window.removeEventListener('hashchange',change);},[]);
  const [editor,setEditor]=useState<{row?:Connection;kind:ProviderForm['kind']}|null>(null);
  const closeEditor=useCallback(()=>setEditor(null),[]);
  const [error,setError]=useState<{message:string; afterSave?:boolean}>(),[loading,setLoading]=useState(true);
  const listRequest=useRef(0);
  const load=useCallback(async(afterSave=false)=>{
    const ticket=++listRequest.current;
    setLoading(true);
    try{
      const [connections,options]=await Promise.all([providerApi.list(),providerApi.options()]);
      if(ticket!==listRequest.current)return;
      setRows(connections);setPresets(options.presets);setError(undefined);
    }catch(e){if(ticket===listRequest.current)setError({message:creationError(e),afterSave});}
    finally{if(ticket===listRequest.current)setLoading(false);}
  },[]);
  useEffect(()=>{const listRef=listRequest;void load();return ()=>{++listRef.current;};},[load]);
  const remove=async(row:Connection)=>{
    if(!window.confirm(`删除供应商“${row.name}”？这会同时移除模型配置。`))return;
    try{await providerApi.remove(row.id,row.revision);await load();}catch(e){setError({message:creationError(e)});}
  };
  return <section className="mantou-providers" aria-label="API供应商">
    <h2 className="ap-h2">API供应商</h2>
    <p className="ap-sub">配置在线 API、本机推理（Ollama / LM Studio / llama.cpp / Unsloth）与本地 ComfyUI；点开卡片可编辑模型、密钥与生成参数。</p>
    <GlobalNetworkSettings/>
    <div className="provider-scope-tabs" role="tablist" aria-label="API 供应商类型" onKeyDown={rovingKeyDown}>
      {(['online','local','comfyui'] as const).map(value => (
        <button key={value} id={`provider-tab-${value}`} type="button" role="tab" aria-selected={kind===value}
          aria-controls="provider-cards" tabIndex={kind===value ? 0 : -1} className={kind===value ? 'active' : ''} onClick={()=>setKind(value)}>
          {value==='online' ? '在线 API' : value==='local' ? '本地模型' : '本地 ComfyUI'}
        </button>
      ))}
    </div>
    {error && <div role="alert" className="ap-alert red mb-3 flex flex-wrap items-center gap-2">
      <span>{error.afterSave && '已保存，列表刷新失败：'}{error.message}</span>
      <button type="button" className="control-button underline" onClick={()=>void load(error.afterSave)}>重新读取供应商列表</button>
    </div>}
    {loading && <p role="status">正在读取供应商…</p>}
    <div id="provider-cards" role="tabpanel" aria-labelledby={`provider-tab-${kind}`} className="ap-grid3 provider-cards">
      {rows.filter(row=>row.kind===kind).map(row => {
        const count = row.selected_models?.length ?? 0;
        return <div key={row.id} className="relative min-w-0">
          <button type="button" className={`ap-prov provider-card h-full w-full${row.is_default ? ' is-default' : ''}${!row.enabled ? ' off' : ''}`}
            aria-label={'编辑 '+row.name} onClick={()=>setEditor({row,kind:row.kind})}
            onKeyDown={e => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                setEditor({row, kind: row.kind});
              }
            }}>
            <span className="top provider-card-head">
              <span className="ava provider-card-avatar" aria-hidden="true">{Array.from(row.name.trim())[0]?.toUpperCase() || '?'}</span>
              <span className="nm provider-card-name" title={row.name}>{row.name}</span>
            </span>
            <span className="tags provider-card-foot">
              <span className="ap-chip cyan provider-card-tag">{labels[row.kind==='comfyui' ? 'comfyui' : row.request_format || row.protocol] || row.protocol}</span>
              {(row.kind==='online'||row.kind==='local') && count>1 && <span className="ap-chip violet provider-card-tag">{count} 个模型</span>}
              {row.is_default && <span className="ap-chip green provider-card-badge">当前</span>}
              {!row.enabled && <span className="ap-chip amber provider-card-tag">已停用</span>}
            </span>
          </button>
          <button type="button" className="provider-card-delete" aria-label={'删除 '+row.name} title={'删除 '+row.name} onClick={()=>void remove(row)}><X size={13}/></button>
        </div>;
      })}
      <button type="button" className="ap-prov prov-add provider-card provider-card-add" onClick={()=>setEditor({kind})}>
        <Plus size={20} aria-hidden="true"/><span>{kind==='comfyui' ? '添加 ComfyUI' : kind==='local' ? '添加本地模型' : '添加在线 API'}</span>
      </button>
    </div>
    {editor && createPortal(editor.row?.protocol==='moss_audio' ? <div role="dialog" aria-modal="true" aria-label="已退役MOSS连接资料" className="mantou-provider-backdrop">
      <section className="mantou-provider-dialog" tabIndex={-1}><h3>{editor.row.name} · 已退役</h3>
        <p>仅展示保留的脱敏配置；不读取密钥、不测试、不获取模型、不重新启用。</p>
        <dl><dt>原连接ID</dt><dd>{editor.row.id}</dd><dt>API URL</dt><dd>{editor.row.base_url}</dd>
          <dt>原模型</dt><dd>{editor.row.model}</dd><dt>原启用标记（历史）</dt><dd>{editor.row.enabled?'启用':'停用'}</dd>
          <dt>密钥存储状态</dt><dd>{editor.row.has_key?'原存储保留（不读取）':'未记录'}</dd></dl>
        <button type="button" className="control-button" onClick={closeEditor}>关闭退役配置资料</button>
      </section>
    </div> : <ProviderDialog key={editor.row?.id||editor.kind} row={editor.row} kind={editor.kind} presets={presets} close={closeEditor} saved={()=>{closeEditor();void load(true);}}/>, document.body)}
  </section>;
}

function ProviderDialog({row:initialRow,kind,presets,close,saved}:{row?:Connection;kind:ProviderForm['kind'];presets:ProviderPreset[];close:()=>void;saved:()=>void}) {
  const [row,setRow]=useState(initialRow);
  const [form,setForm]=useState<ProviderForm>(()=>providerForm(row,kind));
  const current=useRef(form);current.current=form;
  const [models,setModels]=useState<ModelInfo[]>(row?.model_catalog||[]);
  const [manual,setManual]=useState(false),[showKey,setShowKey]=useState(false);
  const [modelQuery,setModelQuery]=useState(''),[extraModel,setExtraModel]=useState('');
  const [status,setStatus]=useState(''),[busy,setBusy]=useState('');
  const [saving,setSaving]=useState(false),[conflict,setConflict]=useState(false);
  const actionSequence=useRef(0);
  const saveLock=useRef(false),modelSequence=useRef(0),mounted=useRef(true),initial=useRef(true);
  const dialog=useRef<HTMLDivElement>(null),nameInput=useRef<HTMLInputElement>(null);
  const comfy=form.kind==='comfyui';
  const isLocalModel=form.kind==='local';
  const scopedPresets=presets.filter(p=>(p.kind||'online')===form.kind);
  const availableFormats=isLocalModel?localFormats:onlineFormats;

  const storedKeyUsable=row?.has_key&&row.base_url===form.base_url&&row.protocol===form.request_format&&!form.clear_key;
  const selected=presets.find(p=>p.id===form.preset_id);
  const set=<K extends keyof ProviderForm>(key:K,value:ProviderForm[K])=>{if(!saveLock.current)setForm(old=>({...old,[key]:value}));};
  const requestClose=()=>{if(!saveLock.current)close();};
  function changeScope(values:Partial<ProviderForm>){
    if(saveLock.current)return;
    modelSequence.current++;actionSequence.current++;setShowKey(false);setModels([]);setModelQuery('');setExtraModel('');setStatus('');setBusy('');
    setForm(old=>({...old,...values,api_key:'',clear_key:false,model_catalog:[],selected_models:[]}));
  }
  useEffect(()=>{
    mounted.current=true;
    const before=document.activeElement as HTMLElement|null;
    nameInput.current?.focus({preventScroll:true});
    const listener=(e:KeyboardEvent)=>{
      if(e.key==='Escape'){e.preventDefault();if(!saveLock.current)close();}
      if(e.key==='Tab'&&dialog.current){const elements=Array.from(dialog.current.querySelectorAll<HTMLElement>('button:not([disabled]),a[href],input:not([disabled]),select:not([disabled]),summary')).filter(node=>node.getClientRects().length>0);const first=elements[0],last=elements.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Request counter: cleanup must invalidate the latest token, not a captured value.
    document.addEventListener('keydown',listener);return()=>{mounted.current=false;modelSequence.current++;actionSequence.current++;document.removeEventListener('keydown',listener);before?.focus();};
  },[close]);
  // Model checks follow URL/key/format edits, not opening a saved card.
  useEffect(()=>{
    if(initial.current){initial.current=false;return;}
    const value=current.current;
    if(saveLock.current||comfy||!value.base_url||(value.kind==='online'&&!value.api_key&&(!row?.has_key||row.base_url!==value.base_url||row.protocol!==value.request_format))){setBusy(old=>old==='models'?'':old);return;}
    const requestCounter = modelSequence; // Invalidate the latest request, not the value at setup.
    const timer = setTimeout(() => void loadModels(true), 350);
    return () => {
      clearTimeout(timer);
      ++requestCounter.current;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[form.base_url,form.api_key,form.request_format,form.kind]);
  async function loadModels(automatic=false){
    if(saveLock.current)return;
    const value=current.current;
    if(!value.base_url||(!value.api_key&&!row?.has_key&&value.kind==='online')){if(!automatic)setStatus('请先填写 API URL 和 API Key');return;}
    const sequence=++modelSequence.current;setBusy('models');if(!automatic)setStatus('正在获取可用模型…');
    try{
      const result=await providerApi.models(value);
      if(!mounted.current||sequence!==modelSequence.current)return;
      if(!result.models.length)throw new Error('接口没有返回可用模型，请检查供应商配置');
      setModels(result.models);
      setForm(old=>({...old,model:old.model||(result.models.length===1?result.models[0].id:''),model_catalog:result.models}));
      setStatus(result.message);
    }catch(e){if(mounted.current&&sequence===modelSequence.current)setStatus('模型检查失败：'+(e instanceof Error&&!('response' in e)?e.message:creationError(e)));}
    finally{if(mounted.current&&sequence===modelSequence.current)setBusy('');}
  }
  function preset(p:ProviderPreset){
    if(saveLock.current)return;setManual(false);
    changeScope({preset_id:p.id,name:p.name,base_url:p.base_url,kind:p.kind,request_format:p.request_format,model:p.model||'',context_window:null,max_output_tokens:null});
  }
  async function save(e:React.FormEvent){
    e.preventDefault();if(saveLock.current)return;if(!comfy&&!current.current.model.trim()){setStatus('请选择或填写模型名称。');return;}saveLock.current=true;modelSequence.current++;actionSequence.current++;setSaving(true);setBusy('save');setStatus('');setConflict(false);
    const value={...current.current};
    try{await providerApi.save(value);}
    catch(error){
      saveLock.current=false;
      if(mounted.current){setSaving(false);setBusy('');setStatus(creationError(error));setConflict((error as {response?:{status?:number}})?.response?.status===409);}
      return;
    }
    if(mounted.current)saved();
  }
  async function test(){if(saveLock.current)return;const sequence=++actionSequence.current;setBusy('test');setStatus('正在测试连接…');try{
    const result=await providerApi.test(current.current);
    const sources:Record<string,string>={explicit:'手动配置',model_catalog:'模型目录',image_probe:'真实图片探针',image_probe_unconfirmed:'图片能力未确认'};
    if(mounted.current&&sequence===actionSequence.current)setStatus(result.message||`推理连接成功：${result.response}；视觉：${result.supports_images?'支持图片':'纯文本'}；来源：${sources[result.capability_source||'']||result.capability_source||'未知'}${result.proxy_state?.note?'；'+result.proxy_state.note:''}`);
  }catch(e){if(mounted.current&&sequence===actionSequence.current)setStatus('模型目录可能可访问，但推理服务不可用：'+creationError(e));}finally{if(mounted.current&&sequence===actionSequence.current)setBusy('');}}
  async function reveal(){
    if(saveLock.current)return;
    if(showKey){setShowKey(false);return;}
    const sequence=++actionSequence.current,value=current.current;setBusy('');
    try{
      if(!value.api_key&&value.id){
        if(row?.base_url!==value.base_url||row.protocol!==value.request_format){setStatus('接口已改变，请重新输入密钥；不会回填原接口密钥。');return;}
        const key=await providerApi.reveal(value.id,value.expected_revision);
        if(!mounted.current||saveLock.current||sequence!==actionSequence.current||current.current.api_key!==value.api_key)return;
        set('api_key',key);
      }
      setShowKey(true);
    }catch(e){if(mounted.current&&sequence===actionSequence.current)setStatus(creationError(e));}
  }
  async function reload(){
    if(saveLock.current||!window.confirm('重新读取会替换当前草稿，请先复制需要保留的内容。继续？'))return;
    const sequence=++actionSequence.current;modelSequence.current++;saveLock.current=true;setSaving(true);setBusy('reload');
    try{
      const fresh=(await providerApi.list()).find(item=>item.id===form.id);
      if(!mounted.current||sequence!==actionSequence.current)return;
      if(!fresh)throw new Error('供应商已删除；当前草稿仍保留。');
      setRow(fresh);setForm(providerForm(fresh));setModels(fresh.model_catalog||[]);setShowKey(false);setConflict(false);setStatus('已重新读取，请核对后保存。');
    }catch(e){if(mounted.current&&sequence===actionSequence.current)setStatus(creationError(e));}
    finally{saveLock.current=false;if(mounted.current&&sequence===actionSequence.current){setSaving(false);setBusy('');}}
  }
  const options=[...models];
  for(const id of [form.model,...form.selected_models]){
    if(id&&!options.some(m=>m.id===id))options.push({id,name:id});
  }
  const modelOptions = [
    ...options.map(model => ({
      value: model.id,
      label: model.name || model.id,
      description: model.name && model.name !== model.id ? model.id : undefined,
    })),
    {value: '__custom__', label: '手动输入模型名称…'},
  ];
  function selectModel(value: string) {
    if(saveLock.current)return;
    if (value === '__custom__') {
      setManual(true);
      return;
    }
    setManual(false);
    setForm(old=>({
      ...old,
      model: value,
      selected_models: old.selected_models.length && !old.selected_models.includes(value)
        ? [value,...old.selected_models] : old.selected_models,
    }));
  }
  function toggleSelectedModel(id: string) {
    if(saveLock.current||!id)return;
    setForm(old=>{
      const base=old.selected_models.length?old.selected_models:(old.model?[old.model]:[]);
      const exists=base.includes(id);
      const next=exists?base.filter(item=>item!==id):[...base,id];
      const nextDefault=next.length?(next.includes(old.model)?old.model:next[0]):old.model;
      return {...old,model:nextDefault,selected_models:next};
    });
  }
  function addExtraModels() {
    if(saveLock.current)return;
    const entries=extraModel.split(/[\n,，]+/).map(item=>item.trim()).filter(Boolean);
    if(!entries.length)return;
    setModels(old=>{
      const next=[...old];
      for(const id of entries){if(!next.some(item=>item.id===id))next.push({id,name:id});}
      return next;
    });
    setForm(old=>{
      const base=old.selected_models.length?[...old.selected_models]:(old.model?[old.model]:[]);
      for(const id of entries){if(!base.includes(id))base.push(id);}
      const catalog=[...old.model_catalog];
      for(const id of entries){if(!catalog.some(item=>item.id===id))catalog.push({id,name:id});}
      return {...old,model:old.model||entries[0],selected_models:base,model_catalog:catalog};
    });
    setExtraModel('');
  }
  const filteredCatalog = modelQuery.trim()
    ? options.filter(item => {
        const q = modelQuery.trim().toLowerCase();
        return item.id.toLowerCase().includes(q) || (item.name || '').toLowerCase().includes(q);
      })
    : options;
  const suggestion=models.find(item=>item.id===form.model);
  const capability=models.find(m=>m.id===form.model)?.supports_images;
  const visionHint=form.supports_images===true?'已强制设为支持图片；用户图片会直接交给该模型。':form.supports_images===false?'已强制设为纯文本；用户原图不会发送给该模型。':typeof capability==='boolean'?`模型目录报告：${capability?'支持图片':'纯文本'}（仍保持自动检测，不写入强制配置）。`:'自动检测会优先读取运行端能力；测试连接时能力未知会执行最小图片探针。';
  return <div className="mantou-provider-backdrop"><div ref={dialog} role="dialog" aria-modal="true" aria-labelledby="provider-dialog-title" className="mantou-provider-dialog"><form onSubmit={save}>
    <div className="dialog-toolbar"><div><h2 id="provider-dialog-title">{row?row.name:comfy?'添加 ComfyUI':isLocalModel?'添加本地模型':'添加 API'}</h2><p>{row?(comfy?'本地 ComfyUI':isLocalModel?'本地大模型服务':'在线 API'):comfy?'配置本机工作流服务':isLocalModel?'配置 Ollama / LM Studio / llama.cpp / Unsloth（免 Key）':'选择供应商模板，选好后只需粘贴 API Key'}</p></div><button className="icon-button" type="button" title="关闭" aria-label="关闭 API 设置" disabled={saving} onClick={requestClose}><X size={18}/></button></div>
    <div className="provider-form-scroll">
    <fieldset disabled={saving} className="provider-form-body" style={{border:0,margin:0,minWidth:0}}>
      {!comfy&&scopedPresets.length>0&&<section className="provider-field provider-preset-section"><span>供应商模板</span><div className="provider-preset-grid" role="group" aria-label="供应商模板">{scopedPresets.map(p=><button type="button" key={p.id} className={'provider-preset-card'+(form.preset_id===p.id?' is-active':'')} aria-pressed={form.preset_id===p.id} title={p.name} onClick={()=>preset(p)}><span className="provider-preset-abbr" aria-hidden="true">{p.abbr}</span><span className="provider-preset-meta"><span className="provider-preset-name">{p.name}</span><span className="provider-preset-sub">{!p.key_required?'免 Key':p.model||'手动填写'}</span></span></button>)}</div><div className="provider-preset-guide"><p>{selected?.hint||fallback}</p>{selected?.key_url&&<button type="button" className="control-button provider-preset-key" onClick={async()=>{try{await providerApi.openPreset(selected.id);}catch(e){setStatus(creationError(e));}}}>打开注册页 ↗</button>}</div></section>}
      <label className="provider-field">供应商名称<input ref={nameInput} aria-label="供应商名称" required maxLength={80} placeholder={isLocalModel?'例如 本机 Ollama':'例如 OpenAI'} value={form.name} onChange={e=>set('name',e.target.value)}/></label>
      <label className="provider-field">{comfy?'ComfyUI 服务地址':'API URL'}<input aria-label="API URL" required placeholder={comfy?'http://127.0.0.1:8188':isLocalModel?'http://127.0.0.1:11434/v1':'https://api.openai.com/v1'} value={form.base_url} onChange={e=>changeScope({base_url:e.target.value})}/></label>
      {comfy&&<p className="hint">先启动 ComfyUI，再填写浏览器中打开它的地址，例如 http://127.0.0.1:8188，也可以填写局域网服务地址。这是服务网址，不是安装文件夹；端口以当前电脑为准。“测试连接”只检查服务，不执行生成。</p>}
      <label className="provider-field">{isLocalModel?'API Key（本地模型可选）':'API Key'}<span className="secret-field"><input aria-label="API Key" type={showKey?'text':'password'} autoComplete="new-password" placeholder={storedKeyUsable?'留空则保留当前 API Key':isLocalModel?'免 Key，本地端点可留空':'填写此接口的 API Key'} value={form.api_key} onChange={e=>{actionSequence.current++;modelSequence.current++;setBusy('');set('api_key',e.target.value);set('clear_key',false);}}/><span className="secret-actions"><span>{form.api_key||storedKeyUsable?'已配置':isLocalModel?'免 Key':'未配置'}</span><button type="button" aria-label={showKey?'隐藏 API Key':'显示 API Key'} title={showKey?'隐藏 API Key':'显示 API Key'} onClick={()=>void reveal()}>{showKey?'隐藏':'显示'}</button></span></span></label>
      {!comfy&&<>
        <p className="hint">{isLocalModel?'本地大模型仅允许连接本机环回地址（127.0.0.1 / localhost）；生图与视频仍使用 ComfyUI。':'在线文本 API 使用远程模型服务；本地生成请使用 ComfyUI。'}</p>
        <label className="provider-field">请求格式<select aria-label="请求格式" value={form.request_format} onChange={e=>changeScope({request_format:e.target.value})}>{Object.entries(availableFormats).map(([id,label])=><option value={id} key={id}>{label}</option>)}</select></label>
        <label className="provider-field">
          默认模型（主模型）
          <span className="model-picker">
            <ModelSelect
              ariaLabel="模型名称"
              value={manual ? '__custom__' : form.model}
              placeholder={options.length > 1 ? `请选择模型（${options.length} 个可用）` : '填写连接信息后自动检查'}
              options={modelOptions}
              onChange={selectModel}
            />
            <button className="control-button" type="button" disabled={!!busy} onClick={()=>void loadModels()}>{busy==='models'?'检查中…':'检查模型'}</button>
          </span>
          {manual && <input aria-label="手动模型名称" required placeholder="输入模型名称，例如 gpt-5-mini" value={form.model} onChange={e=>set('model',e.target.value)}/>}
        </label>
        {form.request_format!=='moss_audio'&&<section className="provider-field multi-model-box" aria-label="可用模型多选">
          <div className="multi-model-head">
            <span>常用模型多选（同一 API 可勾选多个模型，工坊对话与导演 Agent 均可按需切换）</span>
            <span className="multi-model-count">{form.selected_models.length?`已选 ${form.selected_models.length} 个`:`目录共 ${options.length} 个`}</span>
          </div>
          {form.selected_models.length>0&&<div className="multi-model-chips">
            {form.selected_models.map(id=><span key={id} className="multi-model-chip">
              <span>{id}</span>
              {form.model===id?<span>（默认）</span>:<button type="button" onClick={()=>selectModel(id)}>设为默认</button>}
              <button type="button" aria-label={`移除模型 ${id}`} onClick={()=>toggleSelectedModel(id)}>×</button>
            </span>)}
          </div>}
          <div className="multi-model-add">
            <input aria-label="添加其他模型名称" placeholder="手动添加该 API 下的更多模型 ID（支持逗号分隔）" value={extraModel}
              onChange={e=>setExtraModel(e.target.value)}
              onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();addExtraModels();}}}/>
            <button type="button" className="control-button" disabled={!extraModel.trim()} onClick={addExtraModels}>添加模型</button>
          </div>
          {options.length>6&&<input aria-label="筛选可用模型" className="multi-model-search" placeholder="搜索目录中的模型名称…" value={modelQuery} onChange={e=>setModelQuery(e.target.value)}/>}
          {options.length>1&&<div className="multi-model-list" role="group" aria-label="勾选常用模型">
            {filteredCatalog.slice(0,120).map(item=>{
              const checked=form.selected_models.includes(item.id);
              return <label key={item.id} className={'multi-model-option'+(checked?' is-checked':'')} title={item.id}>
                <input type="checkbox" checked={checked} onChange={()=>toggleSelectedModel(item.id)}/>
                <span>{item.name&&item.name!==item.id?`${item.name} (${item.id})`:item.id}</span>
              </label>;
            })}
          </div>}
          {filteredCatalog.length>120&&<small className="hint">仅展示前 120 个匹配模型，请使用上方搜索框精确筛选。</small>}
        </section>}
        <label className="provider-field">上下文窗口 Tokens（可选）<input aria-label="上下文窗口 Tokens（可选）" type="number" min={1} max={1048576} step={1} placeholder="留空则使用供应商默认值" value={form.context_window??''} onChange={e=>set('context_window',e.target.value?Number(e.target.value):null)}/><small className="hint">在线与本地模型有效；只限制上下文容量，不限制单次输出长度。</small></label>
        <label className="provider-field">最大输出 Tokens（可选）<input aria-label="最大输出 Tokens（可选）" type="number" min={1} max={1048576} step={1} placeholder="留空则按接口规则处理" value={form.max_output_tokens??''} onChange={e=>set('max_output_tokens',e.target.value?Number(e.target.value):null)}/><small className="hint">限制单次输出，可能同时包含推理与正文；不改变上下文窗口。<b>脚本编辑、分镜和提示词整理直接跟随此处设置</b>，项目不再单独限制。留空按对应接口规则处理；填写额度须符合模型与服务商支持。保存后下次请求使用新值，不会自动重发正在进行或失败的请求。</small></label>
        {(suggestion?.context_window||suggestion?.max_output_tokens)&&<p className="hint">模型目录建议：上下文 {suggestion.context_window??'未知'}，最大输出 {suggestion.max_output_tokens??'未知'}。<button type="button" className="control-button" onClick={()=>{if(!saveLock.current)setForm(old=>({...old,context_window:suggestion.context_window??null,max_output_tokens:suggestion.max_output_tokens??null}));}}>采用模型建议额度</button></p>}
        <label className="provider-field">温度（可选）<input aria-label="温度（可选）" type="number" min={0} max={2} step={0.1} placeholder="留空则使用供应商默认值" value={form.temperature??''} onChange={e=>set('temperature',e.target.value?Number(e.target.value):null)}/><small className="hint">留空时不发送温度字段。</small></label>
        <label className="provider-field">思维强度<select aria-label="思维强度" value={form.reasoning_effort} onChange={e=>set('reasoning_effort',e.target.value)}>{Object.entries({auto:'自动（供应商默认）',off:'关闭（按接口能力）',low:'低',medium:'中',high:'高'}).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select><small className="hint">自动不指定强度。“关闭”按当前协议映射为关闭、最低档或省略参数，不能保证模型停止思考。{form.request_format==='openai_chat'&&'当前 OpenAI 兼容格式通常只在“低 / 中 / 高”时发送强度字段；“关闭”省略字段后，模型仍可能默认思考。'}遇到推理耗尽预算时，可选择“低”（需接口支持）并预留正文额度；不自动改变模型或调用次数。</small></label>
        <label className="provider-field">视觉输入能力<select aria-label="视觉输入能力" value={form.supports_images===null?'auto':String(form.supports_images)} onChange={e=>set('supports_images',e.target.value==='auto'?null:e.target.value==='true')}><option value="auto">自动检测</option><option value="true">支持图片</option><option value="false">纯文本</option></select><small className="hint">{visionHint}</small></label>
        <details><summary>图片接入（可选）</summary><div className="extra-fields"><p className="hint">出图使用本卡片的模型名称、地址与密钥；按服务商实际接口选择。剧本和 Agent 请另建文本卡片。</p><label className="provider-field">图像接口<select aria-label="图像接口" value={form.image_protocol||''} onChange={e=>set('image_protocol',e.target.value||null)}><option value="">未接入</option><option value="openai_images">OpenAI Images 兼容</option><option value="dashscope_images">DashScope 原生图像</option></select></label><p className="hint">视频固定使用本地 ComfyUI；不配置在线视频接口。</p></div></details>
      </>}
      {!comfy&&!form.image_protocol&&<label className="provider-field checkbox-field"><input aria-label="项目文本流式接收" type="checkbox" checked={form.text_stream??true} onChange={e=>set('text_stream',e.target.checked)}/>项目文本流式接收<small className="hint">默认开启，适合剧本分镜等长回复；完整接收后才展示预览，不增加调用次数。如果中转不支持流式，可关闭并保存。断线不自动重发；等待时间使用下方配置，文本单次读取等待最多1800秒。</small></label>}
      <details><summary>网络与连接管理</summary><div className="extra-fields"><NetworkPolicySummary/><label className="provider-field">任务等待上限（秒）<input aria-label="任务等待上限（秒）" type="number" min={30} max={3600} value={form.timeout} onChange={e=>set('timeout',Number(e.target.value))}/></label><label className="checkbox-field"><input type="checkbox" checked={form.enabled} onChange={e=>set('enabled',e.target.checked)}/>启用此供应商</label><label className="checkbox-field"><input type="checkbox" checked={form.clear_key} onChange={e=>{set('clear_key',e.target.checked);if(e.target.checked)set('api_key','');}}/>清除已保存密钥</label></div></details>
    </fieldset>
    </div>
    <div className="provider-form-footer"><p className="form-error provider-field" role="status">{status}{conflict&&<button type="button" disabled={saving||(!!busy&&busy!=='models')} onClick={()=>void reload()}>重新读取已保存配置</button>}</p><div className="form-actions provider-actions provider-field"><button type="button" className="control-button" disabled={!!busy} onClick={()=>void test()}>{busy==='test'?'测试中…':'测试连接'}</button><button type="button" className="control-button" disabled={saving} onClick={requestClose}>取消</button><button className="primary-button" type="submit" disabled={saving||(!!busy&&busy!=='models')}>{saving?'保存中…':'保存设置'}</button></div></div>
  </form></div></div>;
}
