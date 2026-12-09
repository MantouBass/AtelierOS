'use client';

import {useCallback, useEffect, useRef, useState} from 'react';
import {creationError} from '@/lib/creationApi';
import {providerApi, type NetworkSettings} from '@/lib/providerApi';

function useNetworkSettings() {
  const [settings,setSettings]=useState<NetworkSettings|null>(null);
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);
  const sequence=useRef(0);
  const load=useCallback(async()=>{
    const ticket=++sequence.current;setLoading(true);
    try{const row=await providerApi.network();if(ticket===sequence.current){setSettings(row);setError('');}}
    catch(cause){if(ticket===sequence.current)setError(creationError(cause));}
    finally{if(ticket===sequence.current)setLoading(false);}
  },[]);
  useEffect(()=>{
    void load();
    const refresh=()=>{void load();};
    window.addEventListener('script-toolbox-network-updated',refresh);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Request counter: cleanup must invalidate the latest token, not a captured value.
    return()=>{sequence.current++;window.removeEventListener('script-toolbox-network-updated',refresh);};
  },[load]);
  return {settings,setSettings,error,setError,loading,load,sequence};
}

export default function GlobalNetworkSettings() {
  const {settings,setSettings,error,setError,loading,load,sequence}=useNetworkSettings();
  const [saving,setSaving]=useState(false);
  const locked=useRef(false),mounted=useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  async function toggle(){
    if(!settings||loading||locked.current)return;
    locked.current=true;setSaving(true);setError('');
    const requested=!settings.direct;
    // Invalidate older GETs so a delayed read cannot undo the saved switch.
    sequence.current++;
    try{
      const row=await providerApi.saveNetwork({direct:requested,revision:settings.revision});
      if(mounted.current)setSettings(row);
    }catch(cause){if(mounted.current)setError(creationError(cause));}
    finally{locked.current=false;if(mounted.current)setSaving(false);}
  }
  return <div className="mb-5 rounded-xl border border-glass-border bg-black/20 p-4" aria-label="API 全局网络设置">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h3 className="text-sm font-semibold">API 全局直连</h3>
        <p className="mt-1 text-xs text-text-secondary">开启：所有 API 请求绕过应用代理。关闭：跟随系统或代理软件提供的系统／环境代理设置。</p></div>
      <button type="button" role="switch" aria-label="API 全局直连" aria-checked={settings?.direct??true}
        disabled={!settings||loading||saving} onClick={()=>void toggle()}
        className={'flex shrink-0 items-center gap-2 rounded-lg border px-3 py-2 text-sm disabled:opacity-50 '+((settings?.direct??true)?'border-primary/40 bg-primary/10 text-primary':'border-glass-border text-text-secondary')}>
        <span aria-hidden="true">{(settings?.direct??true)?'●':'○'}</span>
        {saving?'正在保存…':loading?'正在读取…':!settings?'读取失败':settings.direct?'已开启 · 直连':'已关闭 · 跟随系统'}
      </button>
    </div>
    <p className="mt-2 text-xs text-text-muted">默认开启，保存后对后续请求生效；覆盖供应商单独的代理设置。VPN／TUN 等系统网络路由仍由系统决定。</p>
    {error&&<div role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-xs text-red-300">{error}<button type="button" disabled={loading||saving} className="underline" onClick={()=>void load()}>重新读取网络设置</button></div>}
  </div>;
}

export function NetworkPolicySummary(){
  const {settings,error,loading}=useNetworkSettings();
  return <div className="text-xs text-text-secondary">网络环境：{loading?'正在读取全局设置…':error?'全局网络设置读取失败':settings?.direct?'全局直连':'跟随系统／环境代理'}
    <p className="mt-1 text-text-muted">统一由“设置 → API供应商 → API 全局直连”控制。</p>
  </div>;
}
