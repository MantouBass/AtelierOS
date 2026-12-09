import {useId, useRef, useState, type ReactNode} from 'react';
import {ImagePlus, Music, Sparkles, Upload, X} from 'lucide-react';
import {coordinateMediaPlay} from '@/lib/mediaCoordinator';
import {BUTTON, CONTROL, PANEL, type ParameterField, type ParameterFilePreview, type ParameterRecommendation, type ParameterRecommendationItem, type ParamValue, type Values} from './types';

const FORM_CONTROL = CONTROL + ' w-full min-w-0 max-w-full';

function fileAccept(kind?: ParameterField['kind']) {
  if (kind === 'audio') return 'audio/*,.mp3,.wav,.flac,.m4a,.ogg,.aac,.opus';
  if (kind === 'image') return 'image/*,.png,.jpg,.jpeg,.webp';
  if (kind === 'video') return 'video/*,.mp4,.webm';
  return undefined;
}

function fileDisplayName(current: ParamValue | undefined, preview?: ParameterFilePreview) {
  if (current && typeof current === 'object' && 'artifact_ref' in current) {
    return `素材架：${current.artifact_ref.id}`;
  }
  if (preview?.name) return preview.name;
  if (typeof current === 'string' && current.trim()) {
    const parts = current.replace(/\\/g, '/').split('/');
    return parts[parts.length - 1] || current;
  }
  return '';
}

function FileUploadControl({
  inputId, field, current, preview, busy, uploading, error, onUpload, onPick, onClear,
}: {
  inputId: string;
  field: ParameterField;
  current: ParamValue | undefined;
  preview?: ParameterFilePreview;
  busy: boolean;
  uploading: boolean;
  error?: string;
  onUpload?: (field: ParameterField, file: File) => void | Promise<void>;
  onPick?: (field: ParameterField) => void;
  onClear: () => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const disabled = busy || uploading;
  const canUpload = !!onUpload && !disabled;
  const hasValue = Boolean(
    (typeof current === 'string' && current.trim())
    || (current && typeof current === 'object' && 'artifact_ref' in current),
  );
  const name = fileDisplayName(current, preview);
  const mediaLabel = field.kind === 'audio' ? '音频' : field.kind === 'image' ? '图片' : field.kind === 'video' ? '视频' : '文件';

  const handleFiles = (files: FileList | null) => {
    const file = files?.[0];
    if (!disabled && file && onUpload) void onUpload(field, file);
  };

  return <div
    onDragOver={event => {
      if (!canUpload) return;
      event.preventDefault();
      if (!dragging) setDragging(true);
    }}
    onDragLeave={() => setDragging(false)}
    onDrop={event => {
      event.preventDefault();
      setDragging(false);
      handleFiles(event.dataTransfer.files);
    }}
    className={'space-y-2 rounded-lg border border-dashed px-2.5 py-2 transition-colors ' + (
      dragging && canUpload
        ? 'border-primary bg-primary/10'
        : hasValue
          ? 'border-primary/40 bg-surface-inset'
          : 'border-glass-border bg-surface-inset'
    )}>
    <input
      ref={inputRef}
      id={inputId}
      type="file"
      accept={fileAccept(field.kind)}
      className="sr-only"
      disabled={!canUpload}
      onChange={event => {
        handleFiles(event.currentTarget.files);
        event.currentTarget.value = '';
      }}
    />
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex min-w-0 items-center gap-2 text-xs">
        {field.kind === 'audio' && <Music size={15} className="shrink-0 text-primary" aria-hidden="true"/>}
        {hasValue ? (
          <span className="truncate font-medium text-foreground" title={typeof current === 'string' ? current : name}>
            {name}
          </span>
        ) : (
          <span className="text-text-secondary">
            {uploading ? `正在上传${mediaLabel}...` : `尚未上传${mediaLabel}，点击按钮或拖入本地文件`}
          </span>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={BUTTON + (hasValue ? '' : ' border-primary/60 text-primary')}
          disabled={!canUpload}
          onClick={() => inputRef.current?.click()}
        >
          <Upload size={14} aria-hidden="true"/>
          {uploading ? '上传中...' : hasValue ? `替换${mediaLabel}` : `上传本地${mediaLabel}`}
        </button>
        {onPick && <button type="button" className={BUTTON} disabled={disabled} onClick={() => onPick(field)}>
          <ImagePlus size={14} aria-hidden="true"/>从素材架选择
        </button>}
        {hasValue && <button type="button" className={BUTTON} disabled={disabled} onClick={onClear} aria-label={`清除${field.label}`}>
          <X size={14} aria-hidden="true"/>清除
        </button>}
      </div>
    </div>
    {field.kind === 'audio' && preview?.url && (
      <audio controls preload="metadata" src={preview.url} aria-label={name || field.label} className="h-8 w-full"
        onPlay={event => coordinateMediaPlay(event.currentTarget)}/>
    )}
    {error && <p role="alert" className="text-xs text-status-failed-fg">{error}</p>}
  </div>;
}

export function fieldVisible(field: ParameterField, values: Values) {
  return Object.entries(field.visible_when || {}).every(([key, expected]) => {
    const current = values[key];
    return Array.isArray(expected)
      ? (typeof current === 'string' || typeof current === 'number' || typeof current === 'boolean') && expected.includes(current)
      : current === expected;
  });
}

export function parameterDefaults(fields: ParameterField[]): Values {
  return Object.fromEntries(fields.flatMap(field => field.default === undefined ? [] : [[field.id, field.default]]));
}

export default function ParameterFormSurface({
  fields, values, onChange, onPick, onUpload, busy = false, uploadingField, filePreviews, uploadErrors, headerAction, title = '参数', compact = false, embedded = false,
  recommendation, onSelectRecommendation,
}: {
  fields: ParameterField[]; values: Values; onChange: (id: string, value: ParamValue) => void;
  onPick?: (field: ParameterField) => void;
  onUpload?: (field: ParameterField, file: File) => void | Promise<void>;
  busy?: boolean;
  uploadingField?: string;
  filePreviews?: Record<string, ParameterFilePreview>;
  uploadErrors?: Record<string, string>;
  headerAction?: ReactNode; title?: string; compact?: boolean; embedded?: boolean;
  recommendation?: ParameterRecommendation;
  onSelectRecommendation?: (item: ParameterRecommendationItem) => void;
}) {
  const group = useId();
  if (!fields.some(field => fieldVisible(field, values))) return null;
  const activeEngine = typeof values.image_backend === 'string' ? values.image_backend : '';
  return <section aria-label={title} className={embedded ? 'min-w-0 p-3 bg-surface' : PANEL}>
    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-sm font-semibold text-foreground">{title}</h2>{headerAction}
    </div>
    {recommendation && <div aria-label="AI 推荐生图方案" className="mb-3 space-y-2 overflow-hidden rounded-xl border border-primary/40 bg-surface-inset p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-primary">
          <Sparkles size={13} aria-hidden="true"/>
          <span>推荐生图引擎：{recommendation.items.find(item => item.engine === recommendation.recommended_backend)?.label || recommendation.recommended_backend}</span>
        </div>
        {onSelectRecommendation && recommendation.items.find(item => item.engine === recommendation.recommended_backend) &&
          <button type="button" className="px-tab shrink-0 px-2 py-1 text-[11px] text-primary hover:border-primary"
            onClick={() => onSelectRecommendation(recommendation.items.find(item => item.engine === recommendation.recommended_backend)!)}>
            一键应用推荐搭配
          </button>}
      </div>
      {recommendation.reason && <p className="leading-relaxed text-text-secondary">{recommendation.reason}</p>}
      {recommendation.items.length > 0 && <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {recommendation.items.map(item => {
          const isCurrent = activeEngine === item.engine;
          const modelText = item.style && `主模型：${item.style_label || item.style}`;
          const loraText = `LoRA：${item.lora_label || (item.lora_preset && item.lora_preset !== 'none' ? item.lora_preset : '无')}`;
          return <button key={item.engine} type="button"
            onClick={() => onSelectRecommendation?.(item)}
            className={'flex w-full min-w-0 flex-col items-start gap-1 overflow-hidden rounded-xl border px-2 py-1 text-left text-[11px] transition-colors ' + (
              isCurrent
                ? 'border-primary bg-primary/10 text-foreground'
                : 'border-glass-border bg-surface text-text-secondary hover:border-primary/50 hover:text-foreground'
            )}>
            <span className="flex w-full items-center justify-between gap-1 font-semibold">
              <span className="truncate">{item.label}</span>
              {item.recommended && <span className="shrink-0 rounded-md bg-primary px-1.5 py-0.5 text-[10px] font-bold leading-none text-on-accent">推荐</span>}
            </span>
            {modelText && <span className="block w-full max-w-full truncate text-[11px] text-text-secondary" title={modelText}>{modelText}</span>}
            <span className="block w-full max-w-full truncate text-[11px] text-text-muted" title={loraText}>{loraText}</span>
          </button>;
        })}
      </div>}
    </div>}
    <div className={compact ? 'grid items-start gap-2.5 sm:grid-cols-2 xl:grid-cols-3' : 'grid gap-3'}>
      {fields.filter(field => fieldVisible(field, values)).map(field => {
        const inputId = group + field.id;
        const current = values[field.id];
        const options = field.options || [];
        const set = (value: ParamValue) => onChange(field.id, value);
        if (field.type === 'toggle') {
          return <label key={field.id} className={'flex cursor-pointer items-center justify-between gap-3 rounded-lg border border-glass-border bg-surface-inset px-2.5 py-1.5 text-xs font-medium text-foreground'
            + (compact ? ' sm:col-span-2 xl:col-span-3' : '')}>
            <span>
              <span id={inputId + '-label'}>{field.label}{field.required && ' *'}</span>
              {field.description && <span id={inputId + '-description'} className="block text-xs font-normal text-text-secondary">{field.description}</span>}
            </span>
            <input type="checkbox" className="peer sr-only" checked={current === true}
              aria-labelledby={inputId + '-label'} aria-describedby={field.description ? inputId + '-description' : undefined}
              onChange={e => set(e.target.checked)}/>
            <span aria-hidden="true" className="relative h-5 w-9 shrink-0 rounded-full bg-elevated ring-1 ring-inset ring-glass-border after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-text-secondary after:content-[''] peer-checked:bg-primary peer-checked:ring-primary peer-checked:after:translate-x-4 peer-checked:after:bg-on-accent peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-primary motion-safe:after:transition-transform"/>
          </label>;
        }
        const text = typeof current === 'string' ? current : '';
        const numeric = typeof current === 'number' && Number.isFinite(current) ? current : field.type === 'slider' ? field.min ?? 0 : '';
        return <div key={field.id} className={'grid min-w-0 gap-1.5' + (compact && (field.type === 'file_upload' || field.type === 'card_select') ? ' sm:col-span-2 xl:col-span-3' : '')}>
          <label id={inputId + '-label'} htmlFor={inputId} className="text-xs font-medium text-foreground">{field.label}{field.required && ' *'}</label>
          {field.description && <p className="text-xs text-text-secondary">{field.description}</p>}
          {field.type === 'card_select' && <div role="group" aria-labelledby={inputId + '-label'} className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {options.map(option => {
              const selected = current === option.value;
              return <button key={option.value} type="button" aria-pressed={selected} onClick={() => set(option.value)}
                className={'flex min-w-0 flex-col items-start gap-1 rounded-xl border px-2 py-1 text-left text-[11px] whitespace-normal transition-colors ' + (selected
                  ? 'border-primary bg-primary/15 text-foreground' : 'border-glass-border bg-surface text-foreground hover:border-primary/50 hover:bg-hover-bg')}>
                <span className="flex w-full items-center gap-1.5 font-semibold leading-snug">
                  {selected && <span aria-hidden="true" className="inline-block size-1.5 shrink-0 rounded-full bg-primary"/>}
                  <span className="min-w-0 break-words">{option.label}</span>
                </span>
                {option.description && <small className="block w-full text-[11px] leading-snug text-text-secondary">{option.description}</small>}
              </button>;
            })}
          </div>}
          {field.type === 'segmented' && <div role="group" aria-labelledby={inputId + '-label'} className="flex flex-wrap gap-1.5">
            {options.map(option => {
              const selected = current === option.value;
              return <button key={option.value} type="button" aria-pressed={selected} onClick={() => set(option.value)}
                className={compact
                  ? 'px-tab px-2 py-1 text-[11px] ' + (selected
                    ? 'is-active border-primary bg-primary font-semibold text-on-accent' : '')
                  : 'px-btn px-2 py-1 text-[11px]' + (selected ? ' px-btn-gold is-active border-primary text-on-accent' : '')}>
                {selected && <span aria-hidden="true" className="inline-block size-1.5 shrink-0 bg-current"/>}
                <span>{option.label}</span>
              </button>;
            })}
          </div>}
          {(field.type === 'slider' || field.type === 'number') && <div className="flex items-center gap-2">
            <input id={inputId} type={field.type === 'slider' ? 'range' : 'number'} min={field.min} max={field.max}
              step={field.step} value={numeric} onChange={e => {
                if (e.target.value === '') { set(''); return; }
                const parsed = Number(e.target.value);
                if (Number.isFinite(parsed)) set(parsed);
              }}
              className={field.type === 'slider' ? 'w-full min-w-0 max-w-full accent-primary' : FORM_CONTROL}/>
            {field.type === 'slider' && <output htmlFor={inputId} className="text-xs tabular-nums text-text-secondary">{numeric}</output>}
          </div>}
          {(field.type === 'select' || field.type === 'multi_select') && <select id={inputId} className={FORM_CONTROL} multiple={field.type === 'multi_select'}
            value={field.type === 'multi_select' ? (Array.isArray(current) ? current : []) : String(current ?? '')}
            onChange={event => set(field.type === 'multi_select' ? Array.from(event.currentTarget.selectedOptions, item => item.value)
              : options.find(option => String(option.value) === event.currentTarget.value)?.value ?? '')}>
            {field.type === 'select' && <option value="">选择{field.label}</option>}
            {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>}
          {field.type === 'text' && <input id={inputId} className={FORM_CONTROL} value={text} onChange={e => set(e.target.value)}/>}
          {field.type === 'textarea' && <textarea id={inputId} className={FORM_CONTROL + ' min-h-24 max-h-[42dvh] resize-y'} value={text} onChange={e => set(e.target.value)}/>}
          {field.type === 'artifact_picker' && <div className="flex flex-wrap gap-2">
            <button id={inputId} type="button" className={BUTTON} disabled={!onPick} onClick={() => onPick?.(field)}>
              <ImagePlus size={16}/>{current && typeof current === 'object' && 'artifact_ref' in current ? current.artifact_ref.id : '从素材架选择'}
            </button>
            {current && <button type="button" className={BUTTON} onClick={() => set('')}>清除</button>}
          </div>}
          {field.type === 'file_upload' && <FileUploadControl
            inputId={inputId}
            field={field}
            current={current}
            preview={filePreviews?.[field.id]}
            busy={busy}
            uploading={uploadingField === field.id}
            error={uploadErrors?.[field.id]}
            onUpload={onUpload}
            onPick={onPick}
            onClear={() => set('')}
          />}
        </div>;
      })}
    </div>
  </section>;
}
