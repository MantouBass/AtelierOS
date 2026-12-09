import {memo, useEffect, useRef, useState, type ClipboardEvent, type CSSProperties, type DragEvent, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject} from 'react';
import {useShallow} from 'zustand/react/shallow';
import Image from 'next/image';
import {debounceAssistPrompt, EMPTY_ASSIST_SESSION, useStudioDraftStore} from '@/store/studioDraftStore';
import {BookOpen, ChevronDown, Cpu, File as FileIcon, FileText, FolderOpen, ImageIcon, ListChecks, Loader2, PanelRightClose, PanelRightOpen, Paperclip, RotateCcw, Send, Sparkles, Upload, Wrench, X} from 'lucide-react';
import StudioDocumentReader, {StudioMarkdown} from './StudioDocumentReader';
import {
  attachAssistSignal,
  BUTTON, CONTROL, PRIMARY_BUTTON, SOLID_PRIMARY_BUTTON,
  type DocumentItem, type DocumentWorkbenchModel, type ParsedStudioAttachment, type ParsedStudioAttachmentResult,
  type StudioAction, type StudioAssistAttachment, type StudioAssistContext, type StudioAssistReply,
  type StudioAssistResponse, type StudioAssistToolEvent, type StudioRole,
} from './types';

const PROJECT_CONFIG = 'project.json';
const STORYBOARD_DOC = '02_storyboard_prompts.md';
const STORYBOARD_PLACEHOLDER = '待闸门 ① 剧本确认后生成';
const COMPILE_INSTRUCTION = '请结合最新策划文档和右侧讨论方案，完整编译并补全 project.json。遵守插件 SKILL.md 全部规范，仅输出完整合法的纯 JSON 对象。';
const POLISH_INSTRUCTION = '请根据当前内容润色或补全，保留原有设定和文档结构。';
const ATTACHMENT_DEFAULT_INSTRUCTION = '请结合以下随附的图片或文件参考资料，协助推进当前目标文档的创作或修改。';
const PROMPT_LIMIT = 16000;
const COMPILE_DISCUSSION_LIMIT = 8000;
const MAX_ATTACHMENTS = 10;
const MAX_IMAGE_ATTACHMENTS = 4;
const MAX_ATTACHMENT_TOTAL_CHARS = 64000;
const MAX_ATTACHMENT_FILE_CHARS = 32000;
const CARD = 'px-panel flex min-h-0 min-w-0 flex-col overflow-hidden';
const CARD_HEAD = 'flex shrink-0 flex-wrap items-center justify-between gap-2.5 border-b-2 border-glass-border bg-elevated px-4 py-2.5';
const MODE_BUTTON = 'px-tab px-2.5 py-1 text-xs';
const SEGMENT = 'inline-flex flex-wrap gap-1';
const CHAT_BUTTON = 'px-btn px-2.5 py-1 text-xs';
const CHAT_PRIMARY_BUTTON = 'px-btn px-btn-gold px-2.5 py-1 text-xs';

export function WorkbenchSplitHandle({containerRef, value, onChange, label, title, orientation = 'horizontal', min = 20, max = 80, defaultRatio = 44}: {
  containerRef: RefObject<HTMLElement | null>;
  value: number | null;
  onChange: (value: number | null) => void;
  label: string;
  title?: string;
  orientation?: 'horizontal' | 'vertical';
  min?: number;
  max?: number;
  defaultRatio?: number;
}) {
  const stopDrag = useRef<(() => void) | null>(null);
  const ratio = value ?? defaultRatio;
  const columns = orientation === 'vertical';
  const clamp = (next: number) => Math.round(Math.min(max, Math.max(min, next)) * 10) / 10;

  useEffect(() => () => stopDrag.current?.(), []);

  function handlePointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || stopDrag.current) return;
    const {pointerId} = event;

    const move = (pointerEvent: globalThis.PointerEvent) => {
      if (pointerEvent.pointerId !== pointerId) return;
      const rect = containerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const size = columns ? rect.width : rect.height;
      const offset = columns ? pointerEvent.clientX - rect.left : rect.bottom - pointerEvent.clientY;
      if (size > 0) onChange(clamp(offset / size * 100));
    };
    const finish = (pointerEvent: globalThis.PointerEvent) => {
      if (pointerEvent.pointerId === pointerId) stopDrag.current?.();
    };
    stopDrag.current = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      stopDrag.current = null;
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    let next: number | null;
    switch (event.key) {
      case columns ? 'ArrowRight' : 'ArrowUp': next = clamp(ratio + 4); break;
      case columns ? 'ArrowLeft' : 'ArrowDown': next = clamp(ratio - 4); break;
      case 'Home': next = min; break;
      case 'End': next = max; break;
      case 'Enter':
      case 'Escape': next = null; break;
      default: return;
    }
    event.preventDefault();
    onChange(next);
  }

  return <div role="separator" aria-orientation={orientation} tabIndex={0} aria-label={label} title={title ?? `${label}（双击恢复默认）`}
    aria-valuemin={min} aria-valuemax={max} aria-valuenow={ratio}
    className={'group shrink-0 select-none touch-none items-center justify-center bg-surface/80 transition-colors hover:bg-primary/10 focus-visible:outline-primary ' + (columns
      ? 'hidden cursor-col-resize xl:flex' : 'flex h-2.5 cursor-row-resize border-t border-glass-border')}
    onPointerDown={handlePointerDown} onKeyDown={handleKeyDown} onDoubleClick={() => onChange(null)}>
    <span aria-hidden="true" className={'rounded-full bg-glass-border transition-colors group-hover:bg-primary ' + (columns ? 'h-10 w-1' : 'h-1 w-10')}/>
  </div>;
}

interface TurnAttachmentSummary {
  name: string;
  kind: ParsedStudioAttachment['kind'];
  previewUrl?: string;
}

interface ConversationTurn {
  id: number;
  kind: 'discussion' | 'compile';
  documentId?: string;
  documentTitle?: string;
  request: string;
  attachments?: TurnAttachmentSummary[];
  reply?: string;
  toolEvents?: StudioAssistToolEvent[];
  writtenDocuments?: string[];
  error?: string;
  invalidConfiguration?: boolean;
}

function normalizeAssistReply(raw: StudioAssistReply): StudioAssistResponse {
  return typeof raw === 'string' ? {text: raw} : raw;
}

function friendlyAssistError(reason: unknown, wasCancelled = false): string {
  if (wasCancelled) return '已取消本次请求。';
  const raw = reason instanceof Error ? reason.message : typeof reason === 'string' ? reason : '请求失败';
  if (/AbortError|已取消|aborted/i.test(raw)) return '本次请求已中止或取消。';
  if (/signal timed out|TimeoutError|timed out/i.test(raw)) {
    return '请求超时（signal timed out）：模型思考或编译耗时较长。可在「设置 → API 供应商」调大任务等待上限，或适当降低思维强度后重试。';
  }
  return raw || '整理失败';
}

interface DropEntry {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  fullPath?: string;
  file?: (success: (file: File) => void, error?: (reason: unknown) => void) => void;
  createReader?: () => { readEntries: (success: (entries: DropEntry[]) => void, error?: (reason: unknown) => void) => void };
}

function attachmentDisplayName(file: File): string {
  return (file as File & {webkitRelativePath?: string}).webkitRelativePath || file.name;
}

function formatByteSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${Math.max(0, bytes)} B`;
}

function imagePreviewUrl(item: Pick<ParsedStudioAttachment, 'kind' | 'media_type' | 'data'>): string | undefined {
  return item.kind === 'image' && item.media_type && item.data ? `data:${item.media_type};base64,${item.data}` : undefined;
}

function withRelativePath(file: File, relativePath: string): File {
  const clean = relativePath.replace(/^\/+/, '');
  if (!clean || clean === file.name) return file;
  try {
    Object.defineProperty(file, 'webkitRelativePath', {value: clean, configurable: true});
  } catch {
    // Ignore non-configurable property in synthetic environments.
  }
  return file;
}

async function readEntryFiles(entry: DropEntry, prefix = '', limit = 80): Promise<File[]> {
  if (entry.isFile && entry.file) {
    const file = await new Promise<File>((resolve, reject) => {
      entry.file?.(resolve, reject);
    });
    const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
    return [withRelativePath(file, rel)];
  }
  if (entry.isDirectory && entry.createReader) {
    const reader = entry.createReader();
    const collected: File[] = [];
    const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
    while (collected.length < limit) {
      const batch = await new Promise<DropEntry[]>((resolve, reject) => {
        reader.readEntries(resolve, reject);
      });
      if (!batch.length) break;
      for (const child of batch) {
        if (collected.length >= limit) break;
        const files = await readEntryFiles(child, nextPrefix, limit - collected.length);
        collected.push(...files);
      }
    }
    return collected;
  }
  return [];
}

async function collectDroppedFiles(dataTransfer: DataTransfer): Promise<{files: File[]; fromDirectory: boolean}> {
  const items = dataTransfer.items ? Array.from(dataTransfer.items) : [];
  const entries: DropEntry[] = [];
  for (const item of items) {
    const raw = (item as {webkitGetAsEntry?: () => unknown}).webkitGetAsEntry?.();
    if (raw && typeof raw === 'object' && 'isFile' in raw && 'isDirectory' in raw && 'name' in raw) {
      entries.push(raw as DropEntry);
    }
  }
  if (entries.length > 0 && entries.some(entry => entry.isDirectory)) {
    const nested = await Promise.all(entries.map(entry => readEntryFiles(entry)));
    return {files: nested.flat(), fromDirectory: true};
  }
  return {files: Array.from(dataTransfer.files || []), fromDirectory: false};
}

async function fallbackParseFiles(files: File[]): Promise<ParsedStudioAttachmentResult> {
  const attachments: ParsedStudioAttachment[] = [];
  const skipped: {name: string; reason: string}[] = [];
  for (const file of files) {
    const name = attachmentDisplayName(file);
    if (file.type.startsWith('image/')) {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(new Error('图片读取失败'));
        reader.readAsDataURL(file);
      });
      const base64 = dataUrl.includes(';base64,') ? dataUrl.split(';base64,')[1] : '';
      if (!base64) {
        skipped.push({name, reason: '图片内容为空'});
        continue;
      }
      attachments.push({
        name, kind: 'image', content: '', media_type: file.type, data: base64,
        width: 0, height: 0, char_count: 0, original_chars: 0, truncated: false, size_bytes: file.size,
      });
      continue;
    }
    const maxSliceBytes = MAX_ATTACHMENT_FILE_CHARS * 4;
    const slicedBySize = typeof file.size === 'number' && file.size > maxSliceBytes && typeof file.slice === 'function';
    const sourceBlob: Blob = slicedBySize ? file.slice(0, maxSliceBytes) : file;
    const raw = typeof sourceBlob.text === 'function'
      ? await sourceBlob.text()
      : await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(new Error('文件读取失败'));
        reader.readAsText(sourceBlob, 'UTF-8');
      });
    const normalized = raw.replace(/\r\n?/g, '\n');
    if (!normalized.trim()) {
      skipped.push({name, reason: '文件内容为空'});
      continue;
    }
    const truncated = slicedBySize || normalized.length > MAX_ATTACHMENT_FILE_CHARS;
    const content = normalized.length > MAX_ATTACHMENT_FILE_CHARS ? normalized.slice(0, MAX_ATTACHMENT_FILE_CHARS) : normalized;
    attachments.push({
      name, kind: 'text', content, media_type: file.type || 'text/plain', data: '',
      width: 0, height: 0, char_count: content.length, original_chars: normalized.length, truncated, size_bytes: file.size,
    });
  }
  if (!attachments.length) {
    throw new Error(skipped[0]?.reason || '没有可加载的附件');
  }
  return {attachments, skipped};
}

function toAssistAttachments(items: ParsedStudioAttachment[]): StudioAssistAttachment[] {
  return items.map(({name, kind, content, media_type, data, truncated}) => ({
    name, kind, content, media_type, data, truncated,
  }));
}

function toTurnSummaries(items: ParsedStudioAttachment[]): TurnAttachmentSummary[] {
  return items.map(item => ({name: item.name, kind: item.kind, previewUrl: imagePreviewUrl(item)}));
}

function promptWithHistory(request: string, documentId: string | undefined, turns: ConversationTurn[]) {
  const prompt = Array.from(request).slice(0, PROMPT_LIMIT).join('');
  const preamble = '当前文档的近期对话（供参考）：\n';
  const instruction = '\n\n本次要求：\n';
  let remaining = PROMPT_LIMIT - Array.from(preamble + instruction + prompt).length;
  if (remaining <= 0) return prompt;
  const previous = turns.filter(turn => turn.documentId === documentId && turn.reply && !turn.invalidConfiguration).slice(-3);
  const history: string[] = [];
  for (const turn of previous.reverse()) {
    const exchange = '用户：' + turn.request.slice(0, 500) + '\nAI：' + turn.reply?.slice(0, 1200);
    const size = Array.from(exchange).length + 2;
    if (size > remaining) break;
    history.unshift(exchange);
    remaining -= size;
  }
  return history.length ? preamble + history.join('\n\n') + instruction + prompt : prompt;
}

function limitExcerpt(text: string, limit: number) {
  if (text.length <= limit) return text;
  return text.slice(0, limit - 1).replace(/[\uD800-\uDBFF]$/, '') + '…';
}

function compileDiscussion(turns: ConversationTurn[]) {
  const exchanges = turns.filter(turn => turn.kind === 'discussion' && turn.reply?.trim()).slice(-2)
    .map(turn => '用户：' + limitExcerpt(turn.request, 1000) + '\nAI：' + turn.reply);
  if (!exchanges.length) return '';
  const heading = '右侧最近已完成的讨论\n';
  const [earlier, latest] = exchanges;
  const available = COMPILE_DISCUSSION_LIMIT - heading.length;
  if (!latest) return heading + limitExcerpt(earlier, available);
  const exchangeBudget = available - 2;
  const latestBudget = Math.min(latest.length, Math.max(Math.floor(exchangeBudget * 2 / 3), exchangeBudget - earlier.length));
  return heading + limitExcerpt(earlier, exchangeBudget - latestBudget) + '\n\n' + limitExcerpt(latest, latestBudget);
}

function stripTrailingJsonCommas(text: string): string {
  let out = '';
  let inString = false;
  let escaped = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      out += ch;
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') {
      inString = true;
      out += ch;
      continue;
    }
    if (ch === ',') {
      let j = i + 1;
      while (j < text.length && /\s/.test(text[j])) j++;
      if (j < text.length && (text[j] === '}' || text[j] === ']')) continue;
    }
    out += ch;
  }
  return out;
}

function parseJsonObjectCandidate(candidate: string): string | undefined {
  const cleaned = candidate.trim();
  if (!cleaned) return undefined;
  for (const variant of [cleaned, stripTrailingJsonCommas(cleaned)]) {
    try {
      const parsed: unknown = JSON.parse(variant);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return variant;
    } catch {
      // Try next candidate or sanitizer.
    }
  }
  return undefined;
}

function diagnoseInvalidJson(raw: string): string {
  const base = 'AI 未返回合法的 JSON 对象，原配置未写入。';
  const cleaned = raw.replace(/^\uFEFF/, '').replace(/<think(?:ing)?>[\s\S]*?<\/think(?:ing)?>/gi, '').trim();
  if (!cleaned) return base + '（模型返回内容为空，请重试编译）';
  try {
    const parsed: unknown = JSON.parse(cleaned);
    if (Array.isArray(parsed)) return base + '（模型返回了 JSON 数组而非对象，请重试编译）';
  } catch {
    // Inspect truncation / brace balance below.
  }
  let inString = false;
  let escaped = false;
  let openBraces = 0;
  let closeBraces = 0;
  for (const ch of cleaned) {
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') inString = true;
    else if (ch === '{') openBraces++;
    else if (ch === '}') closeBraces++;
  }
  if (openBraces > 0 && (inString || openBraces > closeBraces)) {
    return base + '（疑似输出过长被截断，缺少闭合引号或括号；请在「设置 → API供应商」调大最大输出 Token 或点击重试）';
  }
  return base + '（请在右侧对话查看模型原文，或再次点击「编译为可执行配置」重试）';
}

export function unwrapFence(text: string, documentId: string): string {
  if (!documentId.toLowerCase().endsWith('.json')) return text;
  const stripped = text.replace(/^\uFEFF/, '').replace(/<think(?:ing)?>[\s\S]*?<\/think(?:ing)?>/gi, '').trim();
  if (!stripped) return text;

  try {
    JSON.parse(stripped);
    return stripped;
  } catch {
    // Continue to fence / trailing-comma / balanced-brace extraction.
  }

  const repairedDirect = parseJsonObjectCandidate(stripped);
  if (repairedDirect !== undefined) return repairedDirect;

  const fencePattern = /\x60{3}(?:jsonc?)?[ \t]*\r?\n?([\s\S]*?)\x60{3}/gi;
  let bestObject: string | undefined;
  let firstFenceBody: string | undefined;
  for (const match of stripped.matchAll(fencePattern)) {
    const body = match[1].trim();
    if (firstFenceBody === undefined && body) firstFenceBody = body;
    const valid = parseJsonObjectCandidate(body);
    if (valid !== undefined && (bestObject === undefined || valid.length > bestObject.length)) {
      bestObject = valid;
    }
  }
  if (bestObject !== undefined) return bestObject;

  if (!stripped.startsWith('[')) {
    let inString = false;
    let escaped = false;
    let depth = 0;
    let start = -1;
    for (let i = 0; i < stripped.length; i++) {
      const ch = stripped[i];
      if (inString) {
        if (escaped) escaped = false;
        else if (ch === '\\') escaped = true;
        else if (ch === '"') inString = false;
        continue;
      }
      if (ch === '"') {
        inString = true;
        continue;
      }
      if (ch === '{') {
        if (depth === 0) start = i;
        depth++;
      } else if (ch === '}' && depth > 0) {
        depth--;
        if (depth === 0 && start >= 0) {
          const valid = parseJsonObjectCandidate(stripped.slice(start, i + 1));
          if (valid !== undefined && (bestObject === undefined || valid.length > bestObject.length)) {
            bestObject = valid;
          }
          start = -1;
        }
      }
    }
    if (bestObject !== undefined) return bestObject;
  }

  return firstFenceBody ?? stripped;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

export function mergeOrGuardProjectJson(
  currentContent: string,
  incomingText: string,
): {ok: true; text: string; notice?: string} | {ok: false; error: string} {
  let incomingParsed: unknown;
  try {
    incomingParsed = JSON.parse(incomingText);
  } catch {
    return {ok: false, error: diagnoseInvalidJson(incomingText)};
  }
  if (!isPlainObject(incomingParsed)) {
    return {ok: false, error: diagnoseInvalidJson(incomingText)};
  }

  let currentParsed: unknown;
  const trimmedCurrent = currentContent.trim();
  try {
    currentParsed = JSON.parse(currentContent);
  } catch {
    if (trimmedCurrent.length > 0) {
      const incomingLooksComplete = typeof incomingParsed.project_id === 'string'
        && incomingParsed.project_id.trim().length > 0
        && Array.isArray(incomingParsed.sequences)
        && incomingParsed.sequences.length > 0;
      if (!incomingLooksComplete) {
        return {
          ok: false,
          error: '当前源码框中的 project.json 存在语法错误，且 AI 返回内容不是完整工程配置，已阻止覆盖以免丢失手改内容；请先修复源码语法后再采纳。',
        };
      }
    }
    return {ok: true, text: incomingText};
  }
  if (!isPlainObject(currentParsed)) {
    return {ok: true, text: incomingText};
  }

  const currentPid = typeof currentParsed.project_id === 'string' ? currentParsed.project_id.trim() : '';
  const currentSeqCount = Array.isArray(currentParsed.sequences) ? currentParsed.sequences.length : 0;
  const currentImgCount = Array.isArray(currentParsed.image_assets) ? currentParsed.image_assets.length : 0;
  const currentHasFullStructure = Boolean(currentPid) || currentSeqCount > 0;

  const incomingPid = typeof incomingParsed.project_id === 'string' ? incomingParsed.project_id.trim() : '';
  const incomingHasSequencesArray = Array.isArray(incomingParsed.sequences);
  const incomingSeqCount = incomingHasSequencesArray ? (incomingParsed.sequences as unknown[]).length : 0;
  const incomingImgCount = Array.isArray(incomingParsed.image_assets) ? incomingParsed.image_assets.length : 0;

  if (!currentHasFullStructure) {
    return {ok: true, text: incomingText};
  }

  if (currentSeqCount > 0 && incomingHasSequencesArray && incomingSeqCount === 0) {
    return {
      ok: false,
      error: '检测到 AI 返回的 project.json 中 sequences 为空数组，已阻止整份覆盖以免清空现有分镜与资产数据。',
    };
  }

  if (currentSeqCount > 0 && incomingPid && !incomingHasSequencesArray) {
    return {
      ok: false,
      error: '检测到 AI 返回的 JSON 仅含顶层字段、缺少完整 sequences 分镜列表，已阻止覆盖原 project.json。',
    };
  }

  if (currentImgCount > 0 && incomingSeqCount > 0 && Array.isArray(incomingParsed.image_assets) && incomingImgCount === 0) {
    return {
      ok: false,
      error: '检测到 AI 返回的 project.json 清空了原有 image_assets 资产列表，已阻止整份覆盖。',
    };
  }

  if (currentPid && incomingPid && currentPid !== incomingPid && incomingSeqCount === 0) {
    return {
      ok: false,
      error: `检测到 AI 返回的 project_id（${incomingPid}）与当前项目（${currentPid}）不一致且缺少分镜，已阻止覆盖。`,
    };
  }

  const incomingHasFullStructure = currentSeqCount > 0
    ? (incomingSeqCount > 0 && (!currentPid || !incomingPid || incomingPid === currentPid))
    : (Boolean(incomingPid) || incomingHasSequencesArray);

  if (incomingHasFullStructure) {
    return {ok: true, text: incomingText};
  }

  // Incoming looks like a partial fragment (e.g. a single repaired voice/image/sequence item).
  const itemId = typeof incomingParsed.id === 'string' ? incomingParsed.id.trim() : '';
  if (itemId) {
    for (const listKey of ['voice_assets', 'image_assets', 'sequences'] as const) {
      const list = currentParsed[listKey];
      if (!Array.isArray(list)) continue;
      const idx = list.findIndex(entry => isPlainObject(entry) && entry.id === itemId);
      if (idx >= 0) {
        const nextList = [...list];
        nextList[idx] = {...(list[idx] as Record<string, unknown>), ...incomingParsed};
        const merged = {...currentParsed, [listKey]: nextList};
        return {
          ok: true,
          text: JSON.stringify(merged, null, 2),
          notice: `检测到 AI 仅返回局部片段（${itemId}），已自动合并到完整 project.json，原分镜与配置均已完整保留。`,
        };
      }
    }
    const looksLikeVoice = 'instruct' in incomingParsed || 'voice_design_prompt' in incomingParsed || 'sample_text' in incomingParsed;
    if (looksLikeVoice) {
      const existingVoices = Array.isArray(currentParsed.voice_assets) ? currentParsed.voice_assets : [];
      const merged = {...currentParsed, voice_assets: [...existingVoices, incomingParsed]};
      return {
        ok: true,
        text: JSON.stringify(merged, null, 2),
        notice: `检测到 AI 仅返回局部音色片段（${itemId}），已自动补入完整 project.json 的 voice_assets，原分镜与配置均已完整保留。`,
      };
    }
  }

  return {
    ok: false,
    error: '检测到 AI 仅返回局部 JSON 片段（缺少 project_id 与 sequences），已拦截覆盖以防丢失原配置；请点击「让 AI 修复当前校验错误」要求输出完整 project.json。',
  };
}

export default memo(function DocumentWorkbenchSurface({
  model, drafts, onDraftChange, draftPrefix, manifestVersion, onSave, onLoadDocument, role, onAssist, onParseAttachments, onValidate, onOpenBindings, parameters,
  assistModels, defaultAssistModel, sessionKey,
}: {
  sessionKey?: string;
  model: DocumentWorkbenchModel;
  drafts?: Readonly<Record<string, string>>;
  onDraftChange?: (docId: string, next: string | undefined, expected?: string) => void;
  draftPrefix?: string;
  manifestVersion: number;
  onSave: (action: StudioAction) => Promise<void>;
  onLoadDocument?: (url: string) => Promise<string>;
  role?: StudioRole;
  onAssist?: (prompt: string, context: StudioAssistContext) => Promise<StudioAssistReply>;
  onParseAttachments?: (files: File[]) => Promise<ParsedStudioAttachmentResult>;
  onValidate?: () => void | Promise<void>;
  onOpenBindings?: () => void;
  parameters?: ReactNode;
  assistModels?: string[];
  defaultAssistModel?: string;
}) {
  const storeDrafts = useStudioDraftStore(useShallow(state => {
    if (drafts !== undefined || draftPrefix === undefined) return {};
    return Object.fromEntries(model.documents
      .filter(({id}) => Object.hasOwn(state.drafts, draftPrefix + id))
      .map(({id}) => [id, state.drafts[draftPrefix + id]] as const));
  }));
  const effectiveDrafts = drafts ?? storeDrafts;
  const applyDraftChange = (id: string, next: string | undefined, expected?: string) => {
    if (onDraftChange) onDraftChange(id, next, expected);
    else if (draftPrefix) useStudioDraftStore.getState().setDraft(draftPrefix + id, next, expected);
  };

  const [selected, setSelected] = useState('');
  const [selectedAssistModel, setSelectedAssistModel] = useState('');
  const [advancedMenuOpen, setAdvancedMenuOpen] = useState(false);
  const [assistCollapsed, setAssistCollapsed] = useState(false);
  const [leftRatio, setLeftRatio] = useState<number | null>(null);
  const splitColumns = Boolean(role) && !assistCollapsed;
  const workbenchRef = useRef<HTMLElement>(null);
  const [assistComposerRatio, setAssistComposerRatio] = useState<number | null>(null);
  const [paramRatio, setParamRatio] = useState<number | null>(null);
  const [sourceDocument, setSourceDocument] = useState<string>();
  const [loaded, setLoaded] = useState<{version: number; bodies: Record<string, string>}>();
  const [optimisticSaved, setOptimisticSaved] = useState<{version: number; bodies: Record<string, string>}>();
  const [savingDocument, setSavingDocument] = useState<string>();
  const [readFailure, setReadFailure] = useState<{key: string; message: string}>();
  const [readAttempt, setReadAttempt] = useState(0);
  const [promptInput, setPromptInput] = useState(() => sessionKey ? (useStudioDraftStore.getState().assistSessions[sessionKey]?.prompt ?? '') : '');
  const storedSession = useStudioDraftStore(state => sessionKey ? state.assistSessions[sessionKey] : undefined);
  const storedPrompt = storedSession?.prompt;
  const lastSyncedPrompt = useRef({sessionKey, value: storedPrompt});
  const pendingPrompt = useRef<ReturnType<typeof debounceAssistPrompt> | undefined>(undefined);
  const changePrompt = (value: string, immediate = false) => {
    pendingPrompt.current?.cancel();
    setPromptInput(value);
    if (!sessionKey) return;
    const expected = useStudioDraftStore.getState().assistSessions[sessionKey]?.prompt;
    const persist = () => {
      const store = useStudioDraftStore.getState();
      if (store.assistSessions[sessionKey]?.prompt !== expected) return;
      lastSyncedPrompt.current = {sessionKey, value};
      store.setAssistPrompt(sessionKey, value);
    };
    if (immediate) {
      persist();
      return;
    }
    pendingPrompt.current = debounceAssistPrompt(sessionKey, persist, () => setPromptInput(''));
  };
  const [attachments, setAttachments] = useState<ParsedStudioAttachment[]>([]);
  const [uploadingAttachments, setUploadingAttachments] = useState(false);
  const [attachmentNotice, setAttachmentNotice] = useState('');
  const [adoptBackup, setAdoptBackup] = useState<{docId: string; sessionKey?: string; content: string; autoSaved: boolean} | null>(null);
  const [adoptNotice, setAdoptNotice] = useState('');
  const [compileNotice, setCompileNotice] = useState('');
  const [elapsedSec, setElapsedSec] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [localTurns, setTurns] = useState<ConversationTurn[]>([]);
  const turns = sessionKey ? storedSession?.turns ?? EMPTY_ASSIST_SESSION.turns : localTurns;
  const [localError, setLocalError] = useState('');
  const error = sessionKey ? storedSession?.error ?? '' : localError;
  const setError = (value: string) => sessionKey
    ? useStudioDraftStore.getState().setAssistError(sessionKey, value) : setLocalError(value);
  const [localBusy, setBusy] = useState(false);
  const [localCompiling, setCompiling] = useState(false);
  const busy = sessionKey ? storedSession?.busy ?? false : localBusy;
  const compiling = localCompiling || Boolean(storedSession?.busy && storedSession.turns.at(-1)?.kind === 'compile');
  const mounted = useRef(false);
  const currentManifestVersion = useRef(manifestVersion);
  const messageList = useRef<HTMLDivElement>(null);
  const assistBodyRef = useRef<HTMLDivElement>(null);
  const editorCardRef = useRef<HTMLElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const nextTurnId = useRef(0);
  const activeAssist = useRef(false);
  const activeController = useRef<AbortController | null>(null);
  const userCancelled = useRef(false);
  const conversationVersion = useRef(0);
  const saving = savingDocument !== undefined;
  const isAdvancedDocument = (item: DocumentItem) => {
    const lower = item.id.toLowerCase();
    return lower.endsWith('.json') || lower.includes('handoff');
  };
  const sourceDocuments = model.documents.filter(item => !item.id.toLowerCase().endsWith('.json'));
  const primaryDocuments = model.documents.filter(item => !isAdvancedDocument(item));
  const advancedDocuments = primaryDocuments.length > 0 ? model.documents.filter(isAdvancedDocument) : [];
  const visiblePrimaryDocs = primaryDocuments.length > 0 ? primaryDocuments : model.documents;
  const firstEditableSource = sourceDocuments.find(item => item.saveAction);
  const configDocument = model.documents.find(item => item.id === PROJECT_CONFIG && item.saveAction);
  const canCompile = Boolean(configDocument && firstEditableSource && onAssist);
  const document = model.documents.find(item => item.id === selected)
    || firstEditableSource || sourceDocuments[0] || model.documents[0];
  const viewingAdvancedDoc = Boolean(document && advancedDocuments.some(item => item.id === document.id));
  const documentId = document?.id;
  const editable = Boolean(document?.saveAction);
  const draftOf = (id: string) => Object.hasOwn(effectiveDrafts, id) ? effectiveDrafts[id] : undefined;
  const draft = documentId !== undefined ? draftOf(documentId) : undefined;
  const bodyKey = (url: string) => manifestVersion + '::' + url;
  const baselineOf = (item: DocumentItem) =>
    (optimisticSaved?.version === manifestVersion ? optimisticSaved.bodies[item.id] : undefined)
    ?? item.body ?? (item.url ? loaded?.bodies[bodyKey(item.url)] : undefined);
  const baselineBody = document && baselineOf(document);
  const fullBodyUrl = baselineBody === undefined ? document?.url : undefined;
  const fullBodyKey = fullBodyUrl ? bodyKey(fullBodyUrl) : undefined;
  const content = draft ?? baselineBody;
  const dirty = draft !== undefined && draft !== baselineBody;
  const sourceMode = editable && (dirty || sourceDocument === documentId);
  const currentReadFailure = fullBodyKey && readFailure?.key === fullBodyKey ? readFailure.message : undefined;
  const assistErrors = (model.diagnostics || []).filter(item => item.severity === 'error').slice(0, 40).map(item => item.message);
  const assistBusy = busy || compiling || uploadingAttachments || Boolean(editable && fullBodyUrl && onLoadDocument && draft === undefined);
  const totalAttachmentChars = attachments.reduce((sum, item) => sum + (item.kind === 'image' ? 0 : item.content.length), 0);
  const imageAttachmentCount = attachments.filter(item => item.kind === 'image').length;

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const input = folderInputRef.current;
    if (input) {
      input.setAttribute('webkitdirectory', '');
      input.setAttribute('directory', '');
    }
  }, [role, onAssist, assistCollapsed]);

  useEffect(() => {
    currentManifestVersion.current = manifestVersion;
  }, [manifestVersion]);

  useEffect(() => () => pendingPrompt.current?.flush(), [sessionKey]);

  useEffect(() => {
    if (lastSyncedPrompt.current.sessionKey === sessionKey && lastSyncedPrompt.current.value === storedPrompt) return;
    pendingPrompt.current?.cancel();
    lastSyncedPrompt.current = {sessionKey, value: storedPrompt};
    setPromptInput(storedPrompt ?? '');
  }, [sessionKey, storedPrompt]);

  const currentSessionKeyRef = useRef(sessionKey);
  useEffect(() => {
    currentSessionKeyRef.current = sessionKey;
    setAdoptBackup(null);
    setAdoptNotice('');
    setAttachments([]);
    setAttachmentNotice('');
  }, [sessionKey]);

  useEffect(() => {
    const list = messageList.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [turns, busy, compiling]);

  useEffect(() => {
    if (!busy && !compiling) {
      setElapsedSec(0);
      return;
    }
    setElapsedSec(0);
    const timer = window.setInterval(() => setElapsedSec(sec => sec + 1), 1000);
    return () => window.clearInterval(timer);
  }, [busy, compiling]);

  useEffect(() => {
    if (!editable || !fullBodyUrl || !fullBodyKey || !onLoadDocument) return;
    let current = true;
    setReadFailure(undefined);
    onLoadDocument(fullBodyUrl).then(value => {
      if (current) setLoaded(previous => ({
        version: manifestVersion,
        bodies: {...(previous?.version === manifestVersion ? previous.bodies : {}), [fullBodyKey]: value},
      }));
    }).catch(reason => {
      if (current) setReadFailure({key: fullBodyKey, message: reason instanceof Error ? reason.message : '读取文档失败'});
    });
    return () => { current = false; };
  }, [editable, fullBodyUrl, fullBodyKey, manifestVersion, onLoadDocument, readAttempt]);

  const changeDraft = (id: string, value: string) =>
    applyDraftChange(id, value === baselineBody && id !== savingDocument ? undefined : value);

  const save = async (target: DocumentItem, body: string) => {
    if (!target.saveAction || saving) return false;
    const {id, saveAction, url} = target;
    setSavingDocument(id);
    setError('');
    try {
      await onSave({...saveAction, params: {...saveAction.params, content: body}});
      setOptimisticSaved(previous => ({
        version: manifestVersion,
        bodies: {...(previous?.version === manifestVersion ? previous.bodies : {}), [id]: body},
      }));
      if (url) setLoaded(previous => ({
        version: manifestVersion,
        bodies: {...(previous?.version === manifestVersion ? previous.bodies : {}), [bodyKey(url)]: body},
      }));
      applyDraftChange(id, undefined, body);
      return true;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存文档失败');
      return false;
    }
    finally { setSavingDocument(undefined); }
  };

  const saveAndRevalidate = async (target: DocumentItem, body: string) => {
    const saved = await save(target, body);
    if (!saved || !mounted.current || (target.id !== PROJECT_CONFIG && !assistErrors.length)) return;
    try {
      await onValidate?.();
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : '检查文档失败');
    }
  };

  const adopt = (turn: ConversationTurn, append: boolean, saveNow = false) => {
    if (!document?.saveAction || turn.documentId !== document.id || turn.invalidConfiguration ||
      content === undefined || !turn.reply || compiling || (saveNow && saving)) return;
    const id = document.id;
    let text = unwrapFence(turn.reply, id);
    let notice = '';
    if (!append && id === PROJECT_CONFIG) {
      const guarded = mergeOrGuardProjectJson(content, text);
      if (!guarded.ok) {
        setError(guarded.error);
        return;
      }
      text = guarded.text;
      notice = guarded.notice || '';
    }
    const separator = content.endsWith('\n\n') ? '' : content.endsWith('\n') ? '\n' : '\n\n';
    const nextContent = append && content ? content + separator + text : text;
    setAdoptBackup({docId: id, sessionKey, content, autoSaved: saveNow});
    setAdoptNotice(notice);
    setError('');
    setSourceDocument(id);
    changeDraft(id, nextContent);
    if (saveNow) void saveAndRevalidate(document, nextContent);
  };

  const undoLastAdopt = () => {
    if (!adoptBackup || !document || document.id !== adoptBackup.docId || adoptBackup.sessionKey !== sessionKey || saving || compiling) return;
    const snapshot = adoptBackup;
    setAdoptBackup(null);
    setAdoptNotice('已撤销上次采纳并恢复原文档内容。');
    setError('');
    setSourceDocument(snapshot.docId);
    changeDraft(snapshot.docId, snapshot.content);
    if (snapshot.autoSaved && document.saveAction) {
      void saveAndRevalidate(document, snapshot.content);
    }
  };

  const addTurn = (request: string, target?: DocumentItem, kind: ConversationTurn['kind'] = 'discussion', turnAttachments?: TurnAttachmentSummary[]) => {
    const id = ++nextTurnId.current;
    setTurns(previous => [...previous, {
      id, kind, request, documentId: target?.id, documentTitle: target?.title,
      ...(turnAttachments?.length ? {attachments: turnAttachments} : {}),
    }]);
    return id;
  };

  const finishTurn = (
    id: number, reply: string, invalidConfiguration = false,
    extra?: {toolEvents?: StudioAssistToolEvent[]; writtenDocuments?: string[]},
  ) => {
    setTurns(previous => previous.map(turn => turn.id === id
      ? {...turn, reply, invalidConfiguration, ...(extra?.toolEvents?.length ? {toolEvents: extra.toolEvents} : {}), ...(extra?.writtenDocuments?.length ? {writtenDocuments: extra.writtenDocuments} : {})}
      : turn));
  };

  const failTurn = (id: number, errorMessage: string) => {
    setTurns(previous => previous.map(turn => turn.id === id ? {...turn, error: errorMessage} : turn));
  };

  const cancelActiveAssist = () => {
    userCancelled.current = true;
    activeController.current?.abort(new DOMException('用户取消', 'AbortError'));
  };

  const loadFiles = async (rawFiles: File[]) => {
    if (!rawFiles.length || assistBusy) return;
    setError('');
    setAttachmentNotice('');

    const notices: string[] = [];
    const existingNames = new Set(attachments.map(item => item.name));
    let newSlotBudget = MAX_ATTACHMENTS - attachments.length;
    const selectedFiles: File[] = [];
    let droppedForCount = 0;
    for (const file of rawFiles) {
      const displayName = attachmentDisplayName(file);
      if (existingNames.has(displayName)) {
        selectedFiles.push(file);
      } else if (newSlotBudget > 0) {
        selectedFiles.push(file);
        newSlotBudget -= 1;
      } else {
        droppedForCount += 1;
      }
    }
    if (!selectedFiles.length) {
      setError(`最多只能附加 ${MAX_ATTACHMENTS} 个文件，请先移除部分附件再加载。`);
      return;
    }
    if (droppedForCount > 0) {
      notices.push(`超出 ${MAX_ATTACHMENTS} 个附件上限，已忽略其余 ${droppedForCount} 个文件`);
    }

    setUploadingAttachments(true);
    try {
      const parser = onParseAttachments ?? fallbackParseFiles;
      const result = await parser(selectedFiles);
      if (!mounted.current) return;

      const merged = [...attachments];
      let overflowChars = 0;
      let overflowImages = 0;
      for (const parsed of result.attachments) {
        const existingIndex = merged.findIndex(item => item.name === parsed.name);
        if (parsed.kind === 'image') {
          const currentImages = merged.filter((item, idx) => idx !== existingIndex && item.kind === 'image').length;
          if (currentImages + 1 > MAX_IMAGE_ATTACHMENTS) {
            overflowImages += 1;
            continue;
          }
        } else {
          const currentTotal = merged.reduce((sum, item, idx) =>
            idx === existingIndex || item.kind === 'image' ? sum : sum + item.content.length, 0);
          if (currentTotal + parsed.content.length > MAX_ATTACHMENT_TOTAL_CHARS) {
            overflowChars += 1;
            continue;
          }
        }
        if (existingIndex >= 0) {
          merged[existingIndex] = parsed;
        } else if (merged.length < MAX_ATTACHMENTS) {
          merged.push(parsed);
        }
      }

      const overflowErrors: string[] = [];
      if (overflowImages > 0) {
        overflowErrors.push(`有 ${overflowImages} 张图片超出单次 ${MAX_IMAGE_ATTACHMENTS} 张上限未能加入`);
      }
      if (overflowChars > 0) {
        overflowErrors.push(`有 ${overflowChars} 个文本附件超出总字数上限（${MAX_ATTACHMENT_TOTAL_CHARS.toLocaleString()} 字）未能加入`);
      }
      if (overflowErrors.length > 0) {
        setError(overflowErrors.join('；') + '，请精简或分批发送。');
      }
      setAttachments(merged);

      if (result.skipped.length > 0) {
        const preview = result.skipped.slice(0, 2).map(item => `${item.name}（${item.reason}）`).join('；');
        const extra = result.skipped.length > 2 ? ` 等 ${result.skipped.length} 个文件` : '';
        notices.push(`已跳过：${preview}${extra}`);
      }
      if (notices.length > 0) {
        setAttachmentNotice(notices.join('；'));
      }
    } catch (reason) {
      if (mounted.current) {
        setError(reason instanceof Error ? reason.message : '加载附件失败');
      }
    } finally {
      if (mounted.current) setUploadingAttachments(false);
    }
  };

  const handleDragEnter = (event: DragEvent<HTMLFormElement>) => {
    if (!Array.from(event.dataTransfer.types || []).includes('Files')) return;
    event.preventDefault();
    event.stopPropagation();
    dragDepth.current += 1;
    setDragging(true);
  };

  const handleDragOver = (event: DragEvent<HTMLFormElement>) => {
    if (!Array.from(event.dataTransfer.types || []).includes('Files')) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = 'copy';
  };

  const handleDragLeave = (event: DragEvent<HTMLFormElement>) => {
    if (!Array.from(event.dataTransfer.types || []).includes('Files')) return;
    event.preventDefault();
    event.stopPropagation();
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLFormElement>) => {
    event.preventDefault();
    event.stopPropagation();
    dragDepth.current = 0;
    setDragging(false);
    if (assistBusy) return;
    void collectDroppedFiles(event.dataTransfer)
      .then(({files}) => {
        if (mounted.current && files.length > 0) {
          void loadFiles(files);
        }
      })
      .catch(reason => {
        if (mounted.current) setError(reason instanceof Error ? reason.message : '读取拖入文件失败');
      });
  };

  const handlePaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    if (assistBusy) return;
    const files = Array.from(event.clipboardData?.files || []);
    if (!files.length) return;
    event.preventDefault();
    void loadFiles(files);
  };

  const assist = async (
    requestedPrompt: string,
    pendingAttachments: ParsedStudioAttachment[] = [],
    extraContext?: Partial<StudioAssistContext>,
  ) => {
    const trimmed = requestedPrompt.trim();
    const request = trimmed || (pendingAttachments.length > 0 ? ATTACHMENT_DEFAULT_INSTRUCTION : '');
    if (!onAssist || assistBusy || activeAssist.current || !request) return;
    setCompileNotice('');
    userCancelled.current = false;
    const controller = new AbortController();
    activeController.current = controller;
    if (sessionKey) {
      const modelChoice = selectedAssistModel.trim();
      const assistBody = content ?? document?.preview;
      const context: StudioAssistContext = attachAssistSignal({
        document_id: documentId,
        document_content: assistBody && assistBody.length > 32000 ? Array.from(assistBody).slice(0, 32000).join('') : assistBody,
        diagnostics: assistErrors,
        ...(pendingAttachments.length ? {attachments: toAssistAttachments(pendingAttachments)} : {}),
        ...(modelChoice && modelChoice !== (defaultAssistModel || '').trim() ? {model: modelChoice} : {}),
        ...extraContext,
      }, controller.signal);
      try {
        await useStudioDraftStore.getState().runAssistTurn(sessionKey, {
          kind: 'discussion', request, documentId, documentTitle: document?.title,
          attachments: toTurnSummaries(pendingAttachments),
        }, async () => {
          try {
            return await onAssist(promptWithHistory(request, documentId, turns), context);
          } catch (reason) {
            throw new Error(friendlyAssistError(reason, userCancelled.current));
          }
        });
      } finally {
        if (activeController.current === controller) activeController.current = null;
        userCancelled.current = false;
      }
      return;
    }
    activeAssist.current = true;
    const version = conversationVersion.current;
    const turn = addTurn(request, document, 'discussion', toTurnSummaries(pendingAttachments));
    setBusy(true);
    setError('');
    const assistBody = content ?? document?.preview;
    const documentContent = assistBody && assistBody.length > 32000
      ? Array.from(assistBody).slice(0, 32000).join('') : assistBody;
    const modelChoice = selectedAssistModel.trim();
    const context: StudioAssistContext = attachAssistSignal({
      document_id: documentId,
      document_content: documentContent,
      diagnostics: assistErrors,
      ...(pendingAttachments.length > 0 ? {attachments: toAssistAttachments(pendingAttachments)} : {}),
      ...(modelChoice && modelChoice !== (defaultAssistModel || '').trim() ? {model: modelChoice} : {}),
      ...extraContext,
    }, controller.signal);
    try {
      const normalized = normalizeAssistReply(await onAssist(promptWithHistory(request, documentId, turns), context));
      if (mounted.current && version === conversationVersion.current) {
        finishTurn(turn, normalized.text, false, {
          toolEvents: normalized.tool_events,
          writtenDocuments: normalized.written_documents,
        });
      }
    }
    catch (reason) {
      if (mounted.current && version === conversationVersion.current) {
        const msg = friendlyAssistError(reason, userCancelled.current);
        failTurn(turn, msg);
        setError(msg);
      }
    }
    finally {
      if (activeController.current === controller) activeController.current = null;
      userCancelled.current = false;
      activeAssist.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const submit = () => {
    if (assistBusy || (!promptInput.trim() && attachments.length === 0)) return;
    const currentAttachments = attachments;
    const currentPrompt = promptInput;
    changePrompt('', true);
    setAttachments([]);
    setAttachmentNotice('');
    void assist(currentPrompt, currentAttachments);
  };

  const repair = () => {
    const isProjectJson = document?.id === PROJECT_CONFIG;
    const summary = (isProjectJson
      ? '请修复当前 project.json 的校验错误，必须保留原有全部字段（project_id、defaults、image_assets、voice_assets、sequences 等所有分镜），仅输出修正后的完整 project.json 纯 JSON 对象（严禁只输出单个片段）。\n'
      : '请修复当前文档的校验错误，保留原有全部结构与内容，并输出修正后的完整文档（严禁只输出局部片段）。\n')
      + assistErrors.map(message => '- ' + message).join('\n').slice(0, 15000);
    const fullBody = content ?? document?.preview;
    const extra = isProjectJson && fullBody && fullBody.length > 16000
      ? {compile_context: `project.json 完整原文\n${fullBody}`}
      : undefined;
    changePrompt('', true);
    void assist(summary, [], extra);
  };

  const compile = async () => {
    if (!configDocument || !firstEditableSource || !onAssist || busy || compiling || saving || uploadingAttachments || activeAssist.current) return;
    pendingPrompt.current?.flush();
    const startedSessionKey = sessionKey;
    setCompiling(true);
    setError('');
    setCompileNotice('');
    userCancelled.current = false;
    const controller = new AbortController();
    activeController.current = controller;
    const clearStoryboardCache = () => {
      const sbDoc = model.documents.find(item => item.id === STORYBOARD_DOC);
      if (!sbDoc) return undefined;
      applyDraftChange(STORYBOARD_DOC, undefined);
      setOptimisticSaved(previous => {
        if (!previous?.bodies[STORYBOARD_DOC]) return previous;
        const bodies = {...previous.bodies};
        delete bodies[STORYBOARD_DOC];
        return {...previous, bodies};
      });
      if (sbDoc.url) {
        const key = bodyKey(sbDoc.url);
        setLoaded(previous => {
          if (!previous?.bodies[key]) return previous;
          const bodies = {...previous.bodies};
          delete bodies[key];
          return {...previous, bodies};
        });
      }
      return sbDoc;
    };
    const readContent = async (item: DocumentItem) => {
      const body = draftOf(item.id) ?? baselineOf(item);
      if (body !== undefined) return body;
      if (!item.url) return '';
      if (!onLoadDocument) throw new Error('无法读取文档：' + item.title);
      return onLoadDocument(item.url);
    };
    if (sessionKey) {
      const pendingAttachments = attachments;
      let latestMeta: StudioAssistResponse | undefined;
      try {
        const result = await useStudioDraftStore.getState().runAssistTurn(sessionKey, {
          kind: 'compile', request: COMPILE_INSTRUCTION, documentId: PROJECT_CONFIG,
          documentTitle: configDocument.title, attachments: toTurnSummaries(pendingAttachments),
        }, async () => {
          const [sources, originalConfig] = await Promise.all([
            Promise.all(sourceDocuments.map(async item => {
              const body = await readContent(item);
              return item.title + '（' + item.id + '）\n' + (body.length > 12000 ? Array.from(body).slice(0, 12000).join('') : body);
            })), readContent(configDocument),
          ]);
          const discussion = compileDiscussion(turns);
          const configSource = PROJECT_CONFIG + (draftOf(PROJECT_CONFIG) === undefined ? ' 原文\n' : ' 草稿\n') + originalConfig;
          const modelChoice = selectedAssistModel.trim();
          if (mounted.current && currentSessionKeyRef.current === startedSessionKey) {
            setAttachments([]);
            setAttachmentNotice('');
          }
          try {
            const raw = await onAssist(COMPILE_INSTRUCTION, attachAssistSignal({
              document_id: PROJECT_CONFIG, diagnostics: assistErrors,
              compile_context: [...sources, configSource, ...(discussion ? [discussion] : [])].join('\n\n'),
              ...(pendingAttachments.length ? {attachments: toAssistAttachments(pendingAttachments)} : {}),
              ...(modelChoice && modelChoice !== (defaultAssistModel || '').trim() ? {model: modelChoice} : {}),
            }, controller.signal));
            latestMeta = normalizeAssistReply(raw);
            return latestMeta;
          } catch (reason) {
            throw new Error(friendlyAssistError(reason, userCancelled.current));
          }
        }, {validateReply: raw => {
          try {
            const parsed: unknown = JSON.parse(unwrapFence(raw, PROJECT_CONFIG));
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error();
          } catch {
            return {invalidConfiguration: true, error: diagnoseInvalidJson(raw)};
          }
        }});
        if (!result.ok || result.reply === undefined || !mounted.current || currentManifestVersion.current !== manifestVersion || currentSessionKeyRef.current !== startedSessionKey) return;
        const existingConfigText = draftOf(PROJECT_CONFIG) ?? baselineOf(configDocument) ?? '';
        const guarded = mergeOrGuardProjectJson(existingConfigText, unwrapFence(result.reply, PROJECT_CONFIG));
        if (!guarded.ok) {
          setError(guarded.error);
          return;
        }
        const text = guarded.text;
        setSelected(PROJECT_CONFIG);
        setSourceDocument(PROJECT_CONFIG);
        applyDraftChange(PROJECT_CONFIG, text);
        if (await save(configDocument, text) && mounted.current) {
          const sbDoc = clearStoryboardCache();
          await onValidate?.();
          if (sbDoc && latestMeta?.validation_passed !== false && !(latestMeta?.validation_errors?.length)) {
            setSelected(STORYBOARD_DOC);
            setSourceDocument(undefined);
            setCompileNotice('已编译 project.json 并同步生成「分镜与提示词全稿」。');
          } else {
            setCompileNotice('已编译并保存 project.json，请在上方查看校验结果。');
          }
        }
      } catch (reason) {
        if (mounted.current) setError(friendlyAssistError(reason, userCancelled.current));
      } finally {
        if (activeController.current === controller) activeController.current = null;
        userCancelled.current = false;
        if (mounted.current) setCompiling(false);
      }
      return;
    }
    let turn: number | undefined;
    try {
      const [sources, originalConfig] = await Promise.all([
        Promise.all(sourceDocuments.map(async item => {
          const body = await readContent(item);
          const excerpt = body.length > 12000 ? Array.from(body).slice(0, 12000).join('') : body;
          return item.title + '（' + item.id + '）\n' + excerpt;
        })),
        readContent(configDocument),
      ]);
      if (!mounted.current || currentManifestVersion.current !== manifestVersion) return;
      const discussion = compileDiscussion(turns);
      const configSource = PROJECT_CONFIG + (draftOf(PROJECT_CONFIG) === undefined ? ' 原文\n' : ' 草稿\n') + originalConfig;
      const compileContext = [...sources, configSource, ...(discussion ? [discussion] : [])].join('\n\n');
      const pendingAttachments = attachments;
      setAttachments([]);
      setAttachmentNotice('');
      turn = addTurn(COMPILE_INSTRUCTION, configDocument, 'compile', toTurnSummaries(pendingAttachments));
      const modelChoice = selectedAssistModel.trim();
      const replyMeta = normalizeAssistReply(await onAssist(COMPILE_INSTRUCTION, attachAssistSignal({
        document_id: PROJECT_CONFIG,
        diagnostics: assistErrors,
        compile_context: compileContext,
        ...(pendingAttachments.length > 0 ? {attachments: toAssistAttachments(pendingAttachments)} : {}),
        ...(modelChoice && modelChoice !== (defaultAssistModel || '').trim() ? {model: modelChoice} : {}),
      }, controller.signal)));
      const raw = replyMeta.text;
      if (!mounted.current || currentManifestVersion.current !== manifestVersion) return;
      const text = unwrapFence(raw, PROJECT_CONFIG);
      const guarded = mergeOrGuardProjectJson(originalConfig, text);
      if (!guarded.ok) {
        finishTurn(turn, raw, true);
        setError(guarded.error);
        return;
      }
      finishTurn(turn, raw);
      setSelected(PROJECT_CONFIG);
      setSourceDocument(PROJECT_CONFIG);
      applyDraftChange(PROJECT_CONFIG, guarded.text);
      if (await save(configDocument, guarded.text) && mounted.current) {
        const sbDoc = clearStoryboardCache();
        await onValidate?.();
        if (sbDoc && replyMeta.validation_passed !== false && !(replyMeta.validation_errors?.length)) {
          setSelected(STORYBOARD_DOC);
          setSourceDocument(undefined);
          setCompileNotice('已编译 project.json 并同步生成「分镜与提示词全稿」。');
        } else {
          setCompileNotice('已编译并保存 project.json，请在上方查看校验结果。');
        }
      }
    } catch (reason) {
      if (mounted.current) {
        const msg = friendlyAssistError(reason, userCancelled.current);
        if (turn !== undefined) failTurn(turn, msg);
        setError(msg);
      }
    } finally {
      if (activeController.current === controller) activeController.current = null;
      userCancelled.current = false;
      if (mounted.current) setCompiling(false);
    }
  };

  return <section aria-label="文档工作台" ref={workbenchRef}
    style={splitColumns && leftRatio !== null ? {'--wb-split-cols': `${leftRatio}% 10px minmax(300px, 1fr)`} as CSSProperties : undefined}
    className={`grid min-w-0 gap-4 xl:min-h-[480px] xl:h-[clamp(480px,calc(100dvh-215px),840px)] xl:shrink-0 xl:grid-rows-[minmax(0,1fr)] xl:overflow-hidden ${splitColumns
      ? 'xl:gap-x-0 xl:[grid-template-columns:var(--wb-split-cols,minmax(0,1.45fr)_10px_minmax(320px,.85fr))]' : ''}`}>
      <section aria-label="文档创作" ref={editorCardRef} className={CARD + ' h-full'} onKeyDown={event => {
        if (!document?.saveAction || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 's' || event.nativeEvent.isComposing) return;
        event.preventDefault();
        if (content !== undefined && dirty && !saving && !compiling) void saveAndRevalidate(document, content);
      }}>
        <header className={CARD_HEAD}>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {visiblePrimaryDocs.length > 0 ? <div className={SEGMENT} role="group" aria-label="文档">
              {visiblePrimaryDocs.map(item => <button type="button" key={item.id} aria-pressed={document?.id === item.id}
                className={MODE_BUTTON + (document?.id === item.id ? ' bg-elevated text-primary' : ' text-text-secondary')}
                onClick={() => { setSelected(item.id); setAdvancedMenuOpen(false); }}>
                {item.title}{item.id === PROJECT_CONFIG && <span className="ml-1 text-[10px] text-text-muted">自动/高级</span>}
              </button>)}
            </div> : <h2 className="flex items-center gap-2 text-sm font-semibold"><FileText size={16}/>文档工作台</h2>}
            {advancedDocuments.length > 0 && <div className="relative">
              <button type="button" aria-expanded={advancedMenuOpen}
                className={CHAT_BUTTON + ` inline-flex items-center gap-1 ${viewingAdvancedDoc ? 'border-primary/40 bg-primary/10 text-primary' : 'text-text-secondary'}`}
                onClick={() => setAdvancedMenuOpen(open => !open)}>
                <span>{viewingAdvancedDoc && document ? document.title : '高级文件'}</span>
                <ChevronDown size={13} aria-hidden="true"/>
              </button>
              {advancedMenuOpen && <div role="menu" aria-label="高级文件"
                className="px-panel absolute left-0 top-full z-30 mt-1.5 min-w-[210px] p-1.5">
                {advancedDocuments.map(item => <button key={item.id} type="button" role="menuitem"
                  className={`flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-hover-bg ${document?.id === item.id ? 'bg-primary/15 font-bold text-primary' : 'text-foreground'}`}
                  onClick={() => { setSelected(item.id); setAdvancedMenuOpen(false); }}>
                  <span className="truncate">{item.title}</span>
                  <span className="shrink-0 font-mono text-[10px] text-text-muted">{item.id}</span>
                </button>)}
              </div>}
            </div>}
            {model.checked && <span className={`rounded-md border px-2 py-0.5 text-[11px] font-medium ${assistErrors.length
              ? 'border-status-failed-border bg-status-failed-bg text-status-failed-fg'
              : model.diagnostics?.length ? 'border-status-processing-border bg-status-processing-bg text-status-processing-fg'
                : 'border-primary/30 bg-primary/10 text-primary'}`}>
              {assistErrors.length ? `${assistErrors.length} 项校验错误` : model.diagnostics?.length ? '校验有提醒' : '✓ 校验通过'}
            </span>}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {editable && <div role="group" aria-label="文档视图" className={SEGMENT}>
              <button type="button" aria-pressed={!sourceMode} disabled={dirty || compiling}
                className={MODE_BUTTON + (!sourceMode ? ' bg-elevated text-primary' : ' text-text-secondary')}
                onClick={() => setSourceDocument(undefined)}>阅览视图</button>
              <button type="button" aria-pressed={sourceMode} disabled={content === undefined || compiling}
                className={MODE_BUTTON + (sourceMode ? ' bg-elevated text-primary' : ' text-text-secondary')}
                onClick={() => setSourceDocument(document.id)}>源码编辑</button>
            </div>}
            {role && onAssist && assistCollapsed && <button type="button" className={CHAT_BUTTON + ' inline-flex items-center gap-1 text-primary'}
              onClick={() => setAssistCollapsed(false)}>
              <PanelRightOpen size={14} aria-hidden="true"/>{role === 'director' ? '呼出导演协助' : '呼出执行协助'}
            </button>}
          </div>
        </header>
        <div className="relative min-h-0 flex-1 space-y-3 overflow-y-auto overflow-x-hidden p-4">
        {compileNotice && <p role="status" className="rounded-lg border border-primary/30 bg-primary/10 px-3 py-2 text-xs text-primary">{compileNotice}</p>}
        {document?.id === STORYBOARD_DOC && canCompile && (content ?? document.preview ?? '').includes(STORYBOARD_PLACEHOLDER) &&
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-status-processing-border bg-status-processing-bg px-3 py-2 text-xs text-status-processing-fg">
            <span>当前「分镜与提示词全稿」尚未从剧本编译生成；点击编译将同步生成分镜全稿与 `project.json`。</span>
            <button type="button" className={CHAT_PRIMARY_BUTTON} disabled={busy || compiling || saving} onClick={() => void compile()}>
              {compiling ? '正在编译…' : '立即编译生成'}
            </button>
          </div>}
        {document && <div className="space-y-2">
          {sourceMode && content !== undefined ? <textarea aria-label={document.title}
            className={CONTROL + ' min-h-[220px] w-full resize-y font-mono text-xs leading-relaxed'} value={content} disabled={compiling}
            onChange={e => changeDraft(document.id, e.target.value)}/> :
            (content ?? document.preview) !== undefined && <StudioDocumentReader id={document.id} title={document.title} text={content ?? document.preview ?? ''}/>}
          {document.saveAction && fullBodyUrl && onLoadDocument && (currentReadFailure
            ? <button className={BUTTON} type="button" onClick={() => {
              setReadFailure(undefined); setReadAttempt(value => value + 1);
            }}>重新读取文档</button>
            : <p role="status" className="text-sm text-text-secondary">正在读取文档全文</p>)}
          {!document.saveAction && fullBodyUrl && fullBodyKey && onLoadDocument && <button className={BUTTON} type="button" onClick={async () => {
            setReadFailure(undefined);
            try {
              const value = await onLoadDocument(fullBodyUrl);
              if (mounted.current && currentManifestVersion.current === manifestVersion) setLoaded(previous => ({
                version: manifestVersion,
                bodies: {...(previous?.version === manifestVersion ? previous.bodies : {}), [fullBodyKey]: value},
              }));
            } catch (reason) {
              if (mounted.current && currentManifestVersion.current === manifestVersion) {
                setReadFailure({key: fullBodyKey, message: reason instanceof Error ? reason.message : '读取文档失败'});
              }
            }
          }}>读取文档</button>}
          {currentReadFailure && <p role="alert" className="text-sm text-status-failed-fg">{currentReadFailure}</p>}
        </div>}
        {!!model.cards?.length && <ul className="grid gap-2 sm:grid-cols-2">{model.cards.map(card => <li key={card.id} className="rounded-lg border border-glass-border bg-surface-inset p-3">
          <h3 className="text-sm font-medium text-foreground">{card.title}</h3><p className="whitespace-pre-wrap break-words text-sm text-text-secondary">{card.detail}</p>
        </li>)}</ul>}
        {model.checked && <ul aria-label="校验结果" className="space-y-1 text-sm text-text-secondary">
          {model.diagnostics?.length ? model.diagnostics.map(({severity, message}, index) =>
            <li key={index} className={severity === 'error' ? 'text-status-failed-fg' : 'text-status-processing-fg'}>
              <strong>{severity === 'error' ? '错误' : '提醒'}</strong> {message}
            </li>)
            : <li>检查通过</li>}
        </ul>}
        {(!onAssist || !role || assistCollapsed) && error && <p role="alert" className="text-sm text-status-failed-fg">{error}</p>}
        </div>
        {parameters && <WorkbenchSplitHandle containerRef={editorCardRef} value={paramRatio} onChange={setParamRatio}
          label="上下拖动调整文档区与参数区高度" title="上下拖动调整文档区与参数区高度（双击恢复默认）"/>}
        {parameters && <div className={`relative z-10 shrink-0 overflow-x-hidden bg-surface ${paramRatio === null
          ? 'xl:max-h-[48%] xl:overflow-y-auto' : 'xl:max-h-[82%] overflow-y-auto'}`}
          style={paramRatio === null ? undefined : {height: `${paramRatio}%`}}>
          {parameters}
        </div>}
        {((document?.saveAction && content !== undefined) || canCompile || onValidate) &&
          <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2.5 border-t border-glass-border bg-elevated px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              {document?.saveAction && content !== undefined && <button className={BUTTON} type="button" disabled={saving || compiling}
                onClick={() => void saveAndRevalidate(document, content)}>{saving ? '正在保存文档' : '保存文档'}</button>}
              {onValidate && <button className={BUTTON} type="button" disabled={compiling}
                onClick={() => void onValidate()}><ListChecks size={15}/>检查文档</button>}
              {adoptBackup && document && adoptBackup.docId === document.id && adoptBackup.sessionKey === sessionKey && <button className={BUTTON} type="button"
                disabled={saving || compiling} onClick={undoLastAdopt} title="恢复上次点击「采纳」前的文档内容">
                <RotateCcw size={14}/>撤销上次采纳
              </button>}
              {adoptNotice && <span role="status" className="text-xs text-primary">{adoptNotice}</span>}
              {dirty && document && <>
                <span role="status" className="text-xs text-text-secondary">有未保存修改</span>
                <button className={BUTTON} type="button" disabled={saving || compiling}
                  onClick={() => applyDraftChange(document.id, undefined)}>放弃修改</button>
              </>}
            </div>
            {canCompile && <button className={PRIMARY_BUTTON} type="button" disabled={busy || compiling || saving} onClick={() => void compile()}
              title="根据左侧文档与右侧最新讨论，自动生成并保存 project.json">
              <Cpu size={15}/>{compiling ? '正在编译配置' : '编译为可执行配置'}
            </button>}
          </footer>}
      </section>
      {splitColumns && <WorkbenchSplitHandle containerRef={workbenchRef} orientation="vertical" value={leftRatio} onChange={setLeftRatio}
        min={35} max={75} defaultRatio={63} label="左右拖动调整文档区与导演栏宽度"/>}
      {role && !onAssist && <aside aria-label="模型绑定引导" className={CARD + ' items-start gap-3 p-4'}>
        <p className="text-sm text-text-secondary">尚未绑定{role === 'director' ? '导演' : '执行'}模型，绑定后可一键写稿与编译配置</p>
        {onOpenBindings && <button type="button" className={BUTTON} onClick={onOpenBindings}>去绑定模型</button>}
      </aside>}
      {role && onAssist && !assistCollapsed && <aside aria-label="AI 协助" className={CARD + ' h-full max-xl:h-[540px]'}>
        <header className={CARD_HEAD}>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-md border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">
              <Sparkles size={13}/>
              {role === 'director' ? '导演协助' : '执行协助'}
            </span>
            {document && <span className="break-words rounded-full border border-glass-border bg-elevated px-2.5 py-1 text-xs text-text-secondary">
              当前目标文档：{document.title}
            </span>}
            {assistModels && assistModels.length > 1 && <label className="inline-flex items-center gap-1 text-xs text-text-secondary">
              <span className="sr-only">切换协助模型</span>
              <select aria-label="协助模型"
                className="h-7 max-w-[190px] rounded-lg border border-glass-border bg-elevated px-2 text-xs text-foreground"
                value={selectedAssistModel || defaultAssistModel || assistModels[0] || ''}
                onChange={event => setSelectedAssistModel(event.target.value)}>
                {assistModels.map(item => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button type="button" className={CHAT_BUTTON} disabled={turns.length === 0} onClick={() => {
              if (sessionKey) useStudioDraftStore.getState().clearAssistSession(sessionKey);
              else { conversationVersion.current += 1; setTurns([]); }
            }}>清空记录</button>
            <button type="button" aria-label="收起助手" title="收起助手，全宽阅读文档" className={CHAT_BUTTON + ' inline-flex items-center px-1.5'}
              onClick={() => setAssistCollapsed(true)}>
              <PanelRightClose size={14} aria-hidden="true"/>
            </button>
          </div>
        </header>
        <div ref={assistBodyRef} className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div role="log" aria-label="AI 协助对话" ref={messageList}
            className="min-h-0 flex-1 overflow-y-auto bg-surface-inset p-3.5">
            {turns.length === 0 ? <p className="flex items-center gap-2 py-2 text-sm text-text-secondary">
              <BookOpen size={16}/>输入修改要求，或直接粘贴电脑文件路径让导演 Agent 读取。
            </p> : <ol className="space-y-3">
              {turns.map(turn => <li key={turn.id} className="flex flex-col gap-2">
                <div className="max-w-[92%] self-end space-y-1.5 whitespace-pre-wrap break-words border-2 border-primary bg-elevated px-3 py-2.5 text-[13px] text-foreground">
                  {!!turn.attachments?.length && <div className="flex flex-wrap gap-1.5">
                    {turn.attachments.map(item => <span key={item.name}
                      className="inline-flex max-w-full items-center gap-1.5 border border-primary/50 bg-surface-inset px-1.5 py-0.5 font-mono text-[11px] text-accent">
                      {item.previewUrl ? <Image unoptimized src={item.previewUrl} alt={item.name} width={20} height={20}
                        className="h-5 w-5 shrink-0 object-cover"/>
                        : item.kind === 'image' ? <ImageIcon size={11} className="shrink-0 text-primary"/>
                          : item.kind === 'file' ? <FileIcon size={11} className="shrink-0 text-primary"/>
                            : <Paperclip size={11} className="shrink-0 text-primary"/>}
                      <span className="truncate">{item.name}</span>
                    </span>)}
                  </div>}
                  <div>{turn.request}</div>
                </div>
                {turn.error && <div aria-label="失败详情" className="max-w-[92%] self-start rounded-md border border-status-failed-border bg-status-failed-bg px-3 py-2 text-xs leading-relaxed text-status-failed-fg">
                  <strong>失败：</strong>{turn.error}
                </div>}
                {turn.reply !== undefined && <article aria-label="AI 回复"
                  className="w-full max-w-[92%] space-y-1.5 self-start text-[13px] text-foreground">
                  {!!turn.toolEvents?.length && <div className="flex flex-wrap items-center gap-1.5">
                    {turn.toolEvents.map((ev, evIndex) => <span key={`${ev.tool}-${evIndex}`} title={ev.summary || ev.args_summary || ev.tool}
                      className={`inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] ${ev.ok ? 'border-primary/30 bg-primary/10 text-primary' : 'border-status-failed-border bg-status-failed-bg text-status-failed-fg'}`}>
                      <Wrench size={10} className="shrink-0"/>
                      <span className="truncate">{ev.tool}{ev.args_summary ? `(${ev.args_summary})` : ''}</span>
                    </span>)}
                  </div>}
                  {!!turn.writtenDocuments?.length && <p className="text-[11px] text-primary">
                    Agent 已直接更新文档：{turn.writtenDocuments.join('、')}
                  </p>}
                  <div className="border-2 border-glass-border bg-surface px-3 py-2.5">
                    {turn.documentId !== documentId && turn.documentTitle && <p className="mb-1 text-xs text-text-secondary">{turn.documentTitle}</p>}
                    <StudioMarkdown text={turn.reply}/>
                  </div>
                  {turn.reply && !turn.invalidConfiguration && turn.documentId === documentId && editable &&
                    <div className="flex flex-wrap gap-1.5">
                      <button type="button" className={CHAT_PRIMARY_BUTTON}
                        disabled={content === undefined || saving || compiling} onClick={() => adopt(turn, false, true)}>采纳并直接保存</button>
                      <button type="button" className={CHAT_BUTTON} disabled={content === undefined || compiling}
                        onClick={() => adopt(turn, false)}>填入草稿</button>
                      {!documentId?.toLowerCase().endsWith('.json') && <button type="button" className={CHAT_BUTTON} disabled={content === undefined || compiling}
                        onClick={() => adopt(turn, true)}>追加末尾</button>}
                    </div>}
                </article>}
              </li>)}
            </ol>}
            {(busy || compiling) && <div role="status" className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/10 px-3 py-2 text-xs text-primary">
              <span className="inline-flex items-center gap-1.5">
                <Loader2 size={13} className="animate-spin"/>
                {compiling ? `正在编译 project.json 并同步分镜全稿（已等待 ${elapsedSec}s）…` : `正在思考与调用本地工具（已等待 ${elapsedSec}s）…`}
              </span>
              {activeController.current && <button type="button" className={CHAT_BUTTON} onClick={cancelActiveAssist}>取消</button>}
            </div>}
          </div>
          <WorkbenchSplitHandle containerRef={assistBodyRef} value={assistComposerRatio} onChange={setAssistComposerRatio} min={12}
            label="上下拖动调整对话区与输入区高度" title="上下拖动调整对话区与输入区高度（双击恢复默认）"/>
          <form className={`relative flex min-h-min shrink-0 flex-col gap-1.5 overflow-hidden bg-surface p-2.5 transition-colors ${assistComposerRatio === null
            ? 'max-h-[52%]' : 'max-h-[82%]'} ${dragging ? 'border-primary bg-primary/5 ring-1 ring-inset ring-primary/40' : ''}`}
            style={assistComposerRatio === null ? undefined : {height: `${assistComposerRatio}%`}}
            onDragEnter={handleDragEnter} onDragOver={handleDragOver} onDragLeave={handleDragLeave} onDrop={handleDrop}
            onSubmit={event => { event.preventDefault(); submit(); }}>
            {dragging && <div role="status"
              className="pointer-events-none flex shrink-0 items-center justify-center gap-2 rounded-lg border border-dashed border-primary bg-primary/10 px-3 py-2 text-xs font-medium text-primary">
              <Upload size={14}/>松开即可加载图片、文档或任意文件/文件夹
            </div>}
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-1.5">
              {assistErrors.length > 0 ? <button type="button"
                className={CHAT_BUTTON + ' shrink-0 rounded-full border-status-failed-fg/30 bg-status-failed-bg text-status-failed-fg'}
                disabled={assistBusy} onClick={repair}>让 AI 修复当前校验错误</button> :
                <button type="button" className={CHAT_BUTTON + ' shrink-0 rounded-full'} disabled={assistBusy}
                  onClick={() => changePrompt(POLISH_INSTRUCTION, true)}>根据当前内容润色/补全</button>}
              {attachments.length > 0 && <span className="text-[11px] text-text-muted">
                已附 {attachments.length}/{MAX_ATTACHMENTS} 个
                {imageAttachmentCount > 0 ? ` · 图片 ${imageAttachmentCount}/${MAX_IMAGE_ATTACHMENTS}` : ''}
                {totalAttachmentChars > 0 ? ` · ${totalAttachmentChars.toLocaleString()} 字` : ''}
              </span>}
            </div>
            {attachments.length > 0 && <div aria-label="已选附件" className="flex max-h-20 shrink-0 flex-wrap items-center gap-1.5 overflow-y-auto">
              {attachments.map(item => {
                const thumb = imagePreviewUrl(item);
                const meta = item.kind === 'image'
                  ? (item.width > 0 && item.height > 0 ? `${item.width}×${item.height}` : formatByteSize(item.size_bytes))
                  : item.kind === 'file' ? formatByteSize(item.size_bytes) : `${item.char_count.toLocaleString()}字`;
                const tooltip = item.kind === 'image'
                  ? `${item.name}（图片 ${meta}）`
                  : item.kind === 'file'
                    ? `${item.name}（文件元信息 ${meta}）`
                    : `${item.name}（${item.char_count.toLocaleString()} 字${item.truncated ? `，原文 ${item.original_chars.toLocaleString()} 字已截断` : ''}）`;
                return <span key={item.name} title={tooltip}
                  className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-glass-border bg-elevated px-2 py-0.5 text-xs text-foreground">
                  {thumb ? <Image unoptimized src={thumb} alt={item.name} width={20} height={20}
                    className="h-5 w-5 shrink-0 rounded object-cover"/>
                    : item.kind === 'image' ? <ImageIcon size={12} className="shrink-0 text-primary"/>
                      : item.kind === 'file' ? <FileIcon size={12} className="shrink-0 text-primary"/>
                        : <Paperclip size={12} className="shrink-0 text-primary"/>}
                  <span className="max-w-[150px] truncate">{item.name}</span>
                  <span className="shrink-0 text-[10px] text-text-muted">{meta}</span>
                  {item.kind === 'file' && <span className="shrink-0 rounded bg-surface-inset px-1 text-[10px] text-text-secondary">元信息</span>}
                  {item.truncated && <span className="shrink-0 rounded bg-status-processing-bg px-1 text-[10px] text-status-processing-fg">已截断</span>}
                  <button type="button" aria-label={`移除附件 ${item.name}`} disabled={assistBusy}
                    className="ml-0.5 inline-flex shrink-0 rounded p-0.5 text-text-muted hover:bg-hover-bg hover:text-foreground disabled:opacity-40"
                    onClick={() => setAttachments(previous => previous.filter(entry => entry.name !== item.name))}>
                    <X size={12}/>
                  </button>
                </span>;
              })}
              {attachments.length > 1 && <button type="button" className="text-[11px] text-text-secondary hover:text-foreground disabled:opacity-40"
                disabled={assistBusy} onClick={() => { setAttachments([]); setAttachmentNotice(''); }}>清空附件</button>}
            </div>}
            {attachmentNotice && <div role="status" className="flex shrink-0 items-start justify-between gap-2 rounded-lg border border-status-processing-border bg-status-processing-bg px-2.5 py-1.5 text-[11px] text-status-processing-fg">
              <span className="min-w-0 break-words">{attachmentNotice}</span>
              <button type="button" aria-label="关闭附件提示" className="shrink-0 opacity-80 hover:opacity-100"
                onClick={() => setAttachmentNotice('')}><X size={12}/></button>
            </div>}
            <textarea aria-label="协助请求" rows={2} className={CONTROL + (assistComposerRatio === null
              ? ' min-h-[60px] max-h-[140px] w-full shrink-0 resize-y text-[13px]'
              : ' min-h-[44px] flex-1 w-full resize-none text-[13px]')} value={promptInput} maxLength={PROMPT_LIMIT}
              onPaste={handlePaste}
              onBlur={() => pendingPrompt.current?.flush()}
              onChange={e => changePrompt(e.target.value)} onKeyDown={event => {
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  submit();
                }
              }} placeholder="输入创意想法或修改要求，支持拖入/粘贴图片或直接粘贴电脑文件路径让导演 Agent 读取（Ctrl/⌘+Enter 发送）"/>
            {error && <p role="alert" className="max-h-24 shrink-0 overflow-y-auto break-words text-xs text-status-failed-fg">{error}</p>}
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <input ref={fileInputRef} type="file" multiple className="hidden" aria-label="选择附件文件"
                  disabled={assistBusy} onChange={event => {
                    const files = Array.from(event.target.files || []);
                    event.target.value = '';
                    if (files.length > 0) void loadFiles(files);
                  }}/>
                <input ref={folderInputRef} type="file" multiple className="hidden" aria-label="选择附件文件夹"
                  disabled={assistBusy} onChange={event => {
                    const files = Array.from(event.target.files || []);
                    event.target.value = '';
                    if (files.length > 0) void loadFiles(files);
                  }}/>
                <button type="button" className={CHAT_BUTTON + ' inline-flex items-center gap-1'} disabled={assistBusy}
                  title="选择本地任意文件（支持图片、DOCX/PPTX/XLSX、文本代码及任意附件）"
                  onClick={() => fileInputRef.current?.click()}>
                  <Paperclip size={13}/>{uploadingAttachments ? '加载中…' : '添加附件'}
                </button>
                <button type="button" className={CHAT_BUTTON + ' inline-flex items-center gap-1'} disabled={assistBusy}
                  title="选择电脑文件夹批量加载其中的图片与文件"
                  onClick={() => folderInputRef.current?.click()}>
                  <FolderOpen size={13}/>选择文件夹
                </button>
              </div>
              <button type="submit" className={SOLID_PRIMARY_BUTTON} disabled={assistBusy || (!promptInput.trim() && attachments.length === 0)}>
                <Send size={15}/>{role === 'director' ? '发送给导演' : '发送给执行助手'}
              </button>
            </div>
          </form>
        </div>
      </aside>}
  </section>;
});
