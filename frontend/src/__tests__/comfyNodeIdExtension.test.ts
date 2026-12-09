import {describe,expect,it,vi} from 'vitest';

/**
 * The extension lives in public/ so a user can download and place it into their
 * own ComfyUI. It is imported here through a runtime-constructed specifier —
 * exactly the path Vite must not try to bundle — which also proves it stays
 * importable outside ComfyUI and inert without an app.
 */
const specifier=new URL('../../public/comfyui/script-toolbox-node-id.js',import.meta.url).href;
type NodeIdModule={createNodeIdExtension:(app:unknown)=>{settingId:string;isEnabled:()=>boolean}};
const load=async ():Promise<NodeIdModule>=>await import(/* @vite-ignore */ specifier) as NodeIdModule;

interface CtxSpy {save:ReturnType<typeof vi.fn>;restore:ReturnType<typeof vi.fn>;fillText:ReturnType<typeof vi.fn>;}
function ctxSpy():CtxSpy {
  return {save:vi.fn(),restore:vi.fn(),fillText:vi.fn()};
}

function fakeApp(enabled:boolean|undefined) {
  const registered:Array<Record<string,unknown>>=[];
  const added:Array<Record<string,unknown>>=[];
  const app={registerExtension:(extension:Record<string,unknown>)=>registered.push(extension),
    ...(enabled===undefined?{}:{ui:{settings:{addSetting:(setting:Record<string,unknown>)=>added.push(setting),
      getSettingValue:()=>enabled}}})};
  return {app,registered,added};
}

function drawOnce(registered:Array<Record<string,unknown>>,ctx:CtxSpy,node:Record<string,unknown>) {
  const previous=vi.fn();
  const nodeType={prototype:{onDrawForeground:previous}};
  for(const extension of registered){
    const hook=extension.beforeRegisterNodeDef as ((nodeType:unknown)=>void)|undefined;
    hook?.(nodeType);
  }
  nodeType.prototype.onDrawForeground.call(node,ctx);
  return previous;
}

const sampleGraph={nodes:{'14':{class_type:'KSampler'}},links:[]};

describe('ComfyUI node-id extension',()=>{
  it('imports outside ComfyUI, exports the factory and stays inert without an app',async()=>{
    const ext=await load();
    expect(typeof ext.createNodeIdExtension).toBe('function');
    expect(() => ext.createNodeIdExtension(undefined)).toThrow('ComfyUI app 实例');
    expect(() => ext.createNodeIdExtension({})).toThrow('ComfyUI app 实例');
  });

  it('registers one extension with a default-off setting and draws #id only when enabled',async()=>{
    const ext=await load();
    const on=fakeApp(true),off=fakeApp(false);
    ext.createNodeIdExtension(on.app);
    ext.createNodeIdExtension(off.app);
    expect(on.registered).toHaveLength(1);
    expect(off.registered).toHaveLength(1);
    expect(on.added[0]).toMatchObject({id:'ScriptToolbox.NodeIdOverlay',type:'boolean',defaultValue:false});

    const graphBefore=JSON.parse(JSON.stringify(sampleGraph));
    const ctx=ctxSpy();
    drawOnce(on.registered,ctx,{id:14,size:[220,100]});
    expect(ctx.fillText).toHaveBeenCalledWith('#14',214,expect.any(Number));
    expect(ctx.save).toHaveBeenCalled();expect(ctx.restore).toHaveBeenCalled();

    const quiet=ctxSpy();
    drawOnce(off.registered,quiet,{id:14,size:[220,100]});
    expect(quiet.fillText).not.toHaveBeenCalled();

    const chained=ctxSpy();
    const previous=drawOnce(on.registered,chained,{id:7,size:[220,100]});
    // Chained, never replaced: the node's own foreground drawing still runs.
    expect(previous).toHaveBeenCalled();
    expect(JSON.stringify(sampleGraph)).toBe(JSON.stringify(graphBefore));
  });

  it('keeps drawing off without a settings API and skips nodes without an id',async()=>{
    const ext=await load();
    const bare=fakeApp(undefined);
    ext.createNodeIdExtension(bare.app);
    expect(bare.added).toHaveLength(0);
    const ctx=ctxSpy();
    drawOnce(bare.registered,ctx,{size:[220,100]});
    expect(ctx.fillText).not.toHaveBeenCalled();

    const enabled=fakeApp(true);
    ext.createNodeIdExtension(enabled.app);
    const noId=ctxSpy();
    drawOnce(enabled.registered,noId,{size:[220,100]});
    expect(noId.fillText).not.toHaveBeenCalled();
  });
});
