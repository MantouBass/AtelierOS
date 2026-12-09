import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {API_URL} from '@/lib/api';
import {useOnline} from '@/lib/useOnline';
import {BACKEND_UNAVAILABLE, BootConnectionCard} from '../AppDataBoundary';
import {
  studioApi, type ComfyuiControlResult, type ComfyuiStatus, type ConnectionOption, type Plugin,
} from '../modules/studio-plugins/studioPluginApi';
import BootGatePage from './BootGatePage';

vi.mock('@/lib/useOnline', () => ({useOnline: vi.fn()}));
vi.mock('../modules/studio-plugins/studioPluginApi', () => ({
  studioApi: {
    comfyuiStatus: vi.fn(),
    telemetry: vi.fn(),
    startComfyui: vi.fn(),
    stopComfyui: vi.fn(),
    plugins: vi.fn(),
    connections: vi.fn(),
  },
}));

const COMFY_UPDATED = 'script-toolbox-comfyui-updated';
const comfy: ComfyuiStatus = {
  online: false, url: 'http://127.0.0.1:8188', comfy_root: 'synthetic', can_control: true, message: '',
};
const startResult: ComfyuiControlResult = {ok: true, online: true, url: comfy.url, message: '合成引擎已启动'};
const stopResult: ComfyuiControlResult = {ok: true, online: false, url: comfy.url, message: '合成引擎已关闭'};
const matrix = () => within(screen.getByRole('complementary', {name: '本机引擎实时健康状态'}));
const startButton = () => screen.getByRole('button', {name: '启动 ComfyUI'});
const stopButton = () => screen.getByRole('button', {name: '关闭 ComfyUI'});
const enterButton = () => screen.findByRole('button', {name: '进入工坊中心 →'});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return {promise, resolve};
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '#/boot');
  vi.mocked(useOnline).mockReturnValue(true);
  vi.mocked(fetch).mockImplementation(async url => {
    expect(String(url)).toBe(`${API_URL}/health`);
    return Response.json({ok: true});
  });
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy});
  vi.mocked(studioApi.startComfyui).mockResolvedValue(startResult);
  vi.mocked(studioApi.stopComfyui).mockResolvedValue(stopResult);
  vi.mocked(studioApi.plugins).mockResolvedValue([]);
  vi.mocked(studioApi.connections).mockResolvedValue([]);
});
afterEach(() => { vi.restoreAllMocks(); });

it('shows two live engines and the approved title without fake preview controls', async () => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online: true});
  const {container} = render(<BootGatePage />);
  expect(screen.getByRole('heading', {level: 1, name: '系统启动与环境就绪'})).toBeVisible();
  expect(screen.getByRole('progressbar', {name: '启动进度'})).toBeVisible();
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeDisabled();
  for (const name of ['加载态', '错误态', '离线横幅', '就绪', '退出预览']) {
    expect(screen.queryByRole('button', {name})).not.toBeInTheDocument();
  }
  expect(screen.queryByText('启动门禁 · AppDataBoundary')).not.toBeInTheDocument();
  await enterButton();
  expect(screen.getByText('SYSTEM READY')).toBeVisible();
  expect(screen.getByText('2/2 服务就绪')).toBeVisible();
  expect(screen.getByText(/^最近探测/)).toBeVisible();
  expect(matrix().getAllByRole('listitem')).toHaveLength(2);
  for (const name of ['核心后台服务', 'ComfyUI 算力引擎']) {
    expect(matrix().getByText(name)).toBeVisible();
  }
  expect(matrix().queryByText('VoxCPM2 48kHz 语音')).not.toBeInTheDocument();
  expect(matrix().getByRole('link', {name: '配置地址'})).toHaveAttribute('href', '#/settings/providers/comfyui');
  expect(studioApi.telemetry).not.toHaveBeenCalled();
  expect(matrix().queryByText('外部助手宿主机')).not.toBeInTheDocument();
  expect(matrix().getByText(`FastAPI · ${API_URL}`)).toBeVisible();
  expect(matrix().getByText('GPU Workflow · :8188')).toBeVisible();
  const links = within(screen.getByRole('navigation', {name: '常用工作区直达'})).getAllByRole('link');
  expect(links.map(link => link.getAttribute('href'))).toEqual(['#/hall', '#/plugins/ai-music-studio', '#/plugins', '#/settings']);
  expect(screen.getByText('本机优先 · 素材不出磁盘')).toBeVisible();
  expect(screen.getByText('全部已挂载工坊项目与生成产物均留在本地磁盘')).toBeVisible();
  expect(container.querySelectorAll('.ap-cap-card')).toHaveLength(3);
  expect(container.querySelector('.ap-boot-emblem')).toHaveClass('is-ready');
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});

it.each([false, true])('keeps separate controls with correct disabled state when online=%s', async online => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online});
  render(<BootGatePage />);
  await enterButton();
  expect(startButton()).toHaveClass('ap-btn', 'ap-btn-sm', 'ap-btn-primary');
  expect(stopButton()).toHaveClass('ap-btn', 'ap-btn-sm', 'ap-btn-danger');
  expect(startButton()).toHaveProperty('disabled', online);
  expect(stopButton()).toHaveProperty('disabled', !online);
  expect(studioApi.startComfyui).not.toHaveBeenCalled();
  expect(studioApi.stopComfyui).not.toHaveBeenCalled();
});

it.each(['start', 'stop'] as const)('runs only %s, publishes status and updates both controls', async action => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online: action === 'stop'});
  const pending = deferred<ComfyuiControlResult>();
  const call = action === 'start' ? studioApi.startComfyui : studioApi.stopComfyui;
  const otherCall = action === 'start' ? studioApi.stopComfyui : studioApi.startComfyui;
  const result = action === 'start' ? startResult : stopResult;
  vi.mocked(call).mockReturnValue(pending.promise);
  const dispatch = vi.spyOn(window, 'dispatchEvent');
  render(<BootGatePage />);
  await enterButton();
  fireEvent.click(action === 'start' ? startButton() : stopButton());
  expect(call).toHaveBeenCalledOnce();
  expect(otherCall).not.toHaveBeenCalled();
  expect(screen.getByRole('button', {name: action === 'start' ? '正在启动…' : '正在关闭…'})).toBeDisabled();
  expect(action === 'start' ? stopButton() : startButton()).toBeDisabled();
  await act(async () => { pending.resolve(result); });
  expect(matrix().getByRole('status')).toHaveTextContent(result.message);
  expect(startButton()).toHaveProperty('disabled', result.online);
  expect(stopButton()).toHaveProperty('disabled', !result.online);
  expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({
    type: COMFY_UPDATED, detail: {online: result.online, source: 'boot'},
  }));
  expect(dispatch.mock.calls.filter(([event]) => event.type === COMFY_UPDATED)).toHaveLength(1);
});

it('ticks once per second while starting, then reports the measured duration and clears the interval', async () => {
  const pending = deferred<ComfyuiControlResult>();
  vi.mocked(studioApi.startComfyui).mockReturnValue(pending.promise);
  render(<BootGatePage />);
  await enterButton();
  vi.useFakeTimers({toFake: ['setInterval', 'clearInterval', 'performance']});
  try {
    fireEvent.click(startButton());
    const busy = screen.getByRole('button', {name: '正在启动…'});
    expect(busy).toHaveTextContent('启动中 0s…');
    act(() => { vi.advanceTimersByTime(2250); });
    expect(busy).toHaveTextContent('启动中 2s…');
    await act(async () => { pending.resolve(startResult); });
    expect(matrix().getByRole('status')).toHaveTextContent(`${startResult.message}（耗时 2.3s）`);
    expect(startButton()).toBeDisabled();
    expect(vi.getTimerCount()).toBe(0);
  } finally { vi.useRealTimers(); }
});

it.each([false, true])('locks controls when the engine is not controllable (online=%s)', async online => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online, can_control: false});
  render(<BootGatePage />);
  await enterButton();
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeDisabled();
  fireEvent.click(startButton());
  fireEvent.click(stopButton());
  expect(studioApi.startComfyui).not.toHaveBeenCalled();
  expect(studioApi.stopComfyui).not.toHaveBeenCalled();
});

it.each([false, true])('uses ComfyUI readiness and keeps core controls usable when optional APIs reject (online=%s)', async online => {
  vi.mocked(studioApi.plugins).mockRejectedValue(new Error('合成插件列表不可用'));
  vi.mocked(studioApi.connections).mockRejectedValue(new Error('合成连接列表不可用'));
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online});
  const onEnterHub = vi.fn();
  render(<BootGatePage onEnterHub={onEnterHub} />);
  const enter = await enterButton();
  expect(screen.getByText(online ? 'SYSTEM READY' : 'PARTIAL DEGRADED')).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(enter).toBeEnabled();
  expect(screen.getByRole('navigation', {name: '常用工作区直达'})).toBeVisible();
  const control = online ? stopButton() : startButton();
  expect(control).toBeEnabled();
  fireEvent.click(control);
  await waitFor(() => expect(matrix().getByRole('status')).toHaveTextContent(online ? stopResult.message : startResult.message));
  expect(online ? studioApi.stopComfyui : studioApi.startComfyui).toHaveBeenCalledOnce();
  fireEvent.click(enter);
  expect(onEnterHub).toHaveBeenCalledOnce();
});

it('allows local creation and engine startup while the browser is offline', async () => {
  vi.mocked(useOnline).mockReturnValue(false);
  render(<BootGatePage />);
  const enter = await enterButton();
  expect(screen.getByText('PARTIAL DEGRADED')).toBeVisible();
  expect(screen.getByRole('heading', {name: '网络已离线，仍可在本机创作'})).toBeVisible();
  expect(screen.getByText(/网络已离线，在线服务暂不可用/)).toBeVisible();
  expect(startButton()).toBeEnabled();
  fireEvent.click(enter);
  expect(window.location.hash).toBe('#/plugins');
});

it('allows explicit control when the optional status probe is unavailable', async () => {
  vi.mocked(studioApi.comfyuiStatus).mockRejectedValue(new Error('合成状态不可用'));
  render(<BootGatePage />);
  await enterButton();
  expect(screen.getByText('PARTIAL DEGRADED')).toBeVisible();
  expect(startButton()).toBeEnabled();
  expect(stopButton()).toBeEnabled();
  fireEvent.click(startButton());
  await waitFor(() => expect(matrix().getByRole('status')).toHaveTextContent(startResult.message));
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeEnabled();
});

it.each(['unhealthy', 'rejected'] as const)('reserves errors for an unhealthy backend: %s', async failure => {
  if (failure === 'unhealthy') vi.mocked(fetch).mockResolvedValue(Response.json({ok: false}));
  else vi.mocked(fetch).mockRejectedValue(new Error('合成后台不可用'));
  render(<BootGatePage />);
  expect(await screen.findByRole('alert')).toHaveTextContent(BACKEND_UNAVAILABLE);
  expect(screen.getByText('CONNECTION FAILED')).toBeVisible();
  expect(screen.getByRole('heading', {name: '快速排查建议'})).toBeVisible();
  expect(screen.queryByRole('button', {name: '进入工坊中心 →'})).not.toBeInTheDocument();
  expect(screen.queryByRole('navigation', {name: '常用工作区直达'})).not.toBeInTheDocument();
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeDisabled();
  vi.mocked(fetch).mockImplementation(async () => Response.json({ok: true}));
  fireEvent.click(screen.getByRole('button', {name: '重新连接后台'}));
  expect(await enterButton()).toBeEnabled();
});

it.each(['rejected', 'not-ok'] as const)('shows action failure without announcing success: %s', async failure => {
  if (failure === 'rejected') vi.mocked(studioApi.startComfyui).mockRejectedValue(new Error('合成启动失败'));
  else vi.mocked(studioApi.startComfyui).mockResolvedValue({...startResult, ok: false, online: false, message: '合成启动失败'});
  const dispatch = vi.spyOn(window, 'dispatchEvent');
  render(<BootGatePage />);
  await enterButton();
  fireEvent.click(startButton());
  await waitFor(() => expect(matrix().getByRole('status')).toHaveTextContent('合成启动失败'));
  expect(startButton()).toBeEnabled();
  expect(stopButton()).toBeDisabled();
  expect(dispatch.mock.calls.filter(([event]) => event.type === COMFY_UPDATED)).toHaveLength(0);
});

it('syncs top-bar updates both ways and ignores boot-sourced events', async () => {
  render(<BootGatePage />);
  await enterButton();
  const update = (online: boolean, source: string) => act(() => {
    window.dispatchEvent(new CustomEvent(COMFY_UPDATED, {detail: {online, source}}));
  });
  update(true, 'topbar');
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeEnabled();
  expect(screen.getByText('SYSTEM READY')).toBeVisible();
  update(false, 'boot');
  expect(startButton()).toBeDisabled();
  update(false, 'topbar');
  expect(startButton()).toBeEnabled();
  expect(stopButton()).toBeDisabled();
  expect(studioApi.startComfyui).not.toHaveBeenCalled();
  expect(studioApi.stopComfyui).not.toHaveBeenCalled();
});

it('does not overwrite a newer top-bar update with an in-flight probe', async () => {
  const pending = deferred<ComfyuiStatus>();
  vi.mocked(studioApi.comfyuiStatus).mockReturnValue(pending.promise);
  render(<BootGatePage />);
  act(() => { window.dispatchEvent(new CustomEvent(COMFY_UPDATED, {detail: {online: true, source: 'topbar'}})); });
  await act(async () => { pending.resolve({...comfy, online: false}); });
  await enterButton();
  expect(startButton()).toBeDisabled();
  expect(stopButton()).toBeEnabled();
});

it('preserves real boundary loading, alert and retry contracts', () => {
  const onRetry = vi.fn();
  const {rerender} = render(<BootConnectionCard error="" onRetry={onRetry} />);
  expect(screen.getByRole('status')).toHaveTextContent('正在载入 AtelierOS…');
  expect(screen.getByRole('progressbar', {name: '启动进度'})).toBeVisible();
  rerender(<BootConnectionCard error={BACKEND_UNAVAILABLE} onRetry={onRetry} />);
  expect(screen.getByRole('alert')).toHaveTextContent(BACKEND_UNAVAILABLE);
  const reconnect = screen.getByRole('button', {name: '重新连接后台'});
  expect(reconnect).toHaveClass('ap-btn', 'ap-btn-lg', 'ap-btn-primary');
  fireEvent.click(reconnect);
  expect(onRetry).toHaveBeenCalledOnce();
});

const makePlugin = (id: string, name: string, layout_mode: Plugin['manifest']['layout_mode'] = 'pipeline'): Plugin => ({
  source_type: 'local',
  plugin_dir: `plugins/${id}`,
  bindings: {
    director_connection_id: '',
    executor_connection_id: '',
    compute_connection_id: '',
    comfy_root_override: '',
    workspace_dir_override: '',
  },
  manifest: {
    id,
    name,
    version: '1.0.0',
    layout_mode,
    surfaces: [],
    stages: [],
    model_roles: [],
    compute_profiles: [],
  },
});

const makeConn = (id: string, kind: 'online' | 'comfyui', enabled = true): ConnectionOption => ({
  id, name: id, kind, enabled, base_url: kind === 'comfyui' ? 'http://127.0.0.1:8188' : 'https://example.invalid',
});

it('shows the 3-step onboarding guide with live ComfyUI, plugin mount, and API status', async () => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online: true});
  const onEnterHub = vi.fn();
  render(<BootGatePage onEnterHub={onEnterHub} />);
  await enterButton();

  const guide = within(screen.getByRole('region', {name: '新手配置指引'}));
  expect(guide.getByText('配置 ComfyUI 算力引擎')).toBeVisible();
  expect(guide.getByText('挂载工坊插件（支持任意插件，默认 3 个）')).toBeVisible();
  expect(guide.getByText('配置在线模型 API（可选 · 剧本与提示词辅助）')).toBeVisible();
  expect(guide.getByText('已自动匹配')).toBeVisible();
  expect(guide.getByText('待挂载')).toBeVisible();
  expect(guide.getByText('可选推荐')).toBeVisible();
  expect(guide.getByText('配置进度 1/3')).toBeVisible();

  const links = guide.getAllByRole('link');
  expect(links.map(link => link.getAttribute('href'))).toEqual(['#/settings/providers/comfyui', '#/settings/providers']);
  expect(guide.getByText(/配置一次，全局生效，所有已挂载及新增插件直接复用/)).toBeVisible();

  fireEvent.click(guide.getByRole('button', {name: '去挂载工坊插件 →'}));
  expect(onEnterHub).toHaveBeenCalledOnce();
});

it('reflects mounted plugins and configured online providers in the onboarding guide', async () => {
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...comfy, online: true});
  vi.mocked(studioApi.plugins).mockResolvedValue([
    makePlugin('ai-film-studio', 'AI 影棚'),
    makePlugin('ai-music-studio', 'AI 音乐工坊'),
    makePlugin('krea2-image-lab', 'Krea2 图像工坊'),
  ]);
  vi.mocked(studioApi.connections).mockResolvedValue([makeConn('c1', 'online', true), makeConn('c2', 'comfyui', true)]);

  render(<BootGatePage />);
  await enterButton();

  const guide = within(screen.getByRole('region', {name: '新手配置指引'}));
  expect(guide.getByText('基础配置已就绪')).toBeVisible();
  expect(guide.getByText('已自动匹配')).toBeVisible();
  expect(guide.getByText('已挂载 3 个')).toBeVisible();
  expect(guide.getByText('已配置 1 个')).toBeVisible();
  expect(guide.getByText(/AI 影棚、AI 音乐工坊、Krea2 图像工坊/)).toBeVisible();
  expect(guide.getByRole('button', {name: '管理工坊插件 →'})).toBeVisible();
});

it('lists every mounted plugin with its own direct link and refreshes after a plugin update', async () => {
  const initial = [
    makePlugin('ai-film-studio', 'AI 影棚'),
    makePlugin('ai-music-studio', 'AI 音乐工坊'),
    makePlugin('krea2-image-lab', 'Krea2 图像工坊', 'workbench'),
    makePlugin('krea2-moss-dual-lab', 'Krea2 MOSS 双模实验室', 'workbench'),
    makePlugin('voxcpm2-voice-studio', 'VoxCPM2 语音工坊', 'workbench'),
    makePlugin('subtitle-review', '字幕校对', 'workbench'),
    makePlugin('storyboard-preview', '分镜预览'),
  ];
  const readPlugins = vi.mocked(studioApi.plugins).mockResolvedValue(initial);
  render(<BootGatePage />);
  const panel = within(screen.getByRole('region', {name: '已挂载工坊插件状态'}));
  const assertList = async (expected: Plugin[]) => {
    expect(await panel.findByText(`${expected.length} 个插件 · LIVE SYNC`)).toBeVisible();
    expect(panel.getAllByRole('listitem')).toHaveLength(expected.length);
    for (const {manifest} of expected) {
      const name = panel.getByText(manifest.name);
      expect(name).toBeVisible();
      const row = within(name.closest('li')!);
      expect(row.getByText(`${manifest.id} · v${manifest.version}`)).toBeVisible();
      expect(row.getByText(manifest.layout_mode === 'pipeline' ? '多闸门' : '单工具')).toBeVisible();
      expect(row.getByRole('link', {name: '进入 →'})).toHaveAttribute('href', `#/plugins/${encodeURIComponent(manifest.id)}`);
    }
  };
  await assertList(initial);
  expect(matrix().getAllByRole('listitem')).toHaveLength(2);
  expect(readPlugins).toHaveBeenCalledTimes(1);

  const latest = [initial[3], initial[4], makePlugin('lighting-review', '灯光审片')];
  readPlugins.mockResolvedValue(latest);
  await act(async () => { window.dispatchEvent(new CustomEvent('script-toolbox-plugins-updated')); });
  await assertList(latest);
  expect(panel.queryByText(initial[0].manifest.name)).not.toBeInTheDocument();
  expect(readPlugins).toHaveBeenCalledTimes(2);
});

it.each(['#/boot', ''])('refreshes only on a return to boot (%j) and distinguishes unavailable from empty', async hash => {
  const readPlugins = vi.mocked(studioApi.plugins).mockRejectedValueOnce(new Error('unavailable'));
  const onEnterHub = vi.fn();
  render(<BootGatePage onEnterHub={onEnterHub} />);
  const panel = within(screen.getByRole('region', {name: '已挂载工坊插件状态'}));
  expect(panel.getByText('同步中…')).toBeVisible();
  await enterButton();
  expect(panel.getByText('待后台连接后读取')).toBeVisible();
  expect(panel.queryByRole('button', {name: '去挂载插件 →'})).not.toBeInTheDocument();

  const changeHash = (next: string) => {
    window.history.replaceState(null, '', window.location.pathname + next);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  };
  await act(async () => { changeHash('#/plugins'); });
  expect(readPlugins).toHaveBeenCalledTimes(1);
  await act(async () => { changeHash(hash); });
  expect(await panel.findByText('0 个插件 · LIVE SYNC')).toBeVisible();
  expect(readPlugins).toHaveBeenCalledTimes(2);
  fireEvent.click(panel.getByRole('button', {name: '去挂载插件 →'}));
  expect(onEnterHub).toHaveBeenCalledOnce();
});
