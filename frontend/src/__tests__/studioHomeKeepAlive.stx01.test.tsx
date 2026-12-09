// @vitest-environment happy-dom
import {act, fireEvent, render, screen, within} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {NextIntlClientProvider} from 'next-intl';
import Home from '@/app/page';
import {studioApi, type Plugin} from '@/components/modules/studio-plugins/studioPluginApi';
import {useStudioDraftStore} from '@/store/studioDraftStore';
import messages from '../../messages/zh.json';

vi.mock('@/components/layout/OfflineBanner', () => ({default: () => null}));
vi.mock('@/components/settings/SettingsPage', () => ({default: () => <h1>设置面板</h1>}));

const plugin: Plugin = {
  source_type: 'local', plugin_dir: 'synthetic',
  bindings: {director_connection_id: '', executor_connection_id: '', compute_connection_id: '', comfy_root_override: '', workspace_dir_override: ''},
  manifest: {id: 'fixture', name: '保活合成工坊', version: '1.0.0', layout_mode: 'workbench',
    stages: [], surfaces: ['parameter_form', 'image_gallery', 'video_review'], compute_profiles: [], model_roles: [],
    controls: [{name: 'prompt', label: '合成草稿', type: 'text'}]},
};

function route(hash: string) {
  act(() => { window.history.pushState(null, '', hash); window.dispatchEvent(new Event('hashchange')); });
}
const mount = () => render(<NextIntlClientProvider locale="zh" timeZone="Asia/Shanghai" messages={messages}>
  <Home/>
</NextIntlClientProvider>);
const workshopTab = () => within(screen.getByRole('navigation', {name: '全局功能'})).getByRole('button', {name: '工坊中心'});

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  useStudioDraftStore.getState().clearAll();
  vi.spyOn(studioApi, 'comfyuiStatus').mockResolvedValue({online: false, url: '', comfy_root: '', can_control: false, message: ''});
  vi.spyOn(studioApi, 'plugins').mockResolvedValue([plugin]);
  vi.spyOn(studioApi, 'capabilities').mockResolvedValue({});
  vi.spyOn(studioApi, 'preflight').mockResolvedValue({status: 'ok', checks: []});
  vi.spyOn(studioApi, 'connections').mockResolvedValue([]);
  vi.spyOn(studioApi, 'projects').mockResolvedValue([{id: 'demo', title: '合成项目'}]);
  vi.spyOn(studioApi, 'activeRun').mockResolvedValue({active: false, run_id: null});
  vi.spyOn(studioApi, 'manifest').mockResolvedValue({currentStage: '', statuses: {}, surfaces: {
    image_gallery: {items: [{id: 'still', title: '合成图', path: '/studio-plugins/fixture/media?path=still.png'}]},
    video_review: {clips: [{id: 'clip', title: '合成镜头', path: '/studio-plugins/fixture/media?path=clip.mp4'}]},
  }});
});
afterEach(() => { useStudioDraftStore.getState().clearAll(); vi.restoreAllMocks(); });

function simulatePlaying(media: HTMLMediaElement) {
  Object.defineProperty(media, 'paused', {configurable: true, value: false});
  return vi.spyOn(media, 'pause').mockImplementation(() => {
    Object.defineProperty(media, 'paused', {configurable: true, value: true});
  });
}

it.each([
  ['#/settings', '设置面板'], ['#/boot', '系统启动与环境就绪'],
])('STX01 R08: pauses only workshop media and dismisses its lightbox on %s without remounting', async (hash, heading) => {
  window.history.replaceState(null, '', '#/plugins/fixture');
  vi.mocked(studioApi.activeRun).mockResolvedValue({active: true, run_id: 'synthetic-active'});
  const closeStream = vi.fn();
  const stream = vi.spyOn(studioApi, 'events').mockReturnValue({close: closeStream} as unknown as EventSource);
  mount();
  const draft = await screen.findByRole('textbox', {name: '合成草稿'});
  fireEvent.change(draft, {target: {value: '保活中的草稿'}});
  const video = screen.getByLabelText<HTMLVideoElement>('合成镜头');
  const pauseVideo = simulatePlaying(video);
  fireEvent.click(screen.getByRole('button', {name: '放大 合成图'}));
  const lightbox = screen.getByRole('dialog', {name: '图片预览'});
  expect(draft.closest('[aria-hidden="false"]')).not.toContainElement(lightbox);

  if (hash === '#/boot') {
    vi.mocked(fetch).mockImplementation(async url => {
      if (String(url).endsWith('/health')) return Response.json({ok: true});
      throw new Error('仅允许合成健康检查');
    });
  }
  route(hash);
  expect(await screen.findByRole('heading', {name: heading})).toBeVisible();
  expect(lightbox).not.toBeInTheDocument();
  expect(draft.closest('[aria-hidden="true"]')).toHaveClass('hidden');
  expect(pauseVideo).toHaveBeenCalledOnce();
  expect(stream).toHaveBeenCalledExactlyOnceWith('fixture', 'synthetic-active');
  expect(closeStream).not.toHaveBeenCalled();
  fireEvent.play(video);
  expect(pauseVideo).toHaveBeenCalledTimes(2);

  if (hash === '#/boot') {
    fireEvent.click(await screen.findByRole('button', {name: /进入工坊中心/}));
  } else {
    fireEvent.click(workshopTab());
  }
  expect(workshopTab()).toHaveAttribute('aria-current', 'page');
  expect(await screen.findByRole('textbox', {name: '合成草稿'})).toBe(draft);
  expect(draft).toHaveValue('保活中的草稿');
  expect(screen.getByLabelText('合成镜头')).toBe(video);
  expect(window.location.hash).toBe('#/plugins/fixture');
  expect(screen.queryByRole('dialog', {name: '图片预览'})).toBeNull();
  expect(stream).toHaveBeenCalledTimes(1);
});

it('STX01 R08: closes a workshop drawer but preserves its unsubmitted binding inputs', async () => {
  window.history.replaceState(null, '', '#/plugins/fixture');
  mount();
  fireEvent.click(await screen.findByRole('button', {name: '连接绑定'}));
  const drawer = await screen.findByRole('dialog', {name: '插件连接绑定'});
  fireEvent.change(within(drawer).getByRole('textbox', {name: '插件项目目录（可选）'}), {target: {value: 'D:/合成未提交'}});
  route('#/settings');
  expect(drawer).not.toBeInTheDocument();
  await screen.findByRole('heading', {name: '设置面板'});
  fireEvent.click(workshopTab());
  expect(screen.queryByRole('dialog', {name: '插件连接绑定'})).toBeNull();
  fireEvent.click(await screen.findByRole('button', {name: '连接绑定'}));
  const reopened = await screen.findByRole('dialog', {name: '插件连接绑定'});
  expect(within(reopened).getByRole('textbox', {name: '插件项目目录（可选）'})).toHaveValue('D:/合成未提交');
});
