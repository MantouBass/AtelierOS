import {act,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import type {Connection} from '@/lib/creationApi';

const m=vi.hoisted(()=>({list:vi.fn(),options:vi.fn(),models:vi.fn(),test:vi.fn(),save:vi.fn(),reveal:vi.fn(),remove:vi.fn()}));
vi.mock('@/lib/providerApi',async original=>({...await original<typeof import('@/lib/providerApi')>(),providerApi:m}));
vi.mock('./GlobalNetworkSettings',()=>({default:()=>null,NetworkPolicySummary:()=>null}));
vi.mock('@/components/shared/ModelSelect',()=>({default:(props:import('react').ComponentProps<typeof import('@/components/shared/ModelSelect').default>)=><select aria-label={props.ariaLabel} value={props.value} onChange={event=>props.onChange(event.target.value)}>{props.options.map(option=><option key={typeof option==='object'?option.value:option} value={typeof option==='object'?option.value:option}>{typeof option==='object'?option.label:option}</option>)}</select>}));
import ProviderSettings from './ProviderSettings';

const row:Connection={id:'a',revision:'r1',name:'Original',kind:'online',protocol:'openai_chat',base_url:'https://a.example.test/v1',model:'fixture',has_key:true,enabled:true,network:'direct',proxy_url:'',timeout:900,modes:[],max_output_tokens:2048,context_window:8192};
const preset={id:'b',name:'Destination B',abbr:'B',base_url:'https://b.example.test/v1',request_format:'openai_chat',model:'fixture',kind:'online',key_required:true,key_url:'',hint:'fixture'};
const deferred=<T,>()=>{let resolve!:(value:T)=>void;let reject!:(error:unknown)=>void;const promise=new Promise<T>((yes,no)=>{resolve=yes;reject=no;});return {promise,resolve,reject};};
beforeEach(()=>{vi.resetAllMocks();window.location.hash='#/settings/providers';m.list.mockResolvedValue([row]);m.options.mockResolvedValue({presets:[preset]});m.models.mockResolvedValue({models:[{id:'fixture',context_window:10000,max_output_tokens:4096}],message:'catalog'});m.reveal.mockResolvedValue('fake-old-key');m.save.mockResolvedValue({...row,revision:'r2'});});
async function open(){render(<ProviderSettings/>);fireEvent.click(await screen.findByRole('button',{name:'编辑 Original'}));}
async function pause(){await act(async()=>{await new Promise(done=>setTimeout(done,420));});}

it.each(['visible','hidden'])('does not send a revealed %s old key to a new template',async visibility=>{
 await open();fireEvent.click(screen.getByRole('button',{name:'显示 API Key'}));await waitFor(()=>expect(screen.getByLabelText('API Key')).toHaveValue('fake-old-key'));
 expect(m.reveal).toHaveBeenCalledWith('a','r1');
 if(visibility==='hidden')fireEvent.click(screen.getByRole('button',{name:'隐藏 API Key'}));
 fireEvent.click(screen.getByRole('button',{name:/Destination B/}));expect(screen.getByLabelText('API Key')).toHaveValue('');await pause();
 expect(m.models.mock.calls.filter(([form])=>form.base_url===preset.base_url)).toEqual([]);
 fireEvent.change(screen.getByLabelText('API Key'),{target:{value:'fake-new-key'}});await waitFor(()=>expect(m.models).toHaveBeenCalledWith(expect.objectContaining({base_url:preset.base_url,api_key:'fake-new-key'})));
});

it.each(['url','protocol','new-template'])('clears typed credentials when changing %s',async mode=>{
 if(mode==='new-template'){m.list.mockResolvedValue([]);render(<ProviderSettings/>);fireEvent.click(await screen.findByText('添加在线 API'));}else await open();
 fireEvent.change(screen.getByLabelText('API Key'),{target:{value:'fake-typed-key'}});
 if(mode==='url')fireEvent.change(screen.getByLabelText('API URL'),{target:{value:preset.base_url}});
 else if(mode==='protocol')fireEvent.change(screen.getByLabelText('请求格式'),{target:{value:'claude'}});
 else fireEvent.click(screen.getByRole('button',{name:/Destination B/}));
 expect(screen.getByLabelText('API Key')).toHaveValue('');await pause();expect(m.models).not.toHaveBeenCalled();
});

it('discards a secret reveal which completes after switching template',async()=>{
 const pending=deferred<string>();m.reveal.mockReturnValue(pending.promise);await open();fireEvent.click(screen.getByRole('button',{name:'显示 API Key'}));fireEvent.click(screen.getByRole('button',{name:/Destination B/}));
 await act(async()=>pending.resolve('fake-old-key'));expect(screen.getByLabelText('API Key')).toHaveValue('');await pause();expect(m.models).not.toHaveBeenCalled();
});

it.each(['catalog','empty','failure'])('preserves explicit blank token values with %s metadata',async mode=>{
 if(mode==='empty')m.models.mockResolvedValue({models:[{id:'fixture'}],message:'catalog'});
 if(mode==='failure')m.models.mockRejectedValue(new Error('offline'));
 await open();fireEvent.change(screen.getByLabelText('最大输出 Tokens（可选）'),{target:{value:''}});fireEvent.change(screen.getByLabelText('上下文窗口 Tokens（可选）'),{target:{value:''}});
 fireEvent.click(screen.getByText('检查模型'));await waitFor(()=>expect(screen.getByText('检查模型')).toBeEnabled());
 expect(screen.getByLabelText('最大输出 Tokens（可选）')).toHaveValue(null);
 fireEvent.click(screen.getByText('保存设置'));await waitFor(()=>expect(m.save).toHaveBeenCalledWith(expect.objectContaining({expected_revision:'r1',max_output_tokens:null,context_window:null})));
 expect(m.models).toHaveBeenCalledTimes(1);
});

it('only adopts directory limits when explicitly requested',async()=>{
 await open();fireEvent.click(screen.getByText('检查模型'));fireEvent.click(await screen.findByText('采用模型建议额度'));expect(screen.getByLabelText('最大输出 Tokens（可选）')).toHaveValue(4096);
});

it('freezes the complete form and cancellation until saving finishes',async()=>{
 const pending=deferred<Connection>();m.save.mockReturnValue(pending.promise);await open();fireEvent.click(screen.getByText('保存设置'));await waitFor(()=>expect(m.save).toHaveBeenCalled());
 for(const name of ['API URL','API Key','请求格式','最大输出 Tokens（可选）'])expect(screen.getByLabelText(name)).toBeDisabled();
 expect(screen.getByRole('combobox',{name:'模型名称'})).toBeDisabled();expect(screen.getByRole('button',{name:/Destination B/})).toBeDisabled();expect(screen.getByText('取消')).toBeDisabled();
 fireEvent.change(screen.getByLabelText('API URL'),{target:{value:preset.base_url}});fireEvent.keyDown(document,{key:'Escape'});expect(screen.getByRole('dialog')).toBeInTheDocument();expect(screen.getByLabelText('API URL')).toHaveValue(row.base_url);
 await act(async()=>pending.resolve({...row,revision:'r2'}));await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
});

it('ignores a pending model response after save starts',async()=>{
 const models=deferred<unknown>(),saving=deferred<Connection>();m.models.mockReturnValue(models.promise);m.save.mockReturnValue(saving.promise);await open();
 fireEvent.click(screen.getByText('检查模型'));
 // Submit by keyboard while a read is pending, as a form can be submitted without clicking its button.
 fireEvent.submit(screen.getByRole('dialog').querySelector('form')!);await waitFor(()=>expect(m.save).toHaveBeenCalled());
 await act(async()=>models.resolve({models:[{id:'fixture',max_output_tokens:9999}],message:'stale'}));expect(screen.getByLabelText('API URL')).toBeDisabled();expect(screen.getByLabelText('最大输出 Tokens（可选）')).toHaveValue(2048);
 await act(async()=>saving.resolve({...row,revision:'r2'}));
});

it('preserves a conflicted draft until explicit reload',async()=>{
 m.save.mockRejectedValue({response:{status:409,data:{detail:'配置已变化'}}});await open();fireEvent.change(screen.getByLabelText('供应商名称'),{target:{value:'my draft'}});fireEvent.click(screen.getByText('保存设置'));
 const reload=await screen.findByText('重新读取已保存配置');expect(screen.getByLabelText('供应商名称')).toHaveValue('my draft');
 vi.spyOn(window,'confirm').mockReturnValue(true);m.list.mockResolvedValue([{...row,name:'saved elsewhere',revision:'r3'}]);fireEvent.click(reload);await waitFor(()=>expect(screen.getByLabelText('供应商名称')).toHaveValue('saved elsewhere'));
 m.save.mockResolvedValue({...row,revision:'r4'});fireEvent.click(screen.getByText('保存设置'));await waitFor(()=>expect(m.save).toHaveBeenLastCalledWith(expect.objectContaining({expected_revision:'r3'})));
});

it.each(['add-online','edit-online','add-comfy','edit-comfy'])('keeps the disabled fieldset inside a separate scroller: %s',async mode=>{
 const comfy=mode.endsWith('comfy');
 window.location.hash=comfy?'#/settings/providers/comfyui':'#/settings/providers';
 m.list.mockResolvedValue(mode.startsWith('add')?[]:[{...row,kind:comfy?'comfyui':'online',protocol:comfy?'comfyui':'openai_chat'}]);
 m.options.mockResolvedValue({presets:Array.from({length:12},(_,i)=>({...preset,id:`preset-${i}`,name:`合成模板 ${i+1}`}))});
 render(<ProviderSettings/>);
 fireEvent.click(await screen.findByRole('button',{name:mode.startsWith('add')?(comfy?'添加 ComfyUI':'添加在线 API'):'编辑 Original'}));
 const dialog=screen.getByRole('dialog'),scroller=dialog.querySelector('.provider-form-scroll');
 expect(scroller?.tagName).toBe('DIV');
 expect(scroller?.querySelector(':scope > fieldset.provider-form-body')).not.toBeNull();
 expect(scroller).toContainElement(screen.getByLabelText('任务等待上限（秒）'));
 expect(scroller).not.toContainElement(screen.getByText('保存设置'));
 expect(screen.getByLabelText('API URL')).toBeEnabled();
 // Only synthetic rendered markup, never a live application's DOM or profile.
 if(process.env.SCRIPT_TOOLBOX_SCROLL_SNAPSHOT==='1'){
  const fs=await import('node:fs'),path=await import('node:path');
  const root=path.resolve(process.cwd(),'../work/provider-scroll-check');
  fs.mkdirSync(root,{recursive:true});
  fs.writeFileSync(path.join(root,`${mode}.html`),dialog.parentElement!.outerHTML);
 }
});

it('submits edited lower parameters and keeps them after a failed save',async()=>{
 const pending=deferred<Connection>();m.save.mockReturnValue(pending.promise);
 await open();
 const timeout=screen.getByLabelText('任务等待上限（秒）');
 fireEvent.click(screen.getByText('网络与连接管理'));
 fireEvent.change(timeout,{target:{value:'1234'}});
 fireEvent.change(screen.getByLabelText('最大输出 Tokens（可选）'),{target:{value:'8192'}});
 fireEvent.change(screen.getByLabelText('温度（可选）'),{target:{value:'0.3'}});
 fireEvent.change(screen.getByLabelText('思维强度'),{target:{value:'low'}});
 // This DOM test covers React submission/locking/draft retention, not native validation.
 // Happy DOM uses floating-point remainder for step=0.1; real Edge separately
 // checks 0.3 validity and submits through the actual save button.
 fireEvent.submit(screen.getByRole('dialog').querySelector('form')!);
 await waitFor(()=>expect(m.save).toHaveBeenCalledWith(expect.objectContaining({
  expected_revision:'r1',timeout:1234,max_output_tokens:8192,temperature:0.3,reasoning_effort:'low'
 })));
 expect(timeout).toBeDisabled();
 await act(async()=>pending.reject(new Error('synthetic save failure')));
 await waitFor(()=>expect(timeout).toBeEnabled());
 expect(timeout).toHaveValue(1234);
 expect(screen.getByLabelText('最大输出 Tokens（可选）')).toHaveValue(8192);
 expect(screen.getByRole('dialog')).toBeInTheDocument();
});

it('keeps Save enabled while optional background model discovery is running',async()=>{
 const pendingModels=deferred<{models:Array<{id:string;name?:string}>;message:string}>();
 m.models.mockReturnValue(pendingModels.promise);
 await open();
 fireEvent.click(screen.getByText('检查模型'));
 expect(screen.getByText('检查中…')).toBeDisabled();
 expect(screen.getByText('保存设置')).toBeEnabled();
 await act(async()=>pendingModels.resolve({models:[{id:'m1',name:'Model 1'}],message:'ok'}));
});
