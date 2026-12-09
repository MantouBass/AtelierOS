// @vitest-environment happy-dom
import {act, cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import axios from 'axios';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import DocumentWorkbenchSurface from '@/components/studio-surfaces/DocumentWorkbenchSurface';
import {ASSIST_STORAGE_KEY, useStudioDraftStore} from '@/store/studioDraftStore';
import FFmpegSettings from '@/components/settings/FFmpegSettings';
import ProviderSettings from '@/components/settings/ProviderSettings';
import {providerApi} from '@/lib/providerApi';
import {API_URL} from '@/lib/api';
import type {Connection} from '@/lib/creationApi';

vi.mock('@/components/settings/GlobalNetworkSettings', () => ({default: () => null, NetworkPolicySummary: () => null}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}

afterEach(() => { vi.restoreAllMocks(); });

describe('R09 · pagehide and draft lifetime', () => {
  const a = 'doc::plugin::cut::director', b = 'doc::plugin::cut-2::director';
  const workbench = (sessionKey: string) => <DocumentWorkbenchSurface sessionKey={sessionKey} model={{documents: []}}
    manifestVersion={1} role="director" onSave={async () => {}} onAssist={async () => ''}/>;
  const store = useStudioDraftStore.getState;
  const pageHide = () => act(() => { window.dispatchEvent(new Event('pagehide')); });
  const tick = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
  const typePrompt = (value: string) => fireEvent.change(screen.getByRole('textbox', {name: '协助请求'}), {target: {value}});
  const onDisk = () => JSON.parse(sessionStorage.getItem(ASSIST_STORAGE_KEY) || '{}');

  beforeEach(() => { vi.useFakeTimers(); store().clearAll(); });
  afterEach(() => { cleanup(); store().clearAll(); vi.useRealTimers(); });

  it.each([249, 499])('recovers both project prompts when hidden %i ms after the last keystroke', async elapsed => {
    const view = render(workbench(b));
    typePrompt('独立项目');
    view.rerender(workbench(a));
    typePrompt('第一版');
    tick(200);
    typePrompt('最后一版');
    tick(elapsed);
    // Distinguish the component debounce from the storage debounce; no blur or unmount yet.
    expect(store().assistSessions[a]?.prompt).toBe(elapsed < 250 ? undefined : '最后一版');
    expect(onDisk()[a]).toBeUndefined();
    pageHide();
    expect(onDisk()[a]).toEqual({prompt: '最后一版', turns: [], error: '', version: expect.any(Number)});
    expect(onDisk()[b].prompt).toBe('独立项目');
    view.unmount();
    vi.resetModules();
    const {assistSessions} = (await import('@/store/studioDraftStore')).useStudioDraftStore.getState();
    expect(assistSessions[a].prompt).toBe('最后一版');
    expect(assistSessions[b].prompt).toBe('独立项目');
  });

  it.each([249, 499])('cannot resurrect a project cleared at %i ms, including its first ever input', elapsed => {
    const view = render(workbench(a));
    typePrompt('已删草稿');
    tick(elapsed);
    act(() => {
      store().setAssistPrompt(b, '保留相邻项目');
      store().clearProjectState('plugin', 'cut');
      // Do not wait for React cleanup: pagehide may occur in the same task as deletion.
      window.dispatchEvent(new Event('pagehide'));
    });
    expect(screen.getByRole('textbox', {name: '协助请求'})).toHaveValue('');
    view.unmount();
    tick(1000);
    expect(store().assistSessions[a]).toBeUndefined();
    expect(Object.keys(onDisk())).toEqual([b]);
    expect(onDisk()[b].prompt).toBe('保留相邻项目');
  });

  it('does not replay a pending input over a cleared session with the same empty prompt', () => {
    store().setAssistPrompt(a, '');
    render(workbench(a));
    typePrompt('过期');
    act(() => { store().clearAssistSession(a); });
    tick(500);
    pageHide();
    expect(screen.getByRole('textbox', {name: '协助请求'})).toHaveValue('');
    expect(store().assistSessions[a].prompt).toBe('');
    expect(onDisk()[a]).toBeUndefined();
  });

  it('flushes the live store in the second window even after the workbench unmounts', () => {
    const view = render(workbench(a));
    typePrompt('最后输入');
    view.unmount();
    expect(store().assistSessions[a].prompt).toBe('最后输入');
    expect(onDisk()[a]).toBeUndefined();
    pageHide();
    expect(onDisk()[a].prompt).toBe('最后输入');
  });
});

describe('R10 · FFmpeg initial probe', () => {
  it('publishes detection without replacing an edited draft', async () => {
    const first = deferred<{data: {path: string}}>();
    vi.spyOn(axios, 'get').mockReturnValue(first.promise);
    render(<FFmpegSettings/>);
    const input = screen.getByRole('textbox', {name: 'FFmpeg 完整路径'});
    fireEvent.change(input, {target: {value: 'draft.exe'}});
    await act(async () => first.resolve({data: {path: 'detected.exe'}}));
    expect(input).toHaveValue('draft.exe');
    expect(screen.getByText('当前文件：detected.exe')).toBeVisible();
  });

  it.each(['success', 'error'])('ignores a stale initial GET %s after a successful save', async outcome => {
    const first = deferred<{data: {path: string}}>();
    vi.spyOn(axios, 'get').mockReturnValue(first.promise);
    const put = vi.spyOn(axios, 'put').mockResolvedValue({data: {path: 'saved.exe'}});
    render(<FFmpegSettings/>);
    const input = screen.getByRole('textbox', {name: 'FFmpeg 完整路径'});
    fireEvent.change(input, {target: {value: './saved.exe'}});
    fireEvent.click(screen.getByRole('button', {name: '保存路径'}));
    await screen.findByText('当前文件：saved.exe');
    await act(async () => outcome === 'success' ? first.resolve({data: {path: 'old.exe'}}) : first.reject(new Error('old probe')));
    expect(put).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/\/ffmpeg$/), {path: './saved.exe'});
    expect(input).toHaveValue('saved.exe');
    expect(screen.getByText('当前文件：saved.exe')).toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent('合并组件已就绪');
  });
});

const row: Connection = {id: 'test', revision: 'r1', name: '原配置', kind: 'online', protocol: 'openai_chat',
  base_url: 'https://example.test/v1', model: 'fixture', has_key: false, enabled: true, network: 'direct',
  proxy_url: '', timeout: 900, modes: []};

describe('R10 · provider list', () => {
  beforeEach(() => { window.location.hash = '#/settings/providers'; });

  it('reports a post-save refresh failure in the list and retries with only GETs', async () => {
    const updated = {...row, name: '新配置', revision: 'r2'};
    const refresh = deferred<{data: Connection[]}>();
    const get = vi.spyOn(axios, 'get')
      .mockResolvedValueOnce({data: [row]}).mockResolvedValueOnce({data: {presets: []}})
      .mockReturnValueOnce(refresh.promise).mockResolvedValueOnce({data: {presets: []}})
      .mockResolvedValueOnce({data: [updated]}).mockResolvedValueOnce({data: {presets: []}});
    const post = vi.spyOn(axios, 'post').mockResolvedValue({data: updated});
    const put = vi.spyOn(axios, 'put'), remove = vi.spyOn(axios, 'delete');
    render(<ProviderSettings/>);
    fireEvent.click(await screen.findByRole('button', {name: '编辑 原配置'}));
    fireEvent.change(screen.getByLabelText('供应商名称'), {target: {value: updated.name}});
    fireEvent.click(screen.getByRole('button', {name: '保存设置'}));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await act(async () => refresh.reject(new Error('refresh failed')));
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('已保存，列表刷新失败');
    expect(screen.getByRole('button', {name: '编辑 原配置'})).toBeVisible();
    get.mockClear();
    fireEvent.click(within(alert).getByRole('button', {name: '重新读取供应商列表'}));
    expect(await screen.findByRole('button', {name: '编辑 新配置'})).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(get.mock.calls.map(([url]) => url)).toEqual([`${API_URL}/providers`, `${API_URL}/providers/options`]);
    expect(post).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(/\/providers$/), expect.objectContaining({name: updated.name}));
    expect(put).not.toHaveBeenCalled();
    expect(remove).not.toHaveBeenCalled();
  });

  it.each(['success', 'error'])('ignores an older list read ending in %s after a newer read publishes', async outcome => {
    const stale = deferred<Connection[]>();
    vi.spyOn(providerApi, 'list').mockRejectedValueOnce(new Error('offline')).mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce([{...row, name: '最新列表'}]);
    vi.spyOn(providerApi, 'options').mockResolvedValue({presets: []});
    render(<ProviderSettings/>);
    const retry = await screen.findByRole('button', {name: '重新读取供应商列表'});
    fireEvent.click(retry);
    fireEvent.click(retry);
    await screen.findByRole('button', {name: '编辑 最新列表'});
    await act(async () => outcome === 'success' ? stale.resolve([row]) : stale.reject(new Error('stale read')));
    expect(screen.getByRole('button', {name: '编辑 最新列表'})).toBeVisible();
    expect(screen.queryByRole('button', {name: '编辑 原配置'})).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each(['Enter', ' '])('does not consume %j on Delete or bypass confirmation', async key => {
    vi.spyOn(providerApi, 'list').mockResolvedValue([row]);
    vi.spyOn(providerApi, 'options').mockResolvedValue({presets: []});
    const remove = vi.spyOn(axios, 'delete').mockResolvedValue({data: {}});
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<ProviderSettings/>);
    const button = await screen.findByRole('button', {name: '删除 原配置'});
    button.focus();
    expect(fireEvent.keyDown(button, {key})).toBe(true); // not defaultPrevented by its parent
    fireEvent.keyUp(button, {key});
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // fireEvent does not synthesize the native button click from key events.
    fireEvent.click(button);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining(row.name));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(remove).toHaveBeenCalledExactlyOnceWith(`${API_URL}/providers/${row.id}`, {params: {expected_revision: row.revision}}));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('button', {name: '编辑 原配置'}), {key});
    expect(screen.getByRole('dialog')).toBeVisible();
  });
});
