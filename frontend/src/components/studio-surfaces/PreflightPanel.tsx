import {CircleAlert, CircleCheck, CircleX, Stethoscope} from 'lucide-react';
import {BUTTON, PANEL, type PreflightModel} from './types';

const STATUS = {ok: '已就绪', warn: '有提醒', blocked: '存在阻塞'};

export default function PreflightPanel({model, onRefresh, busy, onControl, inDrawer}: {
  model?: PreflightModel; onRefresh?: () => void; busy?: boolean; onControl?: (action: 'start_comfyui' | 'stop_comfyui') => void;
  inDrawer?: boolean;
}) {
  const statusClass = model?.status === 'blocked' ? 'text-status-failed-fg' : model?.status === 'warn'
    ? 'text-status-processing-fg' : 'text-status-completed-fg';
  return <section aria-label="环境体检" className={inDrawer ? 'grid gap-3' : PANEL + ' space-y-3'}>
    <header className="flex flex-wrap items-center justify-between gap-2">
      {!inDrawer && <h2 className="flex items-center gap-2 font-semibold text-foreground"><Stethoscope size={17}/>环境体检</h2>}
      {model && <p className={`inline-flex items-center gap-2 text-xs font-semibold ${statusClass}`}>
        <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true"/>{STATUS[model.status]}
        {!!model.checks.length && <span className="font-normal text-text-secondary">
          {model.checks.filter(item => item.status === 'ok').length}/{model.checks.length}
        </span>}
      </p>}
      {onRefresh && <button type="button" className={BUTTON} disabled={busy} onClick={onRefresh}>重新检查</button>}
    </header>
    <ul className={inDrawer ? 'grid gap-2.5' : 'grid gap-2 sm:grid-cols-2'}>{model?.checks.map((item, index) => {
      const isError = item.status === 'error' || item.status === 'blocked';
      const Icon = item.status === 'ok' ? CircleCheck : isError ? CircleX : CircleAlert;
      const diagnosticColor = isError ? 'text-status-failed-fg' : 'text-status-processing-fg';
      return <li key={item.id ?? index} className="grid gap-1 rounded-lg border border-glass-border bg-surface-inset p-3 text-xs">
        <h3 className="flex items-center gap-1.5 font-medium text-foreground"><Icon size={15} className={item.status === 'ok' ? 'text-status-completed-fg' : diagnosticColor} aria-hidden="true"/>{item.label}</h3>
        {item.detail && <p className={'break-words ' + (item.status === 'ok' ? 'text-text-secondary' : diagnosticColor)}>{item.detail}</p>}
        {item.fix_hint && <p className="break-words text-text-muted">{item.fix_hint}</p>}
      </li>;
    })}</ul>
    {onControl && <button type="button" className={BUTTON + (inDrawer ? ' w-full' : '')} disabled={busy} onClick={() => onControl(model?.comfy_online ? 'stop_comfyui' : 'start_comfyui')}>
      {model?.comfy_online ? '手动停止本机 ComfyUI' : '手动启动本机 ComfyUI'}
    </button>}
  </section>;
}
