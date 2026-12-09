import {useId, useState} from 'react';
import {FolderOpen, Plug} from 'lucide-react';
import StudioDrawer from '@/components/studio-surfaces/StudioDrawer';
import {BUTTON, CONTROL, SOLID_PRIMARY_BUTTON} from '@/components/studio-surfaces/types';
import {connectionModels, globalComfyConnection, studioApi, type Bindings, type ConnectionOption, type Plugin} from './studioPluginApi';

type DirectoryOverride = 'workspace_dir_override';

export default function PluginBindingsDrawer({plugin, connections, open = true, onClose, onSaved}: {
  plugin: Plugin; connections: ConnectionOption[]; open?: boolean; onClose: () => void; onSaved: (plugin: Plugin) => void;
}) {
  const [draft, setDraft] = useState<Bindings>(plugin.bindings);
  const [customModelRoles, setCustomModelRoles] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [pickingDirectory, setPickingDirectory] = useState<DirectoryOverride>();
  const [error, setError] = useState('');
  const directoryInput = useId();
  const text = connections.filter(item => item.enabled && item.text_capable);
  const effectiveModelRoles = plugin.manifest.model_roles.length > 0 ? plugin.manifest.model_roles
    : (plugin.manifest.layout_mode === 'workbench'
      ? [{id: 'director' as const, label: 'AI 提示词助手（可选）', required: false}] : []);
  const globalComfy = globalComfyConnection(connections);
  const globalLabel = globalComfy?.base_url ? `${globalComfy.name} (${globalComfy.base_url})` : '默认本机 ComfyUI (:8188)';
  const set = (key: keyof Bindings, value: string) => setDraft(previous => ({...previous, [key]: value}));
  const pickDirectory = async (key: DirectoryOverride, title: string) => {
    if (busy || pickingDirectory) return;
    setPickingDirectory(key);
    try {
      const {path, cancelled} = await studioApi.pickDirectory(title, draft[key].trim());
      if (!cancelled && path) {
        set(key, path);
        setError('');
      }
    } catch (reason) { setError(reason instanceof Error ? reason.message : '选择文件夹失败'); }
    finally { setPickingDirectory(undefined); }
  };
  const directoryField = (key: DirectoryOverride, label: string) => {
    const inputId = directoryInput + key;
    const title = '选择' + label;
    return <div className="grid gap-1">
      <label htmlFor={inputId} className="text-sm text-foreground">{label}（可选）</label>
      <div className="flex gap-2">
        <input id={inputId} className={CONTROL + ' min-w-0 flex-1'} value={draft[key]}
          onChange={event => set(key, event.target.value)} maxLength={800}/>
        <button type="button" className={BUTTON + ' shrink-0'} aria-label={title} aria-busy={pickingDirectory === key}
          disabled={busy || Boolean(pickingDirectory)} onClick={() => void pickDirectory(key, title)}>
          <FolderOpen size={15} aria-hidden="true"/>{pickingDirectory === key ? '等待选择...' : '选择'}
        </button>
      </div>
    </div>;
  };
  const roleSlot = (roleId: 'director' | 'executor', label: string) => {
    const connKey = `${roleId}_connection_id` as const;
    const modelKey = `${roleId}_model` as const;
    const selectedId = draft[connKey];
    const selectedConn = text.find(item => item.id === selectedId);
    const models = connectionModels(selectedConn);
    const currentModel = (draft[modelKey] || '').trim();
    const isCustom = Boolean(customModelRoles[roleId]) || (Boolean(currentModel) && !models.includes(currentModel));
    return <div className="grid gap-2">
      <label className="grid gap-1 text-sm text-foreground">
        {label}
        <select className={CONTROL} value={selectedId} onChange={event => {
          const nextId = event.target.value;
          setDraft(previous => {
            const next = {...previous, [connKey]: nextId};
            if (modelKey in previous) next[modelKey] = '';
            return next;
          });
          setCustomModelRoles(previous => ({...previous, [roleId]: false}));
        }}>
          <option value="">未绑定</option>
          {selectedId && !text.some(option => option.id === selectedId) && <option value={selectedId}>原连接不可用</option>}
          {text.map(option => <option key={option.id} value={option.id}>{option.name}{option.model ? ` · ${option.model}` : ''}</option>)}
        </select>
      </label>
      {selectedConn && <div className="grid gap-1.5 pl-3 border-l-2 border-glass-border">
        <label className="grid gap-1 text-xs text-text-secondary">
          {label}使用模型（同一 API 可选不同模型）
          <select aria-label={`${label}使用模型`} className={CONTROL + ' text-xs'}
            value={isCustom ? '__custom__' : currentModel}
            onChange={event => {
              const next = event.target.value;
              if (next === '__custom__') {
                setCustomModelRoles(previous => ({...previous, [roleId]: true}));
              } else {
                setCustomModelRoles(previous => ({...previous, [roleId]: false}));
                set(modelKey, next);
              }
            }}>
            <option value="">沿用供应商默认{selectedConn.model ? `（${selectedConn.model}）` : ''}</option>
            {models.map(modelId => <option key={modelId} value={modelId}>{modelId}</option>)}
            <option value="__custom__">手动输入模型名称…</option>
          </select>
        </label>
        {isCustom && <input aria-label={`${label}手动模型`} className={CONTROL + ' text-xs'} maxLength={200}
          placeholder="输入该 API 下的具体模型名称" value={draft[modelKey] || ''}
          onChange={event => set(modelKey, event.target.value)}/>}
      </div>}
    </div>;
  };
  return <StudioDrawer title="插件连接绑定" icon={<Plug size={17} aria-hidden="true"/>} open={open} onClose={onClose}
    closeLabel="关闭连接绑定" closeDisabled={busy}>
    <p className="mb-4 text-sm text-text-secondary">{plugin.manifest.name}</p>
    <form className="grid gap-4" onSubmit={async event => {
      event.preventDefault();
      if (busy || pickingDirectory) return;
      setBusy(true);
      setError('');
      try {
        onSaved(await studioApi.bindings(plugin.manifest.id, {...draft, compute_connection_id: '', comfy_root_override: ''}));
      }
      catch (reason) { setError(reason instanceof Error ? reason.message : '保存绑定失败'); }
      finally { setBusy(false); }
    }}>
      {effectiveModelRoles.map(role => <div key={role.id}>{roleSlot(role.id, role.label)}</div>)}
      {plugin.manifest.compute_profiles.length > 0 && <div role="note" aria-label="全局 ComfyUI 算力说明"
        className="grid gap-1 rounded-md border border-glass-border bg-surface-inset p-3 text-sm text-text-secondary">
        <p>ComfyUI 算力已由启动页/设置全局统一配置，所有已挂载及新接入的插件自动复用（当前：{globalLabel}）。</p>
        <a className="w-fit text-accent underline" href="#/settings/providers/comfyui" onClick={onClose}>前往修改 ComfyUI →</a>
      </div>}
      {directoryField('workspace_dir_override', '插件项目目录')}
      {error && <p className="text-sm text-status-failed-fg" role="alert">{error}</p>}
      <button className={SOLID_PRIMARY_BUTTON} disabled={busy || Boolean(pickingDirectory)} type="submit">保存绑定</button>
    </form>
  </StudioDrawer>;
}
