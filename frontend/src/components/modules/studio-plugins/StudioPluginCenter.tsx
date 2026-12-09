'use client';

import {useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState} from 'react';
import {Blocks, Film, FolderOpen, FolderPlus, Image, Layers, Music, Plug, Trash2, Video} from 'lucide-react';
import ArtifactShelfDrawer from '@/components/studio-surfaces/ArtifactShelfDrawer';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {BUTTON, CONTROL, SOLID_PRIMARY_BUTTON, type ArtifactItem, type PreflightModel} from '@/components/studio-surfaces/types';
import PluginBindingsDrawer from './PluginBindingsDrawer';
import StudioPluginHost from './StudioPluginHost';
import {globalComfyConnection, studioApi, type ConnectionOption, type Plugin} from './studioPluginApi';

const icons = {film: Film, music: Music, image: Image, video: Video};
const reasonText = (reason: unknown) => reason instanceof Error ? reason.message : '工坊操作失败';
const statusStyle = {
  ok: {label: '就绪', color: 'border-status-completed-border bg-status-completed-bg text-status-completed-fg'},
  warn: {label: '有提醒', color: 'border-status-processing-border bg-status-processing-bg text-status-processing-fg'},
  blocked: {label: '存在阻塞', color: 'border-status-failed-border bg-status-failed-bg text-status-failed-fg'},
  unavailable: {label: '未能读取', color: 'border-glass-border bg-surface-inset text-text-muted'},
  pending: {label: '等待体检', color: 'border-glass-border bg-surface-inset text-text-muted'},
};
const CHIP = 'ap-chip';
const LAST_PLUGIN_KEY = 'studio.lastOpenedPluginId';

export interface StudioPluginCenterProps {
  pluginId?: string;
  initialView?: 'hub' | 'workspace';
  routeView?: 'plugins' | 'hall' | 'workspace';
  onRouteViewChange?: (view: 'plugins' | 'hall' | 'workspace', pluginId?: string) => void;
}

function globalComfyLabel(connections: ConnectionOption[]) {
  const conn = globalComfyConnection(connections);
  return conn ? `${conn.name}（全局）` : '全局 ComfyUI';
}

function connectionLabel(id: string, connections: ConnectionOption[], preferModel = false, modelOverride = '') {
  if (!id) return '未绑定';
  const connection = connections.find(item => item.id === id);
  if (!connection) return modelOverride || '已绑定';
  const name = preferModel ? (modelOverride || connection.model || connection.name) : connection.name;
  return name + (connection.enabled ? '' : '（停用）');
}

export default function StudioPluginCenter({pluginId, initialView = 'workspace', routeView, onRouteViewChange}: StudioPluginCenterProps) {
  const hostMode = routeView === 'hall' ? 'hub' : routeView === 'workspace' ? 'workspace' : undefined;
  const catalog = !hostMode && !pluginId;
  const [lastPluginId, setLastPluginId] = useState(() => {
    try { return typeof window !== 'undefined' ? window.localStorage.getItem(LAST_PLUGIN_KEY) : null; }
    catch { return null; }
  });
  const studioVisible = useContext(StudioVisibleContext);
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const pluginsRef = useRef<Plugin[]>([]);
  pluginsRef.current = plugins;
  const lastHubLoadRef = useRef<{at: number; revision: number} | null>(null);
  const [checks, setChecks] = useState<Record<string, PreflightModel['status'] | 'unavailable'>>({});
  const [directory, setDirectory] = useState('');
  const directoryInput = useId();
  const [pickingDirectory, setPickingDirectory] = useState(false);
  const [mountOpen, setMountOpen] = useState(false);
  const [confirmTrusted, setConfirmTrusted] = useState(false);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [connections, setConnections] = useState<ConnectionOption[]>([]);
  const [connectionDrawer, setConnectionDrawer] = useState<{plugin: Plugin; options: ConnectionOption[]}>();
  const [bindingsOpen, setBindingsOpen] = useState(false);
  const bindingsRequest = useRef(0);
  const [confirmUnmount, setConfirmUnmount] = useState<Plugin>();
  const unmountDialogRef = useRef<HTMLDialogElement>(null);
  const [shelfOpen, setShelfOpen] = useState(false);
  const [shelfBusy, setShelfBusy] = useState(false);
  const [shelfItems, setShelfItems] = useState<ArtifactItem[]>();
  const shelfRequest = useRef<Promise<ArtifactItem[]> | null>(null);
  const [shelfError, setShelfError] = useState('');
  const selected = plugins.find(item => item.manifest.id === pluginId);
  const targetPlugin = catalog ? undefined : selected ?? (hostMode
    ? plugins.find(item => item.manifest.id === lastPluginId) ?? plugins.find(item => item.manifest.layout_mode === 'pipeline') ?? plugins[0]
    : undefined);
  const targetId = targetPlugin?.manifest.id;

  const rememberPlugin = useCallback((id: string) => {
    setLastPluginId(id);
    try { window.localStorage.setItem(LAST_PLUGIN_KEY, id); } catch { /* Storage is optional. */ }
  }, []);
  useEffect(() => {
    if (targetId && targetId !== lastPluginId) rememberPlugin(targetId);
  }, [lastPluginId, rememberPlugin, targetId]);
  // The top bar dispatches before routing to the hall; the catalog may not have a host yet.
  const queuedNewProject = useRef(false);
  const takeNewProjectRequest = useCallback(() => {
    const queued = queuedNewProject.current;
    queuedNewProject.current = false;
    return queued;
  }, []);
  useLayoutEffect(() => {
    if (!studioVisible || catalog) queuedNewProject.current = false;
    if (!studioVisible || targetId) return;
    const queue = () => { queuedNewProject.current = true; };
    window.addEventListener('script-toolbox-new-project', queue);
    return () => window.removeEventListener('script-toolbox-new-project', queue);
  }, [catalog, studioVisible, targetId]);

  // Only explicit shelf opens request this snapshot; coalesce concurrent opens.
  const readShelf = useCallback(() => {
    shelfRequest.current ??= Promise.resolve().then(() => studioApi.shelf()).finally(() => { shelfRequest.current = null; });
    return shelfRequest.current;
  }, []);

  useLayoutEffect(() => {
    if (studioVisible) return;
    setConfirmUnmount(undefined);
    setShelfOpen(false);
    ++bindingsRequest.current;
    setBindingsOpen(false);
  }, [studioVisible]);

  useEffect(() => () => { lastHubLoadRef.current = null; }, []);

  useEffect(() => {
    const lastHubLoad = lastHubLoadRef.current;
    if (lastHubLoad?.revision === revision && pluginsRef.current.length > 0 && (catalog
      ? Date.now() - lastHubLoad.at < 5000
      : !pluginId || pluginsRef.current.some(item => item.manifest.id === pluginId))) {
      setLoading(false);
      return;
    }

    if (catalog || lastHubLoad?.revision !== revision) lastHubLoadRef.current = null;
    let current = true;
    setLoading(true);
    studioApi.plugins().then(rows => {
      if (!current) return;
      setPlugins(rows);
      if (!catalog) return;
      const hubLoad = {at: Date.now(), revision};
      lastHubLoadRef.current = hubLoad;
      const isCurrentHubLoad = () => lastHubLoadRef.current === hubLoad;
      setChecks({});
      if (rows.some(({bindings, manifest}) => bindings.director_connection_id || bindings.executor_connection_id || manifest.compute_profiles.length > 0)) {
        studioApi.connections().then(options => { if (isCurrentHubLoad()) setConnections(options); })
          .catch(() => { if (isCurrentHubLoad()) setConnections([]); });
      } else setConnections([]);
      for (const plugin of rows) {
        const id = plugin.manifest.id;
        studioApi.preflight(id).then(result => {
          if (isCurrentHubLoad()) setChecks(previous => ({...previous, [id]: result.status}));
        }).catch(() => {
          if (isCurrentHubLoad()) setChecks(previous => ({...previous, [id]: 'unavailable'}));
        });
      }
    }).catch(reason => { if (current) setError(reasonText(reason)); }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [catalog, pluginId, revision]);

  useEffect(() => {
    const node = unmountDialogRef.current;
    if (studioVisible && confirmUnmount && node) {
      if (typeof node.showModal === 'function') {
        if (!node.open) node.showModal();
      } else node.setAttribute('open', '');
    } else if (node?.open) {
      node.close?.();
      node.removeAttribute('open');
    }
  }, [catalog, confirmUnmount, pluginId, studioVisible]);

  const editBindings = async (plugin: Plugin) => {
    setError('');
    const ticket = ++bindingsRequest.current;
    setBindingsOpen(connectionDrawer?.plugin.manifest.id === plugin.manifest.id);
    try {
      const options = await studioApi.connections();
      if (ticket !== bindingsRequest.current) return;
      setConnections(options);
      setConnectionDrawer({plugin, options});
      setBindingsOpen(true);
    } catch (reason) {
      if (ticket === bindingsRequest.current) setError(reasonText(reason));
    }
  };

  const openShelf = async () => {
    setShelfOpen(true);
    if (shelfBusy) return;
    setShelfBusy(true);
    setShelfError('');
    setShelfItems(undefined);
    try { setShelfItems(await readShelf()); }
    catch (reason) { setShelfError(reasonText(reason)); }
    finally { setShelfBusy(false); }
  };

  const pickDirectory = async () => {
    if (pickingDirectory || saving) return;
    setPickingDirectory(true);
    try {
      const {path, cancelled} = await studioApi.pickDirectory('选择插件文件夹', directory.trim());
      if (!cancelled && path) {
        setDirectory(path);
        setConfirmTrusted(false);
        setError('');
      }
    } catch (reason) { setError(reasonText(reason)); }
    finally { setPickingDirectory(false); }
  };

  const mount = async () => {
    if (pickingDirectory || !directory.trim() || !confirmTrusted) return;
    setError('');
    setSaving(true);
    try {
      await studioApi.mount(directory.trim());
      window.dispatchEvent(new CustomEvent('script-toolbox-plugins-updated'));
      setDirectory('');
      setConfirmTrusted(false);
      setMountOpen(false);
      setRevision(value => value + 1);
    } catch (reason) { setError(reasonText(reason)); }
    finally { setSaving(false); }
  };

  const unmount = async (id: string) => {
    setError('');
    setSaving(true);
    try {
      await studioApi.unmount(id);
      window.dispatchEvent(new CustomEvent('script-toolbox-plugins-updated'));
      setConfirmUnmount(undefined);
      setRevision(value => value + 1);
    } catch (reason) { setError(reasonText(reason)); }
    finally { setSaving(false); }
  };

  const closeBindings = () => {
    ++bindingsRequest.current;
    setBindingsOpen(false);
    setConnectionDrawer(undefined);
  };
  const drawer = connectionDrawer && <PluginBindingsDrawer key={`bindings:${connectionDrawer.plugin.manifest.id}`}
    plugin={connectionDrawer.plugin} connections={connectionDrawer.options} open={bindingsOpen}
    onClose={closeBindings}
    onSaved={plugin => {
      setPlugins(previous => previous.map(item => item.manifest.id === plugin.manifest.id ? plugin : item));
      closeBindings();
      setRevision(value => value + 1);
    }}/>;

  if (targetPlugin) return <>
    {error && <div role="alert" className="flex items-center justify-between gap-2 px-4 py-2 text-sm text-status-failed-fg">
      <span>{error}</span>
      <button type="button" className="shrink-0 underline" onClick={() => setError('')}>关闭</button>
    </div>}
    <StudioPluginHost key={`host:${targetPlugin.manifest.id}`} plugin={targetPlugin} initialView={hostMode ?? initialView}
      takeNewProjectRequest={takeNewProjectRequest} routeView={hostMode} onViewModeChange={mode => onRouteViewChange?.(mode === 'hub' ? 'hall' : 'workspace', targetPlugin.manifest.id)}
      onBindings={() => void editBindings(targetPlugin)}/>
    {drawer}
  </>;

  if (hostMode) return <div className="ap-wrap">
    <section className="ap-glass space-y-3 p-5">
      <h1>{hostMode === 'hub' ? '项目大厅' : '制作台'}</h1>
      {error && <p role="alert" className="text-status-failed-fg">{error}</p>}
      <p role="status">{loading ? '正在读取已挂载插件' : '暂无可打开的工坊，请先在工坊中心挂载本地目录。'}</p>
      <a href="#/plugins" className={BUTTON}>返回工坊列表</a>
    </section>
  </div>;

  const readyCount = plugins.filter(({manifest}) => checks[manifest.id] === 'ok').length;
  return <div className="ap-wrap">
    <header className="ap-glass ap-hero">
      <div className="min-w-0">
        <div className="ap-eyebrow"><Blocks size={14} aria-hidden="true"/> PLUGIN HOST · 热插拔可视化插件宿主机</div>
        <h1>工坊中心</h1>
        <p className="ap-sub">挂载本地创作插件，按需绑定 API 模型（ComfyUI 算力由启动页全局统一继承），进入工坊或打开实验室。</p>
        <div className="ap-hero-actions">
          <button type="button" className={BUTTON} onClick={() => void openShelf()}>
            <Layers size={15} aria-hidden="true"/>全局素材架{shelfItems && shelfItems.length > 0 && ` (${shelfItems.length})`}
          </button>
          <button type="button" className={SOLID_PRIMARY_BUTTON} aria-expanded={mountOpen} onClick={() => setMountOpen(value => !value)}>
            <FolderPlus size={17} aria-hidden="true"/>挂载本地目录
          </button>
        </div>
      </div>
      <div className="ap-hero-right">
        <div className="ap-stat"><b>{loading && !plugins.length ? '—' : plugins.length}</b><span>已挂载插件</span></div>
        <div className="ap-stat"><b>{loading && !plugins.length ? '—' : readyCount}</b><span>就绪插件</span></div>
        <div className="ap-stat"><b>{shelfItems?.length ?? '—'}</b><span>素材架数量</span></div>
      </div>
    </header>
    <div className="flex flex-col gap-4">
      {mountOpen && <form className="ap-glass max-w-2xl space-y-3 p-4" onSubmit={event => { event.preventDefault(); void mount(); }}>
        <div className="grid gap-1">
          <label htmlFor={directoryInput} className="text-sm text-foreground">插件文件夹的完整路径</label>
          <div className="flex gap-2">
            <input id={directoryInput} className={CONTROL + ' min-w-0 flex-1'} autoFocus value={directory} maxLength={800}
              onChange={event => { setDirectory(event.target.value); setConfirmTrusted(false); }}/>
            <button type="button" className={BUTTON + ' shrink-0'} disabled={pickingDirectory || saving} onClick={() => void pickDirectory()}>
              <FolderOpen size={15} aria-hidden="true"/>{pickingDirectory ? '等待选择...' : '选择文件夹'}
            </button>
          </div>
        </div>
        <label className="flex items-start gap-2 text-sm text-text-secondary">
          <input type="checkbox" className="mt-1 accent-primary" checked={confirmTrusted} onChange={event => setConfirmTrusted(event.target.checked)}/>
          我信任该目录，允许 AtelierOS 运行其中的 Python 适配器。
        </label>
        <div className="flex items-center justify-end gap-2">
          <button type="button" className={BUTTON} disabled={saving} onClick={() => setMountOpen(false)}>取消</button>
          <button type="submit" className={SOLID_PRIMARY_BUTTON} disabled={saving || pickingDirectory || !directory.trim() || !confirmTrusted}>确认挂载</button>
        </div>
      </form>}
      {error && <div role="alert" className="flex items-center justify-between gap-2 text-sm text-status-failed-fg">
        <span>{error}</span>
        <button type="button" className="shrink-0 underline" onClick={() => setError('')}>关闭</button>
      </div>}
      {loading && <p role="status" className="text-sm text-text-secondary">正在读取已挂载插件</p>}
      {!loading && pluginId && !selected && <p className="text-sm text-text-secondary">该插件当前未挂载。<a className="ml-2 text-primary" href="#/plugins">返回工坊列表</a></p>}
      {!loading && !plugins.length && <section className="ap-glass max-w-2xl space-y-2 p-4"><h2 className="font-medium">暂无插件</h2>
        <p className="text-sm text-text-secondary">选择包含 studio.plugin.json 的本地目录。</p>
      </section>}
      <div className="ap-grid3">
        {plugins.map(plugin => {
          const {id, name, version, icon, description, layout_mode} = plugin.manifest;
          const Icon = icon && Object.hasOwn(icons, icon) ? icons[icon as keyof typeof icons] : Blocks;
          const status = statusStyle[checks[id] ?? 'pending'];
          const isPipeline = layout_mode === 'pipeline';
          return <article key={id} className="ap-glass ap-card flex min-w-0 flex-col gap-3 p-[18px]">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="flex min-w-0 flex-1 items-center gap-3">
                <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
                  <Icon size={19} aria-hidden="true"/>
                </span>
                <div className="min-w-0">
                  <h2 className="break-words text-sm font-bold text-foreground">{name}</h2>
                  <p className="mt-0.5 break-all font-mono text-xs text-text-muted">{id} · {version.startsWith('v') ? version : 'v' + version}</p>
                </div>
              </div>
              <span className={CHIP + ' shrink-0 font-bold ' + status.color}>
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current"/>{status.label}
              </span>
            </div>
            {description && <p className="break-words text-sm text-text-secondary">{description}</p>}
            <ul aria-label="插件形态与绑定" className="flex flex-wrap gap-1.5">
              <li className={CHIP + (isPipeline ? ' border-glass-border bg-elevated text-text-secondary' : ' border-accent/30 bg-accent/10 text-accent')}>
                {isPipeline ? `多闸门 Pipeline · ${plugin.manifest.stages.length} 步` : '单工具 Workbench · 零闸门'}
              </li>
              {plugin.manifest.model_roles.map(role => <li key={role.id}
                className={CHIP + ' break-all border-glass-border bg-elevated text-text-secondary'}>
                {role.label}：{connectionLabel(plugin.bindings[`${role.id}_connection_id`], connections, true, plugin.bindings[`${role.id}_model`] || '')}
              </li>)}
              {!isPipeline && plugin.manifest.model_roles.length === 0 && plugin.bindings.director_connection_id &&
                <li className={CHIP + ' break-all border-glass-border bg-elevated text-text-secondary'}>
                  AI 提示词助手：{connectionLabel(plugin.bindings.director_connection_id, connections, true, plugin.bindings.director_model || '')}
                </li>}
              {!!plugin.manifest.compute_profiles.length && <li className={CHIP + ' break-all border-glass-border bg-elevated text-text-secondary'}>
                算力：{globalComfyLabel(connections)}
              </li>}
            </ul>
            <div className="mt-auto flex flex-wrap gap-2 pt-1.5">
              <a href={'#/plugins/' + encodeURIComponent(id)} aria-label={isPipeline ? '进入工坊' : '打开实验室'}
                className={SOLID_PRIMARY_BUTTON + ' min-w-32 flex-1'} onClick={event => {
                  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
                  rememberPlugin(id);
                  if (onRouteViewChange) {
                    event.preventDefault();
                    onRouteViewChange(isPipeline ? 'hall' : 'workspace', id);
                  }
                }}>
                {isPipeline ? '进入工坊' : '打开实验室'}
              </a>
              <button type="button" aria-label="绑定" className={BUTTON} onClick={() => void editBindings(plugin)}><Plug size={15} aria-hidden="true"/>绑定</button>
              <button type="button" className={BUTTON} aria-label={'卸载 ' + name} onClick={() => setConfirmUnmount(plugin)}><Trash2 size={15} aria-hidden="true"/></button>
            </div>
          </article>;
        })}
      </div>
    </div>
    <dialog ref={unmountDialogRef} aria-modal="true" aria-label="确认卸载插件"
      className="fixed inset-0 z-50 m-auto w-[min(90vw,22rem)] rounded-xl border border-glass-border bg-elevated p-4 text-foreground backdrop:bg-background/50"
      onCancel={event => { event.preventDefault(); if (!saving) setConfirmUnmount(undefined); }}
      onClick={event => { if (event.target === unmountDialogRef.current && !saving) setConfirmUnmount(undefined); }}>
      {confirmUnmount && <>
        <h2 className="font-semibold">卸载 {confirmUnmount.manifest.name}？</h2>
        <p className="my-3 text-sm text-text-secondary">仅移除工坊中的挂载与绑定记录。</p>
        {error && <p className="mb-2 text-sm text-status-failed-fg">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className={BUTTON} disabled={saving} autoFocus onClick={() => setConfirmUnmount(undefined)}>取消</button>
          <button type="button" className={BUTTON + ' text-accent'} disabled={saving} onClick={() => void unmount(confirmUnmount.manifest.id)}>确认卸载</button>
        </div>
      </>}
    </dialog>
    {drawer}
    <ArtifactShelfDrawer items={shelfItems ?? []} open={shelfOpen} busy={shelfBusy} error={shelfError} onClose={() => setShelfOpen(false)}/>
  </div>;
}
