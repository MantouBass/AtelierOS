// @vitest-environment happy-dom
import {beforeEach,expect,it,vi} from 'vitest';
import {act,fireEvent,render,screen,within} from '@testing-library/react';
import axios from 'axios';
import {NextIntlClientProvider} from 'next-intl';
import messages from '../../messages/zh.json';
import Home, {type StudioPluginCenterProps} from '@/app/page';

vi.mock('@/components/layout/ActiveGenerationBadge',()=>({default:()=>null}));
vi.mock('@/components/layout/OfflineBanner',()=>({default:()=>null}));
vi.mock('@/components/modules/studio-plugins/StudioPluginCenter',()=>({
  default:({pluginId,initialView,routeView,onRouteViewChange}:StudioPluginCenterProps)=><section
    aria-label="合成工作区" data-plugin-id={pluginId} data-initial-view={initialView} data-route-view={routeView}>
    <h1>{routeView==='workspace'?'制作台':routeView==='hall'?'项目大厅':pluginId??'工坊中心首页'}</h1>
    <button onClick={()=>onRouteViewChange?.('hall','second_plugin')}>选择插件进入大厅</button>
    <button onClick={()=>onRouteViewChange?.('workspace')}>打开制作台</button>
    <button onClick={()=>onRouteViewChange?.('plugins',pluginId)}>返回插件</button>
  </section>,
}));
vi.mock('@/components/settings/SettingsPage',()=>({default:()=><h1>设置面板</h1>}));

beforeEach(()=>{
  window.history.replaceState(null,'','/');
  localStorage.removeItem('st-aurora-bg');
  document.documentElement.classList.remove('ap-bg-dim');
});

const navigation=()=>within(screen.getByRole('navigation',{name:'全局功能'}));
const landing=()=>screen.findByRole('heading',{name:'工坊中心首页'});
const mountHome=()=>render(<NextIntlClientProvider locale="zh" timeZone="Asia/Shanghai" messages={messages}>
  <Home/>
</NextIntlClientProvider>);

it.each(['','#','#/','#/unknown'])('defaults %j to the workshop without requesting legacy projects or series',async hash=>{
  window.history.replaceState(null,'','/'+hash);
  const get=vi.spyOn(axios,'get');
  try{
    mountHome();
    expect(await landing()).toBeVisible();
    expect(navigation().getByRole('button',{name:'工坊中心'})).toHaveAttribute('aria-current','page');
    act(()=>{window.dispatchEvent(new Event('focus'));});
    const reads=[...get.mock.calls,...vi.mocked(fetch).mock.calls].map(([url])=>String(url));
    expect(reads.filter(url=>/\/(?:projects|series)(?:[/?#]|$)/.test(url))).toEqual([]);
  }finally{
    get.mockRestore();
  }
});

it.each([
  '#/playground',
  '#/playground/audio?job=test',
  '#/tasks',
  '#/library',
  '#/new-project',
  '#/project/test#art_direction',
  '#/series/test/episode/unit',
  '#/studio/editor?project=test',
])('replaces the retired URL %s in its existing history entry',async hash=>{
  window.history.replaceState({testEntry:true},'',hash);
  const historyLength=window.history.length;
  mountHome();
  expect(await landing()).toBeVisible();
  expect(window.location.hash).toBe('#/plugins');
  expect(window.history.length).toBe(historyLength);
  expect(window.history.state.testEntry).toBe(true);
});

it('enters the canonical hub from a cold boot without pre-mounting the studio',async()=>{
  window.history.replaceState(null,'','#/boot');
  vi.mocked(fetch).mockImplementation(async url=>{
    if(String(url).endsWith('/health'))return Response.json({ok:true});
    throw new Error('仅允许合成健康检查');
  });
  mountHome();
  expect(await screen.findByRole('heading',{name:'系统启动与环境就绪'})).toBeVisible();
  expect(navigation().getByRole('button',{name:'启动'})).toHaveAttribute('aria-current','page');
  expect(screen.queryByLabelText('合成工作区')).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button',{name:/进入工坊中心/}));
  expect(await landing()).toBeVisible();
  expect(window.location.hash).toBe('#/plugins');
  expect(navigation().getByRole('button',{name:'工坊中心'})).toHaveAttribute('aria-current','page');
});

it('opens all retained destinations and handles legacy links after mounting',async()=>{
  window.history.replaceState(null,'','#/plugins/test_plugin');
  mountHome();
  expect(await screen.findByRole('heading',{name:'test_plugin'})).toBeVisible();
  for(const [button,heading,hash] of [
    ['启动','系统启动与环境就绪','#/boot'],
    ['项目大厅','项目大厅','#/hall'],
    ['制作台','制作台','#/workspace'],
    ['工坊中心','工坊中心首页','#/plugins'],
    ['设置','设置面板','#/settings'],
  ]){
    fireEvent.click(navigation().getByRole('button',{name:button}));
    expect(await screen.findByRole('heading',{name:heading})).toBeVisible();
    expect(window.location.hash).toBe(hash);
    expect(navigation().getByRole('button',{name:button})).toHaveAttribute('aria-current','page');
  }
  act(()=>{window.location.hash='#/agents';});
  expect(await landing()).toBeVisible();
  expect(window.location.hash).toBe('#/plugins');
  act(()=>{window.location.hash='#/skills';});
  expect(await landing()).toBeVisible();
  expect(window.location.hash).toBe('#/plugins');
  act(()=>{window.location.hash='#/settings/providers';});
  expect(await screen.findByRole('heading',{name:'设置面板'})).toBeVisible();
  act(()=>{window.location.hash='#/project/old';});
  expect(await landing()).toBeVisible();
  expect(window.location.hash).toBe('#/plugins');
});

it('returns to the active workshop plugin when traversing browser history',async()=>{
  window.history.replaceState(null,'','#/plugins/test_plugin');
  mountHome();
  expect(await screen.findByRole('heading',{name:'test_plugin'})).toBeVisible();
  fireEvent.click(navigation().getByRole('button',{name:'设置'}));
  expect(await screen.findByRole('heading',{name:'设置面板'})).toBeVisible();
  act(()=>window.history.back());
  expect(await screen.findByRole('heading',{name:'test_plugin'})).toBeVisible();
  expect(navigation().getByRole('button',{name:'工坊中心'})).toHaveAttribute('aria-current','page');
});

it('keeps the workshop container mounted when switching to settings and back',async()=>{
  window.history.replaceState(null,'','#/plugins/test_plugin');
  mountHome();
  const pluginHeading=await screen.findByRole('heading',{name:'test_plugin'});
  fireEvent.click(navigation().getByRole('button',{name:'设置'}));
  expect(await screen.findByRole('heading',{name:'设置面板'})).toBeVisible();
  expect(pluginHeading.closest('[aria-hidden="true"]')).toHaveClass('hidden');
  fireEvent.click(navigation().getByRole('button',{name:'工坊中心'}));
  expect(await screen.findByRole('heading',{name:'test_plugin'})).toBe(pluginHeading);
  expect(pluginHeading).toBeVisible();
});

it.each([['hall','项目大厅','hub'],['workspace','制作台','workspace']])(
  'keeps the studio mounted across boot even when %s is the first route',async(view,label,initialView)=>{
    window.history.replaceState(null,'',`#/${view}`);
    mountHome();
    const studio=await screen.findByRole('region',{name:'合成工作区'});
    expect(studio).toHaveAttribute('data-route-view',view);
    expect(studio).toHaveAttribute('data-initial-view',initialView);
    fireEvent.click(navigation().getByRole('button',{name:'启动'}));
    expect(await screen.findByRole('heading',{name:'系统启动与环境就绪'})).toBeVisible();
    expect(studio.closest('[aria-hidden="true"]')).toHaveClass('hidden');
    expect(studio).not.toHaveAttribute('data-route-view');
    fireEvent.click(navigation().getByRole('button',{name:label}));
    expect(await screen.findByRole('region',{name:'合成工作区'})).toBe(studio);
    expect(studio).toHaveAttribute('data-route-view',view);
  });

it('syncs studio-initiated routes, retaining the selected plugin across hashes without an id',async()=>{
  window.history.replaceState(null,'','#/plugins/first_plugin');
  mountHome();
  const studio=await screen.findByRole('region',{name:'合成工作区'});
  expect(studio).toHaveAttribute('data-plugin-id','first_plugin');
  for(const [action,label,hash] of [
    ['选择插件进入大厅','项目大厅','#/hall'],['打开制作台','制作台','#/workspace'],['返回插件','工坊中心','#/plugins/second_plugin'],
  ]){
    fireEvent.click(within(studio).getByRole('button',{name:action}));
    expect(window.location.hash).toBe(hash);
    // Check the re-parsed URL as well as the synchronous callback state.
    act(()=>{window.dispatchEvent(new Event('hashchange'));});
    expect(navigation().getByRole('button',{name:label})).toHaveAttribute('aria-current','page');
    expect(studio).toHaveAttribute('data-plugin-id','second_plugin');
  }
  expect(await within(studio).findByRole('heading',{name:'second_plugin'})).toBeVisible();
});

it.each([['off',true],['0',true],['1',false],[null,false]] as const)(
  'restores aurora preference %s without replacing the background layers',async(value,dim)=>{
    if(value!==null)localStorage.setItem('st-aurora-bg',value);
    const {container}=mountHome();
    expect(document.documentElement.classList.contains('ap-bg-dim')).toBe(dim);
    const layers=container.querySelectorAll('.ap-aurora > div');
    expect(Array.from(layers,el=>el.className)).toEqual(['ap-blob b1','ap-blob b2','ap-blob b3','ap-grid','ap-beam','ap-beam b2','ap-scan','ap-vig','ap-noise']);
    for(const selector of ['.atelier-page-bloom','.atelier-page-grain','.ap-aurora'])
      expect(container.querySelector(selector)).toHaveAttribute('aria-hidden','true');
    expect(await landing()).toBeVisible();
  });
