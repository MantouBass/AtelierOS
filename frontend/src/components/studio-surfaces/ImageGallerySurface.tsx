import {useContext, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import Image from 'next/image';
import {ChevronLeft, ChevronRight, Columns2, ImageIcon, Maximize2, RefreshCw, Trash2, X} from 'lucide-react';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {BUTTON, type ActionHandler, type StudioAction, type VisualItem} from './types';

const GALLERY_GROUP_LABELS: Record<string, string> = {
  storyboard: '黑白分镜',
  character: '角色定妆',
  scene: '场景空镜',
  prop: '道具特写',
  style_motif: '风格母版',
  keyframe: '关键帧',
  vehicle: '载具',
  creature: '生物',
  other: '其他',
};

const COMPACT_ACTION = 'h-7 flex-1 min-w-0 inline-flex items-center justify-center gap-1 rounded-md border border-primary/35 bg-primary/10 px-2 text-[11px] font-medium text-primary transition-colors hover:border-primary/60 hover:bg-primary/20 truncate';
const COMPACT_DANGER = 'h-7 w-7 shrink-0 inline-flex items-center justify-center rounded-md border border-status-failed-fg/30 bg-status-failed-fg/8 text-status-failed-fg transition-colors hover:border-status-failed-fg/65 hover:bg-status-failed-fg/20';

export function ActionButtons({actions, onAction, disabled, compact = false}: {
  actions?: StudioAction[]; onAction: ActionHandler; disabled?: boolean; compact?: boolean;
}) {
  if (!actions?.length) return null;
  return <div className={compact ? 'flex items-center gap-1.5 border-t border-glass-border/70 bg-surface-inset/45 px-2.5 py-1.5' : 'flex flex-wrap gap-2'}>
    {actions.map((action, index) => {
      const danger = action.variant === 'danger';
      if (compact) {
        const redraw = action.id === 'generate_image' && action.label.length > 8;
        return <button type="button" key={`${action.id}-${index}`} className={danger ? COMPACT_DANGER : COMPACT_ACTION}
          aria-label={action.label} title={action.label} disabled={disabled} onClick={() => onAction(action)}>
          {danger ? <Trash2 size={13} aria-hidden="true"/> : <>
            {redraw && <RefreshCw size={12} className="shrink-0" aria-hidden="true"/>}
            <span className="truncate">{redraw ? '重绘同款' : action.label}</span>
          </>}
        </button>;
      }
      return <button type="button" key={`${action.id}-${index}`}
        className={danger ? BUTTON + ' border-status-failed-fg/40 text-status-failed-fg hover:border-status-failed-fg hover:bg-status-failed-fg/10' : BUTTON}
        disabled={disabled} onClick={() => onAction(action)}>
        {danger && <Trash2 size={13} aria-hidden="true"/>}{action.label}
      </button>;
    })}
  </div>;
}

export function StudioImage({url, title, layout = 'aspect-video'}: {url?: string | null; title: string; layout?: string}) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const broken = !url || failedUrl === url;
  return <div className={`relative flex items-center justify-center overflow-hidden rounded-xl border border-glass-border bg-surface-inset text-text-muted ${layout}`}>
    {!broken ? <Image unoptimized loading="lazy" decoding="async" src={url} alt={title} fill sizes="(min-width: 1024px) 33vw, 95vw" className="object-contain"
      onError={() => setFailedUrl(url)}/>
      : <div className="flex flex-col items-center gap-1 p-2 text-center text-text-muted">
          <ImageIcon size={24} aria-hidden="true"/>
          {url && <span className="text-[10px]">图片加载失败</span>}
        </div>}
  </div>;
}

function GalleryLightbox({items, index = 0, comparison = false, trigger, onStep, onAction, onClose, disabled}: {
  items: VisualItem[]; index?: number; comparison?: boolean; trigger: HTMLButtonElement | null; onStep?: (nextIndex: number) => void; onAction: ActionHandler; onClose: () => void; disabled?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const visibleItems = comparison ? items : (items[index] ? [items[index]] : []);
  const canStep = !comparison && items.length > 1 && !!onStep;

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (typeof node.showModal === 'function') {
      if (!node.open) node.showModal();
    } else if (!node.hasAttribute('open')) {
      node.setAttribute('open', '');
    }
    closeButton.current?.focus();
    return () => {
      if (node.open) {
        if (typeof node.close === 'function') node.close();
        else node.removeAttribute('open');
      }
      if (trigger?.isConnected && !trigger.disabled && !trigger.closest('[aria-hidden="true"]')) trigger.focus();
    };
  }, [trigger]);

  const dismiss = () => {
    const node = dialog.current;
    if (node?.open && typeof node.close === 'function') node.close();
    onClose();
  };

  return createPortal(<dialog ref={dialog} aria-modal="true" aria-label={comparison ? '图片对比' : '图片预览'}
    onCancel={event => { event.preventDefault(); dismiss(); }}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); dismiss(); }
      else if (canStep && event.key === 'ArrowLeft') { event.preventDefault(); onStep((index - 1 + items.length) % items.length); }
      else if (canStep && event.key === 'ArrowRight') { event.preventDefault(); onStep((index + 1) % items.length); }
    }}
    className="fixed inset-0 z-[70] m-0 h-dvh max-h-none w-screen max-w-none overflow-hidden bg-surface p-0 text-foreground open:flex open:flex-col backdrop:bg-overlay">
    <header className="flex shrink-0 items-center justify-between gap-3 border-b border-glass-border px-4 py-3 sm:px-6">
      <div className="flex items-center gap-3">
        <h2 className="font-semibold">{comparison ? '图片对比' : '图片预览'}</h2>
        {canStep && <span className="font-mono text-xs text-text-secondary">{index + 1} / {items.length}</span>}
      </div>
      <div className="flex items-center gap-2">
        {canStep && <>
          <button type="button" className={BUTTON} aria-label="上一张" onClick={() => onStep((index - 1 + items.length) % items.length)}><ChevronLeft size={16}/></button>
          <button type="button" className={BUTTON} aria-label="下一张" onClick={() => onStep((index + 1) % items.length)}><ChevronRight size={16}/></button>
        </>}
        <button type="button" ref={closeButton} className={BUTTON} aria-label="关闭预览" onClick={dismiss}><X size={17}/></button>
      </div>
    </header>
    <div className={`grid min-h-0 flex-1 content-start gap-4 overflow-y-auto overscroll-contain p-4 sm:p-6 ${comparison ? 'md:grid-cols-2' : ''}`}>
      {visibleItems.map(item => {
        const prompt = item.prompt ?? item.description;
        return <figure key={item.id} className={`grid min-w-0 gap-3 ${comparison ? '' : 'lg:grid-cols-[minmax(0,1fr)_minmax(16rem,24rem)]'}`}>
          <StudioImage url={item.url} title={item.title} layout={comparison ? 'h-[45dvh]' : 'h-[52dvh] lg:h-[calc(100dvh-7rem)]'}/>
          <figcaption className="min-w-0 space-y-3 rounded-xl border border-glass-border bg-elevated p-3">
            <h3 className="break-words font-medium">{item.title}</h3>
            {prompt && <details open>
              <summary className="cursor-pointer text-sm font-medium text-text-secondary">完整提示词</summary>
              <p className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-surface-inset p-3 text-sm text-foreground">{prompt}</p>
            </details>}
            <ActionButtons actions={item.actions} disabled={disabled} onAction={action => { dismiss(); onAction(action); }}/>
          </figcaption>
        </figure>;
      })}
    </div>
  </dialog>, document.body);
}

const GALLERY_STATUS: Record<string, string> = {
  pending: '待生成', queued: '等待生成', running: '生成中', in_progress: '生成中',
  processing: '生成中', failed: '生成失败', blocked: '待处理',
};

export default function ImageGallerySurface({items, onAction, disabled, cover}: {
  items: VisualItem[];
  onAction: ActionHandler;
  disabled?: boolean;
  cover?: boolean;
}) {
  const studioVisible = useContext(StudioVisibleContext);
  const [group, setGroup] = useState('');
  const [zoom, setZoom] = useState<{ids: string[]; index: number; comparison: boolean} | null>(null);
  const [compare, setCompare] = useState<string[]>([]);
  useLayoutEffect(() => { if (!studioVisible) setZoom(null); }, [studioVisible]);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const byId = new Map(items.map(item => [item.id, item]));
  const zoomItems = zoom ? zoom.ids.map(id => byId.get(id)).filter((item): item is VisualItem => !!item?.url) : [];
  const chosen = compare.filter(id => !!byId.get(id)?.url);
  const groups = new Map<string, number>();
  for (const {group: key} of items) {
    if (key) groups.set(key, (groups.get(key) ?? 0) + 1);
  }
  const selectedGroup = groups.has(group) ? group : '';
  const visibleItems = items.filter(item => !selectedGroup || item.group === selectedGroup);
  const zoomableVisibleIds = visibleItems.filter(item => !!item.url).map(item => item.id);
  const openZoom = (ids: string[], button: HTMLButtonElement, comparison = false, startIndex = 0) => {
    trigger.current = button;
    setZoom({ids, index: Math.max(0, startIndex), comparison});
  };

  return <section aria-label="图片画廊" className="min-w-0 overflow-hidden rounded-[14px] border border-glass-border bg-surface shadow-sm">
    <header className="flex flex-wrap items-center justify-between gap-2 border-b border-glass-border px-3 py-2">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground"><ImageIcon size={17}/>{cover ? '封面与参考图' : '图片画廊'}</h2>
      <button type="button" className={BUTTON} disabled={chosen.length !== 2}
        onClick={event => openZoom(chosen, event.currentTarget, true)}><Columns2 size={15}/>对比所选</button>
    </header>
    <div className="space-y-2.5 p-3">
      {!!items.length && <div role="group" aria-label="图片分组" className="inline-flex flex-wrap gap-1 border-2 border-[var(--px-dark)] bg-surface-inset p-1">
        {([['', items.length] as const, ...groups]).map(([key, count]) =>
          <button type="button" className={`px-tab px-2 py-1 text-[11px] ${selectedGroup === key
            ? 'is-active font-semibold text-on-accent' : ''}`}
            key={key} aria-pressed={selectedGroup === key} onClick={() => setGroup(key)}>{key ? (GALLERY_GROUP_LABELS[key] ?? key) : '全部'} ({count})</button>)}
      </div>}
      {!items.length && <p className="text-sm text-text-muted">暂无图片</p>}
      <div className={cover ? 'grid gap-3' : 'grid grid-cols-[repeat(auto-fill,minmax(min(100%,185px),1fr))] gap-2.5'}>
        {visibleItems.map(item => {
          const status = item.status ? (GALLERY_STATUS[item.status] ?? item.status) : item.url ? undefined : '待生成';
          const badges = item.badges ?? [];
          const galleryIndex = zoomableVisibleIds.indexOf(item.id);
          return <article key={item.id} className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-glass-border bg-elevated transition-colors hover:border-primary/40">
            {item.url && <div className="relative">
              <button type="button" className="block w-full bg-surface-inset focus-visible:outline-primary"
                aria-label={`放大 ${item.title}`} onClick={event => openZoom(zoomableVisibleIds, event.currentTarget, false, galleryIndex)}>
                <StudioImage url={item.url} title={item.title} layout={cover ? 'aspect-square' : 'aspect-[4/3]'}/>
                <span className="pointer-events-none absolute bottom-1.5 right-1.5 rounded-md border border-glass-border bg-surface/85 p-1 text-foreground backdrop-blur-sm">
                  <Maximize2 size={13} aria-hidden="true"/>
                </span>
              </button>
              {status && <span className="pointer-events-none absolute left-1.5 top-1.5 rounded-full border border-primary/30 bg-surface/85 px-1.5 py-0.5 text-[10px] text-primary backdrop-blur-sm">{status}</span>}
              <label className="absolute right-1.5 top-1.5 z-10 inline-flex cursor-pointer items-center gap-1 rounded-full border border-glass-border bg-surface/85 px-1.5 py-0.5 text-[10px] text-foreground backdrop-blur-sm">
                <input type="checkbox" checked={chosen.includes(item.id)} onChange={event => setCompare(event.target.checked
                  ? [...chosen.slice(-1), item.id] : chosen.filter(id => id !== item.id))} className="accent-primary"/>对比
              </label>
            </div>}
            <div className="px-2.5 py-2 flex-1 flex flex-col gap-1">
              {!item.url && <div className="flex items-center gap-1 text-[10px] text-text-secondary">
                <ImageIcon size={14} aria-hidden="true"/>{status}
              </div>}
              <h3 className="line-clamp-2 break-words text-xs font-semibold leading-snug text-foreground" title={item.title}>{item.title}</h3>
              {!!badges.length && <p className="text-[10.5px] leading-snug font-mono text-text-secondary break-all">{badges.join(' · ')}</p>}
            </div>
            <ActionButtons compact actions={item.actions} onAction={onAction} disabled={disabled}/>
          </article>;
        })}
      </div>
    </div>
    {studioVisible && !!zoomItems.length && zoom && <GalleryLightbox items={zoomItems} index={Math.min(zoom.index, zoomItems.length - 1)} comparison={zoom.comparison}
      trigger={trigger.current} onStep={nextIndex => setZoom(previous => previous ? {...previous, index: nextIndex} : null)}
      onAction={onAction} onClose={() => setZoom(null)} disabled={disabled}/>}
  </section>;
}
