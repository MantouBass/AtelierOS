"use client";

import {useCallback, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {RefreshCw, Loader2, Maximize2, Minimize2, Play, Square, Plus, Zap} from 'lucide-react';
import clsx from 'clsx';
import {studioApi, type ComfyuiStatus, type StudioTelemetry} from '@/components/modules/studio-plugins/studioPluginApi';
import {movePill} from '@/lib/auroraMotion';
import {useSettingsStore} from '@/store/settingsStore';
import {GLOBAL_NAV_ITEMS, isGlobalTabActive, navigateGlobalTab, requestNewProject, type GlobalTab, type GlobalTabChange} from './GlobalSidebar';

const WIDE_LAYOUT_KEY = 'atelier-wide-layout';

interface Props {
  activeTab: GlobalTab;
  onTabChange: GlobalTabChange;
  onOpenCommandPalette?: () => void;
}

function formatComfyEndpoint(url?: string) {
  return url ? url.replace(/^https?:\/\//, '').replace(/^(?:127\.0\.0\.1|localhost)(?=:)/, '') : ':8188';
}

export default function GlobalTopBar({activeTab, onTabChange, onOpenCommandPalette}: Props) {
  const animations = useSettingsStore(s => s.animations);
  const setAnimations = useSettingsStore(s => s.setAnimations);
  const [wideLayout, setWideLayout] = useState(true);
  const applyWidth = useCallback((wide: boolean) => {
    setWideLayout(wide);
    document.documentElement.classList.toggle('ap-layout-centered', !wide);
    try { window.localStorage.setItem(WIDE_LAYOUT_KEY, wide ? '1' : '0'); } catch { /* Storage may be disabled. */ }
  }, []);
  useLayoutEffect(() => {
    let wide = true;
    try { wide = window.localStorage.getItem(WIDE_LAYOUT_KEY) !== '0'; } catch { /* Keep the full-width default. */ }
    applyWidth(wide);
  }, [applyWidth]);
  const navRef = useRef<HTMLElement>(null);
  const pillRef = useRef<HTMLDivElement>(null);

  const syncPill = useCallback(() => {
    const target = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    const pill = pillRef.current;
    if (pill && target && target.getBoundingClientRect().width > 0) movePill(pill, target);
  }, []);

  useLayoutEffect(() => { syncPill(); }, [activeTab, syncPill]);
  useEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    let disposed = false;
    const sync = () => { if (!disposed) syncPill(); };
    sync();
    window.addEventListener('resize', sync);
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(sync);
    observer?.observe(nav);
    void document.fonts?.ready?.then(sync);
    return () => {
      disposed = true;
      window.removeEventListener('resize', sync);
      observer?.disconnect();
    };
  }, [syncPill]);

  const [telemetry, setTelemetry] = useState<StudioTelemetry | null>(null);
  const [comfyOpen, setComfyOpen] = useState(false);
  const [comfyStatus, setComfyStatus] = useState<ComfyuiStatus | null>(null);
  const [comfyLoading, setComfyLoading] = useState(false);
  const [comfyBusy, setComfyBusy] = useState<'start' | 'stop' | null>(null);
  const [comfyNotice, setComfyNotice] = useState<{ok: boolean; text: string} | null>(null);
  const comfyBoxRef = useRef<HTMLDivElement>(null);
  const comfyMountedRef = useRef(true);
  const comfyReadSeq = useRef(0);
  const comfyActionOwner = useRef<object | null>(null);
  const comfyProbeQueued = useRef(false);
  const comfyLastProbeAtRef = useRef(0);
  const comfyLoadingRef = useRef(false);

  const probeComfyui = useCallback(async () => {
    if (comfyActionOwner.current) {
      comfyProbeQueued.current = true;
      return;
    }
    const seq = ++comfyReadSeq.current;
    const isCurrent = () => comfyMountedRef.current && seq === comfyReadSeq.current;
    comfyLastProbeAtRef.current = Date.now();
    comfyLoadingRef.current = true;
    setComfyLoading(true);
    try {
      const status = await studioApi.comfyuiStatus();
      if (!isCurrent()) return;
      comfyLastProbeAtRef.current = Date.now();
      setComfyStatus(status);
    } catch (reason) {
      if (!isCurrent()) return;
      setComfyStatus({
        online: false, url: 'http://127.0.0.1:8188', comfy_root: '', can_control: false,
        message: reason instanceof Error ? reason.message : '无法读取 ComfyUI 状态',
      });
    } finally {
      if (isCurrent()) {
        comfyLoadingRef.current = false;
        setComfyLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const readSeqRef = comfyReadSeq;
    comfyMountedRef.current = true;
    let live = true;
    let reading = false;
    const readTelemetry = async () => {
      if (reading) return;
      reading = true;
      try {
        const value = await studioApi.telemetry();
        if (live) setTelemetry(value);
      } catch {
        if (live) setTelemetry(null);
      } finally {
        reading = false;
      }
    };
    const refreshVisible = () => {
      if (document.hidden) return;
      void readTelemetry();
      if (!comfyLoadingRef.current && !comfyActionOwner.current) void probeComfyui();
    };
    refreshVisible();
    const interval = window.setInterval(refreshVisible, 15_000);
    document.addEventListener('visibilitychange', refreshVisible);
    const onComfyUpdated = (event: Event) => {
      const detail = (event as CustomEvent<{online?: boolean; source?: string}>).detail;
      if (detail?.source === 'topbar') return;
      const online = detail?.online;
      if (!comfyActionOwner.current && typeof online === 'boolean') {
        setComfyStatus(prev => prev ? {...prev, online} : prev);
      }
      void probeComfyui();
    };
    window.addEventListener('script-toolbox-comfyui-updated', onComfyUpdated);
    return () => {
      live = false;
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', refreshVisible);
      comfyMountedRef.current = false;
      comfyLoadingRef.current = false;
      ++readSeqRef.current;
      comfyActionOwner.current = null;
      comfyProbeQueued.current = false;
      window.removeEventListener('script-toolbox-comfyui-updated', onComfyUpdated);
    };
  }, [probeComfyui]);

  useEffect(() => {
    if (!comfyOpen) return;
    if (!comfyActionOwner.current && !comfyLoadingRef.current && (Date.now() - comfyLastProbeAtRef.current > 3000)) {
      void probeComfyui();
    }
    const onPointerDown = (event: MouseEvent) => {
      if (comfyBoxRef.current && !comfyBoxRef.current.contains(event.target as Node)) {
        setComfyOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setComfyOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [comfyOpen, probeComfyui]);

  const handleComfyAction = async (action: 'start' | 'stop') => {
    if (comfyActionOwner.current || comfyLoadingRef.current || comfyStatus?.can_control === false) return;
    const owner = {};
    comfyActionOwner.current = owner;
    ++comfyReadSeq.current;
    const ownsAction = () => comfyMountedRef.current && comfyActionOwner.current === owner;
    setComfyBusy(action);
    setComfyNotice(null);
    try {
      const result = action === 'start' ? await studioApi.startComfyui() : await studioApi.stopComfyui();
      if (!ownsAction()) return;
      setComfyNotice({ok: result.ok, text: result.message || (action === 'start' ? 'ComfyUI 已启动' : 'ComfyUI 已关闭')});
      setComfyStatus(prev => ({
        online: result.online,
        url: result.url || prev?.url || 'http://127.0.0.1:8188',
        comfy_root: prev?.comfy_root || '',
        can_control: prev?.can_control ?? true,
        message: result.message,
      }));
      window.dispatchEvent(new CustomEvent('script-toolbox-comfyui-updated', {detail: {online: result.online, source: 'topbar'}}));
    } catch (reason) {
      if (!ownsAction()) return;
      setComfyNotice({ok: false, text: reason instanceof Error ? reason.message : (action === 'start' ? '启动 ComfyUI 失败' : '关闭 ComfyUI 失败')});
    } finally {
      if (ownsAction()) {
        comfyActionOwner.current = null;
        setComfyBusy(null);
        if (comfyProbeQueued.current) {
          comfyProbeQueued.current = false;
          void probeComfyui();
        }
      }
    }
  };

  const voxReady = telemetry?.voxcpm2?.ready;
  const tps = Math.round(telemetry?.throughput_tps ?? 0);

  return (
    <header className="ap-topbar">
      <div className="ap-brand">
        <div className="ap-brand-mark" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M12 3.5L4.5 20.5H8.1L12 11.2L15.9 20.5H19.5L12 3.5Z" fill="currentColor"/><path d="M9.2 15.2H14.8L13.7 17.8H10.3L9.2 15.2Z" fill="#38BDF8"/></svg>
        </div>
        <div className="ap-brand-name"><b>AtelierOS</b><span>工坊台 · LOCAL STUDIO</span></div>
      </div>

      <nav className="ap-nav" ref={navRef} aria-label="全局功能">
        <div className="ap-nav-pill" ref={pillRef} aria-hidden="true" />
        {GLOBAL_NAV_ITEMS.map(({id, icon: Icon, hash, label, description}) => {
          const active = isGlobalTabActive(activeTab, id);
          return (
            <button key={id} type="button" aria-current={active ? 'page' : undefined}
              aria-label={label} title={label + ' · ' + description} className={clsx(active && 'is-on')}
              onClick={() => navigateGlobalTab(id, hash, onTabChange)}>
              <span className="ap-nav-dot" aria-hidden="true" />
              <Icon size={15} strokeWidth={1.9} aria-hidden="true" />
              <span>{label}</span>
            </button>
          );
        })}
      </nav>

      <div className="ap-sp" />
      <div ref={comfyBoxRef} className="relative">
        <button type="button" className={clsx('ap-tele', comfyBusy ? 'is-run' : comfyStatus?.online ? 'is-on' : 'is-idle')} aria-label="ComfyUI 控制" aria-haspopup="menu" aria-expanded={comfyOpen}
          title="ComfyUI 引擎控制（启动 / 关闭本机 ComfyUI）" onClick={() => setComfyOpen(o => !o)}>
          <span aria-hidden="true" className="px-led" />
          COMFY {formatComfyEndpoint(comfyStatus?.url)}
        </button>
        {comfyOpen && <div role="menu" aria-label="ComfyUI 引擎控制" className="px-panel absolute right-0 top-full z-50 mt-2 w-56 space-y-2.5 rounded-xl bg-surface p-3 shadow-2xl">
          <div className="flex items-center justify-between gap-2 border-b border-glass-border pb-2">
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-xs font-bold text-foreground">
                <span className={clsx('inline-block h-2 w-2 shrink-0', comfyStatus?.online ? 'bg-status-completed-fg' : 'bg-text-muted')}/>
                <span>ComfyUI</span>
                <span className="text-[11px] font-normal text-text-secondary">
                  {comfyLoading ? '检测中…' : comfyStatus?.online ? '运行中' : '未启动'}
                </span>
              </div>
              {comfyStatus?.url && <p className="mt-0.5 truncate font-mono text-[10px] text-text-muted">{comfyStatus.url}</p>}
            </div>
            <button type="button" aria-label="刷新 ComfyUI 状态" disabled={comfyLoading || Boolean(comfyBusy)}
              onClick={() => void probeComfyui()}
              className="px-btn p-1 text-text-secondary hover:text-foreground disabled:opacity-40">
              <RefreshCw size={12} className={comfyLoading ? 'animate-spin' : ''}/>
            </button>
          </div>
          <div className="grid gap-1.5">
            <button type="button" role="menuitem"
              disabled={comfyLoading || Boolean(comfyBusy) || comfyStatus?.can_control === false || comfyStatus?.online === true}
              onClick={() => void handleComfyAction('start')}
              className="px-btn px-btn-gold flex w-full items-center justify-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold disabled:opacity-45">
              {comfyBusy === 'start' ? <Loader2 size={13} className="animate-spin"/> : <Play size={13}/>}
              <span>{comfyBusy === 'start' ? '正在启动 ComfyUI…' : '启动 ComfyUI'}</span>
            </button>
            <button type="button" role="menuitem"
              disabled={comfyLoading || Boolean(comfyBusy) || comfyStatus?.can_control === false || comfyStatus?.online === false}
              onClick={() => void handleComfyAction('stop')}
              className="px-btn flex w-full items-center justify-center gap-1.5 border-status-failed-fg/40 px-2.5 py-1.5 text-xs font-semibold text-status-failed-fg hover:bg-status-failed-bg disabled:opacity-45">
              {comfyBusy === 'stop' ? <Loader2 size={13} className="animate-spin"/> : <Square size={12}/>}
              <span>{comfyBusy === 'stop' ? '正在关闭 ComfyUI…' : '关闭 ComfyUI'}</span>
            </button>
          </div>
          {comfyNotice && <p role="status" className={clsx('break-words text-[11px] leading-relaxed', comfyNotice.ok ? 'text-status-completed-fg' : 'text-status-failed-fg')}>
            {comfyNotice.text}
          </p>}
        </div>}
      </div>

      <span className={clsx('ap-tele ap-tele-vox', voxReady ? 'is-on' : 'is-idle')}
        title={voxReady == null ? 'VOXCPM2：未获取遥测' : voxReady ? 'VOXCPM2：模型就绪' : 'VOXCPM2：模型未就绪'}>
        <span className="px-led" aria-hidden="true" />VOXCPM2 48K
      </span>
      <span className={clsx('ap-tele ap-tele-tps', tps > 0 ? 'is-run' : 'is-idle')} title={telemetry ? '实时吞吐量' : '吞吐量：未获取遥测'}>
        <span className="px-led" aria-hidden="true" />{tps} tok/s
      </span>
      <button type="button" data-ripple="" className="px-btn ap-btn-sm ap-motion-btn" aria-pressed={animations}
        title={animations ? '动效：全开' : '动效：精简'} onClick={() => setAnimations(!animations)}>
        <Zap size={13} aria-hidden="true" /><span>{animations ? '动效：全开' : '动效：精简'}</span>
      </button>
      <button type="button" data-ripple="" className="px-btn ap-btn-sm" aria-label="切换页面宽度模式" aria-pressed={wideLayout}
        title={wideLayout ? '切换为居中布局' : '切换为全宽布局'} onClick={() => applyWidth(!wideLayout)}>
        {wideLayout ? <Maximize2 size={13} aria-hidden="true" /> : <Minimize2 size={13} aria-hidden="true" />}<span>{wideLayout ? '全宽' : '居中'}</span>
      </button>
      <button type="button" className="px-btn ap-btn-sm" aria-label="命令面板" title="命令面板 (Ctrl K)"
        onClick={() => {
          onOpenCommandPalette?.();
          window.dispatchEvent(new CustomEvent('script-toolbox-open-cmd'));
        }}>Ctrl K</button>
      <button type="button" data-mag="" data-ripple="" className="px-btn px-btn-primary ap-btn-sm" title="新建项目"
        onClick={() => requestNewProject(activeTab, () => navigateGlobalTab('hall', '#/hall', onTabChange))}>
        <Plus size={13} strokeWidth={2.6} aria-hidden="true" /><span>新建项目</span>
      </button>
    </header>
  );
}
