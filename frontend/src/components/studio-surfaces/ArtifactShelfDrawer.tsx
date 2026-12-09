import {useState} from 'react';
import {Layers} from 'lucide-react';
import {coordinateMediaPlay} from '@/lib/mediaCoordinator';
import StudioDrawer from './StudioDrawer';
import {StudioImage} from './ImageGallerySurface';
import {BUTTON, type ArtifactItem, type MediaKind} from './types';

const FILTERS: [MediaKind | '', string][] = [['', '全部'], ['image', '图片'], ['audio', '音频'], ['video', '视频']];

export default function ArtifactShelfDrawer({items, kind, open, busy, error, onClose, onSelect}: {
  items: ArtifactItem[]; kind?: MediaKind; open: boolean; busy?: boolean; error?: string;
  onClose: () => void; onSelect?: (item: ArtifactItem) => void;
}) {
  const [filter, setFilter] = useState<MediaKind | ''>('');
  if (!open) return null;
  const admitted = items.filter(item => !(kind || filter) || item.kind === (kind || filter));
  return <StudioDrawer title="跨插件素材架" icon={<Layers size={17} aria-hidden="true"/>} open={open} closeLabel="关闭素材架" onClose={onClose}>
    {!kind && <div role="group" aria-label="素材类型" className="mb-3 inline-flex flex-wrap gap-1 border-2 border-[var(--px-dark)] bg-surface-inset p-1">
      {FILTERS.map(([id, label]) => <button type="button" key={id} className={`px-tab px-3 py-1 text-xs ${filter === id
        ? 'is-active font-semibold text-on-accent' : ''}`}
        aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
    </div>}
    {error && <p role="alert" className="text-sm text-status-failed-fg">{error}</p>}
    {busy && <p role="status" className="text-sm text-text-secondary">正在读取素材</p>}
    {!busy && !error && !admitted.length && <p className="text-sm text-text-muted">暂无可用素材</p>}
    <ul className="grid gap-2.5">
      {admitted.map(item => <li key={`${item.plugin_id}/${item.project_id}/${item.kind}/${item.id}`}
        className="space-y-2 rounded-lg border border-glass-border bg-surface-inset p-3">
        <h3 className="break-words text-sm font-medium">{item.title}</h3>
        <p className="break-words text-xs text-text-secondary">{item.plugin_name} · {item.project_id}</p>
        {item.kind === 'image' && <StudioImage url={item.url} title={item.title}/>}
        {item.kind === 'audio' && <audio controls preload="none" src={item.url} aria-label={item.title}
          onPlay={event => coordinateMediaPlay(event.currentTarget)} className="w-full"/>}
        {item.kind === 'video' && <video controls preload="none" src={item.url} aria-label={item.title}
          onPlay={event => coordinateMediaPlay(event.currentTarget)} className="aspect-video w-full rounded-lg bg-surface-inset"/>}
        {onSelect && <button type="button" className={BUTTON} onClick={() => onSelect(item)}>选用此素材</button>}
      </li>)}
    </ul>
  </StudioDrawer>;
}
