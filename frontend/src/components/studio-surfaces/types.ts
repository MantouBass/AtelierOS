export type LayoutMode = 'pipeline' | 'workbench';
export type StudioRole = 'director' | 'executor';
export type SurfaceId = 'document_workbench' | 'parameter_form' | 'image_gallery' | 'audio_deck'
  | 'video_review' | 'live_progress' | 'preflight_panel' | 'artifact_shelf';

export type MediaKind = 'image' | 'audio' | 'video';
export interface ArtifactRef { plugin_id: string; project_id: string; id: string; kind: MediaKind }
export interface ArtifactItem extends ArtifactRef { title: string; plugin_name: string; url: string }
export type ParamValue = string | number | boolean | string[] | {artifact_ref: ArtifactRef};
export type Values = Record<string, ParamValue>;

export type VisibilityValue = string | number | boolean;

export interface ParameterField {
  id: string;
  label: string;
  type: 'card_select' | 'segmented' | 'toggle' | 'slider' | 'select' | 'multi_select' | 'number' | 'text' | 'textarea' | 'artifact_picker' | 'file_upload';
  options?: { value: string | number; label: string; description?: string }[];
  default?: ParamValue;
  visible_when?: Record<string, VisibilityValue | VisibilityValue[]>;
  min?: number;
  max?: number;
  step?: number;
  required?: boolean;
  description?: string;
  kind?: MediaKind;
  uploadAction?: string;
}

export interface StudioUploadResult {
  name: string;
  relative_path: string;
  url?: string;
  kind: MediaKind;
  size_bytes: number;
}

export interface ParameterFilePreview {
  name: string;
  url?: string;
}

export interface ParameterRecommendationItem {
  engine: string;
  label: string;
  style?: string;
  style_label?: string;
  lora_preset?: string;
  lora_label?: string;
  note?: string;
  recommended?: boolean;
}

export interface ParameterRecommendation {
  recommended_backend: string;
  reason?: string;
  items: ParameterRecommendationItem[];
}

export interface StudioAction {
  id: string;
  label: string;
  params?: Record<string, unknown>;
  fields?: ParameterField[];
  variant?: 'default' | 'danger';
  confirm?: string;
}
export type ActionHandler = (action: StudioAction) => void;

export interface StageGateState {
  unlocked: boolean;
  reason?: string;
}

export interface ActionGateState {
  enabled: boolean;
  reason?: string;
  recommended?: boolean;
}

export interface StudioStage {
  id: string;
  title: string;
  order: number;
  stage_group: 'creative' | 'execution';
  model_role?: StudioRole | null;
  approval_required?: boolean;
  surfaces: SurfaceId[];
  primary_actions?: string[];
  guide_steps?: string[];
}

export interface DocumentItem {
  id: string;
  title: string;
  body?: string;
  preview?: string;
  url?: string;
  saveAction?: StudioAction;
}

export interface DocumentWorkbenchModel {
  documents: DocumentItem[];
  cards?: {id: string; title: string; detail: string}[];
  diagnostics?: {severity: 'error' | 'warning'; message: string}[];
  checked?: boolean;
}

export type StudioAttachmentKind = 'text' | 'image' | 'file';

export interface StudioAssistAttachment {
  name: string;
  kind: StudioAttachmentKind;
  content?: string;
  media_type?: string;
  data?: string;
  truncated?: boolean;
}

export interface ParsedStudioAttachment extends StudioAssistAttachment {
  content: string;
  media_type: string;
  data: string;
  width: number;
  height: number;
  char_count: number;
  original_chars: number;
  truncated: boolean;
  size_bytes: number;
}

export interface ParsedStudioAttachmentResult {
  attachments: ParsedStudioAttachment[];
  skipped: {name: string; reason: string}[];
}

export interface StudioAssistToolEvent {
  tool: string;
  args_summary?: string;
  ok: boolean;
  summary?: string;
}

export interface StudioAssistResponse {
  text: string;
  tool_events?: StudioAssistToolEvent[];
  written_documents?: string[];
  validation_passed?: boolean;
  validation_errors?: string[];
}

export type StudioAssistReply = string | StudioAssistResponse;

export const ASSIST_SIGNAL = Symbol('assistSignal');

export function attachAssistSignal(context: StudioAssistContext, signal: AbortSignal): StudioAssistContext {
  Object.defineProperty(context, ASSIST_SIGNAL, {value: signal, enumerable: false, configurable: true});
  return context;
}

export function readAssistSignal(context?: StudioAssistContext): AbortSignal | undefined {
  if (!context) return undefined;
  return context.signal ?? (context as unknown as Record<symbol, AbortSignal | undefined>)[ASSIST_SIGNAL];
}

export interface StudioAssistContext {
  document_id?: string;
  document_content?: string;
  diagnostics?: string[];
  compile_context?: string;
  attachments?: StudioAssistAttachment[];
  model?: string;
  signal?: AbortSignal;
}

export interface VisualItem {
  id: string;
  title: string;
  url?: string | null;
  group?: string;
  description?: string;
  prompt?: string;
  status?: string;
  badges?: string[];
  actions?: StudioAction[];
}

export interface AudioItem extends VisualItem {
  duration?: number;
  waveform?: number[];
  selected?: boolean;
}

export interface ScoreSheetItem {
  id: string;
  label: string;
  content: string;
  url?: string;
}

export interface SongSheetPanel {
  title?: string;
  style?: string;
  lyrics?: string;
  scores: ScoreSheetItem[];
}

export interface AudioDeckModel {
  auditionsHeading?: string;
  auditionsCountLabel?: string;
  tracksHeading?: string;
  tracksCountLabel?: string;
  sheetPanel?: SongSheetPanel;
  auditions: {id: string; title: string; image?: string; takes: AudioItem[]; actions?: StudioAction[]}[];
  tracks: AudioItem[];
}

export interface DeliveryChecklistItem {
  id: string;
  label: string;
  ready: boolean;
  detail?: string;
}

export interface DeliveryFileItem {
  id: string;
  label: string;
  url: string;
  kind?: string;
}

export interface DeliveryFolderItem {
  id: string;
  label: string;
  subdir: string;
  ready: boolean;
}

export interface DeliveryBundle {
  mode: 'none' | 'ffmpeg_master' | 'jianying_draft' | 'both';
  jianyingReady: boolean;
  jianyingSummary?: string;
  checklist: DeliveryChecklistItem[];
  files: DeliveryFileItem[];
  folders: DeliveryFolderItem[];
}

export interface VideoItem extends VisualItem { frames?: string[]; tailFrame?: string }
export interface VideoReviewModel { clips: VideoItem[]; master?: VideoItem; delivery?: DeliveryBundle }

export interface PreflightModel {
  status: 'ok' | 'warn' | 'blocked';
  comfy_online?: boolean;
  checks: { id: string; label: string; status: string; detail?: string; fix_hint?: string }[];
}

export interface ProgressEvent {
  event: 'start' | 'progress' | 'artifact' | 'log' | 'result';
  message?: string;
  summary?: string;
  text?: string;
  current_item?: string;
  percent?: number;
  completed?: number;
  total?: number;
  path?: string;
  kind?: MediaKind;
  item_id?: string;
  ok?: boolean;
  cancelled?: boolean;
  refresh_manifest?: boolean;
  refresh_projects?: boolean;
  project_id?: string;
  action?: string;
}

export const PANEL = 'px-panel p-3';
export const CONTROL = 'px-well px-2.5 py-1.5 text-xs text-foreground';
export const BUTTON = 'px-btn min-h-7 px-2.5 py-1 text-xs';
export const PRIMARY_BUTTON = 'px-btn px-btn-primary min-h-7 px-2.5 py-1 text-xs';
export const SOLID_PRIMARY_BUTTON = 'px-btn px-btn-gold min-h-7 border-primary bg-primary px-2.5 py-1 text-xs font-semibold text-on-accent';
