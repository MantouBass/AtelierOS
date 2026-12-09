import {useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode} from 'react';
import {ArrowLeft, BookOpen, CircleHelp, FolderOpen, Layers, LayoutGrid, Plug, Plus, RefreshCw, Sparkles, Stethoscope} from 'lucide-react';
import ArtifactShelfDrawer from '@/components/studio-surfaces/ArtifactShelfDrawer';
import AudioDeckSurface from '@/components/studio-surfaces/AudioDeckSurface';
import DocumentWorkbenchSurface, {WorkbenchSplitHandle} from '@/components/studio-surfaces/DocumentWorkbenchSurface';
import ImageGallerySurface from '@/components/studio-surfaces/ImageGallerySurface';
import LiveProgressSurface from '@/components/studio-surfaces/LiveProgressSurface';
import ParameterFormSurface, {fieldVisible, parameterDefaults} from '@/components/studio-surfaces/ParameterFormSurface';
import PreflightPanel from '@/components/studio-surfaces/PreflightPanel';
import StageStepper from '@/components/studio-surfaces/StageStepper';
import StudioDocumentReader from '@/components/studio-surfaces/StudioDocumentReader';
import StudioDrawer from '@/components/studio-surfaces/StudioDrawer';
import VideoReviewSurface from '@/components/studio-surfaces/VideoReviewSurface';
import WorkbenchAssistDrawer, {WorkbenchAssistPanel, type WorkbenchAssistProps} from '@/components/studio-surfaces/WorkbenchAssistDrawer';
import StudioProjectHub from './StudioProjectHub';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {useStudioDraftStore} from '@/store/studioDraftStore';
import {
  BUTTON, CONTROL, PANEL, SOLID_PRIMARY_BUTTON, type ArtifactItem, type ParameterField, type ParameterFilePreview, type PreflightModel, type ProgressEvent,
  type StudioAction, type SurfaceId, type Values,
} from '@/components/studio-surfaces/types';
import {
  actions, audioDeck, connectionModels, documentWorkbench, fields, galleryItems, parameterDynamicDefaults, parameterFilePreviews, parameterRecommendation, progressEvent, record, studioApi, videoReview,
  type Capabilities, type ConnectionOption, type Plugin, type PluginGuide, type PluginView, type ProjectOption,
} from './studioPluginApi';

const errorText = (reason: unknown) => reason instanceof Error ? reason.message : '工坊操作失败';
const COMFY_ACTIONS = new Set(['start_comfyui', 'stop_comfyui']);
const DOCUMENT_ACTIONS = new Set(['create_project', 'save_document']);
const ITEM_ONLY_ACTIONS = new Set(['select_take', 'select_voice_take', 'repair_image_zit', 'delete_asset']);
const LOCAL_APPROVE_NEXT = '__approve_next_stage__';
const NUMBERED_GUIDE = /^\s*(?:[①-⑩]|[0-9０-９]+(?:[.．、)）:：](?![0-9０-９])|\s))/u;
const GUIDE_STORAGE_KEY = 'studio_plugin_guide_open';
const TOOL_BUTTON = 'ap-btn-sm inline-flex h-7 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-glass-border bg-surface/70 px-2 text-[11px] font-medium transition-colors hover:border-primary/40 hover:bg-hover-bg focus-visible:outline-primary disabled:cursor-not-allowed disabled:opacity-50';
const PREFLIGHT_BADGE = {
  ok: {label: '体检·已就绪', color: 'text-primary'},
  warn: {label: '体检·有提醒', color: 'text-status-processing-fg'},
  blocked: {label: '体检·有阻塞', color: 'text-status-failed-fg'},
};

function subscribeViewport(onChange: () => void) {
  window.addEventListener('resize', onChange);
  return () => window.removeEventListener('resize', onChange);
}
const isWideWorkbench = () => window.innerWidth >= 1280;
const serverViewport = () => false;

function actionParams(action: StudioAction) {
  return JSON.stringify(action.params ?? {}, (_, value: unknown) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right))) : value);
}

function selectedValues(definitions: ParameterField[], values: Values) {
  const admitted = definitions.filter(field => fieldVisible(field, values));
  for (const field of admitted) {
    const value = values[field.id];
    const emptyString = typeof value === 'string' && value.trim() === '';
    if (field.required && (value === undefined || emptyString || (Array.isArray(value) && value.length === 0))) {
      throw new Error(`请填写${field.label}`);
    }
  }
  return Object.fromEntries(admitted.flatMap(field => {
    const value = values[field.id];
    if (value === undefined || (field.type === 'number' && !field.required && value === '')) return [];
    return [[field.id, value]];
  }));
}

function ImagePromptWorkspace({content, promptField, negativeField, values, onChange, disabled, assistAction, primaryBar, onPrimary}: {
  content: ReactNode;
  promptField?: ParameterField;
  negativeField?: ParameterField;
  values: Values;
  onChange: (key: string, value: string) => void;
  disabled: boolean;
  assistAction: ReactNode;
  primaryBar: ReactNode;
  onPrimary: () => void;
}) {
  const workspaceRef = useRef<HTMLDivElement>(null);
  const [promptRatio, setPromptRatio] = useState<number | null>(null);
  const [negativeOpen, setNegativeOpen] = useState<boolean | null>(null);
  const negative = typeof values.negative_prompt === 'string' ? values.negative_prompt : '';
  const expanded = negativeOpen ?? Boolean(negative.trim());
  const promptId = useId();
  const negativeId = useId();
  return <div ref={workspaceRef} className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-glass-border bg-surface max-lg:h-[max(540px,80dvh)] lg:h-[calc(100dvh-7.5rem)] lg:min-h-[540px]">
    <div className="grid min-h-0 flex-1 content-start gap-4 overflow-y-auto p-3.5">{content}</div>
    <WorkbenchSplitHandle containerRef={workspaceRef} value={promptRatio} onChange={setPromptRatio}
      min={10} max={65} defaultRatio={26} label="上下拖动调整画布与提示词区高度"/>
    <section aria-label="提示词创作台" className={'flex shrink-0 flex-col gap-1.5 border-t border-glass-border bg-elevated/90 p-2.5 ' +
      (promptRatio === null ? 'min-h-[148px]' : 'min-h-[max(148px,min-content)] max-h-[65%] overflow-hidden')}
      style={promptRatio === null ? undefined : {height: `${promptRatio}%`}}>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {promptField && <label htmlFor={promptId} className="mr-auto text-xs font-semibold">{promptField.label}{promptField.required && ' *'}</label>}
        {negativeField && <button type="button" className={TOOL_BUTTON} aria-expanded={expanded} aria-controls={expanded ? negativeId : undefined}
          disabled={disabled} onClick={() => setNegativeOpen(!expanded)}>{expanded ? '收起负向提示词' : '+ 负向提示词'}</button>}
        {assistAction}
      </div>
      {negativeField && expanded && <input id={negativeId} aria-label={negativeField.label} aria-required={negativeField.required}
        className={CONTROL + ' w-full min-w-0 shrink-0'} placeholder={negativeField.description} disabled={disabled}
        value={negative} onChange={event => onChange('negative_prompt', event.target.value)}/>}
      <div className="flex min-h-0 flex-1 flex-col items-stretch gap-2.5 sm:flex-row">
        {promptField && <textarea id={promptId} aria-label={promptField.label} aria-required={promptField.required} aria-keyshortcuts="Control+Enter Meta+Enter"
          className={CONTROL + (promptRatio === null ? ' min-h-[64px]' : ' min-h-[56px]') + ' w-full min-w-0 flex-1 resize-none'} placeholder={promptField.description} disabled={disabled}
          value={typeof values.prompt === 'string' ? values.prompt : ''} onChange={event => onChange('prompt', event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Enter' || !(event.ctrlKey || event.metaKey) || event.nativeEvent.isComposing) return;
            event.preventDefault();
            if (!event.repeat) onPrimary();
          }}/>}
        {primaryBar}
      </div>
    </section>
  </div>;
}

export default function StudioPluginHost({plugin, initialView = 'workspace', routeView, onViewModeChange, onBindings, takeNewProjectRequest, drafts, onDraftChange}: {
  plugin: Plugin;
  initialView?: 'hub' | 'workspace';
  routeView?: 'hub' | 'workspace';
  onViewModeChange?: (mode: 'hub' | 'workspace') => void;
  onBindings: () => void;
  takeNewProjectRequest?: () => boolean;
  drafts?: Readonly<Record<string, string>>;
  onDraftChange?: (key: string, value: string | undefined, expected?: string) => void;
}) {
  const studioVisible = useContext(StudioVisibleContext);
  const declaration = plugin.manifest;
  const id = declaration.id;
  const configurationKey = JSON.stringify([
    plugin.bindings.compute_connection_id, plugin.bindings.comfy_root_override, plugin.bindings.workspace_dir_override,
  ]);
  const [viewMode, applyViewMode] = useState<'hub' | 'workspace'>(() =>
    (declaration.layout_mode === 'pipeline' ? routeView : undefined)
      ?? useStudioDraftStore.getState().pluginSessions[id]?.viewMode
      ?? (declaration.layout_mode === 'pipeline' && initialView === 'hub' ? 'hub' : 'workspace'));
  useEffect(() => {
    if (declaration.layout_mode === 'pipeline' && routeView) applyViewMode(routeView);
  }, [declaration.layout_mode, routeView]);
  // Local navigation (including enterProject) notifies the router; route sync never echoes back.
  const onViewModeChangeRef = useRef(onViewModeChange);
  onViewModeChangeRef.current = onViewModeChange;
  const setViewMode = useCallback((mode: 'hub' | 'workspace') => {
    applyViewMode(mode);
    onViewModeChangeRef.current?.(mode);
  }, []);
  const [capabilities, setCapabilities] = useState<Capabilities>();
  const pendingNewProject = useRef(false);
  const lastNewProjectAt = useRef(-Infinity);
  const [connections, setConnections] = useState<ConnectionOption[]>([]);
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [deletingProjectId, setDeletingProjectId] = useState('');
  const [project, setProject] = useState(() => useStudioDraftStore.getState().pluginSessions[id]?.project ?? '');
  const [stageId, setStage] = useState(() => useStudioDraftStore.getState().pluginSessions[id]?.stageId ?? '');
  const [view, setView] = useState<PluginView & {loadedKey: string; configurationKey: string; refresh: number; version: number}>();
  const manifestCache = useRef<Map<string, PluginView & {version: number}>>(new Map());
  const manifestVersion = useRef(0);
  const requestedRefresh = useRef(0);
  const forceNextManifest = useRef(false);
  const [, setManifestLoading] = useState(false);
  const [manifestError, setManifestError] = useState('');
  const [preflight, setPreflight] = useState<PreflightModel>();
  const [checkOpen, setCheckOpen] = useState<boolean>();
  const [guideOpen, setGuideOpen] = useState(() => {
    try { return window.localStorage.getItem(GUIDE_STORAGE_KEY) !== 'false'; }
    catch { return true; }
  });
  const [guideDrawerOpen, setGuideDrawerOpen] = useState(false);
  const [guideData, setGuideData] = useState<PluginGuide>();
  const [guideBusy, setGuideBusy] = useState(false);
  const [guideError, setGuideError] = useState('');
  const guideRequest = useRef(0);
  const guideId = useId();
  const guideToggle = useRef<HTMLButtonElement>(null);
  const [checkBusy, setCheckBusy] = useState(false);
  const checkRequest = useRef(0);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [boot, setBoot] = useState(0);
  const [error, setError] = useState('');
  const [validation, setValidation] = useState<Record<string, unknown>>();
  const [form, setForm] = useState<Record<string, Values>>(() => useStudioDraftStore.getState().pluginSessions[id]?.form ?? {});
  const projectSelection = useRef({project, stageId});
  useEffect(() => {
    projectSelection.current = {project, stageId};
    useStudioDraftStore.getState().setPluginSession(id, {project, stageId, viewMode, form});
  }, [id, project, stageId, viewMode, form]);
  const [actionDraft, setActionDraft] = useState<{action: StudioAction; values: Values}>();
  const createDialogRef = useRef<HTMLDialogElement>(null);
  const [hideCreateDialog, setHideCreateDialog] = useState(false);
  const createDialogOpen = studioVisible && !hideCreateDialog && actionDraft?.action.id === 'create_project';
  useEffect(() => {
    const node = createDialogRef.current;
    if (!createDialogOpen || !node) return;
    if (!node.open) {
      if (typeof node.showModal === 'function') node.showModal();
      else node.setAttribute('open', '');
    }
    return () => {
      node.close?.();
      node.removeAttribute('open');
    };
  }, [createDialogOpen]);
  const [selection, setSelection] = useState<{field?: ParameterField; action?: boolean}>();
  const [shelfItems, setShelfItems] = useState<ArtifactItem[]>([]);
  const [shelfBusy, setShelfBusy] = useState(false);
  const [shelfError, setShelfError] = useState('');
  const [runId, setRunId] = useState('');
  const [checkingRun, setCheckingRun] = useState(true);
  const [working, setWorking] = useState(false);
  const [streamRetry, setStreamRetry] = useState(0);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [eventError, setEventError] = useState('');
  const [assistOpen, setAssistOpen] = useState(false);
  const [uploadingField, setUploadingField] = useState('');
  const [uploadErrors, setUploadErrors] = useState<Record<string, string>>({});
  const [uploadedPreviews, setUploadedPreviews] = useState<Record<string, ParameterFilePreview>>({});
  const [openingSubdir, setOpeningSubdir] = useState<string | null>(null);
  const [deliveryFocusToken, setDeliveryFocusToken] = useState(0);
  const pendingDeliveryFocus = useRef<string | null>(null);
  const progressRef = useRef<HTMLDivElement>(null);
  const primaryActionRef = useRef<HTMLButtonElement>(null);
  const submission = useRef(false);
  const activeAction = useRef('');
  const completeRun = useRef<((result: ProgressEvent) => void) | null>(null);
  const shelfRequest = useRef(0);
  useLayoutEffect(() => {
    if (studioVisible) return;
    setHideCreateDialog(true);
    setCheckOpen(false);
    setGuideDrawerOpen(false);
    setAssistOpen(false);
    ++shelfRequest.current;
    setSelection(undefined);
    setShelfBusy(false);
  }, [studioVisible]);
  const currentKey = project + '::' + stageId;
  const cacheScope = JSON.stringify([id, configurationKey, refresh]);
  const manifestCacheScope = useRef(cacheScope);
  const cachedView = manifestCacheScope.current === cacheScope ? manifestCache.current.get(currentKey) : undefined;
  const currentView = view?.loadedKey === currentKey && view.configurationKey === configurationKey ? view
    : cachedView ? {...cachedView, loadedKey: currentKey, configurationKey, refresh} : undefined;
  const stage = declaration.stages.find(item => item.id === (stageId || currentView?.currentStage)) || declaration.stages[0];
  const stageKey = project + '::' + (stage?.id ?? '');
  const pipeline = declaration.layout_mode === 'pipeline';
  const showHub = pipeline && viewMode === 'hub';
  const surfaces = useMemo(() => [...new Set(pipeline ? stage?.surfaces || [] : declaration.surfaces)],
    [pipeline, stage?.surfaces, declaration.surfaces]);
  const hasDocument = surfaces.includes('document_workbench');
  const hasParameters = surfaces.includes('parameter_form');
  const mediaPair = !hasDocument && surfaces.includes('image_gallery') && surfaces.includes('audio_deck');
  const toolCanvas = !pipeline && !hasDocument && !mediaPair && hasParameters
    && (surfaces.includes('image_gallery') || surfaces.includes('video_review'));
  const guideSteps = pipeline ? stage?.guide_steps : undefined;
  const badge = preflight && PREFLIGHT_BADGE[preflight.status];
  const checkExpanded = checkOpen ?? preflight?.status === 'blocked';
  const hasSurfaceTarget = declaration.layout_mode === 'workbench' || Boolean(project);
  const stageReady = !project || Boolean(currentView && !manifestError);
  const stageUpdating = Boolean(project) && !currentView && !manifestError;
  const showSurfaces = !loading && hasSurfaceTarget && stageReady;
  const surfaceData = currentView?.surfaces;
  const parameterData = surfaceData?.parameter_form;
  const parameterDefinitions = stage?.controls ?? declaration.controls ?? record(parameterData).fields ?? capabilities?.controls ?? capabilities?.parameter_schema;
  const parameters = useMemo(() => fields(parameterDefinitions), [parameterDefinitions]);
  const stageFilePreviews: Record<string, ParameterFilePreview> = useMemo(() => ({
    ...parameterFilePreviews(parameterData),
    ...Object.fromEntries(
      parameters.flatMap(field => {
        const local = uploadedPreviews[`${stageKey}::${field.id}`];
        return local ? [[field.id, local]] : [];
      }),
    ),
  }), [parameterData, parameters, stageKey, uploadedPreviews]);
  const stageForm = form[stageKey];
  const formValues = useMemo(() => ({...parameterDefaults(parameters), ...parameterDynamicDefaults(parameterData), ...stageForm}),
    [parameters, parameterData, stageForm]);
  const imagePromptWorkbench = toolCanvas && surfaces.includes('image_gallery') && parameters.some(field => field.id === 'prompt');
  const sidebarFields = imagePromptWorkbench ? parameters.filter(field => field.id !== 'prompt' && field.id !== 'negative_prompt') : parameters;
  const promptField = imagePromptWorkbench ? parameters.find(field => field.id === 'prompt' && fieldVisible(field, formValues)) : undefined;
  const negativeField = imagePromptWorkbench ? parameters.find(field => field.id === 'negative_prompt' && fieldVisible(field, formValues)) : undefined;
  const capabilityActions = capabilities?.actions;
  const allActions = useMemo(() => actions(capabilityActions), [capabilityActions]);
  const createProject = allActions.find(action => action.id === 'create_project');
  const discovered = [...allActions, ...actions(currentView?.actions), ...actions(record(parameterData).actions)];
  const documentData = surfaceData?.document_workbench;
  const stageValidation = validation?.stageKey === stageKey ? validation : undefined;
  const documentModel = useMemo(() => documentWorkbench(documentData, stageValidation), [documentData, stageValidation]);
  const galleryData = surfaceData?.image_gallery;
  const audioData = surfaceData?.audio_deck;
  const videoData = surfaceData?.video_review;
  const gallery = useMemo(() => galleryItems(galleryData), [galleryData]);
  const audio = useMemo(() => audioDeck(audioData), [audioData]);
  const video = useMemo(() => videoReview(videoData), [videoData]);
  const itemActions = [
    ...(surfaces.includes('image_gallery') ? gallery : []),
    ...(surfaces.includes('audio_deck') ? [...audio.tracks, ...audio.auditions, ...audio.auditions.flatMap(group => group.takes)] : []),
    ...(surfaces.includes('video_review') ? [...video.clips, ...(video.master ? [video.master] : [])] : []),
  ].flatMap(item => item.actions ?? []);
  const orderedStages = [...declaration.stages].sort((left, right) => left.order - right.order);
  const stageIndex = stage ? orderedStages.findIndex(item => item.id === stage.id) : -1;
  const nextStage = stageIndex >= 0 ? orderedStages[stageIndex + 1] : undefined;
  const primary = stage?.primary_actions ?? declaration.primary_actions ?? (declaration.layout_mode === 'workbench' ? discovered.map(item => item.id) : []);
  const primaryActions = [...new Set(primary)]
    .filter(action => !COMFY_ACTIONS.has(action) && !DOCUMENT_ACTIONS.has(action) && !ITEM_ONLY_ACTIONS.has(action)
      && (action !== 'validate_project' || !hasDocument))
    .flatMap(action => {
      if (action === 'approve_gate' && !allActions.some(item => item.id === 'approve_gate')) {
        return nextStage ? [{id: LOCAL_APPROVE_NEXT, label: `确认本阶段，进入：${nextStage.title} →`}] : [];
      }
      return [discovered.find(item => item.id === action) ?? {id: action, label: action}];
    })
    .filter(action => !itemActions.some(item => item.id === action.id && (
      ITEM_ONLY_ACTIONS.has(item.id) || (!action.fields?.length && !item.fields?.length && actionParams(action) === actionParams(item))
    )));
  const stageGates = currentView?.stageGates;
  const actionStates = currentView?.actionStates;
  const approveGate = actionStates?.approve_gate;
  const deliveryFolders = !toolCanvas && surfaces.includes('video_review') ? video.delivery?.folders : undefined;
  const deliveryShortcuts = deliveryFolders ? [
    {subdir: '06_jianying_draft', label: '打开剪映包'},
    {subdir: '05_master', label: '打开成片目录'},
  ].filter(({subdir}) => deliveryFolders.some(folder => folder.ready && folder.subdir === subdir)) : [];
  const showPrimaryActions = !showHub && !loading && !manifestError && hasSurfaceTarget
    && (primaryActions.length > 0 || deliveryShortcuts.length > 0);
  const primaryButtons = primaryActions.map(action => ({
    action, gateState: actionStates?.[action.id === LOCAL_APPROVE_NEXT ? 'approve_gate' : action.id],
  }));
  const firstEnabledIndex = primaryButtons.findIndex(({gateState}) => gateState?.enabled !== false);
  const recommendedIndex = primaryButtons.findIndex(({gateState}) => gateState?.recommended === true && gateState.enabled !== false);
  const primaryIndex = recommendedIndex === -1 ? firstEnabledIndex : recommendedIndex;
  const blockedReason = showPrimaryActions && primaryActions.length > 0 && !working && !checkingRun && stageReady && !stageUpdating && firstEnabledIndex === -1
    ? primaryButtons.map(({gateState}) => gateState?.reason?.trim()).find(Boolean) : undefined;
  const approveReason = approveGate?.enabled === false ? approveGate.reason?.trim() : undefined;
  const baseBarTitle = stage?.title || declaration.name;
  const actionBarContext = working ? '任务运行中'
    : [baseBarTitle, approveReason, blockedReason !== approveReason && blockedReason].filter(Boolean).join(' · ');
  const role = stage?.model_role ?? (declaration.layout_mode === 'workbench' ? (declaration.model_roles[0]?.id ?? 'director') : undefined);
  const hasParameterAssist = !hasDocument && Boolean(role);
  const dockable = toolCanvas && hasParameterAssist;
  const [assistDocked, setAssistDocked] = useState(dockable);
  const wideViewport = useSyncExternalStore(subscribeViewport, isWideWorkbench, serverViewport);
  const canDockAssist = dockable && wideViewport;
  const dockLayout = dockable && assistDocked;
  const assistColumn = useRef<HTMLDivElement>(null);
  const boundConnection = role ? connections.find(item => item.id === plugin.bindings[`${role}_connection_id`]) : undefined;
  const defaultAssistModel = role ? (plugin.bindings[`${role}_model`] || boundConnection?.model || '') : '';
  const assistModels = useMemo(() => boundConnection
    ? Array.from(new Set([defaultAssistModel, ...connectionModels(boundConnection)].filter(Boolean)))
    : (defaultAssistModel ? [defaultAssistModel] : []), [boundConnection, defaultAssistModel]);

  useEffect(() => {
    setAssistOpen(false);
    setAssistDocked(dockable);
  }, [id, configurationKey, stageKey, dockable]);
  useEffect(() => { if (canDockAssist) setAssistOpen(false); }, [canDockAssist]);

  const setGuideVisibility = (open: boolean) => {
    setGuideOpen(open);
    try { window.localStorage.setItem(GUIDE_STORAGE_KEY, String(open)); }
    catch { /* The current view can still be toggled when storage is unavailable. */ }
  };

  const openGuideDrawer = async () => {
    const token = ++guideRequest.current;
    setGuideDrawerOpen(true);
    setGuideBusy(true);
    setGuideError('');
    try {
      const payload = await studioApi.guide(id);
      if (guideRequest.current === token) setGuideData(payload);
    } catch (reason) {
      if (guideRequest.current === token) setGuideError(errorText(reason));
    } finally {
      if (guideRequest.current === token) setGuideBusy(false);
    }
  };

  useEffect(() => {
    guideRequest.current += 1;
    setGuideDrawerOpen(false);
    setGuideData(undefined);
    setGuideBusy(false);
    setGuideError('');
  }, [id, configurationKey]);

  useEffect(() => {
    let active = true;
    const loadConnections = () => {
      studioApi.connections().then(rows => { if (active) setConnections(rows); }).catch(() => { /* optional */ });
    };
    loadConnections();
    window.addEventListener('script-toolbox-text-api-updated', loadConnections);
    return () => { active = false; window.removeEventListener('script-toolbox-text-api-updated', loadConnections); };
  }, [plugin.bindings.director_connection_id, plugin.bindings.executor_connection_id]);

  const readCheck = useCallback(async (force = true, showBusy = true) => {
    const ticket = ++checkRequest.current;
    setCheckBusy(showBusy);
    try {
      const result = force ? await studioApi.preflight(id, true) : await studioApi.preflight(id);
      if (ticket === checkRequest.current) setPreflight(result);
    } catch (reason) {
      if (ticket === checkRequest.current) setError(errorText(reason));
    } finally {
      if (ticket === checkRequest.current) setCheckBusy(false);
    }
  }, [id]);

  useEffect(() => {
    const syncComfy = (event: Event) => {
      const detail = (event as CustomEvent<{online?: boolean; source?: string}>).detail;
      const online = detail?.online;
      if (typeof online === 'boolean') {
        setPreflight(previous => previous ? {...previous, comfy_online: online} : previous);
      }
      if (detail?.source !== 'studio-host') void readCheck();
    };
    window.addEventListener('script-toolbox-comfyui-updated', syncComfy);
    return () => window.removeEventListener('script-toolbox-comfyui-updated', syncComfy);
  }, [readCheck]);

  useEffect(() => {
    const checkRequestRef = checkRequest;
    let current = true;
    setLoading(true);
    void readCheck(boot > 0, false);
    setCapabilities(undefined);
    studioApi.capabilities(id).then(features => { if (current) setCapabilities(features); })
      .catch(reason => { if (current) { setCapabilities({}); setError(errorText(reason)); } });
    (boot > 0 ? studioApi.projects(id, true) : studioApi.projects(id)).then(rows => {
      if (!current) return;
      setProjects(rows);
      setProject(previous => rows.some(item => item.id === previous) ? previous : rows[0]?.id || '');
    }).catch(reason => { if (current) setError(errorText(reason)); }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; ++checkRequestRef.current; };
  }, [id, boot, configurationKey, readCheck]);

  useEffect(() => {
    manifestCache.current.clear();
    manifestCacheScope.current = cacheScope;
  }, [cacheScope]);

  useEffect(() => {
    setManifestError('');
    const focusDelivery = pendingDeliveryFocus.current === currentKey;
    pendingDeliveryFocus.current = null;
    const cached = manifestCache.current.get(currentKey);
    if (cached && !forceNextManifest.current && !focusDelivery) {
      setView({...cached, loadedKey: currentKey, configurationKey, refresh});
      setManifestLoading(false);
      return;
    }
    setManifestLoading(Boolean(project));
    if (!project) return;
    let current = true;
    const forceRefresh = requestedRefresh.current !== refresh || forceNextManifest.current || focusDelivery;
    forceNextManifest.current = false;
    requestedRefresh.current = refresh;
    const request = forceRefresh
      ? studioApi.manifest(id, project, stageId, true)
      : studioApi.manifest(id, project, stageId);
    request.then(value => {
      if (!current) return;
      const loaded = {...value, version: ++manifestVersion.current};
      manifestCache.current.set(currentKey, loaded);
      // The adapter's default stage and its explicit gate refer to the same view.
      if (!stageId && value.currentStage) manifestCache.current.set(project + '::' + value.currentStage, loaded);
      setView({...loaded, loadedKey: currentKey, configurationKey, refresh});
      if (focusDelivery) setDeliveryFocusToken(value => value + 1);
    }).catch(reason => {
      if (!current || (reason instanceof DOMException && reason.name === 'AbortError')) return;
      setManifestError(errorText(reason));
    })
      .finally(() => { if (current) setManifestLoading(false); });
    return () => { current = false; };
  }, [id, project, stageId, currentKey, configurationKey, refresh, cacheScope]);

  useEffect(() => {
    let current = true;
    setCheckingRun(true);
    studioApi.activeRun(id).then(result => {
      if (!current || submission.current || !result.active || !result.run_id) return;
      submission.current = true;
      setWorking(true);
      setEvents([]);
      setEventError('');
      setRunId(result.run_id);
    }).catch(reason => { if (current) setError(errorText(reason)); })
      .finally(() => { if (current) setCheckingRun(false); });
    return () => { current = false; };
  }, [id, boot]);

  useEffect(() => {
    if (!runId) return;
    let current = true;
    const stream = studioApi.events(id, runId);
    const resolveOnExit = completeRun.current;
    let settled = false;
    const settleRun = (event: ProgressEvent, shouldRefresh = true) => {
      if (settled) return;
      settled = true;
      const resolve = completeRun.current;
      completeRun.current = null;
      submission.current = false;
      activeAction.current = '';
      setWorking(false);
      setRunId('');
      resolve?.(event);
      if (shouldRefresh) setRefresh(value => value + 1);
    };
    const finish = async (event: ProgressEvent) => {
      if (!current) return;
      const finishedAction = event.action || activeAction.current;
      if (event.ok === true && (finishedAction === 'delete_asset' || event.refresh_projects)) {
        manifestCache.current.clear();
      }
      if (event.ok === true && COMFY_ACTIONS.has(finishedAction)) {
        window.dispatchEvent(new CustomEvent('script-toolbox-comfyui-updated', {
          detail: {online: finishedAction === 'start_comfyui', source: 'studio-host'},
        }));
        void readCheck();
      }
      if (event.ok === true && (event.refresh_projects || event.action === 'create_project')) {
        setActionDraft(previous => previous?.action.id === 'create_project' ? undefined : previous);
        try {
          const rows = await studioApi.projects(id, true);
          if (!current) return;
          setProjects(rows);
          const created = rows.find(item => item.id === event.project_id);
          if (created) {
            for (const key of manifestCache.current.keys()) {
              if (key.startsWith(created.id + '::')) manifestCache.current.delete(key);
            }
            const switched = created.id !== projectSelection.current.project || projectSelection.current.stageId !== '';
            if (switched) {
              forceNextManifest.current = true;
              setProject(created.id);
              setStage('');
              setView(undefined);
              setManifestLoading(true);
              setManifestError('');
              setViewMode('workspace');
              settleRun(event, false);
              return;
            }
          }
        } catch (reason) {
          if (current) setError(errorText(reason));
        }
      } else if (event.ok !== true && !event.cancelled) {
        setError(event.summary || '工坊任务执行失败');
      }
      if (!current) return;
      settleRun(event, true);
    };
    stream.onmessage = message => {
      let event: ProgressEvent | undefined;
      try { event = progressEvent(JSON.parse(message.data)); }
      catch { setEventError('插件进度事件无法读取'); }
      if (!event) return;
      setEventError('');
      setEvents(previous => [...previous.slice(-255), event]);
      if (event.event !== 'result') return;
      stream.close();
      void finish(event);
    };
    const closedReadyState = typeof EventSource !== 'undefined' && typeof EventSource.CLOSED === 'number' ? EventSource.CLOSED : 2;
    let verifyingClose = false;
    stream.onerror = () => {
      if (!current || settled) return;
      if (stream.readyState === closedReadyState) {
        if (verifyingClose) return;
        verifyingClose = true;
        stream.close();
        setEventError('进度流已关闭，正在核对任务状态...');
        void studioApi.activeRun(id).then(status => {
          if (!current || settled) return;
          if (status.active && status.run_id) {
            if (status.run_id !== runId) {
              setRunId(status.run_id);
            } else {
              setEventError('进度流断开，正在重新附着运行中的任务...');
              setStreamRetry(value => value + 1);
            }
            return;
          }
          setEventError('进度流连接已中断，任务状态已重置，请刷新查看最新结果');
          settleRun({event: 'result', ok: false, summary: '进度流连接已关闭，请刷新查看最新结果'});
        }).catch(() => {
          if (!current || settled) return;
          setEventError('进度流连接已中断且无法核对后端状态，已释放操作锁');
          settleRun({event: 'result', ok: false, summary: '进度流连接已关闭，已释放操作锁'});
        });
        return;
      }
      setEventError('进度流暂时断开，正在尝试重新连接');
    };
    return () => {
      current = false;
      stream.close();
      if (!settled && resolveOnExit && completeRun.current === resolveOnExit) {
        settled = true;
        submission.current = false;
        activeAction.current = '';
        resolveOnExit({event: 'result', ok: false, summary: '工坊已离开任务视图，请重新读取结果'});
        completeRun.current = null;
      }
    };
  }, [id, runId, streamRetry, readCheck, setViewMode]);

  const validate = async () => {
    if (!project) return;
    const key = stageKey;
    setValidation(undefined);
    try { setValidation({...await studioApi.validate(id, project), stageKey: key}); }
    catch (reason) { setError(errorText(reason)); }
  };

  const run = async (action: StudioAction, dedicated: Values = {}, control = false, isolated = false): Promise<ProgressEvent> => {
    if (checkingRun) throw new Error('正在核对工坊任务，请稍候');
    if (submission.current) throw new Error('该工坊已有任务正在执行');
    if (!control && action.id !== 'create_project' && (!stageReady || stageUpdating)) {
      throw new Error('请先读取当前阶段数据');
    }
    setError('');
    submission.current = true;
    activeAction.current = action.id;
    try {
      const values = control || isolated || DOCUMENT_ACTIONS.has(action.id) ? {} : selectedValues(parameters, formValues);
      setWorking(true);
      setStreamRetry(0);
      setEvents([]);
      setEventError('');
      const result = await studioApi.run(id, action.id === 'create_project' ? '' : project,
        {...action, params: {...values, ...action.params, ...dedicated}}, control);
      return new Promise(resolve => {
        completeRun.current = event => {
          if (action.id === 'finish_master' && event.ok === true) pendingDeliveryFocus.current = currentKey;
          resolve(event);
        };
        setRunId(result.run_id);
        if (action.id !== 'create_project') setActionDraft(undefined);
      });
    } catch (reason) {
      submission.current = false;
      activeAction.current = '';
      setWorking(false);
      const msg = errorText(reason);
      if (/ComfyUI is not running|ComfyUI 未启动|ComfyUI 尚未启动|WinError 10061|ECONNREFUSED[^\n]*8188/i.test(msg)) {
        setEventError(msg);
      }
      throw reason;
    }
  };

  const dispatch = (action: StudioAction) => {
    if (checkingRun || submission.current || !stageReady || stageUpdating) return;
    if (actionStates?.[action.id]?.enabled === false) {
      setError(actionStates[action.id]?.reason || '请先完成前置步骤');
      return;
    }
    if (action.confirm && !window.confirm(action.confirm)) return;
    const actionFields = action.fields;
    if (actionFields?.length) {
      if (action.id === 'create_project') setHideCreateDialog(false);
      setActionDraft(previous => action.id === 'create_project' && previous?.action.id === action.id
        ? previous : {action, values: parameterDefaults(actionFields)});
    } else if (action.id === 'delete_asset') {
      void run(action, {}, false, true).catch(reason => setError(errorText(reason)));
    } else void run(action).catch(reason => setError(errorText(reason)));
  };

  const openShelf = async (field?: ParameterField, action = false) => {
    const ticket = ++shelfRequest.current;
    setSelection({field, action});
    setShelfItems([]);
    setShelfError('');
    setShelfBusy(true);
    try {
      const items = await studioApi.shelf(field?.kind);
      if (shelfRequest.current === ticket) setShelfItems(items);
    } catch (reason) {
      if (shelfRequest.current === ticket) setShelfError(errorText(reason));
    } finally {
      if (shelfRequest.current === ticket) setShelfBusy(false);
    }
  };
  const closeShelf = () => { ++shelfRequest.current; setSelection(undefined); };
  const setParameter = (key: string, value: Values[string]) => {
    const field = parameters.find(item => item.id === key);
    if (field?.type === 'file_upload' && value === '' && (working || checkingRun)) return;
    setForm(previous => ({...previous, [stageKey]: {...previous[stageKey], [key]: value}}));
    if (field?.type === 'file_upload' && value === '') {
      setUploadedPreviews(previous => {
        const next = {...previous};
        delete next[`${stageKey}::${key}`];
        return next;
      });
      setUploadErrors(previous => {
        const next = {...previous};
        delete next[key];
        return next;
      });
      if (field.uploadAction && project) {
        void run({id: field.uploadAction, label: field.label, params: {[key]: ''}}, {}, false, true)
          .catch(reason => setError(errorText(reason)));
      }
    }
  };
  const uploadParameterFile = async (field: ParameterField, file: File) => {
    setUploadingField(field.id);
    setUploadErrors(previous => {
      const next = {...previous};
      delete next[field.id];
      return next;
    });
    try {
      const uploaded = await studioApi.uploadFile(id, project, file, field.kind || 'audio');
      setForm(previous => ({...previous, [stageKey]: {...previous[stageKey], [field.id]: uploaded.relative_path}}));
      setUploadedPreviews(previous => ({...previous, [`${stageKey}::${field.id}`]: {name: uploaded.name, url: uploaded.url}}));
      if (field.uploadAction && project) {
        const result = await run({id: field.uploadAction, label: field.label, params: {[field.id]: uploaded.relative_path}}, {}, false, true);
        if (result.ok !== true) {
          throw new Error(result.summary || '绑定上传文件失败');
        }
      }
    } catch (reason) {
      setUploadErrors(previous => ({...previous, [field.id]: errorText(reason)}));
    } finally {
      setUploadingField('');
    }
  };
  const chooseArtifact = ({id: artifactId, kind, plugin_id, project_id, title: artifactTitle, url: artifactUrl}: ArtifactItem) => {
    const field = selection?.field;
    if (!field) return;
    const value = {artifact_ref: {id: artifactId, kind, plugin_id, project_id}};
    if (selection.action) setActionDraft(previous => previous && {...previous, values: {...previous.values, [field.id]: value}});
    else {
      setParameter(field.id, value);
      if (field.type === 'file_upload') {
        setUploadedPreviews(previous => ({...previous, [`${stageKey}::${field.id}`]: {name: artifactTitle, url: artifactUrl}}));
        if (field.uploadAction && project && !working && !checkingRun) {
          void run({id: field.uploadAction, label: field.label, params: {[field.id]: value}}, {}, false, true)
            .catch(reason => setError(errorText(reason)));
        }
      }
    }
    closeShelf();
  };

  const openProjectFolder = async (subdir = '') => {
    setOpeningSubdir(subdir);
    setError('');
    try {
      await studioApi.openFolder(id, project, subdir);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setOpeningSubdir(null);
    }
  };

  const hasLocalControl = !!preflight && allActions.some(action =>
    action.id === (preflight.comfy_online ? 'stop_comfyui' : 'start_comfyui'));
  const canStartComfy = !working && allActions.some(action => action.id === 'start_comfyui') && !preflight?.comfy_online;
  const latestResult = events.findLast(item => item.event === 'result');
  const latestPercent = events.findLast(item => item.event === 'progress')?.percent;
  const taskFailed = Boolean(eventError) || latestResult?.ok === false;
  const taskLabel = working
    ? (typeof latestPercent === 'number' && Number.isFinite(latestPercent)
      ? `任务中 ${Math.min(100, Math.max(0, latestPercent))}%` : '任务运行中')
    : taskFailed ? '任务失败' : latestResult?.ok ? '任务完成' : '任务已结束';
  const progress = (working || events.length > 0 || eventError) ? <LiveProgressSurface events={events} active={working} error={eventError}
    onDismiss={!working ? () => { setEvents([]); setEventError(''); } : undefined}
    onStartComfy={canStartComfy ? () => void run({id: 'start_comfyui', label: '启动本机 ComfyUI'}, {}, true).catch(reason => setEventError(errorText(reason))) : undefined}
    onCancel={runId ? () => void studioApi.cancel(id, runId).catch(reason => setEventError(errorText(reason))) : undefined}/> : null;
  const check = <PreflightPanel inDrawer model={preflight} busy={checkBusy || working || checkingRun} onRefresh={() => void readCheck()}
    onControl={hasLocalControl ? action => {
      if (window.confirm(action === 'stop_comfyui' ? '确认手动停止本机 ComfyUI？' : '确认手动启动本机 ComfyUI？')) {
        void run({id: action, label: action}, {}, true).catch(reason => setError(errorText(reason)));
      }
    } : undefined}/>;
  const stageRecommendation = parameters.some(field => field.id === 'image_backend') ? parameterRecommendation(parameterData) : undefined;
  const assistSessionKey = `wb::${id}::${project}::${stage?.id || ''}::${role || ''}`;
  const assistProps: Omit<WorkbenchAssistProps, 'onClose'> = {
    sessionKey: assistSessionKey, pluginName: declaration.name, fields: parameters, values: formValues,
    assistModels, defaultAssistModel, onOpenBindings: onBindings,
    onApplyField: (fieldId, text, append) => {
      const previous = formValues[fieldId];
      const separator = parameters.find(field => field.id === fieldId)?.type === 'text' ? ' ' : '\n';
      setParameter(fieldId, append && typeof previous === 'string' && previous.trim() ? `${previous.trim()}${separator}${text}` : text);
    },
    onAssist: role && plugin.bindings[`${role}_connection_id`] ? (prompt, context) =>
      studioApi.assist(id, role, prompt, project, stage?.id || '', context) : undefined,
    onParseAttachments: role && plugin.bindings[`${role}_connection_id`] ? studioApi.parseAssistAttachments : undefined,
  };
  const assistTrigger = {
    'aria-haspopup': canDockAssist ? undefined : 'dialog' as const,
    'aria-expanded': canDockAssist ? assistDocked && showSurfaces : assistOpen,
  };
  const activateAssist = (toggleDock: boolean) => {
    if (!canDockAssist) { setAssistOpen(true); return; }
    if (toggleDock) setAssistDocked(open => !open);
    else {
      setAssistDocked(true);
      (assistColumn.current?.querySelector('textarea') ?? assistColumn.current)?.focus();
    }
  };
  const assistAction = hasParameterAssist && <button type="button" className={TOOL_BUTTON} {...assistTrigger}
    onClick={() => activateAssist(false)}><Sparkles size={14} aria-hidden="true"/>AI 写词</button>;
  const parameterForm = <ParameterFormSurface fields={sidebarFields} values={formValues} onChange={setParameter}
    busy={working || checkingRun}
    compact={hasDocument} embedded={hasDocument || toolCanvas} onPick={field => void openShelf(field)}
    onUpload={uploadParameterFile} uploadingField={uploadingField} filePreviews={stageFilePreviews} uploadErrors={uploadErrors}
    recommendation={stageRecommendation}
    onSelectRecommendation={item => {
      setForm(previous => {
        const currentStageForm = previous[stageKey] || {};
        const patch: Values = {image_backend: item.engine};
        if (item.engine === 'moss') {
          if (item.style) patch.moss_style = item.style;
          patch.moss_lora = item.lora_preset || 'none';
        } else if (item.engine === 'krea2') {
          if (item.style) patch.krea2_style = item.style;
          patch.krea2_lora = item.lora_preset || 'none';
        } else if (item.engine === 'qwen21') {
          if (item.style) patch.qwen21_style = item.style;
        }
        return {...previous, [stageKey]: {...currentStageForm, ...patch}};
      });
    }}
    headerAction={imagePromptWorkbench ? undefined : assistAction}/>;
  const renderSurface = (surface: SurfaceId): ReactNode => {
    switch (surface) {
      case 'parameter_form':
        return parameterForm;
      case 'document_workbench': {
        const model = documentModel;
        const stageSupportsValidation = Boolean(
          stage?.primary_actions?.includes('validate_project')
          || declaration.primary_actions?.includes('validate_project')
          || model.documents.some(doc => doc.id === 'project.json')
        );
        const draftPrefix = `${id}::${stageKey}::`;
        const draftKey = (docId: string) => draftPrefix + docId;
        const stageDrafts = drafts && Object.fromEntries(model.documents.flatMap(({id: docId}) => {
          const draft = drafts[draftKey(docId)];
          return draft === undefined ? [] : [[docId, draft]];
        }));

        return <DocumentWorkbenchSurface key={stageKey} model={model} manifestVersion={currentView?.version ?? 0}
          sessionKey={`doc::${id}::${project}::${stage?.id || ''}::${role || ''}`}
          parameters={hasParameters && parameters.some(field => fieldVisible(field, formValues)) ? parameterForm : undefined}
          {...(stageDrafts ? {
            drafts: stageDrafts,
            onDraftChange: onDraftChange ? (docId: string, value: string | undefined, expected?: string) =>
              onDraftChange(draftKey(docId), value, expected) : undefined,
          } : {draftPrefix})}
          onSave={async action => {
            const result = await run(action);
            if (result.ok !== true) throw new Error(result.summary || '保存文档失败');
          }} onLoadDocument={studioApi.readDocument} role={role ?? undefined}
          assistModels={assistModels} defaultAssistModel={defaultAssistModel}
          onAssist={role && plugin.bindings[`${role}_connection_id`] ? async (prompt, context) => {
            const res = await studioApi.assist(id, role, prompt, project, stage?.id || '', context);
            if (res.written_documents?.length) {
              manifestCache.current.clear();
              forceNextManifest.current = true;
              setRefresh(value => value + 1);
            }
            return res;
          } : undefined}
          onParseAttachments={role && plugin.bindings[`${role}_connection_id`] ? studioApi.parseAssistAttachments : undefined}
          onValidate={project && stageSupportsValidation ? validate : undefined} onOpenBindings={onBindings}/>;
      }
      case 'image_gallery': return <ImageGallerySurface cover={mediaPair} items={gallery} onAction={dispatch}
        disabled={working || checkingRun || !stageReady || stageUpdating}/>;
      case 'audio_deck': return <AudioDeckSurface model={audio} onAction={dispatch}
        disabled={working || checkingRun || !stageReady || stageUpdating}/>;
      case 'video_review': return <VideoReviewSurface model={video} onAction={dispatch}
        disabled={working || checkingRun || !stageReady || stageUpdating}
        onOpenFolder={project ? openProjectFolder : undefined} openingSubdir={openingSubdir} deliveryFocusToken={deliveryFocusToken}/>;
      case 'live_progress':
      case 'preflight_panel':
      case 'artifact_shelf': return null;
    }
  };

  const draftGateState = actionDraft && actionDraft.action.id !== 'create_project' ? actionStates?.[actionDraft.action.id] : undefined;
  const draftGateBlocked = draftGateState?.enabled === false;
  const actionForm = actionDraft && <div className="space-y-2">
    <ParameterFormSurface title={actionDraft.action.label} fields={actionDraft.action.fields || []} values={actionDraft.values}
      onChange={(key, value) => setActionDraft(previous => previous && {...previous, values: {...previous.values, [key]: value}})}
      onPick={field => void openShelf(field, true)}/>
    {actionDraft.action.id === 'create_project' && error && <p className="text-sm text-status-failed-fg" role="alert">{error}</p>}
    <div className="flex items-center justify-end gap-2 pt-1">
      <button type="button" className={BUTTON} disabled={actionDraft.action.id === 'create_project' && working}
        onClick={() => setActionDraft(undefined)}>取消</button>
      <button type="button" className={draftGateBlocked ? BUTTON : SOLID_PRIMARY_BUTTON}
        disabled={working || checkingRun || draftGateBlocked || (actionDraft.action.id !== 'create_project' && (!stageReady || stageUpdating))} onClick={() => {
        if (draftGateBlocked) {
          setError(draftGateState.reason || '请先完成前置步骤');
          return;
        }
        setError('');
        try {
          const values = selectedValues(actionDraft.action.fields || [], actionDraft.values);
          void run(actionDraft.action, values).catch(reason => setError(errorText(reason)));
        } catch (reason) { setError(errorText(reason)); }
      }}>{actionDraft.action.id === 'create_project' && working ? '创建中…' : '确认执行'}</button>
    </div>
  </div>;

  const primaryBar = showPrimaryActions && <section aria-label="主操作栏"
    className={imagePromptWorkbench ? 'relative ml-auto flex min-w-0 shrink-0 self-end flex-col justify-end gap-1 sm:max-w-[45%]'
      : toolCanvas ? 'mt-auto grid shrink-0 gap-2 border-t border-glass-border bg-elevated p-3' : 'sticky bottom-0 z-20 flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-glass-border bg-surface py-2 pl-5 pr-14'}>
    {actionDraft && actionDraft.action.id !== 'create_project' &&
      <div className={imagePromptWorkbench ? 'absolute bottom-full right-0 z-20 mb-2 max-h-[min(45dvh,18rem)] w-[min(22rem,80vw)] overflow-y-auto rounded-xl border border-glass-border bg-surface p-3'
        : 'max-h-[45dvh] min-w-0 basis-full overflow-y-auto'}>{actionForm}</div>}
    <p aria-live="polite" className={toolCanvas && !working && !blockedReason ? 'sr-only' : 'text-xs text-text-secondary'}>{actionBarContext}</p>
    <div className={imagePromptWorkbench ? 'flex flex-wrap items-center justify-end gap-2' : toolCanvas ? 'grid gap-2' : 'flex flex-wrap items-center gap-2'}>
      {primaryButtons.map(({action, gateState}, index) => {
        const gateBlocked = gateState?.enabled === false;
        const isPrimaryStyle = !gateBlocked && (recommendedIndex !== -1 ? gateState?.recommended === true : index === firstEnabledIndex);
        return <button key={action.id} type="button" ref={imagePromptWorkbench && index === primaryIndex ? primaryActionRef : undefined}
          className={(isPrimaryStyle ? SOLID_PRIMARY_BUTTON : BUTTON) + (imagePromptWorkbench ? ' self-end min-h-8 px-3 text-xs' : '')}
          disabled={working || checkingRun || !stageReady || stageUpdating || gateBlocked}
          title={gateBlocked ? (gateState.reason?.trim() || '请先完成前置步骤') : undefined}
          onClick={() => {
            if (gateBlocked) return;
            if (action.id === LOCAL_APPROVE_NEXT && nextStage) {
              setStage(nextStage.id); setView(undefined); setManifestLoading(Boolean(project));
              setManifestError(''); setActionDraft(undefined);
              return;
            }
            dispatch(action);
          }}>{action.label}</button>;
      })}
      {deliveryShortcuts.map(({subdir, label}) => <button key={subdir} type="button" className={BUTTON}
        disabled={openingSubdir !== null} onClick={() => void openProjectFolder(subdir)}>{label}</button>)}
    </div>
  </section>;
  const otherSurfaces = surfaces.filter(surface => {
    if (surface === 'live_progress' || surface === 'preflight_panel' || surface === 'artifact_shelf') return false;
    if (surface === 'parameter_form') return !hasDocument && !mediaPair && !toolCanvas;
    return !mediaPair || (surface !== 'image_gallery' && surface !== 'audio_deck');
  });
  const content = otherSurfaces.map(surface => {
    const fillDocument = surface === 'document_workbench';
    return <fieldset key={surface} disabled={stageUpdating} className={'min-w-0 border-0 p-0'
      + (fillDocument ? ' flex min-h-0 flex-col' : '')}>
      {renderSurface(surface)}
    </fieldset>;
  });

  const enterProject = (projectId: string) => {
    setViewMode('workspace');
    if (projectId === project) return;
    setProject(projectId);
    setStage('');
    setView(undefined);
    setManifestLoading(true);
    setManifestError('');
    setActionDraft(undefined);
  };

  const openCreateProject = useCallback(() => {
    if (!createProject) return;
    setError('');
    setHideCreateDialog(false);
    setActionDraft(previous => previous?.action.id === 'create_project'
      ? previous : {action: createProject, values: parameterDefaults(createProject.fields || [])});
  }, [createProject]);

  useLayoutEffect(() => {
    if (!studioVisible) {
      pendingNewProject.current = false;
      lastNewProjectAt.current = -Infinity;
      return;
    }
    const consume = () => {
      if (!pendingNewProject.current || loading || !capabilities || checkingRun) return;
      pendingNewProject.current = false;
      if (working || !createProject) return;
      lastNewProjectAt.current = performance.now();
      openCreateProject();
    };
    const request = () => {
      if (performance.now() - lastNewProjectAt.current < 300) return;
      pendingNewProject.current = true;
      consume();
    };
    window.addEventListener('script-toolbox-new-project', request);
    if (takeNewProjectRequest?.()) pendingNewProject.current = true;
    consume();
    return () => window.removeEventListener('script-toolbox-new-project', request);
  }, [studioVisible, loading, capabilities, checkingRun, working, createProject, openCreateProject, takeNewProjectRequest]);

  const deleteProject = async (item: ProjectOption) => {
    if (working || checkingRun || deletingProjectId) return;
    setDeletingProjectId(item.id);
    setError('');
    try {
      await studioApi.deleteProject(id, item.id);
      useStudioDraftStore.getState().clearProjectState(id, item.id);
      setForm(previous => Object.fromEntries(Object.entries(previous).filter(([key]) => !key.startsWith(item.id + '::'))));
      for (const key of manifestCache.current.keys()) {
        if (key.startsWith(item.id + '::')) manifestCache.current.delete(key);
      }
      if (project === item.id) {
        setProject('');
        setStage('');
        setView(undefined);
        setManifestError('');
        setManifestLoading(false);
      }
      const rows = await studioApi.projects(id, true);
      setProjects(rows);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setDeletingProjectId('');
    }
  };

  const toolColumns = imagePromptWorkbench
    ? (dockLayout ? 'lg:grid-cols-[268px_minmax(0,1fr)] xl:grid-cols-[268px_minmax(0,1fr)_312px] 2xl:grid-cols-[280px_minmax(0,1fr)_330px]'
      : 'lg:grid-cols-[268px_minmax(0,1fr)] 2xl:grid-cols-[280px_minmax(0,1fr)]')
    : (dockLayout ? 'lg:grid-cols-[280px_minmax(0,1fr)] xl:grid-cols-[280px_minmax(0,1fr)_312px]'
      : 'lg:grid-cols-[280px_minmax(0,1fr)]');

  return <div className="flex h-full min-h-0 min-w-0 flex-col bg-background text-foreground">
    <header aria-label="工坊顶栏" className="ap-glass flex h-[44px] shrink-0 items-center justify-between gap-3 overflow-x-auto px-4 sm:px-5">
      <div className="flex shrink-0 items-center gap-2.5">
        <a href="#/plugins" aria-label="返回工坊" className={TOOL_BUTTON + ' text-text-secondary hover:text-primary'}><ArrowLeft size={14}/>工坊</a>
        <span aria-hidden="true" className="h-4 w-px bg-glass-border"/>
        <h1 className="max-w-56 truncate text-[13.5px] font-bold text-primary" title={declaration.name}>{declaration.name}</h1>
        <span className="whitespace-nowrap rounded-full border border-glass-border px-2 py-0.5 font-mono text-[10px] font-bold text-text-secondary">
          {pipeline ? '多闸门' : '单工具 Workbench'}
        </span>
        {pipeline && !showHub && <button type="button" className={TOOL_BUTTON + ' text-text-secondary hover:text-primary'}
          onClick={() => setViewMode('hub')}>
          <LayoutGrid size={14} aria-hidden="true"/>项目大厅
        </button>}
      </div>
      <div className="flex shrink-0 items-center gap-2 whitespace-nowrap">
        {!showHub && !!projects.length && <label className="flex items-center"><span className="sr-only">项目</span>
          <select className="h-7 max-w-48 rounded-lg border border-glass-border bg-surface px-2 text-[11px] text-foreground" value={project} onChange={event => enterProject(event.target.value)}>
            {projects.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
          </select>
        </label>}
        {!showHub && project && <button type="button" className={TOOL_BUTTON} title="在系统文件管理器中打开当前项目目录"
          disabled={openingSubdir !== null} onClick={() => void openProjectFolder('')}>
          <FolderOpen size={14} aria-hidden="true"/>打开目录
        </button>}
        {createProject && <button type="button" aria-label="新建项目" className={TOOL_BUTTON} disabled={working || checkingRun} onClick={openCreateProject}><Plus size={14}/>新建</button>}
        {progress && <button type="button" className={TOOL_BUTTON + (taskFailed ? ' text-status-failed-fg'
          : working ? ' text-status-processing-fg' : ' text-status-completed-fg')}
          onClick={() => progressRef.current?.scrollIntoView?.({behavior: 'smooth', block: 'nearest'})}>{taskLabel}</button>}
        {hasParameterAssist && <button type="button" className={TOOL_BUTTON} {...assistTrigger}
          onClick={() => activateAssist(true)}><Sparkles size={14} aria-hidden="true"/>AI 助手</button>}
        <button type="button" className={TOOL_BUTTON} aria-label="连接绑定" onClick={onBindings}><Plug size={14}/>绑定</button>
        <button type="button" className={TOOL_BUTTON} onClick={() => void openShelf()}><Layers size={14}/>素材架</button>
        <button type="button" className={TOOL_BUTTON} aria-haspopup="dialog" aria-expanded={guideDrawerOpen} onClick={() => void openGuideDrawer()}>
          <BookOpen size={14} aria-hidden="true"/>使用指引
        </button>
        <button type="button" className={TOOL_BUTTON} aria-haspopup="dialog" aria-expanded={checkExpanded} onClick={() => setCheckOpen(!checkExpanded)}>
          {badge ? <span className={'inline-flex items-center gap-2 font-mono ' + badge.color}>
            <span aria-hidden="true" className="size-1.5 rounded-full bg-current"/>{badge.label}
          </span> : '体检'}
        </button>
      </div>
    </header>
    {showHub ? (!loading ? <StudioProjectHub plugin={plugin} projects={projects} preflight={preflight}
      canCreate={Boolean(createProject) && !working && !checkingRun}
      onSelectProject={enterProject} onCreateProject={openCreateProject} onOpenPreflight={() => setCheckOpen(true)}
      onDeleteProject={deleteProject} deletingId={deletingProjectId}
      error={createDialogOpen ? '' : error} onDismissError={() => setError('')}/>
      : <div className="flex flex-1 items-center justify-center p-6"><p role="status" className="text-sm text-text-secondary">正在读取项目大厅</p></div>) : <>
    {pipeline && <div className="ap-wrap mx-auto w-full shrink-0 px-4 pt-3 sm:px-5">
      <div className="ap-glass flex min-w-0 items-center gap-3 rounded-xl border border-glass-border px-3 py-2">
        <StageStepper layoutMode={declaration.layout_mode} stages={declaration.stages} activeStage={stage?.id}
          statuses={currentView?.statuses || {}} stageGates={stageGates}
          onSelect={value => {
            if (value === (stageId || currentView?.currentStage)) return;
            if (stageGates?.[value]?.unlocked === false) return;
            setStage(value); setView(undefined); setManifestLoading(Boolean(project));
            setManifestError(''); setActionDraft(undefined);
          }}/>
        {!!guideSteps?.length && <button type="button" ref={guideToggle} className={TOOL_BUTTON + ' text-text-secondary'}
          aria-expanded={guideOpen} aria-controls={guideOpen ? guideId : undefined} onClick={() => setGuideVisibility(!guideOpen)}>
          <CircleHelp size={14} aria-hidden="true"/>本步提示
        </button>}
      </div>
    </div>}
    <div className="ap-wrap mx-auto flex min-h-0 w-full min-w-0 flex-1 flex-col gap-4 overflow-y-auto px-4 pb-6 pt-4 sm:px-5">
    {guideOpen && !!guideSteps?.length && <aside aria-label="流程提示" id={guideId}
      className="ap-glass flex shrink-0 items-start justify-between gap-3 rounded-xl border border-glass-border px-3.5 py-2.5 text-xs text-text-secondary">
      <div className="min-w-0 space-y-1">
        <p className="font-mono font-bold text-primary">★ 流程提示</p>
        <ol aria-label="操作指引" className="flex flex-col flex-wrap gap-1">
          {guideSteps.map((step, index) => <li key={index} className="flex min-w-0 max-w-full items-baseline gap-1">
            {!NUMBERED_GUIDE.test(step) && <span aria-hidden="true" className="shrink-0 text-primary">{index + 1}.</span>}
            <span className="min-w-0 [overflow-wrap:anywhere]">{step}</span>
          </li>)}
        </ol>
      </div>
      <button type="button" className="shrink-0 rounded-md px-2 py-1 hover:bg-hover-bg hover:text-foreground"
        onClick={() => { setGuideVisibility(false); guideToggle.current?.focus(); }}>收起</button>
    </aside>}
    {(manifestError || (error && !createDialogOpen)) && <div className={PANEL + ' flex flex-wrap items-center gap-3'}><span role="alert" className="text-sm text-status-failed-fg">{manifestError || error}</span>
      <button type="button" className={BUTTON} onClick={() => {
        setError(''); setManifestError('');
        if (!manifestError) setBoot(value => value + 1);
        setManifestLoading(Boolean(project)); setRefresh(value => value + 1);
      }}><RefreshCw size={15}/>重新读取</button>
    </div>}
    {loading && <p role="status" className="text-sm text-text-secondary">正在读取工坊</p>}
    {!loading && !hasSurfaceTarget && <p className={PANEL + ' text-sm text-text-secondary'}>此工作区暂无可读取项目</p>}
    {!loading && !manifestError && stageUpdating && <p role="status" className="text-sm text-text-secondary">正在读取当前阶段数据</p>}
    {showSurfaces && (toolCanvas ? <div className={'grid shrink-0 items-start gap-3 ' + toolColumns}>
      <div className="ap-glass flex min-w-0 flex-col overflow-hidden rounded-xl border border-glass-border lg:sticky lg:top-0 lg:max-h-[calc(100dvh-7.5rem)]">
        <div className="min-h-0 flex-1 overflow-y-auto">
          <fieldset disabled={stageUpdating} className="min-w-0 border-0 p-0 m-0">{parameterForm}</fieldset>
        </div>
        {!imagePromptWorkbench && primaryBar}
      </div>
      {imagePromptWorkbench ? <ImagePromptWorkspace key={`${id}::${stageKey}`} content={content} promptField={promptField} negativeField={negativeField}
        values={formValues} onChange={setParameter} disabled={stageUpdating} assistAction={assistAction} primaryBar={primaryBar}
        onPrimary={() => primaryActionRef.current?.click()}/> : <div className="grid min-w-0 content-start gap-4">{content}</div>}
      {canDockAssist && assistDocked && <div ref={assistColumn} tabIndex={-1} className="hidden xl:flex xl:flex-col min-w-0 min-h-0">
        <WorkbenchAssistPanel key={assistSessionKey} {...assistProps} onClose={() => setAssistDocked(false)}/>
      </div>}
    </div> : <div className="grid min-w-0 shrink-0 content-start gap-4">
      {mediaPair && <fieldset disabled={stageUpdating} className="grid min-w-0 items-start gap-[18px] lg:grid-cols-[minmax(300px,360px)_minmax(0,1fr)] xl:grid-cols-[clamp(320px,27vw,400px)_minmax(0,1fr)]">
        <div className="grid min-w-0 gap-4">{renderSurface('image_gallery')}{hasParameters && parameterForm}</div>
        {renderSurface('audio_deck')}
      </fieldset>}
      {content}
    </div>)}
    {progress && <div ref={progressRef} className="shrink-0">{progress}</div>}
    {!showPrimaryActions && actionDraft?.action.id !== 'create_project' && actionForm}
    </div>
    </>}
    {!toolCanvas && primaryBar}
    {createDialogOpen
      ? <dialog ref={createDialogRef} aria-label="新建项目" aria-modal="true"
          className="fixed inset-0 z-40 m-auto max-h-[85vh] w-[min(92vw,34rem)] overflow-auto rounded-xl border border-glass-border bg-elevated p-4 text-foreground shadow-xl backdrop:bg-black/50"
          onCancel={event => { event.preventDefault(); if (!working) setActionDraft(undefined); }}
          onKeyDown={event => {
            if (event.key === 'Escape' && typeof event.currentTarget.showModal !== 'function' && !working) {
              setActionDraft(undefined);
            }
          }}
          onClick={event => { if (event.target === createDialogRef.current && !working) setActionDraft(undefined); }}>
          {actionForm}
        </dialog>
      : null}
    {hasParameterAssist && !canDockAssist && <WorkbenchAssistDrawer key={assistSessionKey} {...assistProps}
      open={assistOpen} onClose={() => setAssistOpen(false)}/>}
    <StudioDrawer title="使用指引" icon={<BookOpen size={17}/>} open={guideDrawerOpen} closeLabel="关闭使用指引" onClose={() => setGuideDrawerOpen(false)}>
      <div className="space-y-4">
        {guideBusy && <p role="status" className="text-sm text-text-secondary">正在读取插件使用指引</p>}
        {guideError && <p role="alert" className="text-sm text-status-failed-fg">{guideError}</p>}
        {declaration.description && <p className="text-xs leading-relaxed text-text-secondary">{declaration.description}</p>}
        {!!(guideData?.guide_steps?.length || declaration.guide_steps?.length) && <section className="px-well space-y-1.5 p-3">
          <h3 className="font-mono text-xs font-bold text-primary">快速上手</h3>
          <ol className="space-y-1 text-xs text-foreground">
            {(guideData?.guide_steps?.length ? guideData.guide_steps : declaration.guide_steps || []).map((step, index) => (
              <li key={index} className="flex items-baseline gap-1.5">
                {!NUMBERED_GUIDE.test(step) && <span aria-hidden="true" className="shrink-0 font-mono text-primary">{index + 1}.</span>}
                <span className="min-w-0 [overflow-wrap:anywhere]">{step}</span>
              </li>
            ))}
          </ol>
        </section>}
        {guideData?.markdown ? (
          <div className="space-y-3">
            <StudioDocumentReader id="GUIDE.md" title={guideData.name || declaration.name} text={guideData.markdown}/>
          </div>
        ) : (!guideBusy && !!declaration.stages.length && <section className="space-y-2.5">
          <h3 className="font-mono text-xs font-bold text-primary">各阶段指引</h3>
          {orderedStages.map(item => (
            <div key={item.id} className="px-well space-y-1 p-3">
              <p className="text-xs font-semibold text-foreground">{item.order}. {item.title}</p>
              {!!item.guide_steps?.length && <ol className="space-y-1 text-xs text-text-secondary">
                {item.guide_steps.map((step, index) => <li key={index}>{step}</li>)}
              </ol>}
            </div>
          ))}
        </section>)}
      </div>
    </StudioDrawer>
    <StudioDrawer title="环境体检" icon={<Stethoscope size={17}/>} open={checkExpanded} onClose={() => setCheckOpen(false)}>{check}</StudioDrawer>
    <ArtifactShelfDrawer items={shelfItems} kind={selection?.field?.kind} open={!!selection} busy={shelfBusy} error={shelfError}
      onClose={closeShelf} onSelect={selection?.field ? chooseArtifact : undefined}/>
  </div>;
}
