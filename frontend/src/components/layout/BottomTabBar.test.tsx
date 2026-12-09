import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
vi.mock('next-intl',()=>({useTranslations:()=>()=> '主导航'}));
import BottomTabBar from './BottomTabBar';
beforeEach(()=>{history.replaceState(null,'','#/');});
afterEach(()=>{cleanup();vi.restoreAllMocks();});

it('shows the five ordered tabs in mobile navigation without retired tabs',()=>{
  const change=vi.fn();render(<BottomTabBar activeTab="plugins" onTabChange={change}/>);
  expect(screen.getAllByRole('button').map(item=>item.getAttribute('aria-label'))).toEqual(['启动','工坊中心','项目大厅','制作台','设置']);
  expect(screen.queryByRole('button',{name:'资产'})).toBeNull();
  expect(screen.queryByRole('button',{name:'任务'})).toBeNull();
  expect(screen.queryByRole('button',{name:'Skill 技能库'})).toBeNull();
  expect(screen.queryByRole('button',{name:'助手'})).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'制作台'}));
  expect(change).toHaveBeenCalledWith('workspace');expect(window.location.hash).toBe('#/workspace');
});

it.each([
  ['boot','启动'],['plugins','工坊中心'],['hall','项目大厅'],
  ['workspace','制作台'],['settings','设置'],
] as const)('highlights exactly the matching entry for %s', (activeTab,label)=>{
  const change=vi.fn();render(<BottomTabBar activeTab={activeTab} onTabChange={change}/>);
  const current=screen.getByRole('button',{name:label});
  expect(current).toHaveAttribute('aria-current','page');
  expect(screen.getAllByRole('button').filter(item=>item.hasAttribute('aria-current'))).toHaveLength(1);
  fireEvent.click(current);
  expect(change).toHaveBeenCalledExactlyOnceWith(activeTab);
  expect(window.location.hash).toBe(`#/${activeTab}`);
});
