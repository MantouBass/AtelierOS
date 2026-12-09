import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import StudioPluginCenter from './StudioPluginCenter';
import {studioApi, type Plugin} from './studioPluginApi';
import {useStudioDraftStore} from '@/store/studioDraftStore';

const bind = {director_connection_id: '', executor_connection_id: '', compute_connection_id: '', comfy_root_override: '', workspace_dir_override: ''};
const guideStorageKey = 'studio_plugin_guide_open';
const workbench: Plugin = {
  source_type: 'local', plugin_dir: 'local-fixture', bindings: bind,
  manifest: {
    id: 'fixture', name: '任意新单工具', version: '1.0.0', layout_mode: 'workbench',
    stages: [], surfaces: ['parameter_form', 'image_gallery'],
    controls: [{name: 'prompt', label: '提示词', type: 'text', required: true}],
    compute_profiles: [], model_roles: [],
  },
};
let plugins: Plugin[];

function mockEventStream() {
  const stream: Pick<EventSource, 'onmessage' | 'close'> = {onmessage: null, close: vi.fn()};
  const open = vi.spyOn(studioApi, 'events').mockReturnValue(stream as EventSource);
  return {open, close: stream.close, deliver: (data: object) => act(() => {
    stream.onmessage?.call(stream as EventSource, new MessageEvent('message', {data: JSON.stringify(data)}));
  })};
}

async function openSource(name: string) {
  const editor = screen.queryByRole('textbox', {name});
  if (editor) return editor;
  const edit = await screen.findByRole('button', {name: '源码编辑'});
  await waitFor(() => expect(edit).toBeEnabled());
  fireEvent.click(edit);
  return screen.findByRole('textbox', {name});
}

beforeEach(() => {
  window.localStorage.removeItem(guideStorageKey);
  useStudioDraftStore.getState().clearAll();
  plugins = [workbench];
  vi.spyOn(studioApi, 'plugins').mockImplementation(async () => plugins);
  vi.spyOn(studioApi, 'preflight').mockResolvedValue({status: 'ok', checks: []});
  vi.spyOn(studioApi, 'projects').mockResolvedValue([{id: 'demo', title: '合成样例'}]);
  vi.spyOn(studioApi, 'activeRun').mockResolvedValue({active: false, run_id: null});
  vi.spyOn(studioApi, 'capabilities').mockResolvedValue({actions: [{id: 'generate', label: '运行样例'}]});
  vi.spyOn(studioApi, 'guide').mockResolvedValue({
    plugin_id: 'fixture', name: '任意新单工具', guide_steps: [], stages: [], markdown: '',
  });
  vi.spyOn(studioApi, 'manifest').mockResolvedValue({currentStage: 'draft', statuses: {}, surfaces: {
    image_gallery: {items: [{id: 'a', title: '生成图'}]},
  }});
});
afterEach(() => {
  window.localStorage.removeItem(guideStorageKey);
  useStudioDraftStore.getState().clearAll();
  vi.restoreAllMocks();
});

it('mounts, binds and unmounts a directory through the center', async () => {
  plugins = [];
  const mount = vi.spyOn(studioApi, 'mount').mockImplementation(async () => {
    const plugin = {...workbench, manifest: {...workbench.manifest, model_roles: [{id: 'director' as const, label: '导演模型'}]}};
    plugins = [plugin];
    return plugin;
  });
  vi.spyOn(studioApi, 'connections').mockResolvedValue([{id: 'director', name: '测试供应商', kind: 'online', enabled: true, text_capable: true}]);
  const setBindings = vi.spyOn(studioApi, 'bindings').mockImplementation(async (_plugin, bindings) => {
    plugins = [{...plugins[0], bindings}];
    return plugins[0];
  });
  const remove = vi.spyOn(studioApi, 'unmount').mockImplementation(async () => {plugins = []; return {ok: true};});
  render(<StudioPluginCenter/>);
  expect(await screen.findByText('暂无插件')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '挂载本地目录'}));
  fireEvent.change(screen.getByLabelText('插件文件夹的完整路径'), {target: {value: 'local-fixture'}});
  expect(screen.getByRole('button', {name: '确认挂载'})).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', {name: '确认挂载'}));
  expect(mount).toHaveBeenCalledExactlyOnceWith('local-fixture');
  expect(await screen.findByRole('link', {name: '打开实验室'})).toHaveAttribute('href', '#/plugins/fixture');
  fireEvent.click(screen.getByRole('button', {name: '绑定'}));
  fireEvent.change(await screen.findByLabelText('导演模型'), {target: {value: 'director'}});
  fireEvent.click(screen.getByRole('button', {name: '保存绑定'}));
  await waitFor(() => expect(setBindings).toHaveBeenCalledExactlyOnceWith('fixture', {...bind, director_connection_id: 'director'}));
  fireEvent.click(screen.getByRole('button', {name: '卸载 任意新单工具'}));
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: '确认卸载'}));
  expect(await screen.findByText('暂无插件')).toBeVisible();
  expect(remove).toHaveBeenCalledExactlyOnceWith('fixture');
});

it('fills a picked folder without granting trust or mounting, and keeps manual input after cancellation', async () => {
  plugins = [];
  const original = 'D:/旧插件';
  const selected = 'D:/合成插件';
  let finishPick!: (result: {path: string; cancelled: boolean}) => void;
  const pick = vi.spyOn(studioApi, 'pickDirectory')
    .mockRejectedValueOnce(new Error('选择窗口暂不可用'))
    .mockImplementationOnce(() => new Promise(resolve => { finishPick = resolve; }))
    .mockResolvedValueOnce({path: '', cancelled: true});
  const mount = vi.spyOn(studioApi, 'mount');
  render(<StudioPluginCenter/>);
  await screen.findByText('暂无插件');
  fireEvent.click(screen.getByRole('button', {name: '挂载本地目录'}));
  const path = screen.getByRole('textbox', {name: '插件文件夹的完整路径'});
  const trust = screen.getByRole('checkbox');
  fireEvent.change(path, {target: {value: '  ' + original + '  '}});
  fireEvent.click(trust);
  fireEvent.click(screen.getByRole('button', {name: '选择文件夹'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('选择窗口暂不可用');
  fireEvent.click(screen.getByRole('button', {name: '选择文件夹'}));
  expect(screen.getByRole('button', {name: '等待选择...'})).toBeDisabled();
  expect(screen.getByRole('button', {name: '确认挂载'})).toBeDisabled();
  expect(pick).toHaveBeenLastCalledWith('选择插件文件夹', original);
  await act(async () => finishPick({path: selected, cancelled: false}));
  expect(path).toHaveValue(selected);
  expect(trust).not.toBeChecked();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('button', {name: '确认挂载'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button', {name: '选择文件夹'}));
  await screen.findByRole('button', {name: '选择文件夹'});
  expect(path).toHaveValue(selected);
  expect(mount).not.toHaveBeenCalled();
});

it('inherits global ComfyUI and saves only the selected project directory, clearing legacy compute overrides', async () => {
  plugins = [{...workbench, bindings: {...bind, compute_connection_id: 'old', comfy_root_override: 'D:/旧算力'},
    manifest: {...workbench.manifest, compute_profiles: [{id: 'render', connection_kind: 'comfyui'}]}}];
  vi.spyOn(studioApi, 'connections').mockResolvedValue([
    {id: 'off', name: '停用算力', kind: 'comfyui', enabled: false, is_default: true, base_url: 'http://off.test:8188'},
    {id: 'old', name: '其他算力', kind: 'comfyui', enabled: true, base_url: 'http://old.test:8188'},
    {id: 'global', name: '首选算力', kind: 'comfyui', enabled: true, is_default: true, base_url: 'http://global.test:8188'},
  ]);
  const pick = vi.spyOn(studioApi, 'pickDirectory').mockResolvedValueOnce({path: 'D:/合成项目', cancelled: false});
  const save = vi.spyOn(studioApi, 'bindings').mockResolvedValue(workbench);
  render(<StudioPluginCenter/>);
  expect(await screen.findByText('算力：首选算力（全局）')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '绑定'}));
  const drawer = within(await screen.findByRole('dialog', {name: '插件连接绑定'}));
  expect(drawer.queryByLabelText('本机或远程 ComfyUI')).toBeNull();
  expect(drawer.queryByRole('textbox', {name: '本机 ComfyUI 根目录（可选）'})).toBeNull();
  const note = drawer.getByRole('note', {name: '全局 ComfyUI 算力说明'});
  expect(note).toBeVisible();
  expect(note).toHaveTextContent('ComfyUI 算力已由启动页/设置全局统一配置，所有已挂载及新接入的插件自动复用（当前：首选算力 (http://global.test:8188)）。');
  expect(within(note).getByRole('link', {name: '前往修改 ComfyUI →'})).toHaveAttribute('href', '#/settings/providers/comfyui');
  const workspace = drawer.getByRole('textbox', {name: '插件项目目录（可选）'});
  fireEvent.click(drawer.getByRole('button', {name: '选择插件项目目录'}));
  await waitFor(() => expect(workspace).toHaveValue('D:/合成项目'));
  expect(pick).toHaveBeenCalledExactlyOnceWith('选择插件项目目录', '');
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(drawer.getByRole('button', {name: '保存绑定'}));
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('fixture', {
    ...bind, compute_connection_id: '', comfy_root_override: '', workspace_dir_override: 'D:/合成项目',
  }));
});

it('hot-plugs a workbench without gates and drives actions and SSE without AI', async () => {
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'test-run'});
  const assist = vi.spyOn(studioApi, 'assist');
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  const prompt = await screen.findByRole('textbox', {name: '提示词'});
  expect(screen.queryByRole('navigation', {name: '工坊阶段'})).toBeNull();
  expect(await screen.findByRole('heading', {name: '生成图'})).toBeVisible();
  const bar = screen.getByRole('region', {name: '主操作栏'});
  expect(bar.parentElement).toContainElement(prompt);
  expect(bar).toHaveClass('shrink-0');
  expect(bar.parentElement).toHaveClass('flex', 'flex-col', 'sm:flex-row');
  expect(screen.getByRole('region', {name: '提示词创作台'})).toContainElement(bar);
  expect(bar.parentElement).not.toContainElement(screen.getByRole('heading', {name: '生成图'}));
  expect(bar).toHaveTextContent('任意新单工具');
  fireEvent.change(prompt, {target: {value: '测试输入'}});
  fireEvent.click(within(bar).getByRole('button', {name: '运行样例'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('fixture', 'test-run'));
  expect(bar).toHaveTextContent('任务运行中');
  expect(run).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({id: 'generate', params: {prompt: '测试输入'}}), false);
  expect(assist).not.toHaveBeenCalled();
  stream.deliver({event: 'result', ok: true, summary: '样例完成', refresh_manifest: true});
  expect(await screen.findByText('样例完成')).toBeVisible();
  expect(stream.close).toHaveBeenCalled();
});

it('keeps workbench parameter controls scrollable and uncrushed when live progress renders and can dismiss completed progress', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, controls: [
    {name: 'prompt', label: '提示词', type: 'textarea', required: true},
    ...Array.from({length: 24}, (_, index) => ({name: `control-${index}`, label: `自定义参数 ${index}`, type: 'number', default: index})),
  ]}}];
  const stream = mockEventStream();
  vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'uncrushed-run'});
  render(<StudioPluginCenter pluginId="fixture"/>);
  const prompt = await screen.findByRole('textbox', {name: '提示词'});
  fireEvent.change(prompt, {target: {value: '长表单合成输入'}});
  const bar = screen.getByRole('region', {name: '主操作栏'});
  const fieldset = screen.getByLabelText('自定义参数 23').closest('fieldset')!;
  const scrollPort = fieldset.parentElement!;
  const card = scrollPort.parentElement!;
  const canvas = card.parentElement;
  const checkLayout = () => {
    expect(canvas).toHaveClass('shrink-0', 'items-start', 'lg:grid-cols-[268px_minmax(0,1fr)]', 'xl:grid-cols-[268px_minmax(0,1fr)_312px]');
    expect(canvas).not.toHaveClass('xl:flex-1');
    expect(canvas).not.toHaveClass('xl:min-h-[540px]');
    expect(scrollPort.tagName).toBe('DIV');
    expect(scrollPort).toHaveClass('min-h-0', 'flex-1', 'overflow-y-auto');
    expect(fieldset).not.toHaveClass('overflow-y-auto');
    expect(card).not.toContainElement(bar);
    expect(card).not.toContainElement(prompt);
    expect(card).toHaveClass('lg:sticky', 'lg:top-0', 'lg:max-h-[calc(100dvh-7.5rem)]');
    expect(bar).toHaveClass('shrink-0');
    expect(within(bar).getByRole('button', {name: '运行样例'})).toBeVisible();
    expect(screen.getByLabelText('自定义参数 23')).toBeVisible();
    const gallery = screen.getByRole('region', {name: '图片画廊'}).parentElement;
    expect(gallery).not.toHaveClass('xl:[&>section]:flex-1');
    expect(gallery?.parentElement).toHaveClass('content-start', 'overflow-y-auto');
  };
  checkLayout();
  fireEvent.click(within(bar).getByRole('button', {name: '运行样例'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'uncrushed-run'));
  expect(screen.getByRole('button', {name: '任务运行中'})).toBeVisible();
  expect(screen.queryByRole('button', {name: '关闭任务进度'})).toBeNull();
  stream.deliver({event: 'progress', percent: 43});
  stream.deliver({event: 'artifact', kind: 'image', path: '/studio-plugins/fixture/media?path=synthetic-progress.png', item_id: '合成进度图'});
  stream.deliver({event: 'log', text: '合成出图日志'});
  expect(screen.getByRole('button', {name: '任务中 43%'})).toBeVisible();
  checkLayout();
  stream.deliver({event: 'result', ok: true, summary: '出图完成'});
  const region = await screen.findByRole('region', {name: '任务进度'});
  const progress = within(region);
  expect(region).toHaveClass('shrink-0');
  expect(region.parentElement).toHaveClass('shrink-0');
  expect(progress.getByText('出图完成')).toBeVisible();
  expect(progress.queryByRole('img')).toBeNull();
  expect(progress.queryByText('任务日志')).toBeNull();
  const shortcut = screen.getByRole('button', {name: '任务完成'});
  expect(shortcut).toHaveClass('text-status-completed-fg');
  expect(screen.getByRole('banner', {name: '工坊顶栏'})).toContainElement(shortcut);
  const scroll = vi.fn();
  Object.defineProperty(region.parentElement, 'scrollIntoView', {value: scroll, configurable: true});
  fireEvent.click(shortcut);
  expect(scroll).toHaveBeenCalledExactlyOnceWith({behavior: 'smooth', block: 'nearest'});
  fireEvent.click(progress.getByRole('button', {name: '展开详情'}));
  expect(progress.getByText('合成出图日志')).toBeVisible();
  expect(progress.getByRole('img', {name: '合成进度图'})).toBeVisible();
  fireEvent.click(progress.getByRole('button', {name: '关闭任务进度'}));
  expect(screen.queryByRole('region', {name: '任务进度'})).toBeNull();
  expect(screen.queryByRole('button', {name: '任务完成'})).toBeNull();
  expect(prompt).toHaveValue('长表单合成输入');
  checkLayout();
});

it('resizes the image canvas independently of the sidebar and keeps generation next to the prompt', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, controls: [
    {name: 'prompt', label: '正向描述', type: 'textarea', required: true},
    {name: 'negative_prompt', label: '排除内容', type: 'text'},
    {name: 'steps', label: '步数', type: 'number', default: 12},
  ]}}];
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'prompt-shortcut'});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  const separator = await screen.findByRole('separator', {name: '上下拖动调整画布与提示词区高度'});
  const composer = screen.getByRole('region', {name: '提示词创作台'});
  const prompt = within(composer).getByRole('textbox', {name: '正向描述'});
  const generate = within(composer).getByRole('button', {name: '运行样例'});
  const fieldset = screen.getByRole('spinbutton', {name: '步数'}).closest('fieldset')!;
  const scrollPort = fieldset.parentElement!;
  expect(separator).toHaveAttribute('aria-orientation', 'horizontal');
  expect(separator).toHaveAttribute('tabindex', '0');
  expect(separator.previousElementSibling).toContainElement(screen.getByRole('region', {name: '图片画廊'}));
  expect(separator.nextElementSibling).toBe(composer);
  expect(prompt.tagName).toBe('TEXTAREA');
  expect(prompt.parentElement).toContainElement(generate);
  expect(composer).toContainElement(screen.getByRole('button', {name: 'AI 写词'}));
  expect(scrollPort).not.toContainElement(prompt);
  expect(scrollPort).not.toContainElement(generate);
  const visibleControls = () => {
    expect(scrollPort.tagName).toBe('DIV');
    expect(scrollPort).toHaveClass('min-h-0', 'flex-1', 'overflow-y-auto');
    expect(fieldset).not.toHaveClass('overflow-y-auto');
    expect(within(scrollPort).getByLabelText('步数')).toBeVisible();
    expect(generate.closest('section')).toHaveClass('shrink-0');
    expect(generate).toBeVisible();
  };
  expect(composer.style.height).toBe('');
  const key = (key: string) => fireEvent.keyDown(separator, {key});
  key('Home');
  expect(composer.style.height).toBe('10%');
  key('ArrowUp');
  expect(composer.style.height).toBe('14%');
  key('ArrowDown');
  expect(composer.style.height).toBe('10%');
  visibleControls();
  key('End');
  key('ArrowUp');
  expect(composer.style.height).toBe('65%');
  expect(composer).toHaveClass('max-h-[65%]');
  visibleControls();
  key('Enter');
  expect(composer.style.height).toBe('');
  const bounds = vi.spyOn(separator.parentElement!, 'getBoundingClientRect').mockReturnValue({
    x: 0, y: 100, top: 100, bottom: 700, height: 600, left: 0, right: 800, width: 800, toJSON: () => ({}),
  });
  const pointer = (target: Element | Window, type: string, clientY: number) =>
    fireEvent(target, Object.assign(new MouseEvent(type, {bubbles: true, clientY}), {pointerId: 4}));
  pointer(separator, 'pointerdown', 550);
  pointer(window, 'pointermove', 400);
  expect(composer.style.height).toBe('50%');
  pointer(window, 'pointerup', 400);
  pointer(window, 'pointermove', 690);
  expect(composer.style.height).toBe('50%');
  bounds.mockRestore();
  fireEvent.doubleClick(separator);
  expect(composer.style.height).toBe('');
  key('Home');
  key('Escape');
  expect(composer.style.height).toBe('');
  expect(within(composer).queryByRole('textbox', {name: '排除内容'})).toBeNull();
  fireEvent.click(within(composer).getByRole('button', {name: '+ 负向提示词'}));
  const negative = within(composer).getByRole('textbox', {name: '排除内容'});
  expect(negative.tagName).toBe('INPUT');
  fireEvent.change(negative, {target: {value: '水印'}});
  fireEvent.click(within(composer).getByRole('button', {name: '收起负向提示词'}));
  expect(within(composer).queryByRole('textbox', {name: '排除内容'})).toBeNull();
  fireEvent.change(prompt, {target: {value: '山谷'}});
  await waitFor(() => expect(generate).toBeEnabled());
  fireEvent.keyDown(prompt, {key: 'Enter'});
  expect(run).not.toHaveBeenCalled();
  fireEvent.keyDown(prompt, {key: 'Enter', ctrlKey: true});
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'prompt-shortcut'));
  expect(run).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({
    id: 'generate', params: {prompt: '山谷', negative_prompt: '水印', steps: 12},
  }), false);
  expect(generate).toBeDisabled();
  fireEvent.keyDown(prompt, {key: 'Enter', metaKey: true});
  expect(run).toHaveBeenCalledTimes(1);
});

it('opens a populated negative prompt by default and respects field visibility and primary confirmation', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, controls: [
    {name: 'advanced', label: '启用创作', type: 'toggle', default: true},
    {name: 'prompt', label: '场景', type: 'textarea', visible_when: {advanced: true}},
    {name: 'negative_prompt', label: '排除项', type: 'text', visible_when: {advanced: true}},
  ]}}];
  vi.mocked(studioApi.manifest).mockResolvedValue({statuses: {}, surfaces: {
    parameter_form: {defaults: {negative_prompt: '噪点'}},
  }});
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [{id: 'generate', label: '运行样例', confirm: '确认生成？'}]});
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  const run = vi.spyOn(studioApi, 'run');
  render(<StudioPluginCenter pluginId="fixture"/>);
  expect(await screen.findByRole('textbox', {name: '排除项'})).toHaveValue('噪点');
  expect(screen.getByRole('button', {name: '收起负向提示词'})).toHaveAttribute('aria-expanded', 'true');
  const prompt = screen.getByRole('textbox', {name: '场景'});
  await waitFor(() => expect(screen.getByRole('button', {name: '运行样例'})).toBeEnabled());
  fireEvent.keyDown(prompt, {key: 'Enter', metaKey: true});
  expect(confirm).toHaveBeenCalledExactlyOnceWith('确认生成？');
  expect(run).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('checkbox', {name: '启用创作'}));
  expect(screen.queryByRole('textbox', {name: '场景'})).toBeNull();
  expect(screen.queryByRole('textbox', {name: '排除项'})).toBeNull();
  expect(screen.queryByRole('button', {name: /负向提示词/})).toBeNull();
});

it('keeps the original tool canvas and a separate scrolling parameter pane without a gallery prompt', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, controls: [{name: 'notes', label: '备注', type: 'textarea'}]}}];
  render(<StudioPluginCenter pluginId="fixture"/>);
  const notes = await screen.findByRole('textbox', {name: '备注'});
  const bar = screen.getByRole('region', {name: '主操作栏'});
  const fieldset = notes.closest('fieldset')!;
  const scrollPort = fieldset.parentElement!;
  expect(notes).toHaveClass('max-h-[42dvh]', 'resize-y');
  expect(scrollPort.tagName).toBe('DIV');
  expect(scrollPort).toHaveClass('min-h-0', 'flex-1', 'overflow-y-auto');
  expect(fieldset).not.toHaveClass('overflow-y-auto');
  expect(scrollPort.nextElementSibling).toBe(bar);
  expect(bar).toHaveClass('mt-auto', 'shrink-0');
  expect(bar.parentElement?.parentElement).toHaveClass('lg:grid-cols-[280px_minmax(0,1fr)]',
    'xl:grid-cols-[280px_minmax(0,1fr)_312px]');
  expect(screen.queryByRole('separator', {name: '上下拖动调整画布与提示词区高度'})).toBeNull();
});

it('docks an unbound assistant inline at xl without blocking the canvas or opening a dialog', async () => {
  vi.stubGlobal('innerWidth', 1280);
  try {
    render(<StudioPluginCenter pluginId="fixture"/>);
    const panel = await screen.findByRole('complementary', {name: 'AI 助手侧栏'});
    const entry = screen.getByRole('button', {name: 'AI 助手'});
    expect(within(panel).getByText(/尚未绑定 AI 文本 API/)).toBeVisible();
    expect(within(panel).getByRole('button', {name: '去绑定 API'})).toBeEnabled();
    expect(screen.getByRole('textbox', {name: '提示词'})).toBeEnabled();
    expect(panel.parentElement?.parentElement?.children).toHaveLength(3);
    expect(panel.parentElement?.parentElement).toHaveClass('xl:grid-cols-[268px_minmax(0,1fr)_312px]', '2xl:grid-cols-[280px_minmax(0,1fr)_330px]');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(entry).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(within(panel).getByRole('button', {name: '收起 AI 助手'}));
    expect(entry).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('complementary', {name: 'AI 助手侧栏'})).toBeNull();
    fireEvent.click(entry);
    expect(screen.getByRole('complementary', {name: 'AI 助手侧栏'})).toBeVisible();
    fireEvent.click(entry);
    expect(screen.queryByRole('complementary', {name: 'AI 助手侧栏'})).toBeNull();
  } finally { vi.unstubAllGlobals(); }
});

it('drags and resets the dock composer independently and keeps its draft when falling back to the drawer', async () => {
  vi.stubGlobal('innerWidth', 1440);
  try {
    plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}}];
    vi.spyOn(studioApi, 'connections').mockResolvedValue([{
      id: 'creative', name: '合成文本 API', kind: 'online', enabled: true, text_capable: true, model: 'base-model',
    }]);
    render(<StudioPluginCenter pluginId="fixture"/>);
    const panel = await screen.findByRole('complementary', {name: 'AI 助手侧栏'});
    const dock = within(panel);
    const separator = dock.getByRole('separator', {name: '上下拖动调整助手对话与输入区高度'});
    const composer = dock.getByRole('form', {name: 'AI 助手输入区'});
    const promptComposer = screen.getByRole('region', {name: '提示词创作台'});
    expect(dock.getByRole('log', {name: 'AI 助手对话'})).toBe(separator.previousElementSibling);
    expect(composer).toBe(separator.nextElementSibling);
    expect(composer).toHaveClass('min-h-[148px]');
    expect(promptComposer).toHaveClass('min-h-[148px]');
    expect(separator).toHaveAttribute('aria-valuenow', '26');
    expect(separator).toHaveAttribute('aria-valuemin', '10');
    expect(separator).toHaveAttribute('aria-valuemax', '65');
    const bounds = vi.spyOn(panel, 'getBoundingClientRect').mockReturnValue({
      x: 0, y: 100, top: 100, bottom: 700, height: 600, left: 0, right: 312, width: 312, toJSON: () => ({}),
    });
    const pointer = (target: Element | Window, type: string, clientY: number) =>
      fireEvent(target, Object.assign(new MouseEvent(type, {bubbles: true, clientY}), {pointerId: 3}));
    pointer(separator, 'pointerdown', 540);
    pointer(window, 'pointermove', 400);
    expect(composer.style.height).toBe('50%');
    pointer(window, 'pointerup', 400);
    pointer(window, 'pointermove', 650);
    expect(composer.style.height).toBe('50%');
    expect(promptComposer.style.height).toBe('');
    fireEvent.keyDown(separator, {key: 'End'});
    expect(composer.style.height).toBe('65%');
    fireEvent.doubleClick(separator);
    expect(composer.style.height).toBe('');
    expect(separator).toHaveAttribute('aria-valuenow', '26');

    bounds.mockReturnValue({
      x: 0, y: 100, top: 100, bottom: 1100, height: 1000, left: 0, right: 312, width: 312, toJSON: () => ({}),
    });
    pointer(separator, 'pointerdown', 840);
    pointer(window, 'pointermove', 952);
    expect(composer.style.height).toBe('14.8%');
    expect(composer).toHaveClass('min-h-[max(148px,min-content)]', 'overflow-hidden');
    pointer(window, 'pointermove', 1100);
    expect(composer.style.height).toBe('10%');
    pointer(window, 'pointerup', 1100);
    fireEvent.doubleClick(separator);
    expect(composer.style.height).toBe('');

    fireEvent.change(dock.getByRole('textbox', {name: '助手请求'}), {target: {value: '继续这个草稿'}});
    vi.stubGlobal('innerWidth', 1279);
    fireEvent(window, new Event('resize'));
    expect(screen.queryByRole('complementary', {name: 'AI 助手侧栏'})).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: 'AI 助手'}));
    const drawer = within(screen.getByRole('dialog', {name: 'AI 助手'}));
    expect(drawer.getByRole('textbox', {name: '助手请求'})).toHaveValue('继续这个草稿');
  } finally { vi.unstubAllGlobals(); }
});

it('opens default workbench API bindings from both assistant entries and applies a fenced reply without leaving the workspace', async () => {
  vi.spyOn(studioApi, 'connections').mockResolvedValue([{
    id: 'creative', name: '合成文本 API', kind: 'online', enabled: true, text_capable: true,
    model: 'base-model', selected_models: ['base-model', 'vision-model'],
  }]);
  const save = vi.spyOn(studioApi, 'bindings').mockImplementation(async (_, bindings) => {
    plugins = [{...plugins[0], bindings}];
    return plugins[0];
  });
  const assist = vi.spyOn(studioApi, 'assist').mockResolvedValue({text: '  ```text\nA cinematic castle\n```  '});
  const run = vi.spyOn(studioApi, 'run');
  render(<StudioPluginCenter pluginId="fixture"/>);
  const prompt = await screen.findByRole('textbox', {name: '提示词'});
  fireEvent.change(prompt, {target: {value: '城堡'}});
  const entry = screen.getByRole('button', {name: 'AI 助手'});
  fireEvent.click(entry);
  expect(entry).toHaveAttribute('aria-expanded', 'true');
  expect(within(screen.getByRole('dialog', {name: 'AI 助手'})).getByText(/尚未绑定 AI 文本 API/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '关闭AI助手'}));
  fireEvent.click(screen.getByRole('button', {name: 'AI 写词'}));
  fireEvent.click(screen.getByRole('button', {name: '去绑定 API'}));
  const binding = within(await screen.findByRole('dialog', {name: '插件连接绑定'}));
  expect(screen.queryByRole('dialog', {name: 'AI 助手'})).toBeNull();
  fireEvent.change(binding.getByRole('combobox', {name: 'AI 提示词助手（可选）'}), {target: {value: 'creative'}});
  fireEvent.click(binding.getByRole('button', {name: '保存绑定'}));
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('fixture', {...bind, director_connection_id: 'creative'}));
  await waitFor(() => expect(screen.queryByRole('dialog', {name: '插件连接绑定'})).toBeNull());
  fireEvent.click(screen.getByRole('button', {name: 'AI 助手'}));
  const drawer = within(screen.getByRole('dialog', {name: 'AI 助手'}));
  const models = await drawer.findByRole('combobox', {name: '助手模型'});
  fireEvent.change(models, {target: {value: 'vision-model'}});
  fireEvent.change(drawer.getByRole('textbox', {name: '助手请求'}), {target: {value: '翻译当前想法'}});
  fireEvent.click(drawer.getByRole('button', {name: '发送给 AI 助手'}));
  await waitFor(() => expect(assist).toHaveBeenCalledExactlyOnceWith('fixture', 'director', '翻译当前想法', 'demo', '', {
    document_id: 'prompt', document_content: '当前目标字段：提示词\n当前内容：城堡\n当前已选工作台参数：{"prompt":"城堡"}', model: 'vision-model',
  }));
  fireEvent.click(await drawer.findByRole('button', {name: '填入参数框'}));
  expect(prompt).toHaveValue('A cinematic castle');
  expect(drawer.getByRole('status')).toHaveTextContent('已填入提示词');
  fireEvent.click(drawer.getByRole('button', {name: '追加到参数框'}));
  expect(prompt).toHaveValue('A cinematic castle A cinematic castle');
  expect(screen.getByRole('banner', {name: '工坊顶栏'})).toHaveTextContent('任意新单工具');
  expect(run).not.toHaveBeenCalled();
});

it('shows the implicit bound assistant on workbench center cards', async () => {
  plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}}];
  vi.spyOn(studioApi, 'connections').mockResolvedValue([{
    id: 'creative', name: '合成文本 API', kind: 'online', enabled: true, text_capable: true, model: 'base-model',
  }]);
  render(<StudioPluginCenter/>);
  expect(await screen.findByText('AI 提示词助手：base-model')).toBeVisible();
});

it('keeps failed task errors visible after collapsing details and allows dismissing the failure', async () => {
  vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'failed-run'});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.change(await screen.findByRole('textbox', {name: '提示词'}), {target: {value: '合成输入'}});
  fireEvent.click(screen.getByRole('button', {name: '运行样例'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'failed-run'));
  stream.deliver({event: 'log', text: '[ERROR] 合成故障'});
  stream.deliver({event: 'result', ok: false, summary: '本轮未完成'});
  expect(screen.getByRole('button', {name: '任务失败'})).toHaveClass('text-status-failed-fg');
  const progress = within(screen.getByRole('region', {name: '任务进度'}));
  fireEvent.click(progress.getByRole('button', {name: '收起详情'}));
  expect(progress.getByRole('list', {name: '任务错误摘要'})).toHaveTextContent('[ERROR] 合成故障');
  expect(progress.queryByText('任务日志')).toBeNull();
  fireEvent.click(progress.getByRole('button', {name: '关闭任务进度'}));
  expect(screen.queryByRole('button', {name: '任务失败'})).toBeNull();
});

it('keeps parameter confirmation within reach after a sticky action is opened', async () => {
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [{id: 'generate', label: '提交样例', fields: [
    {id: 'count', label: '生成份数', type: 'number', default: 2},
  ]}]});
  const stream = mockEventStream();
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'sticky-run'});
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.change(await screen.findByRole('textbox', {name: '提示词'}), {target: {value: '测试输入'}});
  const bar = screen.getByRole('region', {name: '主操作栏'});
  fireEvent.click(within(bar).getByRole('button', {name: '提交样例'}));
  expect(within(bar).getByLabelText('生成份数')).toHaveValue(2);
  fireEvent.click(within(bar).getByRole('button', {name: '确认执行'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'sticky-run'));
  expect(run).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({
    id: 'generate', params: {prompt: '测试输入', count: 2},
  }), false);
  stream.deliver({event: 'result', ok: true, summary: '样例完成'});
  expect(await screen.findByText('样例完成')).toBeVisible();
});

it('places covers above parameters beside the audio deck and keeps item-specific actions on their cards', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, layout_mode: 'pipeline', stages: [{
    id: 'draft', title: '试听', order: 1, stage_group: 'execution',
    surfaces: ['audio_deck', 'parameter_form', 'image_gallery'],
    primary_actions: ['select_take', 'choose_variant', 'generate', 'publish'],
  }]}}];
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [
    {id: 'select_take', label: '选用版本'}, {id: 'choose_variant', label: '固定版本', params: {variant: {id: 'music', track: 1}}},
    {id: 'generate', label: '全部生成'}, {id: 'publish', label: '交付素材'},
  ]});
  vi.mocked(studioApi.manifest).mockResolvedValue({statuses: {}, surfaces: {
    image_gallery: {items: [{id: 'cover', title: '预览封面', path: '/studio-plugins/fixture/media?path=cover.png',
      actions: [{id: 'generate', label: '重出封面', params: {asset_id: 'cover'}}]}]},
    audio_deck: {tracks: [{id: 'music', title: '候选音轨', actions: [
      {id: 'select_take', label: '选用此音轨', params: {take: 'music'}},
      {id: 'choose_variant', label: '固定此音轨', params: {variant: {track: 1, id: 'music'}}},
    ]}]},
  }});
  render(<StudioPluginCenter pluginId="fixture"/>);
  const gallery = await screen.findByRole('region', {name: '图片画廊'});
  const left = gallery.parentElement;
  expect(left).toContainElement(screen.getByRole('region', {name: '参数'}));
  const choose = screen.getByRole('button', {name: '选用此音轨'});
  expect(left).not.toContainElement(choose);
  expect(left?.parentElement).toHaveClass('lg:grid-cols-[minmax(300px,360px)_minmax(0,1fr)]',
    'xl:grid-cols-[clamp(320px,27vw,400px)_minmax(0,1fr)]');
  expect(left?.parentElement?.parentElement).toHaveClass('shrink-0', 'content-start');
  expect(left?.parentElement?.parentElement).not.toHaveClass('flex-1');
  expect(left?.parentElement).toContainElement(choose);
  const bar = within(screen.getByRole('region', {name: '主操作栏'}));
  expect(bar.getByRole('button', {name: '交付素材'})).toBeVisible();
  expect(bar.getByRole('button', {name: '全部生成'})).toBeVisible();
  expect(bar.queryByRole('button', {name: '选用版本'})).toBeNull();
  expect(bar.queryByRole('button', {name: '固定版本'})).toBeNull();
});

it('confirms card deletion, isolates it from a required empty prompt, and refreshes without a global delete action', async () => {
  const remove = {id: 'delete_asset', label: '删除此封面', variant: 'danger', confirm: '确定删除此封面？', params: {asset_id: 'cover'}};
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [
    {id: 'generate', label: '生成封面'}, {id: 'delete_asset', label: '删除素材'},
  ]});
  const keep = {id: 'keep', title: '保留的封面'};
  const manifest = vi.mocked(studioApi.manifest).mockResolvedValueOnce({currentStage: 'draft', statuses: {}, surfaces: {
    image_gallery: {items: [keep, {id: 'cover', title: '待删封面', actions: [remove]}]},
  }}).mockResolvedValue({currentStage: 'draft', statuses: {}, surfaces: {image_gallery: {items: [keep]}}});
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'delete-card'});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  expect(await screen.findByRole('textbox', {name: '提示词'})).toHaveValue('');
  const button = await screen.findByRole('button', {name: remove.label});
  await waitFor(() => expect(button).toBeEnabled());
  expect(button).toHaveClass('text-status-failed-fg');
  const bar = within(screen.getByRole('region', {name: '主操作栏'}));
  expect(bar.getByRole('button', {name: '生成封面'})).toBeEnabled();
  expect(bar.queryByRole('button', {name: /删除/})).toBeNull();

  fireEvent.click(button);
  expect(confirm).toHaveBeenCalledExactlyOnceWith(remove.confirm);
  expect(run).not.toHaveBeenCalled();
  expect(screen.getByRole('heading', {name: '待删封面'})).toBeVisible();

  fireEvent.click(button);
  expect(confirm).toHaveBeenNthCalledWith(2, remove.confirm);
  await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('fixture', 'delete-card'));
  expect(run).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({id: remove.id, params: remove.params}), false);
  stream.deliver({event: 'result', ok: true, summary: '封面已删除'});
  await waitFor(() => expect(manifest).toHaveBeenLastCalledWith('fixture', 'demo', '', true));
  await waitFor(() => expect(screen.queryByRole('heading', {name: '待删封面'})).toBeNull());
  expect(await screen.findByRole('heading', {name: keep.title})).toBeVisible();
  expect(screen.queryByRole('button', {name: /删除/})).toBeNull();
  expect(stream.close).toHaveBeenCalled();
});

it('passes the full manifest prompt to the gallery even when the item has its own description', async () => {
  vi.mocked(studioApi.manifest).mockResolvedValue({statuses: {}, surfaces: {image_gallery: {items: [{
    id: 'synthetic-image', title: '样例图', path: '/studio-plugins/fixture/media?path=synthetic.png',
    description: '图片短说明', prompt: '完整合成提示词，包含构图和灯光',
  }]}}});
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.click(await screen.findByRole('button', {name: '放大 样例图'}));
  const preview = await screen.findByRole('dialog', {name: '图片预览'});
  expect(preview).toHaveTextContent('完整合成提示词，包含构图和灯光');
});

it('picks a cross-plugin audio export from a declared stage without running the adapter', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, id: 'pipeline', name: '阶段插件', layout_mode: 'pipeline',
    stages: [{id: 'draft', title: '成片', order: 1, stage_group: 'execution', surfaces: ['parameter_form', 'artifact_shelf'],
      controls: [{name: 'sound', type: 'artifact_picker', label: '背景音乐', accept: ['audio']}]}],
  }}];
  const run = vi.spyOn(studioApi, 'run');
  vi.spyOn(studioApi, 'shelf').mockResolvedValue([{id: 'owned', title: '另一工坊的母带', kind: 'audio',
    plugin_id: 'other', plugin_name: '音频工坊', project_id: 'demo', url: '/studio-plugins/other/media?path=track.wav'}]);
  render(<StudioPluginCenter pluginId="pipeline"/>);
  expect(await screen.findByRole('navigation', {name: '工坊阶段'})).toBeVisible();
  fireEvent.click(await screen.findByRole('button', {name: '背景音乐'}));
  expect(await screen.findByRole('heading', {name: '另一工坊的母带'})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '选用此素材'}));
  expect(screen.getByRole('button', {name: '背景音乐'})).toHaveTextContent('owned');
  expect(run).not.toHaveBeenCalled();
});

it.each([
  {flags: {action: 'create_project'}, existing: true},
  {flags: {refresh_projects: true}, existing: false},
])(
  'creates from the toolbar and selects the project returned by the SSE result (%j)', async ({flags, existing}) => {
    plugins = [{...workbench, manifest: {...workbench.manifest, layout_mode: 'pipeline', stages: [
      {id: 'draft', title: '创意阶段', order: 1, stage_group: 'creative', surfaces: ['parameter_form'],
        primary_actions: ['create_project', 'save_document'], controls: [{name: 'other', label: '无关参数', type: 'text', required: true}]},
    ]}}];
    const initial = existing ? [{id: 'demo', title: '合成样例'}] : [];
    vi.mocked(studioApi.projects).mockResolvedValueOnce(initial)
      .mockResolvedValueOnce([...initial, {id: 'new', title: '新项目'}]);
    vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [
      {id: 'create_project', label: '新建插件项目', fields: [{id: 'title', type: 'text', label: '项目标题', required: true},
        {id: 'aspect', type: 'segmented', label: '画幅', default: '16:9'}]},
      {id: 'save_document', label: '通用保存入口'},
    ]});
    const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'create-run'});
    const stream = mockEventStream();
    render(<StudioPluginCenter pluginId="fixture"/>);
    const create = await screen.findByRole('button', {name: '新建项目'});
    if (existing) expect(screen.getByRole('combobox', {name: '项目'})).toHaveValue('demo');
    else expect(screen.queryByRole('combobox', {name: '项目'})).toBeNull();
    fireEvent.click(create);
    const form = within(screen.getByRole('dialog', {name: '新建项目'}));
    expect(screen.queryByRole('button', {name: '通用保存入口'})).toBeNull();
    expect(screen.queryByRole('button', {name: '新建插件项目'})).toBeNull();
    fireEvent.change(form.getByLabelText(/项目标题/), {target: {value: '新项目'}});
    fireEvent.click(form.getByRole('button', {name: '确认执行'}));
    await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('fixture', 'create-run'));
    expect(run).toHaveBeenCalledExactlyOnceWith('fixture', '', expect.objectContaining({
      id: 'create_project', params: {title: '新项目', aspect: '16:9'},
    }), false);
    stream.deliver({event: 'result', ok: true, project_id: 'new', ...flags});
    await waitFor(() => expect(screen.getByRole('combobox', {name: '项目'})).toHaveValue('new'));
    expect(studioApi.projects).toHaveBeenCalledTimes(2);
    expect(studioApi.projects).toHaveBeenLastCalledWith('fixture', true);
    await waitFor(() => expect(studioApi.manifest).toHaveBeenCalledWith('fixture', 'new', '', true));
  },
);

it('loads the complete editable document and keeps the draft until a successful save SSE result', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, surfaces: ['document_workbench']}}];
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [{id: 'save_document', label: '底部保存动作'}]});
  vi.mocked(studioApi.manifest).mockResolvedValue({statuses: {}, surfaces: {document_workbench: {documents: [{
    id: 'draft.md', title: '长剧本', preview: '截断预览', path: '/studio-plugins/fixture/media?path=draft.md',
    save_action: {id: 'save_document', label: '保存文档', params: {document_id: 'draft.md'}},
  }]}}});
  const body = '长剧本正文。'.repeat(8000);
  const load = vi.spyOn(studioApi, 'readDocument').mockResolvedValue(body);
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'save-run'});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  const editor = await openSource('长剧本');
  expect(editor).toHaveValue(body);
  expect(load).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('/studio-plugins/fixture/media?path=draft.md'));
  expect(screen.queryByRole('button', {name: '底部保存动作'})).toBeNull();
  fireEvent.change(editor, {target: {value: body + '补充'}});
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('fixture', 'save-run'));
  expect(run).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({
    id: 'save_document', params: {document_id: 'draft.md', content: body + '补充'},
  }), false);
  expect(screen.getByText('有未保存修改')).toBeVisible();
  load.mockResolvedValue(body + '补充');
  stream.deliver({event: 'result', ok: true, summary: '已保存', refresh_manifest: true});
  await waitFor(() => {
    expect(load).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('textbox', {name: '长剧本'})).toHaveValue(body + '补充');
    expect(screen.queryByText('有未保存修改')).toBeNull();
  });
});

it('keeps one document check, highlights the first remaining action, and passes through provider failures', async () => {
  plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}, manifest: {
    ...workbench.manifest, layout_mode: 'pipeline', stages: [{
      id: 'draft', title: '剧本', order: 1, stage_group: 'creative', model_role: 'director',
      surfaces: ['document_workbench'], primary_actions: ['validate_project', 'prepare', 'review'],
    }],
  }}];
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [
    {id: 'validate_project', label: '通用校验'}, {id: 'prepare', label: '准备执行'}, {id: 'review', label: '复看'},
  ]});
  vi.mocked(studioApi.manifest).mockResolvedValue({currentStage: 'draft', statuses: {}, surfaces: {document_workbench: {
    documents: [{id: 'project.json', title: '项目配置', body: '{}'}],
  }}});
  vi.spyOn(studioApi, 'validate').mockResolvedValue({passed: false, errors: ['缺少项目 ID']});
  const timeout = vi.spyOn(AbortSignal, 'timeout');
  const providerMessage = '文本接口 合成供应商 · model-x 调用失败：401 鉴权失败';
  const payloads: Record<string, unknown>[] = [];
  vi.mocked(fetch).mockImplementation(async (input, options) => {
    if (String(input).endsWith('/local-session')) return Response.json({token: 'a'.repeat(40)});
    if (!String(input).endsWith('/studio-plugins/fixture/assist')) throw new Error('Unexpected synthetic request');
    payloads.push(JSON.parse(String(options?.body)));
    return Response.json({detail: providerMessage}, {status: 400});
  });
  render(<StudioPluginCenter pluginId="fixture"/>);
  const prepare = await screen.findByRole('button', {name: '准备执行'});
  expect(prepare).toHaveClass('border-primary', 'bg-primary', 'text-on-accent', 'font-semibold');
  expect(screen.getByRole('button', {name: '复看'})).not.toHaveClass('border-primary');
  expect(screen.queryByRole('button', {name: '通用校验'})).toBeNull();
  const bar = screen.getByRole('region', {name: '主操作栏'});
  expect(bar).toHaveClass('sticky', 'bottom-0', 'border-glass-border', 'pr-14');
  expect(bar).toHaveTextContent('剧本');
  expect(bar).toContainElement(prepare);
  const documentCheck = await screen.findByRole('button', {name: '检查文档'});
  fireEvent.click(documentCheck);
  fireEvent.click(await screen.findByRole('button', {name: '让 AI 修复当前校验错误'}));
  expect(await screen.findByRole('alert')).toHaveTextContent(providerMessage);
  expect(screen.getByRole('alert')).toHaveClass('text-status-failed-fg');
  expect(timeout).toHaveBeenCalledWith(600000);
  expect(payloads).toEqual([{
    role: 'director', project: 'demo', stage: 'draft', prompt: expect.stringContaining('缺少项目 ID'),
    document_id: 'project.json', document_content: '{}', diagnostics: ['缺少项目 ID'],
  }]);
});

it('keeps the tool canvas free of stage chrome and opens a ready check in the right drawer', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest,
    surfaces: ['preflight_panel', 'live_progress', 'parameter_form'], guide_steps: ['① 填入提示词', '2. 运行任务', '查看结果'],
  }}];
  render(<StudioPluginCenter pluginId="fixture"/>);
  const badge = await screen.findByRole('button', {name: '体检·已就绪'});
  expect(badge).toHaveAttribute('aria-expanded', 'false');
  expect(badge.querySelector('.text-primary')).not.toBeNull();
  expect(screen.queryByRole('list', {name: '操作指引'})).toBeNull();
  expect(screen.queryByText('流程提示')).toBeNull();
  expect(screen.queryByRole('navigation', {name: '工坊阶段'})).toBeNull();
  expect(screen.queryByRole('button', {name: '本步提示'})).toBeNull();
  expect(screen.getByRole('banner')).toContainElement(badge);
  expect(screen.getByRole('banner')).toHaveTextContent('单工具 Workbench');
  await screen.findByRole('region', {name: '参数'});
  expect(screen.queryByRole('region', {name: '环境体检'})).toBeNull();
  expect(screen.queryByRole('region', {name: '任务进度'})).toBeNull();
  fireEvent.click(badge);
  const drawer = screen.getByRole('dialog', {name: '环境体检'});
  expect(within(drawer).getByRole('region', {name: '环境体检'})).toBeVisible();
  fireEvent.click(within(drawer).getByRole('button', {name: '关闭环境体检'}));
  expect(screen.queryByRole('region', {name: '环境体检'})).toBeNull();
});

it.each([
  {status: 'warn', name: '体检·有提醒', color: 'text-status-processing-fg'},
  {status: 'blocked', name: '体检·有阻塞', color: 'text-status-failed-fg'},
] as const)('only opens a blocking preflight automatically ($status)', async ({status, name, color}) => {
  vi.mocked(studioApi.preflight).mockResolvedValue({status, checks: []});
  render(<StudioPluginCenter pluginId="fixture"/>);
  const badge = await screen.findByRole('button', {name});
  expect(badge).toHaveAttribute('aria-expanded', String(status === 'blocked'));
  expect(badge.querySelector('.' + color)).not.toBeNull();
  if (status === 'warn') {
    expect(screen.queryByRole('dialog', {name: '环境体检'})).toBeNull();
    fireEvent.click(badge);
  }
  expect(screen.getByRole('dialog', {name: '环境体检'})).toBeVisible();
});

it('keeps six gates in one navigation scroller and remembers the separate guide across mounts', async () => {
  const titles = ['剧本策划', '角色设计', '定妆参考', '试音配音', '分镜渲染', '终审成片'];
  const longGuide = '保留完整的阶段验收指引，检查各项目文件和生成结果。'.repeat(8);
  plugins = [{...workbench, manifest: {...workbench.manifest, layout_mode: 'pipeline',
    stages: titles.map((title, index): Plugin['manifest']['stages'][number] => ({
      id: index === 0 ? 'draft' : `step-${index}`, title, order: index + 1, stage_group: 'execution',
      surfaces: ['parameter_form'], guide_steps: index === 0 ? [longGuide, '核对输出后进入下一阶段'] : [],
    })),
  }}];
  const view = render(<StudioPluginCenter pluginId="fixture"/>);
  const nav = await screen.findByRole('navigation', {name: '工坊阶段'});
  const rail = nav.parentElement!;
  const card = screen.getByRole('complementary', {name: '流程提示'});
  const list = within(card).getByRole('list', {name: '操作指引'});
  const toggle = within(rail).getByRole('button', {name: '本步提示'});

  expect(within(nav).getAllByRole('button')).toHaveLength(6);
  expect(nav).toHaveClass('min-w-0', 'flex-1');
  expect(nav).not.toHaveClass('overflow-x-auto');
  for (const gate of within(nav).getAllByRole('button')) expect(gate).toHaveClass('whitespace-nowrap');
  expect(rail).not.toHaveClass('overflow-x-auto');
  expect(rail).not.toContainElement(card);
  expect(card.parentElement).toHaveClass('overflow-y-auto');
  expect(card.parentElement?.firstElementChild).toBe(card);
  expect(list).toHaveClass('flex-wrap');
  expect(list).not.toHaveClass('overflow-x-auto');
  expect(list).not.toHaveClass('whitespace-nowrap');
  expect(within(list).getByText(longGuide)).toBeVisible();
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(toggle).toHaveAttribute('aria-controls', card.id);

  fireEvent.click(within(card).getByRole('button', {name: '收起'}));
  expect(screen.queryByRole('complementary', {name: '流程提示'})).toBeNull();
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(toggle).toHaveFocus();
  expect(window.localStorage.getItem(guideStorageKey)).toBe('false');

  view.unmount();
  render(<StudioPluginCenter pluginId="fixture"/>);
  const reopenedToggle = await screen.findByRole('button', {name: '本步提示'});
  expect(reopenedToggle).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('list', {name: '操作指引'})).toBeNull();
  fireEvent.click(reopenedToggle);
  expect(screen.getByRole('list', {name: '操作指引'})).toBeVisible();
  expect(reopenedToggle).toHaveAttribute('aria-expanded', 'true');
  expect(window.localStorage.getItem(guideStorageKey)).toBe('true');
  fireEvent.click(reopenedToggle);
  expect(screen.queryByRole('list', {name: '操作指引'})).toBeNull();
  fireEvent.click(reopenedToggle);
  fireEvent.click(screen.getByRole('button', {name: /终审成片/}));
  expect(screen.queryByRole('list', {name: '操作指引'})).toBeNull();
  expect(screen.queryByRole('button', {name: '本步提示'})).toBeNull();
});

it('changes the guide with the gate and opens the model-binding drawer from the document surface', async () => {
  plugins = [{...workbench, manifest: {...workbench.manifest, layout_mode: 'pipeline',
    guide_steps: ['流程顶层提示'],
    model_roles: [{id: 'director', label: '导演模型'}],
    stages: [
      {id: 'draft', title: '策划阶段', order: 1, stage_group: 'creative', model_role: 'director',
        surfaces: ['document_workbench', 'parameter_form'], guide_steps: ['① 写策划稿', '2. 阅读', '确认']},
      {id: 'next', title: '执行阶段', order: 2, stage_group: 'execution',
        surfaces: ['parameter_form'], guide_steps: ['设置生成参数']},
    ],
  }}];
  vi.mocked(studioApi.manifest).mockResolvedValue({currentStage: 'draft', statuses: {}, surfaces: {document_workbench: {
    documents: [{id: 'draft.md', title: '策划文档', body: '正文'}],
  }}});
  vi.spyOn(studioApi, 'connections').mockResolvedValue([]);
  render(<StudioPluginCenter pluginId="fixture"/>);
  expect(await screen.findByText('① 写策划稿')).toBeVisible();
  const rail = screen.getByRole('navigation', {name: '工坊阶段'}).parentElement;
  const guidance = screen.getByRole('list', {name: '操作指引'});
  expect(rail).not.toContainElement(guidance);
  expect(screen.getByRole('complementary', {name: '流程提示'})).toContainElement(guidance);
  expect(within(guidance).getAllByRole('listitem').map(item => item.textContent)).toEqual(['① 写策划稿', '2. 阅读', '3.确认']);
  expect(screen.queryByText('流程顶层提示')).toBeNull();
  const hint = await screen.findByRole('complementary', {name: '模型绑定引导'});
  const documentArea = screen.getByRole('region', {name: '文档创作'});
  expect(documentArea).toContainElement(screen.getByRole('region', {name: '参数'}));
  expect(documentArea).not.toContainElement(hint);
  expect(hint).toHaveTextContent('尚未绑定导演模型，绑定后可一键写稿与编译配置');
  fireEvent.click(within(hint).getByRole('button', {name: '去绑定模型'}));
  const bindings = await screen.findByRole('dialog', {name: '插件连接绑定'});
  expect(within(bindings).getByText('导演模型')).toBeVisible();
  fireEvent.click(within(bindings).getByRole('button', {name: '关闭连接绑定'}));
  fireEvent.click(screen.getByRole('button', {name: /执行阶段/}));
  expect(await screen.findByText('设置生成参数')).toBeVisible();
  expect(screen.queryByText('① 写策划稿')).toBeNull();
});

it('waits for the compile write acknowledgement before running validation through the host', async () => {
  plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}, manifest: {
    ...workbench.manifest, layout_mode: 'pipeline', stages: [{
      id: 'draft', title: '策划阶段', order: 1, stage_group: 'creative', model_role: 'director', surfaces: ['document_workbench'],
    }],
  }}];
  const compiled = '{"project_id":"demo"}';
  const documentView = {currentStage: 'draft', statuses: {}, surfaces: {document_workbench: {
    documents: [
      {id: 'project.json', title: '项目配置', body: '{}', save_action: {id: 'save_document', params: {document_id: 'project.json'}}},
      {id: 'plan.md', title: '策划文档', body: '策划稿', save_action: {id: 'save_document', params: {document_id: 'plan.md'}}},
    ],
  }}};
  vi.mocked(studioApi.manifest).mockResolvedValue(documentView);
  vi.spyOn(studioApi, 'assist').mockResolvedValue({text: compiled});
  const save = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'compile-save'});
  const validate = vi.spyOn(studioApi, 'validate').mockResolvedValue({passed: true});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.click(await screen.findByRole('button', {name: '编译为可执行配置'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'compile-save'));
  expect(save).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', expect.objectContaining({
    id: 'save_document', params: {document_id: 'project.json', content: compiled},
  }), false);
  expect(validate).not.toHaveBeenCalled();
  documentView.surfaces.document_workbench.documents[0].body = compiled;
  stream.deliver({event: 'result', ok: true});
  await waitFor(() => expect(validate).toHaveBeenCalledExactlyOnceWith('fixture', 'demo'));
  const editor = await openSource('项目配置');
  await waitFor(() => expect(editor).toHaveValue(compiled));
});

function configureDocumentPipeline() {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest, layout_mode: 'pipeline', controls: [], model_roles: [{id: 'director', label: '导演模型'}],
    stages: [
      {id: 'draft', title: '策划阶段', order: 1, stage_group: 'creative', model_role: 'director',
        surfaces: ['document_workbench'], primary_actions: ['generate']},
      {id: 'next', title: '复核阶段', order: 2, stage_group: 'creative', model_role: 'director',
        surfaces: ['document_workbench'], primary_actions: ['generate']},
    ],
  }}];
}

function documentManifest(stage: string, title: string, body: string) {
  return {currentStage: stage, statuses: {}, surfaces: {document_workbench: {documents: [{
    id: 'draft.md', title, body, save_action: {id: 'save_document', params: {document_id: 'draft.md'}},
  }]}}};
}

it('keeps each stage and project draft after switching and saving a connection binding', async () => {
  configureDocumentPipeline();
  vi.mocked(studioApi.projects).mockResolvedValue([{id: 'demo', title: '合成样例'}, {id: 'other', title: '另一项目'}]);
  vi.mocked(studioApi.manifest).mockImplementation(async (_, project, stage) => stage === 'next'
    ? documentManifest('next', '复核稿', '复核原文')
    : documentManifest('draft', project === 'demo' ? '策划稿' : '另一项目稿', '项目原文'));
  vi.spyOn(studioApi, 'connections').mockResolvedValue([{id: 'creative', name: '合成文本连接', kind: 'online', enabled: true, text_capable: true}]);
  vi.spyOn(studioApi, 'bindings').mockImplementation(async (_, bindings) => {
    plugins = [{...plugins[0], bindings}];
    return plugins[0];
  });
  const save = vi.spyOn(studioApi, 'run');
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.change(await openSource('策划稿'), {target: {value: '未保存策划稿'}});
  fireEvent.click(screen.getByRole('button', {name: /复核阶段/}));
  fireEvent.change(await openSource('复核稿'), {target: {value: '未保存复核稿'}});
  fireEvent.change(screen.getByRole('combobox', {name: '项目'}), {target: {value: 'other'}});
  expect(await openSource('另一项目稿')).toHaveValue('项目原文');
  fireEvent.change(screen.getByRole('combobox', {name: '项目'}), {target: {value: 'demo'}});
  expect(await screen.findByRole('textbox', {name: '策划稿'})).toHaveValue('未保存策划稿');
  fireEvent.click(screen.getByRole('button', {name: /复核阶段/}));
  expect(await screen.findByRole('textbox', {name: '复核稿'})).toHaveValue('未保存复核稿');
  fireEvent.click(screen.getByRole('button', {name: '去绑定模型'}));
  const bindings = await screen.findByRole('dialog', {name: '插件连接绑定'});
  fireEvent.change(within(bindings).getByLabelText('导演模型'), {target: {value: 'creative'}});
  fireEvent.click(within(bindings).getByRole('button', {name: '保存绑定'}));
  expect(await screen.findByLabelText('协助请求')).toBeVisible();
  expect(screen.getByRole('textbox', {name: '复核稿'})).toHaveValue('未保存复核稿');
  expect(screen.getByText('有未保存修改')).toBeVisible();
  expect(save).not.toHaveBeenCalled();
});

it('blocks old-stage operations while the requested manifest loads or fails and retries the current stage', async () => {
  configureDocumentPipeline();
  plugins = [{...plugins[0], bindings: {...bind, director_connection_id: 'creative'}}];
  let rejectManifest!: (error: Error) => void;
  const pending = new Promise<never>((_, reject) => { rejectManifest = reject; });
  const manifest = vi.mocked(studioApi.manifest);
  manifest.mockImplementation(async (_, _project, stage) => stage === 'next'
    ? pending : documentManifest('draft', '策划稿', '策划原文'));
  const assist = vi.spyOn(studioApi, 'assist').mockResolvedValue({text: '合成答复'});
  const run = vi.spyOn(studioApi, 'run');
  const validate = vi.spyOn(studioApi, 'validate');
  render(<StudioPluginCenter pluginId="fixture"/>);
  await openSource('策划稿');
  const prompt = await screen.findByLabelText('协助请求');
  fireEvent.change(prompt, {target: {value: '整理旧稿'}});
  fireEvent.click(screen.getByRole('button', {name: /复核阶段/}));
  expect(screen.getByText('正在读取当前阶段数据')).toBeVisible();
  expect(screen.queryByRole('textbox', {name: '策划稿'})).toBeNull();
  expect(screen.queryByLabelText('协助请求')).toBeNull();
  expect(screen.queryByRole('button', {name: '保存文档'})).toBeNull();
  expect(screen.queryByRole('button', {name: '检查文档'})).toBeNull();
  expect(screen.queryByRole('button', {name: '编译为可执行配置'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '运行样例'}));
  expect(screen.getByRole('button', {name: '运行样例'})).toBeDisabled();
  await act(async () => rejectManifest(new Error('合成清单读取失败')));
  expect(screen.getByRole('alert')).toHaveTextContent('合成清单读取失败');
  expect(screen.queryByRole('textbox', {name: '策划稿'})).toBeNull();
  expect(screen.queryByRole('button', {name: '运行样例'})).toBeNull();
  expect(assist).not.toHaveBeenCalled();
  expect(run).not.toHaveBeenCalled();
  expect(validate).not.toHaveBeenCalled();

  manifest.mockResolvedValue(documentManifest('next', '复核稿', '复核原文'));
  fireEvent.click(screen.getByRole('button', {name: '重新读取'}));
  expect(await openSource('复核稿')).toHaveValue('复核原文');
  fireEvent.change(screen.getByLabelText('协助请求'), {target: {value: '复核新稿'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  expect(assist).toHaveBeenCalledExactlyOnceWith('fixture', 'director', '复核新稿', 'demo', 'next',
    expect.objectContaining({document_id: 'draft.md', document_content: '复核原文'}));
  expect(manifest).toHaveBeenLastCalledWith('fixture', 'demo', 'next', true);
});

it('shows and saves the latest manifest body after a successful execution refresh', async () => {
  configureDocumentPipeline();
  const manifest = vi.mocked(studioApi.manifest);
  manifest.mockResolvedValue(documentManifest('draft', '策划稿', '原始正文'));
  const run = vi.spyOn(studioApi, 'run').mockResolvedValueOnce({run_id:'save'}).mockResolvedValueOnce({run_id:'generate'})
    .mockResolvedValueOnce({run_id:'save-latest'});
  const stream = mockEventStream();
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.change(await openSource('策划稿'), {target: {value: '手动保存的正文'}});
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  await waitFor(() => expect(stream.open).toHaveBeenLastCalledWith('fixture', 'save'));
  manifest.mockResolvedValue(documentManifest('draft', '策划稿', '手动保存的正文'));
  stream.deliver({event: 'result', ok: true});
  await waitFor(() => expect(screen.queryByText('有未保存修改')).toBeNull());
  const execute = screen.getByRole('button', {name: '运行样例'});
  await waitFor(() => expect(execute).toBeEnabled());
  fireEvent.click(execute);
  await waitFor(() => expect(stream.open).toHaveBeenLastCalledWith('fixture', 'generate'));
  manifest.mockResolvedValue(documentManifest('draft', '策划稿', '适配器更新的正文'));
  stream.deliver({event: 'result', ok: true, refresh_manifest: true});
  await waitFor(() => expect(screen.getByRole('textbox', {name: '策划稿'})).toHaveValue('适配器更新的正文'));
  expect(screen.queryByText('有未保存修改')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  await waitFor(() => expect(run).toHaveBeenLastCalledWith('fixture', 'demo', expect.objectContaining({
    id: 'save_document', params: {document_id: 'draft.md', content: '适配器更新的正文'},
  }), false));
  await waitFor(() => expect(stream.open).toHaveBeenLastCalledWith('fixture', 'save-latest'));
  stream.deliver({event: 'result', ok: true, summary: '已保存最新清单'});
  expect(await screen.findByText('已保存最新清单')).toBeVisible();
});

it('reconnects to the same active run and can cancel it after reopening the plugin', async () => {
  const resume = vi.mocked(studioApi.activeRun);
  resume.mockResolvedValueOnce({active: false, run_id: null}).mockResolvedValueOnce({active: true, run_id: 'active-run'});
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'active-run'});
  const cancel = vi.spyOn(studioApi, 'cancel').mockResolvedValue({ok: true});
  const stream = mockEventStream();
  const {rerender} = render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.change(await screen.findByRole('textbox', {name: '提示词'}), {target: {value: '测试输入'}});
  fireEvent.click(screen.getByRole('button', {name: '运行样例'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('fixture', 'active-run'));
  rerender(<StudioPluginCenter/>);
  expect(stream.close).toHaveBeenCalled();
  rerender(<StudioPluginCenter pluginId="fixture"/>);
  const cancelButton = await screen.findByRole('button', {name: '取消适配器任务'});
  expect(await screen.findByRole('button', {name: '运行样例'})).toBeDisabled();
  await waitFor(() => expect(stream.open.mock.calls).toEqual([['fixture', 'active-run'], ['fixture', 'active-run']]));
  fireEvent.click(cancelButton);
  expect(cancel).toHaveBeenCalledExactlyOnceWith('fixture', 'active-run');
  stream.deliver({event: 'result', ok: false, cancelled: true, summary: '已取消原任务'});
  expect(await screen.findByText('已取消原任务')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('button', {name: '运行样例'})).toBeEnabled());
  expect(run).toHaveBeenCalledTimes(1);
});

it('renders the Project Hub main page when initialView="hub", filters cards, enters workspace, and returns to hub', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'film',
    name: '全自动 AI 影棚',
    layout_mode: 'pipeline',
    stages: [
      {id: 'gate1', title: '剧本与表演谱', order: 1, stage_group: 'creative', surfaces: ['document_workbench']},
      {id: 'gate2', title: '分镜与生图', order: 2, stage_group: 'creative', surfaces: ['parameter_form']},
    ],
  }}];
  vi.mocked(studioApi.projects).mockResolvedValue([
    {id: 'xian_1936', title: '1936年12月12日：那一夜', aspectRatio: '9:16', sequenceCount: 15, currentStage: 'gate1', currentStageTitle: '剧本与表演谱', currentStageOrder: 1, stagesTotal: 2, hasMaster: false, statusLabel: '剧本与表演谱'},
    {id: 'fenglang', title: '封狼居胥·冠军侯', aspectRatio: '16:9', sequenceCount: 12, currentStage: 'gate2', currentStageTitle: '分镜与生图', currentStageOrder: 2, stagesTotal: 2, hasMaster: true, statusLabel: '已交付'},
  ]);
  vi.mocked(studioApi.manifest).mockResolvedValue({
    currentStage: 'gate1',
    statuses: {gate1: 'in_progress'},
    surfaces: {document_workbench: {documents: [{id: '01_screenplay.md', title: '剧本', body: '# 第一场'}]}},
  });

  render(<StudioPluginCenter pluginId="film" initialView="hub"/>);
  expect(await screen.findByText('全自动 AI 影棚 · 项目大厅')).toBeVisible();
  expect(screen.getByText('1936年12月12日：那一夜')).toBeVisible();
  expect(screen.getByText('封狼居胥·冠军侯')).toBeVisible();

  fireEvent.click(screen.getByRole('button', {name: /已交付/}));
  expect(screen.queryByText('1936年12月12日：那一夜')).toBeNull();
  expect(screen.getByText('封狼居胥·冠军侯')).toBeVisible();

  fireEvent.click(screen.getByRole('button', {name: /封狼居胥·冠军侯.*进入制作台/}));
  expect(await screen.findByRole('button', {name: '项目大厅'})).toBeVisible();
  expect(await screen.findByText('第一场')).toBeVisible();

  fireEvent.click(screen.getByRole('button', {name: '项目大厅'}));
  expect(await screen.findByText('全自动 AI 影棚 · 项目大厅')).toBeVisible();
});

it('opens the rich guide drawer with GUIDE.md in workbench mode and turns undeclared approve_gate into a local next-stage button', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    guide_steps: ['① 填好提示词', '② 点击立即生成'],
  }}];
  vi.mocked(studioApi.guide).mockResolvedValue({
    plugin_id: 'fixture',
    name: '任意新单工具',
    guide_steps: ['① 填好提示词', '② 点击立即生成'],
    stages: [],
    markdown: '## 用途简介\n\n这是一个由 ComfyUI 工作流自动封装的热插拔插件。\n\n## 参数说明\n\n- **提示词**：输入主体描述。',
  });

  const view = render(<StudioPluginCenter pluginId="fixture"/>);
  const guideBtn = await screen.findByRole('button', {name: '使用指引'});
  fireEvent.click(guideBtn);
  const drawer = await screen.findByRole('dialog', {name: '使用指引'});
  expect(await within(drawer).findByText(/由 ComfyUI 工作流自动封装的热插拔插件/)).toBeVisible();
  expect(within(drawer).getByText('① 填好提示词')).toBeVisible();
  fireEvent.click(within(drawer).getByRole('button', {name: '关闭使用指引'}));
  view.unmount();

  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'film',
    name: '全自动 AI 影棚',
    layout_mode: 'pipeline',
    stages: [
      {id: 'gate1', title: '剧本与表演谱', order: 1, stage_group: 'creative', surfaces: ['document_workbench'], primary_actions: ['approve_gate']},
      {id: 'gate2', title: '分镜提示词与生图方案', order: 2, stage_group: 'creative', surfaces: ['parameter_form'], primary_actions: ['generate']},
    ],
  }}];
  vi.mocked(studioApi.manifest).mockResolvedValue({
    currentStage: 'gate1',
    statuses: {gate1: 'ready'},
    surfaces: {document_workbench: {documents: [{id: '01_screenplay.md', title: '剧本', body: '# 第一场'}]}},
  });
  const runSpy = vi.spyOn(studioApi, 'run');

  render(<StudioPluginCenter pluginId="film"/>);
  const nextBtn = await screen.findByRole('button', {name: '确认本阶段，进入：分镜提示词与生图方案 →'});
  await waitFor(() => expect(nextBtn).toBeEnabled());
  expect(screen.queryByRole('button', {name: 'approve_gate'})).toBeNull();
  fireEvent.click(nextBtn);
  expect(runSpy).not.toHaveBeenCalled();
  await waitFor(() => expect(studioApi.manifest).toHaveBeenCalledWith('film', 'demo', 'gate2'));
});

it('preserves unsaved studio document drafts when unmounting and remounting across global routes', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'film',
    name: '全自动 AI 影棚',
    layout_mode: 'pipeline',
    stages: [
      {id: 'gate1', title: '剧本与表演谱', order: 1, stage_group: 'creative', surfaces: ['document_workbench']},
    ],
  }}];
  vi.mocked(studioApi.manifest).mockResolvedValue({
    currentStage: 'gate1',
    statuses: {gate1: 'ready'},
    surfaces: {document_workbench: {documents: [{
      id: '01_screenplay.md', title: '剧本', body: '初始剧本正文',
      save_action: {id: 'save_document', label: '保存文档', params: {document_id: '01_screenplay.md'}},
    }]}},
  });
  const runSpy = vi.spyOn(studioApi, 'run');

  const firstMount = render(<StudioPluginCenter pluginId="film"/>);
  const editor = await openSource('剧本');
  fireEvent.change(editor, {target: {value: '切换去设置前尚未保存的草稿内容'}});
  expect(screen.getByText('有未保存修改')).toBeVisible();

  // Simulate navigating away to Settings and returning
  firstMount.unmount();
  render(<StudioPluginCenter pluginId="film"/>);

  const restored = await openSource('剧本');
  expect(restored).toHaveValue('切换去设置前尚未保存的草稿内容');
  expect(screen.getByText('有未保存修改')).toBeVisible();
  expect(runSpy).not.toHaveBeenCalled();
});


it('keeps Gate 1 documents clean while retaining one save, toolbar shelf and the next-stage action', async () => {
  plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}, manifest: {
    ...workbench.manifest, controls: [], layout_mode: 'pipeline', stages: [
      {id: 'gate1', title: '剧本与表演谱', order: 1, stage_group: 'creative', model_role: 'director',
        surfaces: ['document_workbench', 'artifact_shelf'], primary_actions: ['approve_gate', 'select_voice_take', 'repair_image_zit']},
      {id: 'gate2', title: '分镜提示词与生图方案', order: 2, stage_group: 'creative', surfaces: ['document_workbench']},
    ],
  }}];
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [
    {id: 'select_voice_take', label: '选用声音版本'}, {id: 'repair_image_zit', label: '修复单张图片'},
  ]});
  vi.mocked(studioApi.manifest).mockResolvedValue({currentStage: 'gate1', statuses: {}, surfaces: {document_workbench: {
    documents: [{id: '01_screenplay.md', title: '剧本正文', body: '第一场合成剧本',
      save_action: {id: 'save_document', params: {document_id: '01_screenplay.md'}}}],
  }}});
  const {container} = render(<StudioPluginCenter pluginId="fixture"/>);
  await screen.findByRole('region', {name: '文档创作'});
  expect(screen.getByRole('button', {name: '保存文档'})).toBeVisible();
  expect(screen.queryByRole('button', {name: '检查文档'})).toBeNull();
  expect(screen.queryByRole('button', {name: '编译为可执行配置'})).toBeNull();
  expect(screen.queryByRole('button', {name: '查看本阶段可用素材'})).toBeNull();
  expect(screen.getAllByRole('button', {name: '素材架'})).toHaveLength(1);
  expect([...container.querySelectorAll('fieldset')].every(fieldset => !!fieldset.firstElementChild)).toBe(true);
  const bar = within(screen.getByRole('region', {name: '主操作栏'}));
  expect(bar.getAllByRole('button').map(button => button.textContent)).toEqual(['确认本阶段，进入：分镜提示词与生图方案 →']);
});

it.each(['select_take', 'select_voice_take', 'repair_image_zit'])(
  'never places item-only %s in the primary bar even when there are no generated items', async action => {
    plugins = [{...workbench, manifest: {...workbench.manifest, primary_actions: [action, 'generate']}}];
    vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [{id: action, label: '卡片专属操作'}, {id: 'generate', label: '整批生成'}]});
    vi.mocked(studioApi.manifest).mockResolvedValue({statuses: {}, surfaces: {image_gallery: {items: []}}});
    render(<StudioPluginCenter pluginId="fixture"/>);
    const generate = await screen.findByRole('button', {name: '整批生成'});
    await waitFor(() => expect(generate).toBeEnabled());
    expect(screen.queryByRole('button', {name: '卡片专属操作'})).toBeNull();
  },
);

it('shows project documents before slow capabilities finish loading', async () => {
  configureDocumentPipeline();
  let complete!: (value: Awaited<ReturnType<typeof studioApi.capabilities>>) => void;
  vi.mocked(studioApi.capabilities).mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  vi.mocked(studioApi.manifest).mockResolvedValue(documentManifest('draft', '策划稿', '并行加载的正文'));
  render(<StudioPluginCenter pluginId="fixture"/>);
  expect(await openSource('策划稿')).toHaveValue('并行加载的正文');
  expect(studioApi.manifest).toHaveBeenCalledExactlyOnceWith('fixture', 'demo', '');
  expect(screen.queryByText('正在读取工坊')).toBeNull();
  await act(async () => complete({actions: [{id: 'generate', label: '运行样例'}]}));
});

it('returns to visited gates from client cache without loading flashes and invalidates all gates on task completion', async () => {
  configureDocumentPipeline();
  const manifest = vi.mocked(studioApi.manifest);
  manifest.mockImplementation(async (_, _project, stage) => documentManifest(stage || 'draft', stage === 'next' ? '复核稿' : '策划稿', '缓存正文'));
  const stream = mockEventStream();
  vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'invalidate-gates'});
  render(<StudioPluginCenter pluginId="fixture"/>);
  await openSource('策划稿');
  fireEvent.click(screen.getByRole('button', {name: /复核阶段/}));
  await openSource('复核稿');
  expect(manifest).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', {name: /策划阶段/}));
  expect(screen.queryByText('正在读取当前阶段数据')).toBeNull();
  await openSource('策划稿');
  expect(manifest).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', {name: '运行样例'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledWith('fixture', 'invalidate-gates'));
  stream.deliver({event: 'result', ok: true});
  await waitFor(() => expect(manifest).toHaveBeenLastCalledWith('fixture', 'demo', 'draft', true));
  await waitFor(() => expect(screen.getByRole('button', {name: '运行样例'})).toBeEnabled());
  fireEvent.click(screen.getByRole('button', {name: /复核阶段/}));
  await openSource('复核稿');
  expect(manifest).toHaveBeenCalledTimes(4);
});

it('forces only a manual preflight refresh and keeps background reads on the default cached call', async () => {
  const preflight = vi.mocked(studioApi.preflight);
  render(<StudioPluginCenter pluginId="fixture"/>);
  const badge = await screen.findByRole('button', {name: '体检·已就绪'});
  expect(preflight).toHaveBeenCalledExactlyOnceWith('fixture');
  fireEvent.click(badge);
  fireEvent.click(within(screen.getByRole('dialog', {name: '环境体检'})).getByRole('button', {name: '重新检查'}));
  await waitFor(() => expect(preflight).toHaveBeenLastCalledWith('fixture', true));
  expect(preflight).toHaveBeenCalledTimes(2);
});

it('preserves in-flight director assist reply, conversation history, and selected project when navigating away and returning', async () => {
  plugins = [{...workbench, bindings: {...bind, director_connection_id: 'creative'}, manifest: {
    ...workbench.manifest,
    id: 'film',
    name: '全自动 AI 影棚',
    layout_mode: 'pipeline',
    model_roles: [{id: 'director', label: '导演模型'}],
    stages: [
      {id: 'gate1', title: '剧本与表演谱', order: 1, stage_group: 'creative', model_role: 'director', surfaces: ['document_workbench']},
      {id: 'gate2', title: '分镜提示词与生图方案', order: 2, stage_group: 'creative', model_role: 'director', surfaces: ['document_workbench']},
    ],
  }}];
  vi.mocked(studioApi.projects).mockResolvedValue([
    {id: 'demo', title: '旧项目'},
    {id: 'ceshi002', title: '测试002'},
  ]);
  vi.mocked(studioApi.manifest).mockImplementation(async (_id, project) => ({
    currentStage: 'gate1',
    statuses: {gate1: 'in_progress'},
    surfaces: {document_workbench: {documents: [{
      id: '01_screenplay.md',
      title: '剧本与中文台词表演谱',
      body: project === 'ceshi002' ? '# 测试002 初始模板' : '# 旧项目模板',
      save_action: {id: 'save_document', label: '保存文档', params: {document_id: '01_screenplay.md'}},
    }]}},
  }));
  let resolveAssist!: (value: {text: string}) => void;
  const assist = vi.spyOn(studioApi, 'assist').mockImplementation(() => new Promise(resolve => {
    resolveAssist = resolve;
  }));

  const firstMount = render(<StudioPluginCenter pluginId="film" initialView="workspace"/>);
  const projectSelect = await screen.findByRole('combobox', {name: '项目'});
  fireEvent.change(projectSelect, {target: {value: 'ceshi002'}});
  expect(await screen.findByText('测试002 初始模板')).toBeVisible();

  const assistInput = await screen.findByLabelText('协助请求');
  fireEvent.change(assistInput, {target: {value: '写一个雨夜都市奇遇短片剧本'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  await waitFor(() => expect(assist).toHaveBeenCalledTimes(1));

  // Simulate user switching away to #/settings while director LLM is still replying
  firstMount.unmount();

  // Backend LLM finishes while user is on the settings page
  await act(async () => {
    resolveAssist({text: '# 第一场 雨夜街头\n\n角色林晚撑伞走进巷口。'});
  });

  // User navigates back to studio plugin (even with initialView="hub", session restores workspace + ceshi002)
  render(<StudioPluginCenter pluginId="film" initialView="hub"/>);
  expect(await screen.findByRole('combobox', {name: '项目'})).toHaveValue('ceshi002');
  const log = await screen.findByRole('log', {name: 'AI 协助对话'});
  expect(within(log).getByText('写一个雨夜都市奇遇短片剧本')).toBeVisible();
  expect(within(log).getByText(/角色林晚撑伞走进巷口/)).toBeVisible();
  expect(within(log).getByRole('button', {name: '采纳并直接保存'})).toBeVisible();
});

it('uploads cover reference audio via file_upload control and triggers bind_reference_audio', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'music',
    name: 'YuE2 音乐工坊',
    layout_mode: 'pipeline',
    stages: [{
      id: 'gate1',
      title: '词曲设定与出曲参数',
      order: 1,
      stage_group: 'creative',
      surfaces: ['parameter_form'],
      controls: [
        {name: 'mode', label: '创作模式', type: 'segmented', default: 'text_to_music',
          options: [{value: 'text_to_music', label: '原创写歌'}, {value: 'cover', label: '参考曲扒谱翻唱'}]},
        {name: 'reference_audio', label: '参考音频', type: 'file_upload', kind: 'audio',
          upload_action: 'bind_reference_audio', visible_when: {mode: 'cover'}, default: ''},
      ],
    }],
  }}];
  vi.mocked(studioApi.projects).mockResolvedValue([{id: 'bapu', title: '扒谱'}]);
  vi.mocked(studioApi.capabilities).mockResolvedValue({actions: [{id: 'bind_reference_audio', label: '绑定翻唱参考音频'}]});
  vi.mocked(studioApi.manifest).mockResolvedValue({
    currentStage: 'gate1',
    statuses: {gate1: 'in_progress'},
    surfaces: {parameter_form: {defaults: {mode: 'cover', reference_audio: ''}}},
  });
  const upload = vi.spyOn(studioApi, 'uploadFile').mockResolvedValue({
    name: '初恋.mp3',
    relative_path: 'uploads/初恋.mp3',
    url: '/studio-plugins/music/media?path=uploads%2F%E5%88%9D%E6%81%8B.mp3',
    kind: 'audio',
    size_bytes: 1234,
  });
  const run = vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'bind-run'});
  const stream = mockEventStream();

  render(<StudioPluginCenter pluginId="music" initialView="workspace"/>);
  const input = await screen.findByLabelText('参考音频');
  const mp3 = new File([new Uint8Array([1, 2, 3])], '初恋.mp3', {type: 'audio/mpeg'});
  fireEvent.change(input, {target: {files: [mp3]}});

  await waitFor(() => expect(upload).toHaveBeenCalledExactlyOnceWith('music', 'bapu', mp3, 'audio'));
  await waitFor(() => expect(run).toHaveBeenCalledExactlyOnceWith('music', 'bapu', expect.objectContaining({
    id: 'bind_reference_audio',
    params: {reference_audio: 'uploads/初恋.mp3'},
  }), false));
  stream.deliver({event: 'result', ok: true, summary: '已绑定参考音频', refresh_manifest: true});
  await waitFor(() => expect(screen.getByText('初恋.mp3')).toBeVisible());
  expect(screen.getByLabelText('初恋.mp3').tagName).toBe('AUDIO');
});

it('keeps the create_project dialog open and displays the error summary when creation fails', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'music',
    name: 'YuE2 音乐工坊',
    layout_mode: 'pipeline',
    stages: [{id: 'gate1', title: '词曲设定', order: 1, stage_group: 'creative', surfaces: ['parameter_form']}],
  }}];
  vi.mocked(studioApi.projects).mockResolvedValue([{id: 'bgm', title: 'BGM'}]);
  const projectIdField = {id: 'project_id', name: 'project_id', label: '项目 ID', type: 'text' as const, required: true};
  vi.mocked(studioApi.capabilities).mockResolvedValue({
    actions: [{id: 'create_project', label: '新建项目', fields: [projectIdField]}],
  });
  vi.spyOn(studioApi, 'run').mockResolvedValue({run_id: 'create-fail-1'});
  const stream = mockEventStream();

  render(<StudioPluginCenter pluginId="music" initialView="hub"/>);
  fireEvent.click(await screen.findByRole('button', {name: /^(新建项目|新建音乐作品)$/}));
  const dialog = await screen.findByRole('dialog', {name: '新建项目'});
  const form = within(dialog);
  fireEvent.change(form.getByLabelText(/项目 ID/), {target: {value: 'bgm'}});
  fireEvent.click(form.getByRole('button', {name: '确认执行'}));
  await waitFor(() => expect(stream.open).toHaveBeenCalledExactlyOnceWith('music', 'create-fail-1'));

  stream.deliver({event: 'result', action: 'create_project', ok: false, summary: '项目 bgm 已存在'});
  const alert = await form.findByRole('alert');
  expect(dialog).toBeVisible();
  expect(alert).toBeVisible();
  expect(alert).toHaveTextContent('项目 bgm 已存在');
  expect(form.getByLabelText(/项目 ID/)).toHaveValue('bgm');
});

it('confirms and deletes a project card from StudioProjectHub via studioApi.deleteProject', async () => {
  plugins = [{...workbench, manifest: {
    ...workbench.manifest,
    id: 'film',
    name: '全自动 AI 影棚',
    layout_mode: 'pipeline',
    stages: [{id: 'gate1', title: '剧本', order: 1, stage_group: 'creative', surfaces: ['document_workbench']}],
  }}];
  vi.mocked(studioApi.projects)
    .mockResolvedValueOnce([{id: 'demo1', title: '雨夜归客'}, {id: 'demo2', title: '星辰大海'}])
    .mockResolvedValueOnce([{id: 'demo2', title: '星辰大海'}]);
  const deleteProject = vi.spyOn(studioApi, 'deleteProject')
    .mockResolvedValue({ok: true, project_id: 'demo1', deleted_count: 1});

  render(<StudioPluginCenter pluginId="film" initialView="hub"/>);
  expect(await screen.findByText('雨夜归客')).toBeVisible();
  expect(screen.getByText('星辰大海')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '删除项目 雨夜归客'}));
  const dialog = screen.getByRole('dialog', {name: '确认删除项目'});
  expect(dialog).toHaveTextContent('雨夜归客');
  expect(dialog).toHaveTextContent('ID: demo1');
  fireEvent.click(within(dialog).getByRole('button', {name: '确认删除'}));

  await waitFor(() => {
    expect(deleteProject).toHaveBeenCalledExactlyOnceWith('film', 'demo1');
    expect(screen.queryByRole('dialog', {name: '确认删除项目'})).toBeNull();
    expect(screen.queryByText('雨夜归客')).toBeNull();
    expect(screen.getByText('星辰大海')).toBeVisible();
  });
});

it.each([true, false])('STX01 R07: only the latest preflight publishes on result=%s', async success => {
  type Check = Awaited<ReturnType<typeof studioApi.preflight>>;
  let resolveInitial!: (value: Check) => void;
  let resolveManual!: (value: Check) => void;
  let rejectManual!: (reason: Error) => void;
  let resolveLatest!: (value: Check) => void;
  let rejectLatest!: (reason: Error) => void;
  const preflight = vi.mocked(studioApi.preflight)
    .mockImplementationOnce(() => new Promise(resolve => { resolveInitial = resolve; }))
    .mockImplementationOnce(() => new Promise((resolve, reject) => { resolveManual = resolve; rejectManual = reject; }))
    .mockImplementationOnce(() => new Promise((resolve, reject) => { resolveLatest = resolve; rejectLatest = reject; }));
  vi.spyOn(studioApi, 'connections').mockResolvedValue([]);
  render(<StudioPluginCenter pluginId="fixture"/>);
  fireEvent.click(await screen.findByRole('button', {name: '体检'}));
  const check = within(screen.getByRole('dialog', {name: '环境体检'}));
  const refresh = check.getByRole('button', {name: '重新检查'});
  await waitFor(() => expect(refresh).toBeEnabled());
  fireEvent.click(refresh);
  act(() => { window.dispatchEvent(new CustomEvent('script-toolbox-comfyui-updated', {
    detail: {source: 'sidebar', online: true},
  })); });
  expect(preflight.mock.calls).toEqual([['fixture'], ['fixture', true], ['fixture', true]]);

  await act(async () => {
    if (success) rejectManual(new Error('过期的手动预检错误'));
    else resolveManual({status: 'warn', checks: [{id: 'stale', label: '过期的手动预检', status: 'warn'}]});
  });
  expect(refresh).toBeDisabled();
  expect(screen.queryByText(/过期的手动预检/)).not.toBeInTheDocument();

  await act(async () => {
    if (success) resolveLatest({status: 'warn', checks: [{id: 'new', label: '最新预检结果', status: 'warn'}]});
    else rejectLatest(new Error('最新预检失败'));
  });
  await act(async () => { resolveInitial({status: 'blocked', checks: [{id: 'old', label: '过期的首读预检', status: 'blocked'}]}); });
  expect(refresh).toBeEnabled();
  expect(screen.queryByText('过期的首读预检')).not.toBeInTheDocument();
  if (success) expect(check.getByText('最新预检结果')).toBeVisible();
  else expect(screen.getByRole('alert')).toHaveTextContent('最新预检失败');
});
