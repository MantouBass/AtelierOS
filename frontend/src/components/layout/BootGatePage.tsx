'use client';

import {useCallback, useEffect, useRef, useState} from 'react';
import {CircleAlert, Cpu, Server, type LucideIcon} from 'lucide-react';
import {API_URL} from '@/lib/api';
import {useOnline} from '@/lib/useOnline';
import {BACKEND_UNAVAILABLE, BootEmblem, BootProgress, BootTroubleshooting, type BootState} from '../AppDataBoundary';
import {
  studioApi, type ComfyuiStatus, type ConnectionOption, type Plugin,
} from '../modules/studio-plugins/studioPluginApi';

const COMFY_UPDATED = 'script-toolbox-comfyui-updated';
const PLUGINS_UPDATED = 'script-toolbox-plugins-updated';
type ComfyUpdate = Pick<ComfyuiStatus, 'online'> & Partial<Pick<ComfyuiStatus, 'url' | 'comfy_root'>>;
type Snapshot = {
  healthy: boolean; comfy: (ComfyUpdate & {can_control?: boolean}) | null;
  plugins: Plugin[] | null; connections: ConnectionOption[] | null;
  checkedAt: number; elapsedMs: number;
};
type Action = 'start' | 'stop';

async function probe<T>(read: () => Promise<T>): Promise<T | null> {
  try { return await read(); } catch { return null; }
}

async function readHealth(signal: AbortSignal) {
  const response = await fetch(`${API_URL}/health`, {cache: 'no-store', signal});
  return response.ok && (await response.json()).ok === true;
}

function useBootServices(online: boolean) {
  const [attempt, setAttempt] = useState(0);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [comfyBusy, setComfyBusy] = useState<Action | null>(null);
  const [comfyNotice, setComfyNotice] = useState<{ok: boolean; text: string} | null>(null);
  const latestUpdate = useRef<ComfyUpdate | null>(null);
  const startTime = useRef(0);
  const [elapsedSec, setElapsedSec] = useState(0);

  useEffect(() => {
    if (comfyBusy !== 'start') return;
    const timer = window.setInterval(() => setElapsedSec(Math.floor((performance.now() - startTime.current) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [comfyBusy]);

  const updateComfy = useCallback((update: ComfyUpdate) => {
    latestUpdate.current = update;
    setSnapshot(prev => prev && {...prev, comfy: {...prev.comfy, ...update}});
  }, []);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const detail = (event as CustomEvent<{online?: boolean; source?: string}>).detail;
      if (detail?.source === 'boot') return;
      setComfyNotice(null);
      if (typeof detail?.online === 'boolean') updateComfy({online: detail.online});
      else setAttempt(n => n + 1);
    };
    const refresh = () => setAttempt(n => n + 1);
    const onHashChange = () => {
      const {hash} = window.location;
      if (hash === '#/boot' || hash === '') refresh();
    };
    window.addEventListener(COMFY_UPDATED, onUpdated);
    window.addEventListener(PLUGINS_UPDATED, refresh);
    window.addEventListener('hashchange', onHashChange);
    return () => {
      window.removeEventListener(COMFY_UPDATED, onUpdated);
      window.removeEventListener(PLUGINS_UPDATED, refresh);
      window.removeEventListener('hashchange', onHashChange);
    };
  }, [updateComfy]);

  useEffect(() => {
    let live = true;
    const started = performance.now();
    const initialUpdate = latestUpdate.current;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    void Promise.all([
      probe(() => readHealth(controller.signal)),
      probe(() => studioApi.comfyuiStatus()),
      typeof studioApi.plugins === 'function' ? probe(() => studioApi.plugins()) : Promise.resolve(null),
      typeof studioApi.connections === 'function' ? probe(() => studioApi.connections()) : Promise.resolve(null),
    ]).then(([healthy, comfy, plugins, connections]) => {
      window.clearTimeout(timer);
      if (!live) return;
      // A command (here or in the top bar) may have completed after this read started.
      const update = latestUpdate.current;
      setSnapshot({
        healthy: healthy === true,
        plugins,
        connections,
        comfy: update && update !== initialUpdate ? {...comfy, ...update} : comfy,
        checkedAt: Date.now(),
        elapsedMs: Math.round(performance.now() - started),
      });
    });
    return () => { live = false; window.clearTimeout(timer); controller.abort(); };
  }, [online, attempt]);

  const controlsBlocked = snapshot === null || !snapshot.healthy || comfyBusy !== null || snapshot.comfy?.can_control === false;
  const control = async (action: Action) => {
    if (controlsBlocked || snapshot?.comfy?.online === (action === 'start')) return;
    const started = performance.now();
    if (action === 'start') {
      startTime.current = started;
      setElapsedSec(0);
    }
    const report = (ok: boolean, message: string) => setComfyNotice({
      ok, text: action === 'start' ? `${message}（耗时 ${((performance.now() - started) / 1000).toFixed(1)}s）` : message,
    });
    setComfyBusy(action);
    setComfyNotice(null);
    const failure = action === 'start' ? '启动 ComfyUI 失败' : '关闭 ComfyUI 失败';
    try {
      const result = action === 'start' ? await studioApi.startComfyui() : await studioApi.stopComfyui();
      const success = action === 'start' ? 'ComfyUI 已启动' : 'ComfyUI 已关闭';
      report(result.ok, result.message || (result.ok ? success : failure));
      updateComfy(result.url ? {online: result.online, url: result.url} : {online: result.online});
      if (result.ok) window.dispatchEvent(new CustomEvent(COMFY_UPDATED, {detail: {online: result.online, source: 'boot'}}));
    } catch (reason) {
      report(false, reason instanceof Error ? reason.message : failure);
    } finally {
      setComfyBusy(null);
    }
  };

  const retry = () => { setSnapshot(null); setComfyNotice(null); setAttempt(n => n + 1); };
  return {snapshot, comfyBusy, elapsedSec, comfyNotice, controlsBlocked, control, retry};
}

const COPY = {
  ready: {tone: 'green', badge: 'SYSTEM READY', title: '本地制片引擎已全部就绪',
    desc: '核心服务与 ComfyUI 算力引擎均已联机，所有已挂载及后续接入的工坊插件均可直接使用。'},
  degraded: {tone: 'amber', badge: 'PARTIAL DEGRADED', title: '局部服务未启动，核心创作仍可用',
    desc: '核心后台已连接，可进入工坊继续本地创作。ComfyUI 算力引擎状态见右侧探测结果。'},
  loading: {tone: 'cyan', badge: 'BOOT PROBING', title: '正在启动 AtelierOS…',
    desc: '正在核验本机后台接口与本地生成引擎，就绪后即可进入工作区。'},
  error: {tone: 'red', badge: 'CONNECTION FAILED', title: '无法读取本机后台服务状态',
    desc: '未收到后台 /health 的健康响应，暂时无法读取工坊列表与项目档案。'},
} as const;

const SHORTCUTS = [
  ['#/hall', '🎬', 'AI 影棚与项目大厅', '按 6 道闸门继续制片进度'],
  ['#/plugins/ai-music-studio', '🎵', 'AI 音乐工坊', 'YuE2 · VoxCPM2 声线铸造'],
  ['#/plugins', '🧩', '工坊中心与素材架', '管理已挂载工坊插件与全局素材'],
  ['#/settings', '⚙', 'API 供应商与外观设置', '配置文本 / 本地 / 生图模型与动效'],
] as const;

function SetupGuide({snapshot, endpoint, onEnterHub}: {snapshot: Snapshot; endpoint: string; onEnterHub: () => void}) {
  const comfy = snapshot.comfy;
  const hasComfyConnection = Boolean(snapshot.connections?.some(item => item.kind === 'comfyui' && item.enabled));
  const comfyOnline = comfy?.online === true;
  const comfyDetected = comfyOnline || Boolean(comfy?.comfy_root) || hasComfyConnection;

  const mountedPlugins = snapshot.plugins;
  const mountedCount = mountedPlugins?.length ?? 0;
  const pluginNames = mountedPlugins?.map(item => item.manifest.name || item.manifest.id).filter(Boolean).join('、') || '';

  const onlineProviderCount = snapshot.connections?.filter(item => (item.kind === 'online' || item.kind === 'local') && item.enabled).length ?? 0;
  const doneCount = Number(comfyOnline || comfyDetected) + Number(mountedCount > 0) + Number(onlineProviderCount > 0);
  const baseReady = comfyOnline && mountedCount > 0;

  const comfyStep = comfyOnline
    ? {
        chipTone: 'green',
        chipText: '已自动匹配',
        desc: `已自动连接 ComfyUI（${endpoint}），如需修改地址或切换远程算力可在设置中调整`,
      }
    : comfy?.online === false && comfyDetected
      ? {
          chipTone: 'amber',
          chipText: '待启动',
          desc: `已检测到 ComfyUI 配置（${endpoint}），可在右侧点击「启动 ComfyUI」或前往设置核对`,
        }
      : {
          chipTone: 'cyan',
          chipText: '第 1 步',
          desc: '先前往「设置 → API 供应商」填写本地或远程 ComfyUI 地址（默认 127.0.0.1:8188）',
        };

  const pluginStep = mountedPlugins === null
    ? {
        chipTone: 'cyan',
        chipText: '第 2 步',
        desc: '进入工坊中心挂载任意本地插件目录（官方默认提供 3 个工坊插件）',
      }
    : mountedCount > 0
      ? {
          chipTone: 'green',
          chipText: `已挂载 ${mountedCount} 个`,
          desc: `已挂载：${pluginNames}；可在工坊中心随时挂载或热刷新任意本地插件`,
        }
      : {
          chipTone: 'amber',
          chipText: '待挂载',
          desc: '进入「工坊中心 → 挂载本地目录」选择含 studio.plugin.json 的文件夹（支持任意插件，默认推荐 AI 影棚 / AI 音乐工坊 / Krea2 图像工坊）',
        };

  const apiStep = onlineProviderCount > 0
    ? {
        chipTone: 'green',
        chipText: `已配置 ${onlineProviderCount} 个`,
        desc: `已就绪 ${onlineProviderCount} 个文本模型供应商（含内置导演 Agent），可在插件「绑定」中指定导演/执行模型`,
      }
    : {
        chipTone: 'cyan',
        chipText: '可选推荐',
        desc: '在「设置 → API 供应商」配置在线或本机（Ollama / LM Studio）模型，为导演 Agent 与工坊提供 AI 能力',
      };

  return (
    <section className="ap-boot-guide" aria-label="新手配置指引">
      <div className="ap-guide-head">
        <h3>新手配置指引 · QUICK START</h3>
        <span className={`ap-chip ${baseReady ? 'green' : 'cyan'}`}>
          {baseReady ? '基础配置已就绪' : `配置进度 ${doneCount}/3`}
        </span>
      </div>
      <ol className="ap-guide-list">
        <li className="ap-guide-step">
          <span className="ap-guide-num" aria-hidden="true">01</span>
          <div className="ap-guide-body">
            <div className="ap-guide-title">
              <b>配置 ComfyUI 算力引擎</b>
              <span className={`ap-chip ${comfyStep.chipTone}`}>{comfyStep.chipText}</span>
            </div>
            <p>{comfyStep.desc}。配置一次，全局生效，所有已挂载及新增插件直接复用。</p>
          </div>
          <a className="ap-guide-action" href="#/settings/providers/comfyui">配置 / 检查 ComfyUI →</a>
        </li>
        <li className="ap-guide-step">
          <span className="ap-guide-num" aria-hidden="true">02</span>
          <div className="ap-guide-body">
            <div className="ap-guide-title">
              <b>挂载工坊插件（支持任意插件，默认 3 个）</b>
              <span className={`ap-chip ${pluginStep.chipTone}`}>{pluginStep.chipText}</span>
            </div>
            <p>{pluginStep.desc}</p>
          </div>
          <button type="button" className="ap-guide-action" onClick={onEnterHub}>
            {mountedCount > 0 ? '管理工坊插件 →' : '去挂载工坊插件 →'}
          </button>
        </li>
        <li className="ap-guide-step">
          <span className="ap-guide-num" aria-hidden="true">03</span>
          <div className="ap-guide-body">
            <div className="ap-guide-title">
              <b>配置在线模型 API（可选 · 剧本与提示词辅助）</b>
              <span className={`ap-chip ${apiStep.chipTone}`}>{apiStep.chipText}</span>
            </div>
            <p>{apiStep.desc}</p>
          </div>
          <a className="ap-guide-action" href="#/settings/providers">配置 API 供应商 →</a>
        </li>
      </ol>
    </section>
  );
}

function QuickLaunch() {
  return (
    <nav className="ap-boot-quick" aria-label="常用工作区直达">
      <h3>常用工作区直达 · QUICK LAUNCHPAD</h3>
      <div className="ap-quick-grid">
        {SHORTCUTS.map(([href, icon, title, desc]) => <a key={href} className="ap-quick-link" href={href}>
          <span className="ap-quick-ico" aria-hidden="true">{icon}</span>
          <span className="ap-quick-meta"><b>{title}</b><span>{desc}</span></span>
          <span className="ap-quick-arrow" aria-hidden="true">→</span>
        </a>)}
      </div>
    </nav>
  );
}

function Capabilities({snapshot, online}: {snapshot: Snapshot | null; online: boolean}) {
  const gpu = snapshot?.comfy?.online;
  const caps = [
    {title: '本地 ComfyUI 生成与渲染', available: gpu, desc: gpu && snapshot?.healthy ? 'T2I 定妆照、H3 视频渲染与 SeedVR2 放大可用' : '需连接后台与 ComfyUI 算力节点后提交渲染'},
    {title: '已挂载工坊插件与本地项目', available: snapshot?.healthy, desc: '全部已挂载工坊项目与生成产物均留在本地磁盘'},
    {title: '在线模型 API 与云端同步', available: online, desc: online ? '需绑定供应商后调用在线模型与同步服务' : '网络已离线，恢复连接后可使用在线服务'},
  ];
  return (
    <section className="ap-boot-caps" aria-label="当前环境能力边界">
      {caps.map(({title, available, desc}, index) => <div key={title} className="ap-glass ap-cap-card" data-spot="">
        <span className="ap-cap-ico" aria-hidden="true">0{index + 1}</span>
        <div className="ap-cap-txt"><b>{title}</b><span title={desc}>{desc}</span></div>
        <span className={`ap-chip ${!snapshot ? 'cyan' : !snapshot.healthy ? 'red' : available ? 'green' : 'amber'}`}>
          {!snapshot ? '探测中' : !snapshot.healthy ? '待重连' : available ? '可用' : '受限'}
        </span>
      </div>)}
    </section>
  );
}

function MountedPluginsPanel({mountedPlugins, enter}: {mountedPlugins: Plugin[] | null; enter: () => void}) {
  return (
    <section className="ap-boot-matrix ap-boot-plugins" aria-label="已挂载工坊插件状态">
      <div className="ap-matrix-head">
        <h3>已挂载工坊插件</h3>
        <span className="ap-chip" aria-live="polite">{mountedPlugins === null ? '同步中…' : `${mountedPlugins.length} 个插件 · LIVE SYNC`}</span>
      </div>
      {mountedPlugins === null ? (
        <p className="ap-boot-plugin-note"><span>正在同步已挂载插件…</span><span>待后台连接后读取</span></p>
      ) : mountedPlugins.length === 0 ? (
        <div className="ap-boot-plugin-note">尚未挂载工坊插件。
          <button type="button" className="ap-guide-action" onClick={enter}>去挂载插件 →</button>
        </div>
      ) : (
        <ul className="ap-boot-plugins-list">
          {mountedPlugins.map(({manifest}) => (
            <li key={manifest.id} className="ap-svc-row ap-plugin-row">
              <div className="ap-svc-info"><b>{manifest.name}</b><span title={manifest.id}>{manifest.id} · v{manifest.version}</span></div>
              <span className="ap-chip">{manifest.layout_mode === 'pipeline' ? '多闸门' : '单工具'}</span>
              <a className="ap-guide-action" href={`#/plugins/${encodeURIComponent(manifest.id)}`}>进入 →</a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

type Service = {name: string; meta: string; Icon: LucideIcon; up?: boolean; yes: string; no: string};
const SERVICE_CHIPS = {probe: 'cyan', fail: 'red', ok: 'green', warn: 'amber'} as const;

export function BootGatePage({onEnterHub}: {onEnterHub?: () => void} = {}) {
  const online = useOnline();
  const {snapshot, comfyBusy, elapsedSec, comfyNotice, controlsBlocked, control, retry} = useBootServices(online);
  const comfy = snapshot?.comfy;
  const endpoint = comfy?.url?.replace(/^https?:\/\//, '').replace(/^(?:127\.0\.0\.1|localhost)(?=:)/, '') || ':8188';
  const services: Service[] = [
    {name: '核心后台服务', meta: `FastAPI · ${API_URL}`, Icon: Server, up: snapshot?.healthy, yes: '在线', no: '连接失败'},
    {name: 'ComfyUI 算力引擎', meta: `GPU Workflow · ${endpoint}`, Icon: Cpu, up: comfy?.online, yes: '运行中', no: '未启动'},
  ];
  const count = services.filter(service => service.up === true).length;
  const state: BootState = !snapshot ? 'loading' : !snapshot.healthy ? 'error' : !online || count < services.length ? 'degraded' : 'ready';
  const localOnly = snapshot?.healthy && !online;
  const {tone, badge, title, desc} = COPY[state];
  const summary = state === 'loading' ? `正在自检 ${services.length} 项本机服务` : state === 'error' ? '无法连接本机后台'
    : state === 'ready' ? `${services.length}/${services.length} 服务就绪` : `${count}/${services.length} 服务在线 · 可继续本地创作`;
  const enter = () => { if (onEnterHub) onEnterHub(); else window.location.hash = '#/plugins'; };

  return (
    <div id="sc-boot" className="ap-wrap ap-boot-wrap">
      <header className="ap-boot-head">
        <div className="ap-boot-title-group">
          <i className="ap-boot-title-bar" aria-hidden="true" /><h1>系统启动与环境就绪</h1>
          <span className="ap-boot-eyebrow">LOCAL AI STUDIO HOST</span>
        </div>
        <div className="ap-boot-head-right">
          <span className={`ap-chip ${tone}`} aria-live="polite"><i className="ap-boot-led" aria-hidden="true" />{summary}</span>
          <span className="ap-chip">{snapshot ? `最近探测 ${new Date(snapshot.checkedAt).toLocaleTimeString('zh-CN', {hour12: false})} · ${snapshot.elapsedMs}ms` : '正在连接本机后台…'}</span>
        </div>
      </header>

      <section className="ap-glass ap-boot-hero" data-spot="">
        <div className="ap-boot-left">
          <div className="ap-boot-identity">
            <BootEmblem state={state} />
            <div className="ap-boot-copy">
              <div className="ap-boot-badges"><span className={`ap-chip ${tone}`}>{badge}</span><span className="ap-chip">本机优先 · 素材不出磁盘</span></div>
              <h2>{localOnly ? '网络已离线，仍可在本机创作' : title}</h2><p>{localOnly ? '本机后台可用；在线模型与云端同步将在网络恢复后可用。' : desc}</p>
            </div>
          </div>
          {(state === 'degraded' || state === 'error') && <div className={`ap-boot-notice ${tone}`} role={state === 'error' ? 'alert' : 'status'}>
            <CircleAlert aria-hidden="true" /><span>{state === 'error' ? BACKEND_UNAVAILABLE : localOnly ? '网络已离线，在线服务暂不可用；已连接的本地引擎仍可使用。' : 'ComfyUI 算力引擎尚未就绪。可先进入工坊，恢复服务后点击「重新探测」。'}</span>
          </div>}
          {state === 'loading' && <BootProgress>正在探测核心后台与 ComfyUI 算力引擎…</BootProgress>}
          {state === 'error' && <BootTroubleshooting />}
          <div className="ap-boot-actions">
            {snapshot?.healthy && <button type="button" className="ap-btn ap-btn-lg ap-btn-primary" data-ripple="" onClick={enter}>进入工坊中心 →</button>}
            {state === 'error' && <button type="button" className="ap-btn ap-btn-lg ap-btn-primary" onClick={retry}>重新连接后台</button>}
            <button type="button" className="ap-btn ap-btn-lg" disabled={state === 'loading' || comfyBusy !== null} onClick={retry}>
              {state === 'loading' ? '正在探测后台连接…' : '重新探测'}
            </button>
          </div>
          {snapshot?.healthy && <SetupGuide snapshot={snapshot} endpoint={endpoint} onEnterHub={enter} />}
          {snapshot?.healthy && <QuickLaunch />}
        </div>

        <div className="ap-boot-right">
          <aside className="ap-boot-matrix" aria-label="本机引擎实时健康状态">
            <div className="ap-matrix-head"><h3><i className={`ap-boot-led ${tone}`} aria-hidden="true" />引擎与服务实时状态</h3><span>LIVE PROBE</span></div>
            <ul className="ap-matrix-list">
              {services.map(({name, meta, Icon, up, yes, no}) => {
                const level = state === 'loading' ? 'probe' : state === 'error' ? 'fail' : up ? 'ok' : 'warn';
                const label = level === 'probe' ? '探测中…' : level === 'fail' && Icon !== Server || up == null ? '未获取' : up ? yes : no;
                return <li key={name} className={`ap-svc-row is-${level}`}>
                  <span className="ap-svc-ico" aria-hidden="true"><Icon /></span>
                  <div className="ap-svc-info"><b>{name}</b><span title={meta}>{meta}</span></div>
                  <span className={`ap-chip ${SERVICE_CHIPS[level]}`}>{label}</span>
                  {Icon === Cpu && <>
                    <div className="ap-svc-actions">
                      <button type="button" className="ap-btn ap-btn-sm ap-btn-primary" aria-label={comfyBusy === 'start' ? '正在启动…' : undefined}
                        disabled={controlsBlocked || comfy?.online === true} onClick={() => void control('start')}>
                        {comfyBusy === 'start' ? `启动中 ${elapsedSec}s…` : '启动 ComfyUI'}
                      </button>
                      <button type="button" className="ap-btn ap-btn-sm ap-btn-danger" disabled={controlsBlocked || comfy?.online === false} onClick={() => void control('stop')}>
                        {comfyBusy === 'stop' ? '正在关闭…' : '关闭 ComfyUI'}
                      </button>
                      <a className="ap-btn ap-btn-sm" href="#/settings/providers/comfyui">配置地址</a>
                    </div>
                    {comfyNotice && <p className={`ap-svc-notice ${comfyNotice.ok ? 'is-ok' : 'is-fail'}`} role="status">{comfyNotice.text}</p>}
                  </>}
                </li>;
              })}
            </ul>
          </aside>
          <MountedPluginsPanel mountedPlugins={snapshot?.plugins ?? null} enter={enter} />
        </div>
      </section>
      <Capabilities snapshot={snapshot} online={online} />
    </div>
  );
}

export default BootGatePage;
