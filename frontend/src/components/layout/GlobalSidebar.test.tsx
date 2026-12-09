import {act,fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import StudioPluginCenter from '@/components/modules/studio-plugins/StudioPluginCenter';
import {StudioVisibleContext} from '@/lib/studioVisibility';
import {studioApi, type Capabilities, type Plugin, type ComfyuiControlResult, type ComfyuiStatus} from '@/components/modules/studio-plugins/studioPluginApi';
import {initAuroraMotion} from '@/lib/auroraMotion';
import {GLOBAL_NAV_ITEMS} from './GlobalSidebar';
import GlobalTopBar from './GlobalTopBar';
const width=Object.getOwnPropertyDescriptor(window,'innerWidth');
function setWidth(value:number){Object.defineProperty(window,'innerWidth',{configurable:true,value});}
const offline: ComfyuiStatus = {online: false, can_control: true, comfy_root: '', url: 'http://127.0.0.1:8188', message: ''};
beforeEach(()=>{
  localStorage.clear();
  vi.spyOn(studioApi,'comfyuiStatus').mockResolvedValue(offline);
  vi.spyOn(studioApi,'telemetry').mockRejectedValue(new Error('未获取遥测'));
});
afterEach(()=>{if(width)Object.defineProperty(window,'innerWidth',width);else Reflect.deleteProperty(window,'innerWidth');vi.restoreAllMocks();});
it('shows the five destinations in order in the top navigation',()=>{
  setWidth(1024);
  const change=vi.fn();render(<GlobalTopBar activeTab="plugins" onTabChange={change}/>);
  const nav=screen.getByRole('navigation',{name:'全局功能'});
  expect(within(nav).getAllByRole('button').map(item=>item.getAttribute('aria-label'))).toEqual(['启动','工坊中心','项目大厅','制作台','设置']);
  expect(within(nav).queryByRole('button',{name:'资产'})).toBeNull();
  expect(within(nav).queryByRole('button',{name:'任务'})).toBeNull();
  expect(within(nav).queryByRole('button',{name:'Skill 技能库'})).toBeNull();
  expect(within(nav).queryByRole('button',{name:'助手'})).toBeNull();
  expect(GLOBAL_NAV_ITEMS.every(item=>/[\u4e00-\u9fff]/.test(item.label))).toBe(true);
  fireEvent.click(screen.getByLabelText('制作台'));expect(change).toHaveBeenCalledWith('workspace');expect(window.location.hash).toBe('#/workspace');
  expect(nav.closest('header')).toHaveClass('ap-topbar');
  expect(screen.queryByLabelText('展开导航')).not.toBeInTheDocument();
  expect(localStorage.getItem('script_toolbox_sidebar_compact')).toBeNull();
});
it('routes new projects to the hall and still honors router-supplied hashes',()=>{
  const change=vi.fn();render(<GlobalTopBar activeTab="plugins" onTabChange={change}/>);
  const workshop=screen.getByRole('button',{name:'工坊中心'});
  expect(workshop).toHaveAttribute('aria-current','page');
  fireEvent.click(workshop);
  expect(change).toHaveBeenCalledWith('plugins');expect(window.location.hash).toBe('#/plugins');
  const create=vi.fn();
  window.addEventListener('script-toolbox-new-project',create);
  try {
    fireEvent.click(screen.getByRole('button',{name:'新建项目'}));
    expect(create).toHaveBeenCalledOnce();
    expect(change).toHaveBeenCalledTimes(2);expect(change).toHaveBeenLastCalledWith('hall');
    expect(window.location.hash).toBe('#/hall');
    change.mockReturnValue('#/plugins/fixture');
    fireEvent.click(screen.getByRole('button',{name:'新建项目'}));
    expect(change).toHaveBeenLastCalledWith('hall');expect(window.location.hash).toBe('#/plugins/fixture');
  } finally { window.removeEventListener('script-toolbox-new-project',create); }
});
it.each(['catalog', 'host'] as const)('consumes a new-project request from the %s once the active host is ready', async source => {
  const plugin: Plugin = {
    source_type: 'local', plugin_dir: 'fixture', bindings: {director_connection_id: '', executor_connection_id: '',
      compute_connection_id: '', comfy_root_override: '', workspace_dir_override: ''},
    manifest: {id: 'sidebar-fixture', name: '测试工坊', version: '1', layout_mode: 'pipeline',
      stages: [], surfaces: [], compute_profiles: [], model_roles: []},
  };
  vi.spyOn(studioApi, 'plugins').mockResolvedValue([plugin]);
  vi.spyOn(studioApi, 'preflight').mockResolvedValue({status: 'ok', checks: []});
  vi.spyOn(studioApi, 'projects').mockResolvedValue([]);
  vi.spyOn(studioApi, 'connections').mockResolvedValue([]);
  vi.spyOn(studioApi, 'activeRun').mockResolvedValue({active: false, run_id: null});
  const shelf = vi.spyOn(studioApi, 'shelf').mockResolvedValue([]);
  let ready!: (value: Capabilities) => void;
  const caps = vi.spyOn(studioApi, 'capabilities').mockReturnValue(new Promise(resolve => { ready = resolve; }));
  const change = vi.fn();
  const ui = (route: 'plugins' | 'hall', visible = true) => <>
    <GlobalTopBar activeTab={route} onTabChange={change}/>
    <StudioVisibleContext.Provider value={visible}><StudioPluginCenter routeView={route}/></StudioVisibleContext.Provider>
  </>;
  const view = render(ui(source === 'catalog' ? 'plugins' : 'hall'));
  if (source === 'catalog') {
    fireEvent.click(screen.getByRole('button', {name: '新建项目'}));
    expect(change).toHaveBeenCalledWith('hall');
    view.rerender(ui('hall'));
  }
  await waitFor(() => expect(caps).toHaveBeenCalledWith('sidebar-fixture'));
  const request = () => window.dispatchEvent(new CustomEvent('script-toolbox-new-project'));
  if (source === 'host') act(() => { request(); request(); });
  expect(screen.queryByRole('dialog', {name: '新建项目'})).not.toBeInTheDocument();
  const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
  await act(async () => { ready({actions: [{id: 'create_project', label: '新建项目'}]}); });
  const dialog = screen.getByRole('dialog', {name: '新建项目'});
  fireEvent.click(within(dialog).getByRole('button', {name: '取消'}));
  act(() => { request(); });
  expect(screen.queryByRole('dialog', {name: '新建项目'})).not.toBeInTheDocument();
  clock.mockReturnValue(1500);
  view.rerender(ui('hall', false));
  act(() => { request(); });
  view.rerender(ui('hall'));
  expect(screen.queryByRole('dialog', {name: '新建项目'})).not.toBeInTheDocument();
  act(() => { request(); });
  expect(screen.getAllByRole('dialog', {name: '新建项目'})).toHaveLength(1);
  expect(shelf).not.toHaveBeenCalled();
});

it('skips telemetry while hidden and refreshes both probes on return', async () => {
  vi.useFakeTimers();
  try {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    const view = render(<GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/>);
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(studioApi.telemetry).not.toHaveBeenCalled();
    expect(studioApi.comfyuiStatus).not.toHaveBeenCalled();
    hidden.mockReturnValue(false);
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(studioApi.telemetry).toHaveBeenCalledOnce();
    expect(studioApi.comfyuiStatus).toHaveBeenCalledOnce();
    view.unmount();
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(studioApi.telemetry).toHaveBeenCalledOnce();
    expect(studioApi.comfyuiStatus).toHaveBeenCalledOnce();
  } finally { vi.useRealTimers(); }
});

it('switches top navigation entries and keeps highlighting synced',()=>{
  const change=vi.fn();
  const view=render(<GlobalTopBar activeTab="workspace" onTabChange={change}/>);
  expect(screen.getByRole('button',{name:'制作台'})).toHaveAttribute('aria-current','page');
  expect(screen.getByRole('button',{name:'工坊中心'})).not.toHaveAttribute('aria-current');
  fireEvent.click(screen.getByRole('button',{name:'制作台'}));
  expect(change).toHaveBeenCalledWith('workspace');expect(window.location.hash).toBe('#/workspace');
  view.rerender(<GlobalTopBar activeTab="settings" onTabChange={change}/>);
  expect(screen.getByRole('button',{name:'设置'})).toHaveAttribute('aria-current','page');
  expect(screen.getByRole('button',{name:'制作台'})).not.toHaveAttribute('aria-current');
});
it('renders three telemetry capsules from status and telemetry without CAT capsule',async()=>{
  const metric={value:0,unit:'',delta:'0',up:false,spark:Array(8).fill(0)};
  vi.mocked(studioApi.telemetry).mockResolvedValue({
    voxcpm2:{ready:true,label:'VOXCPM2 48K',model_dir:''},
    throughput_tps:23.7,
    kpis:{active_projects:metric,weekly_shots:metric,avg_gate_minutes:metric,retry_rate_pct:metric},
  });
  vi.mocked(studioApi.comfyuiStatus).mockResolvedValue({...offline,online:true,url:'http://localhost:8191'});
  const change=vi.fn();render(<GlobalTopBar activeTab="plugins" onTabChange={change}/>);
  const header=screen.getByRole('banner');
  await within(header).findByText('24 tok/s');
  const capsules=Array.from(header.querySelectorAll('.ap-tele'));
  expect(capsules.map(el=>el.textContent?.trim())).toEqual(['COMFY :8191','VOXCPM2 48K','24 tok/s']);
  for(const capsule of capsules.slice(0,2)) expect(capsule).toHaveClass('is-on');
  expect(capsules[2]).toHaveClass('is-run');
  expect(studioApi.telemetry).toHaveBeenCalledOnce();
});
it('opens, refreshes and dismisses the topbar ComfyUI menu and runs start/stop actions',async()=>{
  setWidth(1440);
  const statusSpy=vi.spyOn(studioApi,'comfyuiStatus').mockResolvedValue({
    online:false,url:'http://127.0.0.1:8188',comfy_root:'G:/ComfyUI',can_control:true,message:'本机 ComfyUI 未启动',
  });
  const startSpy=vi.spyOn(studioApi,'startComfyui').mockResolvedValue({
    ok:true,online:true,url:'http://127.0.0.1:8188',message:'ComfyUI 启动成功',
  });
  const stopSpy=vi.spyOn(studioApi,'stopComfyui').mockResolvedValue({
    ok:true,online:false,url:'http://127.0.0.1:8188',message:'ComfyUI 已关闭',
  });
  render(<GlobalTopBar activeTab="settings" onTabChange={vi.fn()}/>);
  const trigger=screen.getByRole('button',{name:'ComfyUI 控制'});
  fireEvent.click(trigger);
  const menu=await screen.findByRole('menu',{name:'ComfyUI 引擎控制'});
  await within(menu).findByText('http://127.0.0.1:8188');
  expect(trigger).toHaveAttribute('aria-expanded','true');
  expect(trigger).toHaveTextContent(/^COMFY :8188$/);
  expect(statusSpy).toHaveBeenCalledTimes(1);
  statusSpy.mockResolvedValueOnce({...offline,url:'https://localhost:8190'});
  const refresh=within(menu).getByRole('button',{name:'刷新 ComfyUI 状态'});
  fireEvent.mouseDown(refresh);fireEvent.click(refresh);
  await waitFor(()=>expect(trigger).toHaveTextContent(/^COMFY :8190$/));
  const startBtn=within(menu).getByRole('menuitem',{name:'启动 ComfyUI'});
  const stopBtn=within(menu).getByRole('menuitem',{name:'关闭 ComfyUI'});
  expect(startBtn).toBeEnabled();expect(stopBtn).toBeDisabled();
  fireEvent.click(startBtn);
  await waitFor(()=>expect(startSpy).toHaveBeenCalledTimes(1));
  expect(await within(menu).findByText('ComfyUI 启动成功')).toBeVisible();
  expect(stopBtn).toBeEnabled();
  fireEvent.click(stopBtn);
  await waitFor(()=>expect(stopSpy).toHaveBeenCalledTimes(1));
  expect(await within(menu).findByText('ComfyUI 已关闭')).toBeVisible();
  expect(statusSpy).toHaveBeenCalledTimes(2); // Topbar must ignore its own notifications.
  fireEvent.mouseDown(document.body);
  expect(trigger).toHaveAttribute('aria-expanded','false');
  expect(menu).not.toBeInTheDocument();
  fireEvent.click(trigger);fireEvent.keyDown(document,{key:'Escape'});
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
});
it('toggles the global motion preference without writing a rail expansion preference',()=>{
  setWidth(1440);
  render(<GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/>);
  const motion=screen.getByRole('button',{name:'动效：全开'});
  expect(motion).toHaveAttribute('aria-pressed','true');
  fireEvent.click(motion);
  expect(screen.getByRole('button',{name:'动效：精简'})).toHaveAttribute('aria-pressed','false');
  fireEvent.click(motion);
  expect(screen.queryByLabelText('收起导航')).not.toBeInTheDocument();
  expect(localStorage.getItem('script_toolbox_sidebar_compact')).toBeNull();
});
it.each(['true','false'])('leaves legacy expansion preference %s untouched',value=>{
  setWidth(1440);
  localStorage.setItem('script_toolbox_sidebar_compact',value);
  render(<GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/>);
  expect(screen.getByRole('navigation',{name:'全局功能'})).toHaveClass('ap-nav');
  expect(localStorage.getItem('script_toolbox_sidebar_compact')).toBe(value);
});

it.each([true, false])('STX01 R07: releases topbar control on result=%s with concurrent notifications', async success => {
  let resolveOld!: (value: ComfyuiStatus) => void;
  let resolveQueued!: (value: ComfyuiStatus) => void;
  let resolveAction!: (value: ComfyuiControlResult) => void;
  let rejectAction!: (reason: Error) => void;
  const probe = vi.spyOn(studioApi, 'comfyuiStatus')
    .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve; }))
    .mockResolvedValueOnce(offline)
    .mockImplementationOnce(() => new Promise(resolve => { resolveQueued = resolve; }));
  const start = vi.spyOn(studioApi, 'startComfyui').mockImplementation(() => new Promise((resolve, reject) => {
    resolveAction = resolve;
    rejectAction = reject;
  }));
  const notify = () => window.dispatchEvent(new CustomEvent('script-toolbox-comfyui-updated', {
    detail: {source: 'studio-host', online: false},
  }));
  render(<GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button', {name: 'ComfyUI 控制'}));
  const menu = within(screen.getByRole('menu', {name: 'ComfyUI 引擎控制'}));
  await act(async () => { notify(); });
  expect(probe).toHaveBeenCalledTimes(2);
  const startButton = menu.getByRole('menuitem', {name: '启动 ComfyUI'});
  expect(startButton).toBeEnabled();
  fireEvent.click(startButton);
  expect(start).toHaveBeenCalledTimes(1);
  expect(menu.getByRole('menuitem', {name: '正在启动 ComfyUI…'})).toBeDisabled();

  const staleUrl = 'http://127.0.0.1:8189';
  await act(async () => {
    notify();
    notify();
    resolveOld({...offline, online: true, url: staleUrl});
  });
  expect(probe).toHaveBeenCalledTimes(2);
  expect(menu.queryByText(staleUrl)).not.toBeInTheDocument();
  const message = success ? '合成启动成功' : '合成启动失败';
  await act(async () => {
    if (success) resolveAction({ok: true, online: true, url: offline.url, message});
    else rejectAction(new Error(message));
  });
  expect(menu.getByRole('status')).toHaveTextContent(message);
  expect(menu.queryByRole('menuitem', {name: '正在启动 ComfyUI…'})).not.toBeInTheDocument();
  expect(probe).toHaveBeenCalledTimes(3);

  await act(async () => { resolveQueued({...offline, online: success}); });
  expect(menu.getByText(success ? '运行中' : '未启动')).toBeVisible();
  expect(menu.getByRole('menuitem', {name: success ? '关闭 ComfyUI' : '启动 ComfyUI'})).toBeEnabled();
  expect(menu.getByRole('menuitem', {name: success ? '启动 ComfyUI' : '关闭 ComfyUI'})).toBeDisabled();
});

it('delegates motion once to late-mounted buttons and clears magnetism only on exit', () => {
  const html = document.documentElement, original = html.className;
  let dispose: ReturnType<typeof initAuroraMotion>;
  try {
    html.className = 'aurora-pulse';
    dispose = initAuroraMotion();
    expect(initAuroraMotion()).toBe(dispose);
    const view = render(<section data-spot=""><GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/></section>);
    const spot = view.container.firstElementChild as HTMLElement;
    const button = screen.getByRole('button', {name: '新建项目'});
    const icon = button.querySelector('svg')!;
    const spotRect = vi.spyOn(spot, 'getBoundingClientRect').mockReturnValue(new DOMRect(5, 5, 100, 100));
    vi.spyOn(button, 'getBoundingClientRect').mockReturnValue(new DOMRect(10, 10, 20, 20));
    let frame!: FrameRequestCallback;
    const raf = vi.spyOn(window, 'requestAnimationFrame').mockImplementation(run => { frame = run; return 42; });
    fireEvent.pointerMove(icon, {clientX: 10, clientY: 10});
    fireEvent.pointerMove(icon, {clientX: 25, clientY: 25});
    expect(raf).toHaveBeenCalledOnce();
    expect(spotRect).not.toHaveBeenCalled();
    frame(16);
    expect(spotRect).toHaveBeenCalledOnce();
    expect(spot.style.getPropertyValue('--mx')).toBe('20px');
    expect(spot.style.getPropertyValue('--my')).toBe('20px');
    expect(button.style.transform).toBe('translate(1.5px, 1.5px)');
    fireEvent.pointerOut(icon, {relatedTarget: button});
    expect(button.style.transform).not.toBe('');
    fireEvent.pointerOut(icon, {relatedTarget: document.body});
    expect(button.style.transform).toBe('');
    fireEvent.pointerDown(icon);
    expect(button.querySelectorAll('.ap-ripple')).toHaveLength(1);
    fireEvent.animationEnd(button.querySelector('.ap-ripple')!);
    html.classList.add('no-motion');
    fireEvent.pointerDown(icon);
    expect(button.querySelector('.ap-ripple')).toBeNull();
  } finally { dispose?.(); html.className = original; }
});
