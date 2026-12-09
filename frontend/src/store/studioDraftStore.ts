import {create} from 'zustand';
import type {StudioAssistReply, StudioAssistToolEvent, Values} from '@/components/studio-surfaces/types';

export interface StoredAssistAttachmentSummary {
  name: string;
  kind: 'image' | 'text' | 'file';
  previewUrl?: string;
}

export interface StoredAssistTurn {
  id: number;
  kind: 'discussion' | 'compile';
  documentId?: string;
  documentTitle?: string;
  fieldLabel?: string;
  request: string;
  attachments?: StoredAssistAttachmentSummary[];
  reply?: string;
  toolEvents?: StudioAssistToolEvent[];
  writtenDocuments?: string[];
  error?: string;
  invalidConfiguration?: boolean;
}

export interface StoredAssistSession {
  turns: StoredAssistTurn[];
  prompt: string;
  busy: boolean;
  error: string;
  version: number;
}

export interface StudioPluginSession {
  project?: string;
  stageId?: string;
  viewMode?: 'hub' | 'workspace';
  form?: Record<string, Values>;
}

type Outcome = {reply?: string; toolEvents?: StudioAssistToolEvent[]; writtenDocuments?: string[]; error?: string; invalidConfiguration?: boolean};
type TurnResult = {ok: boolean; reply?: string; toolEvents?: StudioAssistToolEvent[]; writtenDocuments?: string[]; error?: string; stale?: boolean};
export const ASSIST_STORAGE_KEY = 'studio-assist-sessions-v1';
export const EMPTY_ASSIST_SESSION: StoredAssistSession = {turns: [], prompt: '', busy: false, error: '', version: 0};

// Explicit text-only projection: never serialize attachment payloads or preview URLs.
function textTurn(value: unknown): StoredAssistTurn | undefined {
  if (!value || typeof value !== 'object') return;
  const raw = value as Partial<StoredAssistTurn>;
  if (typeof raw.request !== 'string' || !Number.isSafeInteger(raw.id)) return;
  const turn: StoredAssistTurn = {id: raw.id!, kind: raw.kind === 'compile' ? 'compile' : 'discussion', request: raw.request};
  for (const key of ['documentId', 'documentTitle', 'fieldLabel', 'reply', 'error'] as const) {
    if (typeof raw[key] === 'string') turn[key] = raw[key];
  }
  if (typeof raw.invalidConfiguration === 'boolean') turn.invalidConfiguration = raw.invalidConfiguration;
  if (Array.isArray(raw.writtenDocuments)) {
    turn.writtenDocuments = raw.writtenDocuments.filter((item): item is string => typeof item === 'string');
  }
  if (Array.isArray(raw.toolEvents)) {
    turn.toolEvents = raw.toolEvents.flatMap(item => item && typeof item === 'object' && typeof item.tool === 'string'
      ? [{tool: item.tool, ok: item.ok !== false, ...(typeof item.args_summary === 'string' ? {args_summary: item.args_summary} : {}), ...(typeof item.summary === 'string' ? {summary: item.summary} : {})}] : []);
  }
  if (Array.isArray(raw.attachments)) {
    turn.attachments = raw.attachments.flatMap(item => item && typeof item.name === 'string'
      && ['image', 'text', 'file'].includes(item.kind) ? [{name: item.name, kind: item.kind}] : []);
  }
  return turn;
}

function readSessions(): Record<string, StoredAssistSession> {
  try {
    if (typeof window === 'undefined') return {};
    const raw: unknown = JSON.parse(window.sessionStorage.getItem(ASSIST_STORAGE_KEY) || '{}');
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw).flatMap(([key, value]) => {
      if (!value || typeof value !== 'object') return [];
      const item = value as Partial<StoredAssistSession>;
      if (!Array.isArray(item.turns)) return [];
      return [[key, {turns: item.turns.slice(-20).flatMap(turn => textTurn(turn) ?? []),
        prompt: typeof item.prompt === 'string' ? item.prompt : '', busy: false,
        error: typeof item.error === 'string' ? item.error : '',
        version: Number.isSafeInteger(item.version) ? item.version! : 0}]];
    }));
  } catch { return {}; }
}

// Input → store and store → storage have separate debounce windows. A project
// can be removed in the first window, before it has an assistSessions entry.
type PendingPrompt = {cancel: () => void; flush: () => void; discard: () => void};
const pendingPrompts = new Map<string, PendingPrompt>();
let persistPromptTimer: ReturnType<typeof setTimeout> | null = null;

export function debounceAssistPrompt(key: string, commit: () => void, onDiscard: () => void) {
  pendingPrompts.get(key)?.cancel();
  const pending = {
    cancel() {
      if (pendingPrompts.get(key) !== pending) return;
      clearTimeout(timer);
      pendingPrompts.delete(key);
      stopListeningIfIdle();
    },
    flush() {
      if (pendingPrompts.get(key) !== pending) return;
      pending.cancel();
      commit();
    },
    discard() {
      pending.cancel();
      onDiscard();
    },
  };
  const timer = setTimeout(pending.flush, 250);
  pendingPrompts.set(key, pending);
  listenForPageHide();
  return pending;
}

function flushPersistSessions(sessions: Record<string, StoredAssistSession>) {
  if (persistPromptTimer !== null) {
    clearTimeout(persistPromptTimer);
    persistPromptTimer = null;
  }
  persistSessions(sessions);
  stopListeningIfIdle();
}

function flushCurrentSessions() {
  flushPersistSessions(useStudioDraftStore.getState().assistSessions);
}

function schedulePersistSessions() {
  if (persistPromptTimer !== null) clearTimeout(persistPromptTimer);
  persistPromptTimer = setTimeout(flushCurrentSessions, 250);
  listenForPageHide();
}

function persistSessions(sessions: Record<string, StoredAssistSession>) {
  try {
    if (typeof window === 'undefined') return;
    const entries = Object.entries(sessions).filter(([, value]) => value.turns.length || value.prompt || value.error)
      .map(([key, value]) => [key, {turns: value.turns.slice(-20).map(textTurn), prompt: value.prompt,
        error: value.error, version: value.version}]);
    if (entries.length) window.sessionStorage.setItem(ASSIST_STORAGE_KEY, JSON.stringify(Object.fromEntries(entries)));
    else window.sessionStorage.removeItem(ASSIST_STORAGE_KEY);
  } catch { /* Private mode, quota and malformed storage never block the in-memory reply. */ }
}

const initialSessions = readSessions();
let versionClock = Math.max(0, ...Object.values(initialSessions).map(session => session.version));
let turnClock = Math.max(0, ...Object.values(initialSessions).flatMap(session => session.turns.map(turn => turn.id)));
const freshSession = (): StoredAssistSession => ({...EMPTY_ASSIST_SESSION, turns: [], version: versionClock});

function removeMatchingKeys<T>(entries: Record<string, T>, matches: (key: string) => boolean): Record<string, T> {
  let next = entries;
  for (const key of Object.keys(entries)) {
    if (!matches(key)) continue;
    if (next === entries) next = {...entries};
    delete next[key];
  }
  return next;
}

interface StudioDraftState {
  drafts: Record<string, string>;
  pluginSessions: Record<string, StudioPluginSession>;
  assistSessions: Record<string, StoredAssistSession>;
  setPluginSession: (pluginId: string, patch: Partial<StudioPluginSession>) => void;
  setAssistPrompt: (key: string, prompt: string) => void;
  setAssistError: (key: string, error: string) => void;
  clearAssistSession: (key: string) => void;
  startAssistTurn: (key: string, turn: Omit<StoredAssistTurn, 'id'>) => {turnId: number; version: number};
  completeAssistTurn: (key: string, turnId: number, version: number, outcome: Outcome) => void;
  runAssistTurn: (key: string, turn: Omit<StoredAssistTurn, 'id'>, executor: () => Promise<StudioAssistReply>,
    options?: {clearPrompt?: boolean; validateReply?: (reply: string) => Pick<Outcome, 'invalidConfiguration' | 'error'> | void}) => Promise<TurnResult>;
  setDraft: (key: string, value: string | undefined, expected?: string) => void;
  clearProjectState: (pluginId: string, projectId: string) => void;
  clearAll: () => void;
}

export const useStudioDraftStore = create<StudioDraftState>((set, get) => ({
  drafts: {},
  pluginSessions: {},
  assistSessions: initialSessions,
  setPluginSession: (key, patch) => set(state => ({pluginSessions: {
    ...state.pluginSessions, [key]: {...state.pluginSessions[key], ...patch},
  }})),
  setAssistPrompt: (key, prompt) => set(state => {
    const assistSessions = {...state.assistSessions, [key]: {...(state.assistSessions[key] ?? freshSession()), prompt}};
    schedulePersistSessions();
    return {assistSessions};
  }),
  setAssistError: (key, error) => set(state => {
    const assistSessions = {...state.assistSessions, [key]: {...(state.assistSessions[key] ?? freshSession()), error}};
    flushPersistSessions(assistSessions);
    return {assistSessions};
  }),
  clearAssistSession: key => set(state => {
    pendingPrompts.get(key)?.discard();
    ++versionClock;
    const assistSessions = {...state.assistSessions, [key]: freshSession()};
    flushPersistSessions(assistSessions);
    return {assistSessions};
  }),
  startAssistTurn: (key, turn) => {
    const session = get().assistSessions[key] ?? freshSession();
    const turnId = ++turnClock;
    const next = {...session, busy: true, error: '', turns: [...session.turns, {...turn, id: turnId}]};
    const assistSessions = {...get().assistSessions, [key]: next};
    set({assistSessions});
    flushPersistSessions(assistSessions);
    return {turnId, version: session.version};
  },
  completeAssistTurn: (key, turnId, version, outcome) => {
    const session = get().assistSessions[key];
    if (!session || session.version !== version || !session.turns.some(turn => turn.id === turnId)) return;
    const assistSessions = {...get().assistSessions, [key]: {...session, busy: false, error: outcome.error || '',
      turns: session.turns.map(turn => turn.id === turnId ? {...turn, ...outcome} : turn)}};
    set({assistSessions});
    flushPersistSessions(assistSessions);
  },
  runAssistTurn: async (key, turn, executor, options) => {
    if (get().assistSessions[key]?.busy) return {ok: false, error: '正在等待模型回复'};
    const {turnId, version} = get().startAssistTurn(key, turn);
    if (options?.clearPrompt) get().setAssistPrompt(key, '');
    const isCurrent = () => get().assistSessions[key]?.version === version
      && get().assistSessions[key]?.turns.some(item => item.id === turnId);
    try {
      const rawReply = await executor();
      const normalized = typeof rawReply === 'string' ? {text: rawReply} : rawReply;
      const reply = normalized.text ?? '';
      const toolEvents = normalized.tool_events;
      const writtenDocuments = normalized.written_documents;
      if (!isCurrent()) return {ok: false, stale: true};
      const validation = options?.validateReply?.(reply) || undefined;
      get().completeAssistTurn(key, turnId, version, {reply, toolEvents, writtenDocuments, ...validation});
      return {
        ok: !validation?.error,
        reply,
        toolEvents,
        writtenDocuments,
        ...(validation?.error ? {error: validation.error} : {}),
      };
    } catch (reason) {
      if (!isCurrent()) return {ok: false, stale: true};
      const error = reason instanceof Error ? reason.message : '助手请求失败';
      get().completeAssistTurn(key, turnId, version, {error});
      return {ok: false, error};
    }
  },
  setDraft: (key, value, expected) => set(state => {
    if (state.drafts[key] === value || (expected !== undefined && state.drafts[key] !== expected)) {
      return state;
    }
    const next = {...state.drafts};
    if (value === undefined) delete next[key];
    else next[key] = value;
    return {drafts: next};
  }),
  clearProjectState: (pluginId, projectId) => set(state => {
    const projectPrefix = `${projectId}::`;
    const draftPrefix = `${pluginId}::${projectPrefix}`;
    const documentPrefix = `doc::${draftPrefix}`;
    const workbenchPrefix = `wb::${draftPrefix}`;
    const drafts = removeMatchingKeys(state.drafts, key => key.startsWith(draftPrefix));
    const matchesSession = (key: string) => key.startsWith(documentPrefix) || key.startsWith(workbenchPrefix);
    for (const [key, pending] of pendingPrompts) {
      if (matchesSession(key)) pending.discard();
    }
    const assistSessions = removeMatchingKeys(state.assistSessions, matchesSession);

    let pluginSessions = state.pluginSessions;
    const session = pluginSessions[pluginId];
    if (session) {
      const form = session.form && removeMatchingKeys(session.form, key => key.startsWith(projectPrefix));
      const resetSelection = session.project === projectId;
      if (form !== session.form || resetSelection) {
        pluginSessions = {...pluginSessions, [pluginId]: {
          ...session,
          ...(form !== session.form ? {form} : {}),
          ...(resetSelection ? {project: '', stageId: ''} : {}),
        }};
      }
    }

    if (assistSessions !== state.assistSessions) {
      ++versionClock;
      flushPersistSessions(assistSessions);
    }
    if (drafts === state.drafts && assistSessions === state.assistSessions && pluginSessions === state.pluginSessions) return state;
    return {drafts, assistSessions, pluginSessions};
  }),
  clearAll: () => {
    for (const pending of pendingPrompts.values()) pending.discard();
    ++versionClock;
    set({drafts: {}, pluginSessions: {}, assistSessions: {}});
    flushPersistSessions({});
  },
}));

function onPageHide() {
  for (const pending of pendingPrompts.values()) pending.flush();
  flushCurrentSessions();
}

function listenForPageHide() {
  if (typeof window !== 'undefined') window.addEventListener('pagehide', onPageHide);
}

function stopListeningIfIdle() {
  if (!pendingPrompts.size && persistPromptTimer === null && typeof window !== 'undefined') {
    window.removeEventListener('pagehide', onPageHide);
  }
}
