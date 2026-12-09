import {type Ref, useContext, useEffect, useRef, useState} from 'react';
import {CheckCircle2, Circle, Download, Film, FolderOpen, PackageCheck, Play, Square} from 'lucide-react';
import {coordinateMediaPlay} from '@/lib/mediaCoordinator';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {ActionButtons, StudioImage} from './ImageGallerySurface';
import {BUTTON, type ActionHandler, type DeliveryBundle, type VideoItem, type VideoReviewModel} from './types';

function Clip({item, onAction, master, disabled}: {item: VideoItem; onAction: ActionHandler; master?: boolean; disabled?: boolean}) {
  const status = item.status || (item.url ? '可预览' : '暂无成品');
  const frames = (item.frames ?? []).filter(url => url !== item.tailFrame);
  const badges = (item.badges ?? []).filter(badge => badge !== status);
  return <article className={`min-w-0 overflow-hidden rounded-xl border ${master
    ? 'border-primary/30 bg-primary/5' : 'border-glass-border bg-elevated transition-colors hover:border-primary/40'}`}>
    {item.url && !master && <video aria-label={item.title} src={item.url} controls preload="none"
      onPlay={event => coordinateMediaPlay(event.currentTarget)}
      className="block aspect-[8/5] w-full bg-surface-inset object-contain"/>}
    <div className="space-y-2.5 px-3 py-2.5">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          {master && <p className="mb-1 flex items-center gap-1.5 text-xs font-medium text-primary"><Film size={14}/>成片交付</p>}
          <h3 className={`break-words font-semibold text-foreground ${master ? 'text-lg' : 'text-[13px]'}`}>{item.title}</h3>
        </div>
        <span aria-label="视频状态" className={`rounded-md border px-2 py-0.5 text-xs font-medium ${item.url
          ? 'border-primary/30 bg-primary/10 text-primary' : 'border-glass-border bg-surface-inset text-text-secondary'}`}>{status}</span>
      </header>
      {item.url && master && <video aria-label={item.title} src={item.url} controls preload="none"
        onPlay={event => coordinateMediaPlay(event.currentTarget)}
        className="block aspect-video max-h-[55vh] w-full rounded-lg border border-glass-border bg-surface-inset object-contain"/>}
      {!item.url && <p className="text-xs text-text-muted">暂无视频</p>}
      {!!badges.length && <p className="break-words text-xs text-text-secondary">{badges.join(' · ')}</p>}
      {(item.tailFrame || !!frames.length) && <ul aria-label={item.tailFrame ? '尾帧缩略条' : '抽帧检查'} className="flex gap-1 overflow-x-auto">
        {frames.map((url, index) => <li key={`${url}-${index}`} className="w-[4.5rem] shrink-0">
          <StudioImage url={url} title={`${item.title} 抽帧 ${index + 1}`} layout="h-[34px]"/>
        </li>)}
        {item.tailFrame && <li className="w-[4.5rem] shrink-0">
          <StudioImage url={item.tailFrame} title={`${item.title} 尾帧`} layout="h-[34px]"/>
          <p className="mt-1 text-[10px] text-text-secondary">尾帧</p>
        </li>}
      </ul>}
      <ActionButtons actions={item.actions} onAction={onAction} disabled={disabled}/>
    </div>
  </article>;
}

function DeliveryCard({
  delivery, deliveryRef, onOpenFolder, openingSubdir,
}: {
  delivery: DeliveryBundle;
  deliveryRef: Ref<HTMLElement>;
  onOpenFolder?: (subdir: string) => void | Promise<void>;
  openingSubdir?: string | null;
}) {
  const readyFolders = delivery.folders.filter(folder => folder.ready);
  if (!delivery.checklist.length && !delivery.files.length && !readyFolders.length) return null;
  return <article ref={deliveryRef} aria-label="最终交付包" className="space-y-3 rounded-xl border border-primary/30 bg-elevated p-3.5">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        <PackageCheck size={16} className="text-primary" aria-hidden="true"/>
        <h3 className="text-sm font-semibold text-foreground">全量项目交付资料包（文案 + 全部素材）</h3>
      </div>
      <span className="rounded-md border border-glass-border bg-surface-inset px-2 py-0.5 font-mono text-[11px] text-text-secondary">
        {delivery.mode === 'both'
          ? '成片 MP4 + 剪映包均已就绪'
          : delivery.mode === 'jianying_draft'
            ? '已导出跨电脑剪映交付包'
            : delivery.mode === 'ffmpeg_master'
              ? '已生成 FFmpeg 成片 + ASS 字幕'
              : '待执行最终交付'}
      </span>
    </header>
    {!!delivery.checklist.length && <ul aria-label="交付资料核对" className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      {delivery.checklist.map(item => (
        <li key={item.id} className={'flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs ' + (
          item.ready ? 'border-primary/30 bg-primary/5 text-foreground' : 'border-glass-border bg-surface-inset text-text-muted'
        )}>
          {item.ready
            ? <CheckCircle2 size={14} className="shrink-0 text-primary" aria-hidden="true"/>
            : <Circle size={14} className="shrink-0 text-text-muted" aria-hidden="true"/>}
          <span className="min-w-0 truncate font-medium">{item.label}</span>
          {item.detail && <span className="ml-auto shrink-0 text-[11px] text-text-secondary">{item.detail}</span>}
        </li>
      ))}
    </ul>}
    {delivery.jianyingSummary && (
      <p className="rounded-lg border border-primary/30 bg-primary/10 px-3 py-2 text-xs leading-relaxed text-foreground">
        {delivery.jianyingSummary}
      </p>
    )}
    {(!!delivery.files.length || (!!readyFolders.length && !!onOpenFolder)) && (
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {onOpenFolder && readyFolders.map(folder => (
          <button
            key={folder.id}
            type="button"
            className={BUTTON + (folder.subdir === '' ? ' border-primary/60 text-primary' : '')}
            disabled={openingSubdir !== null && openingSubdir !== undefined}
            onClick={() => void onOpenFolder(folder.subdir)}
          >
            <FolderOpen size={14} aria-hidden="true"/>
            {openingSubdir === folder.subdir ? '正在打开...' : folder.label}
          </button>
        ))}
        {delivery.files.map(file => (
          <a key={file.id} href={file.url} download target="_blank" rel="noreferrer" className={BUTTON}>
            <Download size={14} aria-hidden="true"/>{file.label}
          </a>
        ))}
      </div>
    )}
  </article>;
}

export default function VideoReviewSurface({
  model, onAction, disabled, onOpenFolder, openingSubdir, deliveryFocusToken,
}: {
  model: VideoReviewModel;
  deliveryFocusToken?: number;
  onAction: ActionHandler;
  disabled?: boolean;
  onOpenFolder?: (subdir: string) => void | Promise<void>;
  openingSubdir?: string | null;
}) {
  const studioVisible = useContext(StudioVisibleContext);
  const deliveryRef = useRef<HTMLElement>(null);
  const lastDeliveryFocus = useRef(0);
  useEffect(() => {
    if (!deliveryFocusToken || deliveryFocusToken <= 0 || !model.delivery || !deliveryRef.current
      || lastDeliveryFocus.current === deliveryFocusToken) return;
    lastDeliveryFocus.current = deliveryFocusToken;
    const reducedMotion = document.documentElement.classList.contains('no-motion')
      || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    deliveryRef.current?.scrollIntoView?.({behavior: reducedMotion ? 'auto' : 'smooth', block: 'start'});
  }, [deliveryFocusToken, model.delivery]);
  const [playIndex, setPlayIndex] = useState<number | null>(null);
  const playable = model.clips.filter(item => item.url);
  const clipsSignature = playable.map(item => `${item.id}:${item.url ?? ''}`).join('|');
  useEffect(() => {
    setPlayIndex(null);
  }, [clipsSignature]);
  const playing = playIndex === null ? undefined : playable[playIndex];

  return <section aria-label="视频审片" className="min-w-0 overflow-hidden rounded-[14px] border border-glass-border bg-surface shadow-sm">
    <header className="flex flex-wrap items-center justify-between gap-2 border-b border-glass-border px-4 py-3">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground"><Film size={17}/>视频审片</h2>
      {!!playable.length && <button type="button" className={BUTTON} onClick={() => setPlayIndex(playing ? null : 0)}>
        {playing ? <Square size={15}/> : <Play size={15}/>} {playing ? '结束连播' : '顺序连播'}
      </button>}
    </header>
    <div className="space-y-3 p-4">
      {model.delivery && <DeliveryCard delivery={model.delivery} deliveryRef={deliveryRef} onOpenFolder={onOpenFolder} openingSubdir={openingSubdir}/>}
      {model.master && <Clip item={model.master} onAction={onAction} master disabled={disabled}/>}
      {playing && <div className="rounded-lg bg-surface-inset p-3">
        <p className="mb-2 text-sm text-text-secondary">{playing.title}</p>
        <video key={playing.id} aria-label="分镜连播" src={playing.url ?? undefined} autoPlay playsInline controls preload="none"
          onPlay={event => coordinateMediaPlay(event.currentTarget)} className="max-h-[50vh] w-full"
          onEnded={() => {
            if (studioVisible) setPlayIndex(index => index !== null && index + 1 < playable.length ? index + 1 : null);
          }}/>
      </div>}
      {!model.master && !model.clips.length && <p className="text-sm text-text-muted">暂无视频</p>}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-3.5">
        {model.clips.map(item => <Clip key={item.id} item={item} onAction={onAction} disabled={disabled}/>)}
      </div>
    </div>
  </section>;
}
