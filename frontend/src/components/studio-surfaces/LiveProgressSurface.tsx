import {memo, useEffect, useMemo, useState} from 'react';
import {ListChecks, Square, X} from 'lucide-react';
import {StudioImage} from './ImageGallerySurface';
import {BUTTON, PANEL, type ProgressEvent} from './types';

export default memo(function LiveProgressSurface({events, active, onCancel, onDismiss, onStartComfy, error}: {
  events: ProgressEvent[]; active: boolean; onCancel?: () => void; onDismiss?: () => void; onStartComfy?: () => void; error?: string;
}) {
  const [detailsExpanded, setDetailsExpanded] = useState<boolean>();
  useEffect(() => { if (active) setDetailsExpanded(undefined); }, [active]);
  const {last, progress, percent, images, logs, failed, hasDetails, errorLines, comfyOfflineError} = useMemo(() => {
    const last = events.findLast(item => item.event === 'result');
    const progress = events.findLast(item => item.event === 'progress');
    const percent = last?.ok ? 100 : Math.min(100, Math.max(0, progress?.percent ?? 0));
    const images = events.filter(item => item.event === 'artifact' && item.kind === 'image' && item.path).slice(-8);
    const logs = events.filter(item => item.event === 'log').map(item => item.text || item.message || '').join('\n');
    const failed = Boolean(last && !last.ok);
    const comfyOfflineError = Boolean((failed || error) && !active &&
      /ComfyUI is not running|ComfyUI 未启动|ComfyUI 尚未启动|WinError 10061|ECONNREFUSED[^\n]*8188/i.test([error || '', last?.summary || '', logs].join('\n')));
    const hasDetails = images.length > 0 || Boolean(logs);
    const errorLines = failed ? [...new Set(logs.split(/\r?\n/).map(line => line.trim())
      .filter(line => /\[ERROR\]|X |ERROR:|Blocked/.test(line)))].slice(0, 4) : [];
    return {last, progress, percent, images, logs, failed, hasDetails, errorLines, comfyOfflineError};
  }, [events, active, error]);
  if (!active && !error && events.length === 0) return null;
  const showDetails = detailsExpanded ?? (active || failed || Boolean(error));
  return <section aria-label="任务进度" className={PANEL + ' shrink-0 space-y-2'}>
    <header className="flex items-center justify-between gap-2">
      <h2 className="flex items-center gap-2 font-semibold text-foreground"><ListChecks size={17}/>任务进度</h2>
      <div className="flex flex-wrap items-center justify-end gap-2">
        {active && onCancel && <button type="button" className={BUTTON} onClick={onCancel}><Square size={15}/>取消适配器任务</button>}
        {hasDetails && <button type="button" className="px-btn px-2 py-1 text-xs" aria-expanded={showDetails}
          onClick={() => setDetailsExpanded(!showDetails)}>{showDetails ? '收起详情' : '展开详情'}</button>}
        {!active && onDismiss && <button type="button" className="px-btn px-2 py-1 text-xs" aria-label="关闭任务进度"
          onClick={onDismiss}><X size={14} aria-hidden="true"/>关闭</button>}
      </div>
    </header>
    {(active || !!last || !!progress) && <progress aria-label="运行进度" value={percent} max={100} className="h-2 w-full accent-primary"/>}
    <p aria-live="polite" className={error || failed ? 'text-sm text-status-failed-fg' : 'text-sm text-text-secondary'}>
      {error || last?.summary || progress?.message || progress?.current_item || (active ? '等待适配器更新' : '暂无执行任务')}
    </p>
    {comfyOfflineError && onStartComfy && <div className="rounded-lg border border-glass-border bg-surface-inset px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
      <span>本机 ComfyUI 未启动，启动后再重新执行当前步骤即可（已锁定的参数与素材不会丢失）。</span>
      <button type="button" className={BUTTON + ' border-primary/60 text-primary'} onClick={onStartComfy}>启动本机 ComfyUI</button>
    </div>}
    {errorLines.length > 0 && <ul aria-label="任务错误摘要" className="space-y-1 break-words text-xs text-status-failed-fg">
      {errorLines.map(line => <li key={line}>{line}</li>)}
    </ul>}
    {showDetails && !!images.length && <div className="flex gap-2 overflow-x-auto">{images.map((item, index) =>
      <StudioImage key={index} url={item.path} title={item.item_id || '任务产物'} layout="h-14 w-24 shrink-0"/>)}</div>}
    {showDetails && logs && <details key={last?.ok === false ? 'failed' : 'normal'} open={failed || detailsExpanded === true}
      className="rounded-lg border border-glass-border bg-surface-inset p-2 text-xs text-text-secondary">
      <summary className="cursor-pointer">任务日志</summary>
      <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words">{logs}</pre>
    </details>}
  </section>;
});
