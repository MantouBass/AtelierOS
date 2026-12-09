'use client';
import {useEffect, useId, useState, type ReactNode} from 'react';
import {AlignLeft, Check, CircleX, TriangleAlert} from 'lucide-react';
import {API_URL} from '@/lib/api';

export const BACKEND_UNAVAILABLE = '无法读取本机后台状态，请确认软件后台已启动后重试。';
export type BootState = 'loading' | 'ready' | 'degraded' | 'error';

export function BootEmblem({state}: {state: BootState}) {
  const arcId = useId();
  const Icon = {loading: AlignLeft, ready: Check, degraded: TriangleAlert, error: CircleX}[state];
  return (
    <div className={`ap-boot-emblem is-${state}`} aria-hidden="true">
      <svg className="ap-boot-orbit" viewBox="0 0 56 56" fill="none">
        <defs>
          <linearGradient id={arcId} x2="100%" y2="100%">
            <stop stopColor="var(--color-primary)" />
            <stop offset="55%" stopColor="var(--color-primary-hover, var(--color-primary))" />
            <stop offset="100%" stopColor="var(--color-accent, var(--color-primary))" />
          </linearGradient>
        </defs>
        <circle cx="28" cy="28" r="24" stroke="var(--color-border-default)" strokeWidth="2.2" />
        <circle cx="28" cy="28" r="24" stroke={state === 'loading' ? `url(#${arcId})` : 'currentColor'}
          strokeWidth="2.4" strokeLinecap="round" strokeDasharray={state === 'loading' ? '92 151' : undefined} />
      </svg>
      <Icon className="ap-boot-glyph" />
    </div>
  );
}

export function BootProgress({children}: {children: ReactNode}) {
  return (
    <div className="ap-boot-progress-box">
      <span>{children}</span>
      <div className="ap-pbar" role="progressbar" aria-label="启动进度"><i /></div>
    </div>
  );
}

export function BootTroubleshooting() {
  return (
    <div className="ap-boot-trouble">
      <h3>快速排查建议</h3>
      <ol>
        <li><span className="ap-chip red" aria-hidden="true">01</span><span>确认已通过根目录的 <code>打开 AtelierOS.cmd</code>（或双击桌面端）启动应用。</span></li>
        <li><span className="ap-chip red" aria-hidden="true">02</span><span>检查 <code>{API_URL}/health</code> 是否可访问，确认端口未被占用。</span></li>
        <li><span className="ap-chip amber" aria-hidden="true">03</span><span>后台启动后，点击「重新连接后台」恢复连接。</span></li>
      </ol>
    </div>
  );
}

export function BootConnectionCard({error, onRetry}: {error: string; onRetry: () => void}) {
  return (
    <section className="ap-glass ap-boot-card" data-spot="">
      <BootEmblem state={error ? 'error' : 'loading'} />
      <div className="ap-boot-copy">
        <span className={`ap-chip ${error ? 'red' : 'cyan'}`}>{error ? '连接异常' : 'BOOT PROBING'}</span>
        <h2>{error ? '后台连接失败' : '启动 AtelierOS'}</h2>
        <p role={error ? 'alert' : 'status'}>{error || '正在载入 AtelierOS…'}</p>
      </div>
      {error ? <>
        <BootTroubleshooting />
        <button type="button" className="ap-btn ap-btn-lg ap-btn-primary" data-ripple="" onClick={onRetry}>重新连接后台</button>
      </> : <BootProgress>正在连接本机后台接口…</BootProgress>}
    </section>
  );
}

/** Reset this app origin only after an explicit server-side data reset. */
export default function AppDataBoundary({children}:{children:ReactNode}){
  const [ready,setReady]=useState(false),[error,setError]=useState(''),[attempt,setAttempt]=useState(0);
  useEffect(()=>{
    let live=true;
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),8000);
    setError('');
    fetch(API_URL+'/health',{cache:'no-store',signal:controller.signal}).then(response=>{if(!response.ok)throw new Error('后台尚未就绪');return response.json();}).then(value=>{
      if(!live)return;
      const epoch=typeof value.data_reset_epoch==='string'?value.data_reset_epoch:'';
      if(epoch&&localStorage.getItem('script_toolbox_data_epoch')!==epoch){
        const hadData=localStorage.length>0;
        localStorage.clear();sessionStorage.clear();
        localStorage.setItem('script_toolbox_data_epoch',epoch);
        if(hadData){window.location.reload();return;}
      }
      setReady(true);
    }).catch(()=>{if(live)setError(BACKEND_UNAVAILABLE);}).finally(()=>clearTimeout(timer));
    return()=>{live=false;clearTimeout(timer);controller.abort();};
  },[attempt]);
  if (!ready) return (
    <div className="ap-wrap ap-boot-wrap min-h-screen">
      <BootConnectionCard error={error} onRetry={() => setAttempt(value => value + 1)} />
    </div>
  );
  return <>{children}</>;
}
