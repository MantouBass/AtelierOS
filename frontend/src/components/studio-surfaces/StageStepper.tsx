import {Check, Lock} from 'lucide-react';
import type {LayoutMode, StageGateState, StudioStage} from './types';

const STATUS: Record<string, [label: string, short: string]> = {
  completed: ['已完成', '完成'], ready: ['可开始', '就绪'], pending: ['待开始', '待启'],
  in_progress: ['进行中', '进行'], failed: ['失败', '失败'], blocked: ['受阻', '受阻'],
};

export default function StageStepper({layoutMode, stages, statuses, stageGates, activeStage, onSelect}: {
  layoutMode: LayoutMode; stages: StudioStage[]; statuses: Record<string, string>;
  stageGates?: Record<string, StageGateState>;
  activeStage?: string; onSelect: (id: string) => void;
}) {
  if (layoutMode !== 'pipeline') return null;
  return <nav aria-label="工坊阶段" className="ap-track min-w-0 flex-1">
    <ol className="flex w-full min-w-0 flex-wrap items-center gap-y-2 lg:flex-nowrap">
      {[...stages].sort((a, b) => a.order - b.order).map((stage, index, ordered) => {
        const active = stage.id === activeStage;
        const status = statuses[stage.id] || 'pending';
        const [label, short] = STATUS[status] || [status, status];
        const completed = status === 'completed';
        const prevDone = index > 0 && statuses[ordered[index - 1].id] === 'completed';
        const gate = stageGates?.[stage.id];
        const isGateLocked = gate?.unlocked === false;
        const locked = isGateLocked && !active;
        const tooltip = isGateLocked ? (gate?.reason || '请先完成前置步骤') : label;
        const nodeState = active ? 'now' : locked ? 'locked' : completed ? 'done' : '';
        return <li key={stage.id} className="flex min-w-0 flex-1 items-center first:flex-none">
          {index > 0 && <span aria-hidden="true" className={`ap-link ${!prevDone && !active ? 'off' : ''}`} />}
          <button type="button" aria-current={active ? 'step' : undefined} disabled={locked}
            onClick={() => { if (!locked) onSelect(stage.id); }}
            title={tooltip} className={`ap-node min-w-0 max-w-full whitespace-nowrap ${nodeState}`}>
            <span aria-hidden="true" className="num">
              {completed ? <Check size={12}/> : isGateLocked ? <Lock size={11}/> : String(index + 1).padStart(2, '0')}
            </span>
            <span className="min-w-0 truncate">{stage.title}</span>
            <span aria-hidden="true" className="st shrink-0">{isGateLocked ? '锁定' : active ? '当前' : short}</span>
            <span className="sr-only">
              {stage.stage_group === 'creative' ? '创意' : '执行'} · {isGateLocked ? '未解锁' : label}
              {stage.approval_required && ' · 需确认'}
            </span>
          </button>
        </li>;
      })}
    </ol>
  </nav>;
}
