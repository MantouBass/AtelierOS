import {API_URL} from '@/lib/api';
import {sessionFetch} from '@/lib/localSession';
import {
  ASSIST_SIGNAL,
  type ActionGateState, type ArtifactItem, type AudioDeckModel, type AudioItem, type DeliveryBundle, type DocumentWorkbenchModel, type LayoutMode, type MediaKind, type ParameterField,
  type ParameterFilePreview, type ParameterRecommendation, type ParameterRecommendationItem,
  type ParsedStudioAttachmentResult, type PreflightModel, type ProgressEvent, type StageGateState, type StudioAction, type StudioAssistContext, type StudioAssistResponse, type StudioRole, type StudioStage, type StudioUploadResult, type SurfaceId, type Values, type VideoItem, type VideoReviewModel, type VisualItem,
} from '@/components/studio-surfaces/types';

export interface KpiMetric {
  value: number;
  unit: string;
  delta: string;
  up: boolean;
  spark: number[];
}

export interface StudioTelemetry {
  voxcpm2: {ready: boolean; model_dir: string; label: string};
  throughput_tps: number;
  kpis: Record<'active_projects' | 'weekly_shots' | 'avg_gate_minutes' | 'retry_rate_pct', KpiMetric>;
}
export interface ComfyuiStatus {
  online: boolean;
  url: string;
  comfy_root: string;
  can_control: boolean;
  message: string;
}

export interface ComfyuiControlResult {
  ok: boolean;
  online: boolean;
  url: string;
  message: string;
}

export interface Bindings {
  director_connection_id: string;
  director_model?: string;
  executor_connection_id: string;
  executor_model?: string;
  compute_connection_id: string;
  comfy_root_override: string;
  workspace_dir_override: string;
}
export interface Plugin {
  source_type: 'local';
  plugin_dir: string;
  bindings: Bindings;
  manifest: {
    id: string; name: string; version: string; icon?: string; description?: string; layout_mode: LayoutMode;
    surfaces: SurfaceId[]; stages: (StudioStage & {controls?: unknown})[];
    guide_steps?: string[];
    controls?: unknown; primary_actions?: string[];
    model_roles: {id: StudioRole; label: string; required?: boolean}[];
    compute_profiles: {id: string; connection_kind: string}[];
  };
}

export interface ConnectionOption {
  id: string;
  name: string;
  model?: string;
  selected_models?: string[];
  model_catalog?: Array<{id: string; name?: string}>;
  kind: 'comfyui' | 'online' | 'local';
  enabled: boolean;
  is_default?: boolean;
  text_capable?: boolean;
  base_url?: string;
}

export function globalComfyConnection(connections: ConnectionOption[]) {
  const enabled = connections.filter(item => item.enabled && item.kind === 'comfyui');
  return enabled.find(item => item.is_default) ?? enabled[0];
}

export function connectionModels(connection?: ConnectionOption): string[] {
  if (!connection) return [];
  const list: string[] = [];
  const push = (value?: string) => {
    const clean = (value || '').trim();
    if (clean && !list.includes(clean)) list.push(clean);
  };
  if (connection.selected_models?.length) {
    for (const item of connection.selected_models) push(item);
    push(connection.model);
    return list;
  }
  push(connection.model);
  for (const item of connection.model_catalog || []) push(item.id);
  return list;
}
export interface ProjectOption {
  id: string;
  title: string;
  aspectRatio?: string;
  mode?: string;
  currentStage?: string;
  currentStageTitle?: string;
  currentStageOrder?: number;
  stagesCompleted?: number;
  stagesTotal?: number;
  sequenceCount?: number;
  imageCount?: number;
  voiceCount?: number;
  takesCount?: number;
  hasMaster?: boolean;
  statusLabel?: string;
  coverUrl?: string;
  previewAudio?: string;
  updatedAt?: string;
}
export interface PluginView {
  currentStage?: string; statuses: Record<string, string>; surfaces: Partial<Record<SurfaceId, unknown>>;
  actions?: unknown;
  stageGates?: Record<string, StageGateState>;
  actionStates?: Record<string, ActionGateState>;
}
export interface PluginGuide {
  plugin_id: string;
  name: string;
  guide_steps: string[];
  stages: Array<{id: string; title: string; guide_steps: string[]}>;
  markdown: string;
}
export interface Capabilities { actions?: unknown; controls?: unknown; parameter_schema?: unknown }

type Row = Record<string, unknown>;
export const record = (value: unknown): Row => value && typeof value === 'object' && !Array.isArray(value) ? value as Row : {};
export const records = (value: unknown): Row[] => Array.isArray(value) ? value.filter(item => item && typeof item === 'object' && !Array.isArray(item)) as Row[] : [];
const string = (...values: unknown[]): string => values.find(item => typeof item === 'string' && item !== '') as string || '';
const number = (value: unknown): number | undefined => typeof value === 'number' && Number.isFinite(value) ? value : undefined;

const endpoint = (id: string, route: string) => '/studio-plugins/' + encodeURIComponent(id) + route;
const send = (method: string, value?: unknown): RequestInit => ({
  method, ...(value === undefined ? {} : {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)}),
});
async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await sessionFetch(API_URL + path, {cache: 'no-store', ...options, signal: options.signal ?? AbortSignal.timeout(90000)});
  if (!response.ok) {
    const data = record(await response.json().catch(() => null));
    const detail = typeof data.detail === 'string'
      ? data.detail
      : (Array.isArray(data.detail)
        ? data.detail.map(item => string(record(item).msg, item)).filter(Boolean).join('；')
        : '');
    throw new Error(detail || `工坊请求失败（${response.status}）`);
  }
  if (response.status === 204 || response.headers.get('content-length') === '0') {
    return undefined as T;
  }
  return response.json() as Promise<T>;
}

export function parameterDynamicDefaults(surface: unknown): Values {
  const raw = record(record(surface).defaults);
  const out: Values = {};
  for (const [key, value] of Object.entries(raw)) {
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      out[key] = value;
    } else if (Array.isArray(value) && value.every(item => typeof item === 'string')) {
      out[key] = value as string[];
    }
  }
  return out;
}

export function parameterFilePreviews(surface: unknown): Record<string, ParameterFilePreview> {
  const raw = record(record(surface).file_previews);
  const out: Record<string, ParameterFilePreview> = {};
  for (const [key, value] of Object.entries(raw)) {
    const item = record(value);
    const name = string(item.name);
    const url = mediaLink(item.path) ?? mediaLink(item.url);
    if (name || url) out[key] = {name: name || key, url};
  }
  return out;
}

export function parameterRecommendation(surface: unknown): ParameterRecommendation | undefined {
  const raw = record(record(surface).recommendation);
  const items: ParameterRecommendationItem[] = records(raw.items).flatMap(item => {
    const engine = string(item.engine);
    const label = string(item.label, engine);
    if (!engine) return [];
    return [{
      engine,
      label,
      style: string(item.style) || undefined,
      style_label: string(item.style_label) || undefined,
      lora_preset: string(item.lora_preset) || undefined,
      lora_label: string(item.lora_label) || undefined,
      note: string(item.note) || undefined,
      recommended: item.recommended === true,
    }];
  });
  const recommended = string(raw.recommended_backend);
  if (!recommended && items.length === 0) return undefined;
  return {
    recommended_backend: recommended || items.find(item => item.recommended)?.engine || items[0]?.engine || '',
    reason: string(raw.reason) || undefined,
    items,
  };
}

export function mediaLink(value: unknown): string | undefined {
  return typeof value === 'string' && /^\/studio-plugins\/[a-zA-Z0-9_-]+\/media\?path=/.test(value) ? API_URL + value : undefined;
}

function assistTimeoutSignal(timeoutMs: number, externalSignal?: AbortSignal): {signal: AbortSignal; cleanup: () => void} {
  if (!externalSignal) {
    return {signal: AbortSignal.timeout(timeoutMs), cleanup: () => {}};
  }
  const maybeAny = (AbortSignal as unknown as {any?: (signals: AbortSignal[]) => AbortSignal}).any;
  if (typeof maybeAny === 'function') {
    return {signal: maybeAny([AbortSignal.timeout(timeoutMs), externalSignal]), cleanup: () => {}};
  }
  const controller = new AbortController();
  const onAbort = () => controller.abort(externalSignal.reason);
  if (externalSignal.aborted) {
    controller.abort(externalSignal.reason);
    return {signal: controller.signal, cleanup: () => {}};
  }
  externalSignal.addEventListener('abort', onAbort, {once: true});
  const timer = setTimeout(() => controller.abort(new DOMException('signal timed out', 'TimeoutError')), timeoutMs);
  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      externalSignal.removeEventListener('abort', onAbort);
    },
  };
}

const activeManifestRequests = new Map<string, AbortController>();

export const studioApi = {
  plugins: () => request<Plugin[]>('/studio-plugins'),
  connections: () => request<ConnectionOption[]>('/playground/connections'),
  telemetry: () => request<StudioTelemetry>('/studio-plugins/telemetry', {signal: AbortSignal.timeout(8000)}),
  comfyuiStatus: () => request<ComfyuiStatus>('/studio-plugins/comfyui/status', {signal: AbortSignal.timeout(8000)}),
  startComfyui: () => request<ComfyuiControlResult>('/studio-plugins/comfyui/start', {
    ...send('POST', {confirm: true}), signal: AbortSignal.timeout(150000),
  }),
  stopComfyui: () => request<ComfyuiControlResult>('/studio-plugins/comfyui/stop', {
    ...send('POST', {confirm: true}), signal: AbortSignal.timeout(50000),
  }),
  pickDirectory: (title = '选择插件文件夹', initialDir = '') =>
    request<{path: string; cancelled: boolean}>('/studio-plugins/pick-directory', {
      ...send('POST', {title, initial_dir: initialDir}), signal: AbortSignal.timeout(195000),
    }),
  mount: (directory: string) => request<Plugin>('/studio-plugins/mount', send('POST', {directory})),
  unmount: (id: string) => request(endpoint(id, ''), send('DELETE')),
  bindings: (id: string, bindings: Bindings) => request<Plugin>(endpoint(id, '/bindings'), send('PUT', bindings)),
  guide: (id: string) => request<PluginGuide>(endpoint(id, '/guide')),
  preflight: async (id: string, refresh = false): Promise<PreflightModel> => {
    const data = await request<Row>(endpoint(id, '/preflight?refresh=' + String(refresh)));
    const status = data.status;
    if (status !== 'ok' && status !== 'warn' && status !== 'blocked') throw new Error('插件体检结果格式无效');
    return {status, comfy_online: typeof data.comfy_online === 'boolean' ? data.comfy_online : undefined,
      checks: records(data.checks).map((item, index) => ({id: string(item.id, String(index)),
        label: string(item.label, item.id, '检查项'), status: string(item.status), detail: string(item.detail), fix_hint: string(item.fix_hint)}))};
  },
  capabilities: (id: string) => request<Capabilities>(endpoint(id, '/capabilities')),
  projects: async (id: string, refresh = false): Promise<ProjectOption[]> => {
    const data = await request<Row>(endpoint(id, '/projects' + (refresh ? '?refresh=true' : '')));
    return records(data.projects).flatMap(row => {
      const projectId = string(row.id, row.project_id);
      if (!projectId) return [];
      const coverUrl = mediaLink(row.cover_url) ?? mediaLink(row.thumbnail_path) ?? mediaLink(row.thumbnail) ?? mediaLink(row.cover_path);
      const previewAudio = mediaLink(row.preview_audio) ?? mediaLink(row.master_mp3) ?? mediaLink(row.master_flac);
      return [{
        id: projectId,
        title: string(row.title, row.name, projectId),
        aspectRatio: string(row.aspect_ratio) || undefined,
        mode: string(row.mode) || undefined,
        currentStage: string(row.current_stage) || undefined,
        currentStageTitle: string(row.current_stage_title) || undefined,
        currentStageOrder: number(row.current_stage_order),
        stagesCompleted: number(row.stages_completed),
        stagesTotal: number(row.stages_total),
        sequenceCount: number(row.sequence_count),
        imageCount: number(row.image_count),
        voiceCount: number(row.voice_count),
        takesCount: number(row.takes_count),
        hasMaster: row.has_master === true,
        statusLabel: string(row.status_label) || undefined,
        coverUrl,
        previewAudio,
        updatedAt: string(row.updated_at) || undefined,
      }];
    });
  },
  deleteProject: (pluginId: string, projectId: string) =>
    request<{ok: boolean; project_id: string; deleted_count?: number}>(
      endpoint(pluginId, '/projects/' + encodeURIComponent(projectId)),
      send('DELETE'),
    ),
  manifest: async (id: string, project: string, stage = '', refresh = false): Promise<PluginView> => {
    const reqKey = `${id}::${project}`;
    activeManifestRequests.get(reqKey)?.abort();
    const controller = new AbortController();
    activeManifestRequests.set(reqKey, controller);
    const params = new URLSearchParams({project});
    if (stage) params.set('stage', stage);
    if (refresh) params.set('refresh', 'true');
    try {
      const data = await request<Row>(endpoint(id, '/manifest?' + params), {signal: controller.signal});
      const info = record(data.project);
      const statuses = Object.fromEntries(Object.entries(record(info.stages_status ?? data.stages_status))
        .filter((entry): entry is [string, string] => typeof entry[1] === 'string'));
      const rawStageGates = record(info.stage_gates ?? data.stage_gates);
      const stageGates = Object.keys(rawStageGates).length
        ? Object.fromEntries(Object.entries(rawStageGates).flatMap(([key, value]) => {
          const entry = record(value);
          if (typeof entry.unlocked !== 'boolean') return [];
          return [[key, {unlocked: entry.unlocked, reason: string(entry.reason) || undefined}]];
        }))
        : undefined;
      const rawActionStates = record(data.action_states ?? info.action_states);
      const actionStates = Object.keys(rawActionStates).length
        ? Object.fromEntries(Object.entries(rawActionStates).flatMap(([key, value]) => {
          const entry = record(value);
          if (typeof entry.enabled !== 'boolean') return [];
          return [[key, {
            enabled: entry.enabled,
            reason: string(entry.reason) || undefined,
            recommended: entry.recommended === true,
          }]];
        }))
        : undefined;
      return {
        currentStage: string(info.current_stage, data.current_stage),
        statuses,
        surfaces: record(data.surfaces),
        actions: data.actions,
        stageGates,
        actionStates,
      };
    } finally {
      if (activeManifestRequests.get(reqKey) === controller) {
        activeManifestRequests.delete(reqKey);
      }
    }
  },
  validate: (id: string, project: string) => request<Row>(endpoint(id, '/validate'), send('POST', {project})),
  assist: async (id: string, role: StudioRole, prompt: string, project: string, stage: string, context?: StudioAssistContext): Promise<StudioAssistResponse> => {
    const symbolSignal = context ? (context as unknown as Record<symbol, AbortSignal | undefined>)[ASSIST_SIGNAL] : undefined;
    const {signal: propSignal, ...payloadContext} = context || {};
    const externalSignal = propSignal ?? symbolSignal;
    const timeoutMs = payloadContext.compile_context ? 900000 : 600000;
    const {signal, cleanup} = assistTimeoutSignal(timeoutMs, externalSignal);
    try {
      return await request<StudioAssistResponse>(endpoint(id, '/assist'), {
        ...send('POST', {role, prompt, project, stage, ...payloadContext}),
        signal,
      });
    } finally {
      cleanup();
    }
  },
  parseAssistAttachments: (files: File[]) => {
    const formData = new FormData();
    for (const file of files) {
      const displayName = (file as File & {webkitRelativePath?: string}).webkitRelativePath || file.name;
      formData.append('files', file, displayName);
    }
    return request<ParsedStudioAttachmentResult>('/studio-plugins/assist/attachments/parse', {
      method: 'POST',
      body: formData,
      signal: AbortSignal.timeout(60000),
    });
  },
  uploadFile: async (id: string, project: string, file: File, kind: MediaKind = 'audio'): Promise<StudioUploadResult> => {
    const formData = new FormData();
    formData.append('file', file, file.name);
    formData.append('project', project);
    formData.append('kind', kind);
    const data = await request<StudioUploadResult>(endpoint(id, '/uploads'), {
      method: 'POST',
      body: formData,
      signal: AbortSignal.timeout(120000),
    });
    return {...data, url: mediaLink(data.url)};
  },
  openFolder: (id: string, project: string, subdir = '') =>
    request<{ok: boolean; opened: boolean; folder_name: string}>(endpoint(id, '/open-folder'), send('POST', {project, subdir})),
  run: (id: string, project: string, action: StudioAction, control = false) =>
    request<{run_id: string}>(endpoint(id, '/runs'), send('POST', {project, action: action.id, params: action.params || {}, confirm_comfy_control: control})),
  activeRun: (id: string) => request<{active: boolean; run_id: string | null}>(endpoint(id, '/runs/active')),
  cancel: (id: string, run: string) => request(endpoint(id, `/runs/${encodeURIComponent(run)}/cancel`), send('POST')),
  events: (id: string, run: string) => new EventSource(API_URL + endpoint(id, `/runs/${encodeURIComponent(run)}/events`)),
  shelf: async (kind?: MediaKind) => {
    const {items} = await request<{items: ArtifactItem[]}>('/studio-plugins/artifact-shelf' + (kind ? '?kind=' + kind : ''));
    return items.flatMap(item => {
      const url = mediaLink(item.url);
      return url ? [{...item, url}] : [];
    });
  },
  readDocument: async (url: string) => {
    let parsed: URL;
    let base: URL;
    try {
      const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'http://127.0.0.1';
      base = new URL(API_URL || '/', origin);
      parsed = new URL(url, base);
    } catch {
      throw new Error('文档地址无效');
    }
    const basePrefix = base.pathname.replace(/\/+$/, '');
    if (parsed.origin !== base.origin || !parsed.pathname.startsWith(basePrefix + '/studio-plugins/')) {
      throw new Error('文档地址无效');
    }
    const response = await sessionFetch(url, {cache: 'no-store', signal: AbortSignal.timeout(15000)});
    if (!response.ok) throw new Error('文档读取失败');
    const reader = response.body?.getReader();
    if (!reader) return '';
    const decoder = new TextDecoder();
    let size = 0;
    let text = '';
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > 512 * 1024) throw new Error('文档过大，请打开原文件');
        text += decoder.decode(value, {stream: true});
      }
      return (text + decoder.decode()).replace(/\r\n?/g, '\n');
    } finally { await reader.cancel(); }
  },
};

const TYPES = new Set(['card_select', 'segmented', 'toggle', 'slider', 'select', 'multi_select', 'number', 'text', 'textarea', 'artifact_picker', 'file_upload']);
export function fields(value: unknown): ParameterField[] {
  return records(value).flatMap(row => {
    const id = string(row.name, row.id);
    const type = string(row.type) as ParameterField['type'];
    if (!/^[a-zA-Z][\w-]*$/.test(id) || !TYPES.has(type)) return [];
    const choices = records(row.options).flatMap(option => typeof option.value === 'string' || typeof option.value === 'number'
      ? [{value: option.value, label: string(option.label, String(option.value)), description: string(option.description)}] : []);
    const kind = string(row.kind, Array.isArray(row.accept) && row.accept.length === 1 ? row.accept[0] : undefined);
    const defaultValue = row.default;
    const normalizedDefault = (
      typeof defaultValue === 'string'
      || typeof defaultValue === 'number'
      || typeof defaultValue === 'boolean'
    )
      ? defaultValue
      : (type === 'multi_select' && Array.isArray(defaultValue) && defaultValue.every(item => typeof item === 'string')
        ? defaultValue as string[]
        : undefined);
    return [{
      id, type, label: string(row.label, id), options: choices, min: number(row.min), max: number(row.max), step: number(row.step),
      default: normalizedDefault,
      required: row.required === true, description: string(row.description),
      kind: kind === 'image' || kind === 'audio' || kind === 'video' ? kind : undefined,
      uploadAction: string(row.upload_action) || undefined,
      visible_when: Object.fromEntries(Object.entries(record(row.visible_when)).flatMap<[string, string | number | boolean | Array<string | number | boolean>]>(([key, expected]) => {
        if (typeof expected === 'string' || typeof expected === 'number' || typeof expected === 'boolean') return [[key, expected]];
        if (Array.isArray(expected)) {
          const allowed = expected.filter((item): item is string | number | boolean =>
            typeof item === 'string' || typeof item === 'number' || typeof item === 'boolean');
          return allowed.length ? [[key, allowed]] : [];
        }
        return [];
      })),
    }];
  });
}

export function actions(value: unknown): StudioAction[] {
  return records(value).flatMap(row => {
    const id = string(row.id);
    if (!id) return [];
    return [{
      id, label: string(row.label, id), params: record(row.params), fields: fields(row.fields ?? row.controls),
      variant: row.variant === 'danger' ? 'danger' : undefined, confirm: string(row.confirm) || undefined,
    }];
  });
}

export function progressEvent(value: unknown): ProgressEvent | undefined {
  const row = record(value);
  if (!['start', 'progress', 'artifact', 'log', 'result'].includes(string(row.event))) return;
  return {...row, path: mediaLink(row.path), action: typeof row.action === 'string' ? row.action : undefined,
    project_id: typeof row.project_id === 'string' ? row.project_id : undefined, refresh_projects: row.refresh_projects === true} as ProgressEvent;
}

function visual(row: Row, index: number): VisualItem {
  const id = string(row.id, row.take, row.label, String(index));
  return {
    id, title: string(row.title, row.label, row.name, row.take, id),
    url: mediaLink(row.path) ?? mediaLink(row.preview_video) ?? mediaLink(row.url),
    group: string(row.group), description: string(row.description, row.prompt),
    prompt: string(row.prompt) || undefined, status: string(row.status) || undefined,
    badges: [row.status, row.backend, row.resolution, row.aspect].filter((value): value is string => typeof value === 'string' && !!value),
    actions: actions(row.actions),
  };
}
export const galleryItems = (value: unknown) => records(record(value).items).map(visual);

function waveformPoints(raw: unknown, limit = 1000): number[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const out: number[] = [];
  for (let i = 0; i < raw.length && out.length < limit; i++) {
    const val = number(raw[i]);
    if (val !== undefined) out.push(val);
  }
  return out;
}

function audio(row: Row, index: number): AudioItem {
  const view = visual(row, index);
  const metrics = [['f0_median_hz', 'F0', ' Hz'], ['centroid_hz', '亮度', ' Hz'], ['integrated_lufs', '响度', ' LUFS'],
    ['f0_drift_pct', 'F0 漂移', '%'], ['true_peak_dbtp', '峰值', ' dBTP']];
  return {
    ...view, duration: number(row.duration_sec ?? row.duration), selected: row.selected === true,
    waveform: waveformPoints(row.waveform, 1000),
    badges: [...(view.badges || []), ...metrics.flatMap(([field, label, unit]) => number(row[field]) !== undefined ? [`${label} ${row[field]}${unit}`] : []),
      string(row.qa_status)].filter(Boolean),
  };
}
export function audioDeck(value: unknown): AudioDeckModel {
  const model = record(value);
  const rawSheet = record(model.sheet_panel);
  return {
    auditions: records(model.auditions).map((group, index) => ({
      id: string(group.id, group.voice_id, String(index)), title: string(group.title, group.name, '试听'),
      image: mediaLink(group.reference_image), takes: records(group.takes).map(audio), actions: actions(group.actions),
    })),
    tracks: records(model.tracks).map(audio),
    auditionsHeading: string(model.auditions_heading) || undefined,
    auditionsCountLabel: string(model.auditions_count_label) || undefined,
    tracksHeading: string(model.tracks_heading) || undefined,
    tracksCountLabel: string(model.tracks_count_label) || undefined,
    sheetPanel: Object.keys(rawSheet).length > 0 ? {
      title: string(rawSheet.title) || undefined,
      style: string(rawSheet.style) || undefined,
      lyrics: typeof rawSheet.lyrics === 'string' ? rawSheet.lyrics : undefined,
      scores: records(rawSheet.scores).map((item, idx) => ({
        id: string(item.id, String(idx)), label: string(item.label, item.id, '曲谱'),
        content: typeof item.content === 'string' ? item.content : '',
        url: mediaLink(item.path) ?? mediaLink(item.url),
      })),
    } : undefined,
  };
}

const video = (row: Row, index: number): VideoItem => ({
  ...visual(row, index),
  tailFrame: mediaLink(row.tail_frame) ?? mediaLink(row.last_frame),
  frames: Array.isArray(row.qa_frames) ? row.qa_frames.flatMap(item => {
    const url = mediaLink(item) ?? mediaLink(record(item).path);
    return url ? [url] : [];
  }) : [],
});
export function videoReview(value: unknown): VideoReviewModel {
  const model = record(value);
  const master = record(model.master);
  const rawDelivery = record(model.delivery);
  let delivery: DeliveryBundle | undefined;
  if (Object.keys(rawDelivery).length > 0) {
    const rawMode = string(rawDelivery.mode);
    const mode: DeliveryBundle['mode'] =
      rawMode === 'ffmpeg_master' || rawMode === 'jianying_draft' || rawMode === 'both' ? rawMode : 'none';
    const checklist = records(rawDelivery.checklist).map((item, idx) => ({
      id: string(item.id, String(idx)),
      label: string(item.label, item.id, '资料'),
      ready: item.ready === true,
      detail: string(item.detail) || undefined,
    }));
    const files = records(rawDelivery.files).flatMap((item, idx) => {
      const url = mediaLink(item.path) ?? mediaLink(item.url);
      if (!url) return [];
      return [{
        id: string(item.id, String(idx)),
        label: string(item.label, item.id, '文件'),
        url,
        kind: string(item.kind) || undefined,
      }];
    });
    const folders = records(rawDelivery.folders).map((item, idx) => ({
      id: string(item.id, String(idx)),
      label: string(item.label, '打开目录'),
      subdir: typeof item.subdir === 'string' ? item.subdir : '',
      ready: item.ready === true,
    }));
    delivery = {
      mode,
      jianyingReady: rawDelivery.jianying_ready === true,
      jianyingSummary: string(rawDelivery.jianying_summary) || undefined,
      checklist,
      files,
      folders,
    };
  }
  return {
    clips: records(model.clips).map(video),
    master: master.path ? video({...master, id: 'master', title: string(master.title, '成片')}, 0) : undefined,
    delivery,
  };
}

export function documentWorkbench(value: unknown, validation?: Row): DocumentWorkbenchModel {
  const model = record(value);
  return {
    documents: records(model.documents).map((row, index) => {
      const url = mediaLink(row.path);
      const saveAction = actions([row.save_action])[0];
      // Manifest previews may be truncated. Editable files are read in full before saving.
      const preview = typeof row.preview === 'string' ? row.preview : undefined;
      const body = typeof row.body === 'string' ? row.body : url ? undefined : preview;
      return {id: string(row.id, String(index)), title: string(row.title, row.id, '文档'),
        body, preview: !saveAction && url ? preview : undefined,
        url, saveAction};
    }),
    cards: records(model.cards ?? model.shots).map((row, index) => ({
      id: string(row.id, String(index)),
      title: string(row.title, row.label, row.id, '条目'),
      detail: [string(row.detail, row.spoken_text), string(row.prosody_instruct),
        number(row.duration_sec) === undefined ? '' : `${row.duration_sec} 秒`].filter(Boolean).join('\n'),
    })),
    checked: !!validation,
    diagnostics: (['error', 'warning'] as const).flatMap(severity => {
      const entries = validation?.[`${severity}s`];
      if (!Array.isArray(entries)) return [];
      return entries.map(item => ({severity, message: string(item, record(item).message, record(item).detail, '请核对插件校验结果')}));
    }),
  };
}
