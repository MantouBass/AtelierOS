import {useEffect, useRef, useState} from 'react';
import {AudioLines, Music2} from 'lucide-react';
import {ActionButtons, StudioImage} from './ImageGallerySurface';
import WaveformPlayer from './WaveformPlayer';
import {BUTTON, type ActionHandler, type AudioDeckModel, type AudioItem, type SongSheetPanel} from './types';

function Take({item, onAction, onPlay, disabled}: {item: AudioItem; onAction: ActionHandler; onPlay: (media: HTMLAudioElement) => void; disabled?: boolean}) {
  const metrics = [...(item.duration === undefined ? [] : [`时长 ${item.duration.toFixed(2)} 秒`]), ...(item.badges ?? [])];
  return <article className={`min-w-0 space-y-2.5 rounded-[13px] border px-4 py-3.5 ${item.selected
    ? 'border-primary bg-gradient-to-b from-primary/15 to-surface' : 'border-glass-border bg-surface'}`}>
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {item.selected && <span className="shrink-0 rounded-md border border-primary/30 bg-primary/15 px-2 py-0.5 text-xs font-medium text-primary">★ 已选定主轨</span>}
        <h4 className="min-w-0 break-words text-sm font-semibold text-foreground">{item.title}</h4>
      </div>
      <ActionButtons actions={item.actions} onAction={onAction} disabled={disabled}/>
    </header>
    {item.url ? <WaveformPlayer key={item.url} url={item.url} title={item.title} declaredDuration={item.duration}
      samples={item.waveform} onPlay={onPlay}/> : <p className="text-xs text-text-muted">暂无音频</p>}
    {!!metrics.length && <ul aria-label="音频质检指标" className="flex gap-1.5 overflow-x-auto">
      {metrics.map((metric, index) => <li key={`${metric}-${index}`}
        className="shrink-0 whitespace-nowrap rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-xs tabular-nums text-text-secondary">{metric}</li>)}
    </ul>}
  </article>;
}

const SHEET_TAB = 'px-tab px-2.5 py-1 text-xs aria-pressed:border-primary aria-pressed:text-primary';

function SheetPanel({sheet}: {sheet: SongSheetPanel}) {
  const [tab, setTab] = useState<'lyrics' | 'abc'>('lyrics');
  const [scoreId, setScoreId] = useState<string>();
  const [copyFeedback, setCopyFeedback] = useState<{content: string; label: string}>();
  const {scores, lyrics = ''} = sheet;
  const activeScore = scores.find(score => score.id === scoreId) ?? scores[0];
  const content = tab === 'lyrics' ? lyrics : activeScore?.content ?? '';
  const metadata = tab === 'abc' ? Array.from(content.matchAll(/^([TMKQ]):[ \t]*([^\r\n]+)/gm),
    ([, field, value]) => `${field}: ${value.trim()}`) : [];

  useEffect(() => {
    if (!copyFeedback) return;
    const timer = window.setTimeout(() => setCopyFeedback(undefined), 1500);
    return () => window.clearTimeout(timer);
  }, [copyFeedback]);

  const copyContent = async () => {
    try {
      const clipboard = navigator.clipboard;
      await clipboard?.writeText(content);
      setCopyFeedback({content, label: clipboard ? '已复制' : '请手动复制'});
    } catch {
      setCopyFeedback({content, label: '请手动复制'});
    }
  };

  return <section aria-label="歌词与曲谱" className="min-w-0 overflow-hidden rounded-[14px] border border-glass-border bg-surface shadow-sm">
    <header className="flex flex-wrap items-center gap-2 border-b border-glass-border px-4 py-3">
      <h2 className="mr-auto flex min-w-0 items-center gap-2 break-words text-sm font-semibold text-foreground">
        <Music2 size={17} aria-hidden="true" className="shrink-0"/>歌词与曲谱{sheet.title && ` · ${sheet.title}`}
      </h2>
      <div role="group" aria-label="内容视图" className="flex flex-wrap gap-1">
        <button type="button" className={SHEET_TAB} aria-pressed={tab === 'lyrics'} onClick={() => setTab('lyrics')}>当前歌词</button>
        <button type="button" className={SHEET_TAB} aria-pressed={tab === 'abc'} onClick={() => setTab('abc')}>ABC 曲谱 ({scores.length})</button>
      </div>
      <button type="button" className={BUTTON} disabled={!content.trim()} onClick={copyContent}>
        <span aria-live="polite">{copyFeedback?.content === content ? copyFeedback.label : '复制当前内容'}</span>
      </button>
    </header>
    <div className="min-w-0 space-y-3 p-4">
      {tab === 'lyrics' ? <>
        {sheet.style && <p className="rounded-lg border border-glass-border bg-surface-inset px-3 py-2 text-xs text-text-secondary">曲风：{sheet.style}</p>}
        {lyrics.trim() ? <div className="max-h-[420px] overflow-y-auto space-y-1 whitespace-pre-wrap break-words rounded-lg border border-glass-border bg-surface-inset p-3 text-sm">
          {lyrics.split(/\r\n?|\n/).map((line, index) => <p key={index}
            className={/^\s*\[[^\]]+\]\s*$/.test(line) ? 'font-mono text-xs font-semibold text-primary pt-2 first:pt-0' : undefined}>{line || <br/>}</p>)}
        </div> : <p className="text-sm text-text-muted">暂无歌词</p>}
      </> : activeScore ? <>
        {scores.length > 1 && <div role="group" aria-label="选择曲谱" className="flex flex-wrap gap-1.5">
          {scores.map((score, index) => <button type="button" key={score.id} className={SHEET_TAB}
            aria-pressed={score === activeScore} onClick={() => setScoreId(score.id)}>{score.label || `Seed ${index + 1}`}</button>)}
        </div>}
        {metadata.length > 0 && <ul aria-label="ABC 元数据" className="flex flex-wrap gap-1.5">
          {metadata.map((badge, index) => <li key={index} className="rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-xs text-text-secondary">{badge}</li>)}
        </ul>}
        <pre className="max-h-[420px] overflow-auto rounded-lg border border-glass-border bg-surface-inset p-3 font-mono text-xs leading-relaxed text-foreground">{activeScore.content}</pre>
      </> : <p className="text-sm text-text-muted">暂无 ABC 曲谱（可在第一步点「仅生成可编辑 ABC 乐谱」，或生成音乐后自动查看）</p>}
    </div>
  </section>;
}

export default function AudioDeckSurface({model, onAction, disabled}: {model: AudioDeckModel; onAction: ActionHandler; disabled?: boolean}) {
  const active = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => { active.current = null; }, []);
  const onPlay = (media: HTMLAudioElement) => {
    if (active.current && active.current !== media && !active.current.paused) active.current.pause();
    active.current = media;
  };
  const auditionTakeCount = model.auditions.reduce((total, group) => total + group.takes.length, 0);
  const trackCount = model.tracks.length + auditionTakeCount;

  const deck = <section aria-label="音频试听" className="min-w-0 overflow-hidden rounded-[14px] border border-glass-border bg-surface shadow-sm">
    <header className="flex flex-wrap items-center gap-2 border-b border-glass-border px-4 py-3">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground"><AudioLines size={17}/>音频试听</h2>
      {trackCount > 0 && <span className="rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-xs text-text-secondary">共 {trackCount} 轨</span>}
    </header>
    <div className="space-y-4 p-4">
      {(!model.auditions.length && !model.tracks.length) && <p className="text-sm text-text-muted">暂无音轨</p>}
      {!!model.auditions.length && <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-glass-border pb-2">
          <h3 className="text-xs font-semibold text-primary">{model.auditionsHeading || '① 试音选角池（仅用于音色定角与克隆，不会混入成片）'}</h3>
          <span className="rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-[11px] text-text-secondary">{model.auditionsCountLabel || '试音'} {auditionTakeCount} 轨</span>
        </div>
        {model.auditions.map(group => <section key={group.id} aria-label={group.title}
          className={`grid items-start gap-3 ${group.image ? 'md:grid-cols-[minmax(0,11rem)_minmax(0,1fr)]' : ''}`}>
          <header className="flex min-w-0 items-center gap-2 rounded-xl border border-glass-border bg-elevated p-3 md:flex-col md:items-start">
            {group.image && <StudioImage url={group.image} title={group.title} layout="aspect-[8/5] w-20 shrink-0 md:w-full"/>}
            <h3 className="break-words text-sm font-medium text-foreground">{group.title}</h3>
          </header>
          <div className="min-w-0 space-y-3">
            <div className="grid gap-3">{group.takes.map(item => <Take key={item.id} item={item} onAction={onAction} onPlay={onPlay} disabled={disabled}/>)}</div>
            <ActionButtons actions={group.actions} onAction={onAction} disabled={disabled}/>
          </div>
        </section>)}
      </div>}
      {!!model.tracks.length && <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-glass-border pb-2">
          <h3 className="text-xs font-semibold text-foreground">{model.tracksHeading || '② 成片配音轨（旁白 / 台词 WAV，将混入最终成片）'}</h3>
          <span className="rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-[11px] text-text-secondary">{model.tracksCountLabel || '成片轨'} {model.tracks.length} 条</span>
        </div>
        <div className="grid gap-3">{model.tracks.map(item => <Take key={item.id} item={item} onAction={onAction} onPlay={onPlay} disabled={disabled}/>)}</div>
      </div>}
    </div>
  </section>;
  return model.sheetPanel ? <div className="grid min-w-0 gap-4">
    {deck}
    <SheetPanel sheet={model.sheetPanel}/>
  </div> : deck;
}
