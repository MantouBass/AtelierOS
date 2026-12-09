"use client";
import {Blocks, Clapperboard, FolderKanban, Power, Settings} from 'lucide-react';

export type GlobalTab = 'boot' | 'plugins' | 'hall' | 'workspace' | 'settings';
export type GlobalTabChange = (tab: GlobalTab) => string | void;
/** Single source of truth for the navigation and the command palette. */
export const GLOBAL_NAV_ITEMS: Array<{id: GlobalTab; icon: typeof Blocks; hash: string; label: string; section: string; description: string}> = [
  {id: 'boot', icon: Power, hash: '#/boot', label: '启动', section: '系统', description: '检查后台连接与本地服务状态'},
  {id: 'plugins', icon: Blocks, hash: '#/plugins', label: '工坊中心', section: '创作', description: '挂载和打开本地 Studio 插件'},
  {id: 'hall', icon: FolderKanban, hash: '#/hall', label: '项目大厅', section: '创作', description: '浏览和管理创作项目'},
  {id: 'workspace', icon: Clapperboard, hash: '#/workspace', label: '制作台', section: '创作', description: '进入项目制作流程'},
  {id: 'settings', icon: Settings, hash: '#/settings', label: '设置', section: '设置', description: '管理通用偏好、API 供应商与软件信息'},
];

/** Notify an already-mounted project view before handing navigation to its router. */
export function requestNewProject(activeTab: GlobalTab, enterHall: () => void) {
  if (activeTab === 'hall' || activeTab === 'plugins') {
    window.dispatchEvent(new CustomEvent('script-toolbox-new-project'));
  }
  enterHall();
}

export const isGlobalTabActive=(activeTab:GlobalTab,id:GlobalTab)=>activeTab===id;
export function navigateGlobalTab(id: GlobalTab, hash: string, onTabChange: GlobalTabChange) {
  window.location.hash = onTabChange(id) ?? hash;
}
