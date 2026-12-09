import {useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {flushSync} from 'react-dom';
import Image from 'next/image';
import {Clapperboard, Film, Layers, Music, Pause, Play, Plus, RotateCcw, Search, Sparkles, Stethoscope, Timer, Trash2} from 'lucide-react';
import {coordinateMediaPlay, unregisterMediaElement} from '@/lib/mediaCoordinator';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {BUTTON, CONTROL, SOLID_PRIMARY_BUTTON, type PreflightModel} from '@/components/studio-surfaces/types';
import {studioApi, type Plugin, type ProjectOption, type StudioTelemetry} from './studioPluginApi';

const MODE_LABELS: Record<string, string> = {
  instrumental: '纯音乐 OST',
  text_to_music: '原创歌曲',
  original: '原创歌曲',
  audio_cover: '扒谱翻唱',
  cover: '扒谱翻唱',
};

function modeLabel(mode?: string): string {
  if (!mode) return '';
  return MODE_LABELS[mode] || mode;
}

function progressPercent(project: ProjectOption, fallbackTotal: number): number {
  const total = project.stagesTotal || fallbackTotal;
  if (!total) return 0;
  if (project.hasMaster) return 100;
  const completed = project.stagesCompleted ?? 0;
  const order = project.currentStageOrder ?? 0;
  const value = Math.max(completed, order > 0 ? order - 0.5 : 0);
  return Math.max(8, Math.min(100, Math.round((value / total) * 100)));
}

const KPI_CARDS = [
  {key: 'active_projects', label: '活跃项目', icon: Layers, localLabel: '活跃项目', unit: '个'},
  {key: 'weekly_shots', label: '本周镜头', icon: Clapperboard, localLabel: '在册镜头', unit: '镜'},
  {key: 'avg_gate_minutes', label: '平均闸门耗时', icon: Timer, localLabel: '平均完成阶段', unit: '阶段/项目'},
  {key: 'retry_rate_pct', label: '重试率', icon: RotateCcw, localLabel: '项目交付率', unit: '%'},
] as const;

function Sparkline({samples}: {samples?: number[]}) {
  const valid = Array.isArray(samples) ? samples.filter(Number.isFinite) : [];
  // With no trend samples show a level line, not a fabricated trend.
  const series = valid.length > 1 ? valid : [valid[0] ?? 0, valid[0] ?? 0];
  const low = Math.min(...series), high = Math.max(...series);
  const y = (n: number) => high === low ? 13 : 23 - 20 * (n - low) / (high - low);
  const points = series.map((n, i) => `${3 + 86 * i / (series.length - 1)},${y(n)}`).join(' ');
  return <svg className="ap-spark" viewBox="0 0 92 26" aria-hidden="true" focusable="false">
    <polyline className="ln" points={points} stroke="var(--color-primary)" strokeWidth="2" fill="none" strokeLinejoin="round"/>
    <circle cx="89" cy={y(series[series.length - 1])} r="2.4" fill="var(--color-primary)"/>
  </svg>;
}

function ProjectKpis({projects, completed, stageTotal}: {projects: ProjectOption[]; completed: number; stageTotal: number}) {
  const visible = useContext(StudioVisibleContext);
  const [kpis, setKpis] = useState<StudioTelemetry['kpis']>();
  useEffect(() => {
    if (!visible) return;
    let current = true;
    async function load() {
      try {
        const result = await studioApi.telemetry?.();
        if (current) setKpis(result?.kpis);
      } catch { if (current) setKpis(undefined); }
    }
    void load();
    return () => { current = false; };
  }, [visible, projects.length]);

  // ProjectOption has no per-shot timestamps, gate durations or retry history.
  // For a missing metric, name the local statistic rather than inventing a time or rate.
  const local = useMemo(() => {
    const shots = projects.reduce((sum, p) => sum + (p.sequenceCount ?? 0), 0);
    const stages = projects.reduce((sum, p) => sum + (p.hasMaster ? p.stagesTotal || stageTotal
      : p.stagesCompleted ?? Math.max(0, (p.currentStageOrder ?? 1) - 1)), 0);
    return {active_projects: projects.length - completed, weekly_shots: shots,
      avg_gate_minutes: projects.length ? Math.round(10 * stages / projects.length) / 10 : 0,
      retry_rate_pct: projects.length ? Math.round(100 * completed / projects.length) : 0};
  }, [projects, completed, stageTotal]);
  return <section className="ap-kpis" aria-label="项目指标">
    {KPI_CARDS.map(({key, label, icon: Icon, localLabel, unit}) => {
      const candidate = kpis?.[key];
      const metric = candidate && Number.isFinite(candidate.value) ? candidate : undefined;
      return <article key={key} className="ap-glass ap-kpi" aria-label={metric ? label : `${localLabel}（${label}暂无遥测）`}>
        <div className="ap-kpi-top"><span className="k-lbl">{metric ? label : localLabel}</span><span className="k-ico"><Icon size={14} aria-hidden="true"/></span></div>
        <div className="ap-kpi-val"><b>{metric?.value ?? local[key]}</b><span className="unit">{metric?.unit ?? unit}</span></div>
        <div className="ap-kpi-foot"><span className={`ap-delta ${metric?.up === false ? 'down' : 'up'}`}
          title={metric ? undefined : `${label}暂无遥测，显示当前工坊的${localLabel}`}>
          {metric ? metric.delta || '暂无对比' : '本地项目统计'}
        </span><Sparkline samples={metric?.spark}/></div>
      </article>;
    })}
  </section>;
}

function ProjectArt({projectId, music}: {projectId: string; music: boolean}) {
  const glow = useId();
  const seed = Array.from(projectId).reduce((n, ch) => (Math.imul(31, n) + ch.charCodeAt(0)) >>> 0, 0);
  const crest = 60 + seed % 180;
  return <svg viewBox="0 0 320 180" preserveAspectRatio="xMidYMid slice" className="absolute inset-0 h-full w-full" aria-hidden="true" focusable="false">
    <defs><radialGradient id={glow} cx={`${25 + seed % 51}%`} cy="40%" r="78%">
      <stop stopColor="var(--color-accent)" stopOpacity={0.62}/>
      <stop offset="0.5" stopColor="var(--color-primary)" stopOpacity={0.24}/>
      <stop offset="1" stopColor="var(--color-background)"/>
    </radialGradient></defs>
    <rect width="320" height="180" fill="var(--color-background)"/>
    <rect width="320" height="180" fill={`url(#${glow})`}/>
    {Array.from({length: 18}, (_, i) => <circle key={i} cx={(seed + i * 73) % 320} cy={(seed % 73 + i * i * 7) % 120}
      r={i % 4 === 0 ? 1.4 : 0.8} fill="var(--color-foreground)" fillOpacity={0.5}/>)}
    {music ? <g stroke="var(--color-primary)" strokeWidth="2.5" strokeLinecap="round">
      {Array.from({length: 48}, (_, i) => {
        const amplitude = 3 + 42 * Math.abs(Math.sin(i * 0.21 + crest) * Math.cos(i * 0.57));
        return <line key={i} x1={19 + 6 * i} x2={19 + 6 * i} y1={90 - amplitude} y2={90 + amplitude} strokeOpacity={0.78}/>;
      })}
    </g> : <>
      <circle cx={crest} cy="58" r="20" fill="var(--color-accent)" fillOpacity={0.36}/>
      <path d={`M0 146 Q${crest} 44 245 122 T360 98 V180 H0Z`} fill="var(--color-primary)" fillOpacity={0.26}/>
      <path d={`M0 140 Q80 164 ${crest} 133 T320 122 V180 H0Z`} fill="var(--color-background)" fillOpacity={0.77}/>
    </>}
  </svg>;
}

export default function StudioProjectHub({
  plugin,
  projects,
  preflight,
  canCreate,
  onSelectProject,
  onCreateProject,
  onOpenPreflight,
  onDeleteProject,
  deletingId,
  error,
  onDismissError,
}: {
  plugin: Plugin;
  projects: ProjectOption[];
  preflight?: PreflightModel;
  canCreate: boolean;
  onSelectProject: (projectId: string) => void;
  onCreateProject?: () => void;
  onOpenPreflight: () => void;
  onDeleteProject?: (item: ProjectOption) => Promise<void>;
  deletingId?: string;
  error?: string;
  onDismissError?: () => void;
}) {
  const [filter, setFilter] = useState('all');
  const [query, setQuery] = useState('');
  const studioVisible = useContext(StudioVisibleContext);
  const [preview, setPreview] = useState<{id: string; url: string; ticket: number} | null>(null);
  const previewSequence = useRef(0);
  const playingId = preview?.id ?? '';
  const [pendingDelete, setPendingDelete] = useState<ProjectOption | null>(null);
  const [brokenCovers, setBrokenCovers] = useState<Record<string, true>>({});
  const deleteDialogRef = useRef<HTMLDialogElement>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    const node = deleteDialogRef.current;
    if (!pendingDelete || !node) return;
    if (typeof node.showModal === 'function') {
      if (!node.open) node.showModal();
    } else if (!node.hasAttribute('open')) {
      node.setAttribute('open', '');
    }
    return () => {
      if (node.open && typeof node.close === 'function') node.close();
      else node.removeAttribute('open');
    };
  }, [pendingDelete]);
  const declaration = plugin.manifest;
  const isMusic = declaration.icon === 'music' || projects.some(item => Boolean(item.mode));
  const stageTotal = declaration.stages.length || 1;

  useLayoutEffect(() => {
    if (studioVisible) return;
    setPreview(null);
    setPendingDelete(null);
  }, [studioVisible]);

  useLayoutEffect(() => {
    const audio = audioRef.current;
    return () => {
      if (!audio) return;
      if (!audio.paused) audio.pause();
      unregisterMediaElement(audio);
    };
  }, [preview]);

  const finishPreview = (audio: HTMLAudioElement, ticket: number) => {
    if (audioRef.current !== audio) return;
    setPreview(current => current?.ticket === ticket ? null : current);
  };

  const togglePreview = async (item: ProjectOption) => {
    const url = item.previewAudio;
    if (!studioVisible || !url) return;
    if (playingId === item.id) {
      setPreview(null);
      return;
    }
    const ticket = ++previewSequence.current;
    // Mount the new instance before play() so it shares the click's user activation.
    flushSync(() => setPreview({id: item.id, url, ticket}));
    const audio = audioRef.current;
    if (!audio) return;
    try { await audio.play(); }
    catch { finishPreview(audio, ticket); }
  };

  const completedCount = useMemo(() => projects.filter(item => item.hasMaster).length, [projects]);
  const inProgressCount = projects.length - completedCount;

  const filterOptions = useMemo(() => {
    if (isMusic) {
      return [
        {id: 'all', label: `全部作品 (${projects.length})`},
        {id: 'instrumental', label: '纯音乐 / OST'},
        {id: 'original', label: '原创歌曲'},
        {id: 'cover', label: '扒谱翻唱'},
        {id: 'done', label: `已交付 (${completedCount})`},
      ];
    }
    return [
      {id: 'all', label: `全部项目 (${projects.length})`},
      {id: 'working', label: `制作中 (${inProgressCount})`},
      {id: 'done', label: `已交付 (${completedCount})`},
    ];
  }, [isMusic, projects.length, completedCount, inProgressCount]);

  const visibleProjects = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return projects.filter(item => {
      if (filter === 'done' && !item.hasMaster) return false;
      if (filter === 'working' && item.hasMaster) return false;
      if (filter === 'instrumental' && item.mode !== 'instrumental') return false;
      if (filter === 'original' && item.mode !== 'text_to_music' && item.mode !== 'original') return false;
      if (filter === 'cover' && item.mode !== 'audio_cover' && item.mode !== 'cover') return false;
      if (!keyword) return true;
      return item.title.toLowerCase().includes(keyword)
        || item.id.toLowerCase().includes(keyword)
        || (item.statusLabel || '').toLowerCase().includes(keyword)
        || modeLabel(item.mode).toLowerCase().includes(keyword);
    });
  }, [projects, filter, query]);

  const Icon = isMusic ? Music : Film;
  const hubHeading = isMusic ? `${declaration.name} · 曲库大厅` : `${declaration.name} · 项目大厅`;

  return <div aria-label="工坊项目大厅" className="ap-wrap min-h-0 flex-1 overflow-y-auto">
    {preview && <audio key={preview.ticket} ref={audioRef} src={preview.url} preload="none" hidden
      onPlay={event => {
        if (studioVisible && audioRef.current === event.currentTarget) coordinateMediaPlay(event.currentTarget);
      }}
      onPause={event => finishPreview(event.currentTarget, preview.ticket)}
      onEnded={event => finishPreview(event.currentTarget, preview.ticket)}
      onError={event => finishPreview(event.currentTarget, preview.ticket)}/>}
    <header className="ap-glass ap-hero">
      <div className="min-w-0">
        <div className="ap-eyebrow"><Icon size={14} aria-hidden="true"/> PROJECT HALL · 创作空间</div>
        <h1>{hubHeading}</h1>
        <p className="ap-sub">{declaration.description || '选择一个项目继续制作，或从新项目开始。'}</p>
        <div className="ap-hero-actions">
          <button type="button" className={BUTTON} onClick={onOpenPreflight}><Stethoscope size={15} aria-hidden="true"/>环境体检</button>
          {canCreate && onCreateProject && <button type="button" className={SOLID_PRIMARY_BUTTON} onClick={onCreateProject}>
            <Plus size={16} aria-hidden="true"/>{isMusic ? '新建音乐作品' : '新建影视项目'}
          </button>}
          {preflight && <span className={`ap-chip ${preflight.status === 'ok' ? 'text-status-completed-fg'
            : preflight.status === 'warn' ? 'text-status-processing-fg' : 'text-status-failed-fg'}`}>
            {preflight.status === 'ok' ? '环境已就绪' : preflight.status === 'warn' ? '环境有提醒' : '环境有阻塞'}
          </span>}
        </div>
      </div>
      <div className="ap-hero-right">
        <div className="ap-stat"><b>{projects.length}</b><span>全部项目</span></div>
        <div className="ap-stat"><b>{inProgressCount}</b><span>制作中</span></div>
        <div className="ap-stat"><b>{completedCount}</b><span>已交付</span></div>
      </div>
    </header>
    {error && <div role="alert" className="ap-glass flex items-center justify-between gap-3 p-3 text-sm text-status-failed-fg">
      <span className="min-w-0 break-words">{error}</span>
      {onDismissError && <button type="button" className={BUTTON + ' shrink-0'} onClick={onDismissError}>关闭</button>}
    </div>}
    <ProjectKpis projects={projects} completed={completedCount} stageTotal={stageTotal}/>
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2.5">
      <div role="group" aria-label="项目筛选" className="ap-seg flex-wrap">
        {filterOptions.map(option => <button key={option.id} type="button" aria-pressed={filter === option.id}
          onClick={() => setFilter(option.id)} className={filter === option.id ? 'is-on' : undefined}>
          {option.label}
        </button>)}
      </div>
      <label className="relative flex w-full max-w-xs items-center text-xs">
        <Search size={13} aria-hidden="true" className="pointer-events-none absolute left-2.5 text-text-muted"/>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)}
          aria-label="搜索项目" placeholder={isMusic ? '搜索曲名、模式或 ID…' : '搜索项目标题、阶段或 ID…'}
          className={CONTROL + ' h-7 w-full pl-8'}/>
      </label>
    </div>

    {visibleProjects.length === 0 ? <div className="ap-glass flex shrink-0 flex-col items-center justify-center gap-3 px-6 py-16 text-center">
      <Sparkles size={24} className="text-primary" aria-hidden="true"/>
      <p className="text-sm font-bold text-foreground">{projects.length === 0 ? '工作区还没有项目' : '没有匹配当前筛选条件的项目'}</p>
      <p className="text-xs text-text-secondary">
        {projects.length === 0 ? '点击下方按钮创建你的第一个作品，按清晰阶段逐步完成。' : '尝试清空搜索词或切换上方筛选分类。'}
      </p>
      {projects.length === 0 && canCreate && onCreateProject && <button type="button" className={SOLID_PRIMARY_BUTTON + ' mt-1'} onClick={onCreateProject}>
        <Plus size={15} aria-hidden="true"/>{isMusic ? '新建第一首音乐' : '新建第一个项目'}
      </button>}
    </div> : <div role="list" aria-label="项目列表" className="ap-grid4">
      {visibleProjects.map((item, idx) => {
        const pct = progressPercent(item, stageTotal);
        const total = item.stagesTotal || stageTotal;
        const stageBadge = item.statusLabel || item.currentStageTitle || (item.hasMaster ? '已交付' : '创作中');
        const primaryTag = item.aspectRatio || modeLabel(item.mode) || (isMusic ? '音乐作品' : '影视项目');
        const stats = [
          item.sequenceCount !== undefined ? `${item.sequenceCount} 镜` : '',
          item.takesCount !== undefined ? `${item.takesCount} 轨候选` : '',
          item.imageCount ? `${item.imageCount} 图` : '',
        ].filter(Boolean).join(' · ');
        const cover = item.coverUrl;
        return <article key={item.id} role="listitem" data-pod="" className="ap-glass ap-card ap-pod"
          onClick={() => onSelectProject(item.id)}>
          <div className="ap-pod-cover">
            {cover && !brokenCovers[cover] ? <Image unoptimized loading="lazy" decoding="async" src={cover} alt={item.title} fill sizes="(min-width: 1200px) 25vw, (min-width: 700px) 50vw, 100vw"
              className="object-cover" onError={() => setBrokenCovers(previous => previous[cover] ? previous : {...previous, [cover]: true})}/>
              : <ProjectArt projectId={item.id} music={isMusic}/>}
            <div className="tag"><span className="ap-chip">{primaryTag}</span></div>
            <div className="state"><span className={`ap-chip ${item.hasMaster ? 'text-status-completed-fg' : 'text-primary'}`}>{stageBadge}</span></div>
            {item.previewAudio && <button type="button" aria-label={playingId === item.id ? `暂停试听 ${item.title}` : `快速试听 ${item.title}`}
              onClick={event => { event.stopPropagation(); void togglePreview(item); }} className="ap-pod-play z-20">
              {playingId === item.id ? <Pause size={15} aria-hidden="true"/> : <Play size={15} aria-hidden="true"/>}
            </button>}
          </div>
          <div className="ap-pod-body">
            <div className="ap-pod-id"><span>POD-{String(idx + 1).padStart(2, '0')}</span><span className="truncate" title={item.id}>{stats || item.id}</span></div>
            <h3 className="ap-pod-title" title={item.title}>{item.title}</h3>
            <div className="ap-pod-progress">
              <div className="row"><span>{item.currentStageOrder ? `阶段 ${item.currentStageOrder} / ${total}` : `${item.stagesCompleted ?? 0} / ${total} 阶段`}</span><span>{pct}%</span></div>
              <div className={'ap-pbar' + (item.hasMaster ? ' done' : '')} aria-hidden="true"><i style={{width: `${pct}%`}}/></div>
            </div>
            <div className="ap-pod-foot"><span className="min-w-0 truncate">{item.currentStageTitle || stageBadge}</span>
              <div className="ml-auto flex shrink-0 items-center gap-2">
                <button type="button" className="go" aria-label={`${item.title} 进入制作台`}>进入制作台 →</button>
                {onDeleteProject && <button type="button" aria-label={`删除项目 ${item.title}`} title="删除项目" disabled={Boolean(deletingId)}
                  className="relative z-20 rounded p-1 text-text-muted hover:text-status-failed-fg"
                  onClick={event => { event.stopPropagation(); setPendingDelete(item); }}><Trash2 size={14} aria-hidden="true"/></button>}
              </div>
            </div>
          </div>
        </article>;
      })}
    </div>}
    {studioVisible && pendingDelete && <dialog ref={deleteDialogRef} aria-label="确认删除项目" aria-modal="true"
      className="fixed inset-0 z-40 m-auto max-h-[85vh] w-[min(92vw,34rem)] overflow-auto rounded-xl border border-glass-border bg-elevated p-4 text-foreground shadow-xl backdrop:bg-background/50"
      onCancel={event => { event.preventDefault(); if (!deletingId) setPendingDelete(null); }}
      onClick={event => { if (event.target === event.currentTarget && !deletingId) setPendingDelete(null); }}
      onKeyDown={event => {
        if (event.key === 'Escape' && typeof event.currentTarget.showModal !== 'function' && !deletingId) {
          setPendingDelete(null);
        }
      }}>
      <div className="space-y-3">
        <h3 className="text-base font-semibold">确认删除项目</h3>
        <div className="break-words">
          <p className="text-sm font-semibold">{pendingDelete.title}</p>
          <p className="font-mono text-xs text-text-muted">ID: {pendingDelete.id}</p>
        </div>
        <p className="text-sm text-status-failed-fg">将永久删除该项目在本地 ComfyUI 输出目录中的全部文档、图片与音视频文件，此操作不可撤销。</p>
        <div className="flex items-center justify-end gap-2 pt-1">
          <button type="button" className={BUTTON} disabled={Boolean(deletingId)} onClick={() => setPendingDelete(null)}>取消</button>
          <button type="button" className={BUTTON + ' border-status-failed-border text-status-failed-fg hover:bg-status-failed-bg'}
            disabled={Boolean(deletingId)} onClick={async () => {
              if (!onDeleteProject) return;
              try { await onDeleteProject(pendingDelete); }
              finally { setPendingDelete(null); }
            }}>
            {deletingId === pendingDelete.id ? '删除中…' : '确认删除'}
          </button>
        </div>
      </div>
    </dialog>}
  </div>;
}
