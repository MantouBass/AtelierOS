import {useEffect, useId, useRef, useState} from 'react';
import {EMPTY_ASSIST_SESSION, useStudioDraftStore} from '@/store/studioDraftStore';
import {PanelRightClose, Paperclip, Send, Sparkles, X} from 'lucide-react';
import {WorkbenchSplitHandle} from './DocumentWorkbenchSurface';
import {fieldVisible} from './ParameterFormSurface';
import {StudioMarkdown} from './StudioDocumentReader';
import StudioDrawer from './StudioDrawer';
import {
  BUTTON, CONTROL, SOLID_PRIMARY_BUTTON, type ParameterField, type ParsedStudioAttachment,
  type ParsedStudioAttachmentResult, type StudioAssistContext, type Values,
} from './types';

function cleanReply(text: string) {
  const trimmed = text.trim();
  const fence = /^(`{3,})[^\r\n]*\r?\n([\s\S]*?)\r?\n\1$/.exec(trimmed);
  return (fence?.[2] ?? trimmed).trim();
}

export type WorkbenchAssistProps = {
  sessionKey?: string;
  onClose: () => void; pluginName: string; fields: ParameterField[]; values: Values;
  onApplyField: (fieldId: string, value: string, append?: boolean) => void;
  assistModels?: string[]; defaultAssistModel?: string;
  onAssist?: (prompt: string, context: StudioAssistContext) => Promise<import('./types').StudioAssistReply>;
  onParseAttachments?: (files: File[]) => Promise<ParsedStudioAttachmentResult>;
  onOpenBindings: () => void;
};

export default function WorkbenchAssistDrawer(props: WorkbenchAssistProps & {open: boolean}) {
  return <WorkbenchAssistSurface {...props} panel={false}/>;
}

export function WorkbenchAssistPanel(props: WorkbenchAssistProps) {
  return <WorkbenchAssistSurface {...props} panel/>;
}

function WorkbenchAssistSurface({panel, open = false, onClose, pluginName, fields, values, onApplyField,
  assistModels = [], defaultAssistModel = '', onAssist, onParseAttachments, onOpenBindings, sessionKey}:
  WorkbenchAssistProps & {panel: boolean; open?: boolean}) {
  const panelRef = useRef<HTMLElement>(null);
  const [composerRatio, setComposerRatio] = useState<number | null>(null);
  const [targetId, setTargetId] = useState('');
  const [model, setModel] = useState(defaultAssistModel);
  const fallbackId = useId();
  const key = sessionKey || `local-wb::${fallbackId}`;
  const {prompt, turns, busy, error} = useStudioDraftStore(state => state.assistSessions[key] ?? EMPTY_ASSIST_SESSION);
  const setPrompt = (value: string) => useStudioDraftStore.getState().setAssistPrompt(key, value);
  const setError = (value: string) => useStudioDraftStore.getState().setAssistError(key, value);
  const [attachments, setAttachments] = useState<ParsedStudioAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState('');
  const live = useRef(true);
  const pending = useRef(false);
  const parsing = useRef(false);
  const filesInput = useRef<HTMLInputElement>(null);
  const visibleFields = fields.filter(field => fieldVisible(field, values));
  const textFields = visibleFields.filter(field => field.type === 'text' || field.type === 'textarea');
  const target = textFields.find(field => field.id === targetId)
    ?? textFields.find(field => field.type === 'textarea') ?? textFields[0];
  const models = [...new Set([defaultAssistModel, ...assistModels].filter(Boolean))];
  const selectedModel = models.includes(model) ? model : defaultAssistModel || models[0] || '';
  const disabled = busy || uploading;

  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  useEffect(() => { setModel(defaultAssistModel); }, [defaultAssistModel]);

  const send = async (requested = prompt) => {
    const request = requested.trim() || (attachments.length ? '请根据参考附件反推适合本工作流的提示词，仅输出提示词正文。' : '');
    if (!onAssist || pending.current || parsing.current || useStudioDraftStore.getState().assistSessions[key]?.busy || !request) return;
    pending.current = true;
    setError('');
    setNotice('');
    const history = turns.filter(turn => turn.reply).slice(-4)
      .map(turn => `用户：${turn.request}\nAI：${turn.reply}`).join('\n\n').slice(-8000);
    const currentText = target && typeof values[target.id] === 'string' ? values[target.id] : '';
    const summary = Object.fromEntries(visibleFields.map(field => [field.id, values[field.id]]));
    const context: StudioAssistContext = {
      document_id: target?.id ?? 'prompt',
      document_content: `当前目标字段：${target?.label ?? '提示词'}\n当前内容：${currentText}\n当前已选工作台参数：${JSON.stringify(summary)}`.slice(0, 16000),
      ...(selectedModel && selectedModel !== defaultAssistModel ? {model: selectedModel} : {}),
      ...(attachments.length ? {attachments: attachments.map(({name, kind, content, media_type, data, truncated}) =>
        ({name, kind, content, media_type, data, truncated}))} : {}),
    };
    try {
      const result = await useStudioDraftStore.getState().runAssistTurn(key, {
        kind: 'discussion', request, fieldLabel: target?.label,
        attachments: attachments.map(({name, kind}) => ({name, kind})),
      }, () => onAssist(history ? `此前已完成的对话（参考）：\n${history}\n\n本轮请求：${request}` : request, context));
      if (result.ok) {
        useStudioDraftStore.getState().setAssistPrompt(key, '');
        if (live.current) setAttachments([]);
      }
    } finally {
      pending.current = false;
    }
  };

  const loadFiles = async (files: File[]) => {
    if (!onParseAttachments || parsing.current || pending.current || !files.length) return;
    if (files.some(file => file.size > 10 * 1024 * 1024) || files.reduce((sum, file) => sum + file.size, 0) > 14 * 1024 * 1024) {
      setError('单个附件不能超过 10 MiB，每次上传总计不能超过 14 MiB');
      return;
    }
    const available = 10 - attachments.length;
    if (available <= 0) { setError('最多添加 10 个附件'); return; }
    parsing.current = true;
    setUploading(true);
    setError('');
    try {
      const result = await onParseAttachments(files.slice(0, available));
      if (!live.current) return;
      const merged = [...attachments];
      const notices = result.skipped.map(item => `${item.name}：${item.reason}`);
      if (files.length > available) notices.push('超过 10 个的附件未添加');
      for (const item of result.attachments) {
        if (merged.length >= 10 || (item.kind === 'image' && merged.filter(entry => entry.kind === 'image').length >= 4)
          || merged.reduce((sum, entry) => sum + entry.content.length, 0) + item.content.length > 64000) {
          notices.push(`${item.name}：超出附件数量或文本预算`);
        } else merged.push(item);
      }
      setAttachments(merged);
      setNotice(notices.join('；'));
    } catch (reason) {
      if (live.current) setError(reason instanceof Error ? reason.message : '附件读取失败');
    } finally {
      parsing.current = false;
      if (live.current) setUploading(false);
    }
  };

  const apply = (reply: string, append: boolean) => {
    if (!target) return;
    onApplyField(target.id, cleanReply(reply), append);
    setNotice(`已${append ? '追加到' : '填入'}${target.label}`);
  };

  const labelClass = 'grid min-w-0 gap-1 text-xs text-foreground';
  const selectClass = panel ? 'px-well w-full min-w-0 py-1 px-2 text-[11px] text-foreground' : CONTROL;
  const quickClass = panel ? 'px-tab rounded-full px-2 py-1 text-[11px]' : BUTTON;
  const controls = <>
    <div className={panel ? 'grid grid-cols-2 gap-1.5' : 'grid gap-2'}>
      <label className={labelClass}>{panel ? '目标字段' : '目标参数框'}
        <select className={selectClass} value={target?.id ?? ''} disabled={disabled || !target} onChange={event => setTargetId(event.target.value)}>
          {!target && <option value="">当前没有可写入的文本参数</option>}
          {textFields.map(field => <option key={field.id} value={field.id}>{field.label}</option>)}
        </select>
      </label>
      {(panel || models.length > 1) && <label className={labelClass}>{panel ? '模型选择' : '助手模型'}
        <select className={selectClass} value={selectedModel} disabled={disabled || models.length < 2} onChange={event => setModel(event.target.value)}>
          {!models.length && <option value="">默认模型</option>}
          {models.map(value => <option key={value} value={value}>{value}</option>)}
        </select>
      </label>}
    </div>
    <div className="flex flex-wrap gap-1.5">
      <button type="button" className={quickClass} disabled={disabled} onClick={() => void send('请结合当前目标字段和已选主模型、LoRA、画幅等工作台参数，润色扩写当前提示词，仅输出可直接使用的提示词正文。')}>{panel ? '润色扩写' : '润色扩写当前词'}</button>
      <button type="button" className={quickClass} disabled={disabled} onClick={() => void send('请将当前中文想法转写为适合本工作流的结构化专业英文提示词，仅输出可直接使用的提示词正文。')}>{panel ? '中译英' : '中译英提示词'}</button>
      <button type="button" className={quickClass} disabled={disabled} onClick={() => { useStudioDraftStore.getState().clearAssistSession(key); setNotice(''); }}>{panel ? '清空' : '清空记录'}</button>
    </div>
  </>;
  const unbound = <section className="px-well space-y-2 p-2.5">
    <p className="text-xs leading-relaxed text-text-secondary">尚未绑定 AI 文本 API，绑定后可在本工坊内直接扩写、翻译或按参考图反推提示词</p>
    <button type="button" className={BUTTON} onClick={() => { if (!panel) onClose(); onOpenBindings(); }}>去绑定 API</button>
  </section>;
  const conversation = <div role="log" aria-label="AI 助手对话" aria-live="polite"
    className={panel ? 'flex-1 min-h-0 overflow-y-auto px-3 py-2 space-y-2' : 'max-h-[45dvh] space-y-2 overflow-y-auto'}>
    {turns.map(turn => <article key={turn.id} className="px-well space-y-1.5 p-2.5 text-xs text-foreground">
      <p className="whitespace-pre-wrap break-words text-text-secondary">{turn.request}</p>
      {turn.fieldLabel && <p className="text-xs text-text-muted">请求目标：{turn.fieldLabel}</p>}
      {turn.reply !== undefined && <>
        <StudioMarkdown text={cleanReply(turn.reply)}/>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className={BUTTON} disabled={!target || disabled} onClick={() => apply(turn.reply!, false)}>填入参数框</button>
          <button type="button" className={BUTTON} disabled={!target || disabled} onClick={() => apply(turn.reply!, true)}>追加到参数框</button>
        </div>
      </>}
      {turn.error && <p className="text-status-failed-fg">{turn.error}</p>}
    </article>)}
    {busy && <p role="status" className="text-xs text-text-secondary">AI 助手正在回复</p>}
  </div>;
  const composer = <form aria-label="AI 助手输入区" className={panel
    ? 'flex shrink-0 flex-col gap-1.5 border-t border-glass-border bg-elevated/90 p-2.5 ' + (composerRatio === null ? 'min-h-[148px]' : 'min-h-[max(148px,min-content)] max-h-[65%] overflow-hidden')
    : 'space-y-2'} style={panel && composerRatio !== null ? {height: `${composerRatio}%`} : undefined}
    onSubmit={event => { event.preventDefault(); void send(); }}>
    <label className={panel ? 'flex min-h-0 flex-1 flex-col gap-1 text-xs text-foreground' : labelClass}>助手请求
      <textarea className={CONTROL + (panel ? ' flex-1 resize-none text-xs ' + (composerRatio === null ? 'min-h-[64px]' : 'min-h-[48px]') : ' min-h-28 resize-y')}
        value={prompt} maxLength={6000} disabled={disabled} aria-keyshortcuts="Control+Enter Meta+Enter"
        placeholder="描述想法，或添加参考图让多模态模型反推提示词" onChange={event => setPrompt(event.target.value)}
        onKeyDown={event => {
          if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
            event.preventDefault(); void send();
          }
        }}/>
    </label>
    <input ref={filesInput} type="file" multiple aria-label="添加助手附件" className="sr-only" disabled={disabled || !onParseAttachments}
      accept="image/*,.txt,.md,.json,.csv,.yaml,.yml,.docx,.pptx,.xlsx" onChange={event => {
        const files = Array.from(event.target.files || []); event.target.value = ''; void loadFiles(files);
      }}/>
    {!!attachments.length && <ul aria-label="助手附件" className="max-h-20 space-y-1 overflow-y-auto text-xs text-text-secondary">
      {attachments.map((item, index) => <li key={`${item.name}-${item.kind}-${item.size_bytes ?? item.content.length}-${index}`} className="flex items-center justify-between gap-2">
        <span className="min-w-0 break-all">{item.kind === 'image' ? '参考图' : '文档'}：{item.name}</span>
        <button type="button" className={BUTTON} aria-label={`移除附件 ${item.name}`} disabled={disabled}
          onClick={() => setAttachments(previous => previous.filter((_, i) => i !== index))}><X size={14} aria-hidden="true"/></button>
      </li>)}
    </ul>}
    <div className="flex shrink-0 flex-wrap justify-end gap-1.5">
      <button type="button" className={BUTTON + ' h-7 text-[11px]'} disabled={disabled || !onParseAttachments} onClick={() => filesInput.current?.click()}>
        <Paperclip size={13} aria-hidden="true"/>{uploading ? '正在读取附件' : '添加图片/文档'}
      </button>
      <button type="submit" className={SOLID_PRIMARY_BUTTON + ' h-7 text-[11px]'} disabled={disabled || (!prompt.trim() && !attachments.length)}>
        <Send size={13} aria-hidden="true"/>发送给 AI 助手
      </button>
    </div>
    {error && <p role="alert" className="shrink-0 text-xs text-status-failed-fg">{error}</p>}
    {notice && <p role="status" className="shrink-0 text-xs text-text-secondary">{notice}</p>}
  </form>;

  if (panel) return <aside aria-label="AI 助手侧栏" ref={panelRef}
    className="ap-glass flex min-w-0 flex-col overflow-hidden rounded-xl border border-glass-border lg:h-[calc(100dvh-7.5rem)] lg:min-h-[540px]">
    <header className="shrink-0 space-y-1.5 border-b border-glass-border px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-1.5 text-xs font-semibold text-primary"><Sparkles size={15} aria-hidden="true"/>AI 助手</h2>
        <button type="button" aria-label="收起 AI 助手" className={BUTTON} onClick={onClose}><PanelRightClose size={14} aria-hidden="true"/></button>
      </div>
      {onAssist && controls}
    </header>
    {onAssist ? <>
      {conversation}
      <WorkbenchSplitHandle containerRef={panelRef} value={composerRatio} onChange={setComposerRatio}
        min={10} max={65} defaultRatio={26} label="上下拖动调整助手对话与输入区高度"/>
      {composer}
    </> : <div className="p-2.5">{unbound}</div>}
  </aside>;

  return <StudioDrawer title="AI 助手" icon={<Sparkles size={17} aria-hidden="true"/>} open={open} onClose={onClose} closeLabel="关闭AI助手">
    <p className="mb-2 text-xs text-text-secondary">{pluginName} · 参数写词助手</p>
    {onAssist ? <div className="space-y-2.5">{controls}{conversation}{composer}</div> : unbound}
  </StudioDrawer>;
}
