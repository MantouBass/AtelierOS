'use client';

import {APP_NAME, APP_VERSION, frontendBuildInfo} from '@/lib/appInfo';

export type BackendCheckState = 'checking' | 'reachable' | 'unreachable';

export default function AppRuntimeInfo({backendState = 'checking', buildMode = process.env.NODE_ENV}: {backendState?: BackendCheckState; buildMode?: string}) {
  const build = frontendBuildInfo(buildMode);
  const rows = [
    {label: '应用版本', value: `${APP_NAME} ${APP_VERSION}`},
    {label: '运行模式', value: build.modeLabel},
    {label: '页面方式', value: build.pageLabel},
    {label: '当前页面', value: '设置 / 关于'},
    {label: '后端最近检查', value: {checking: '正在检查', reachable: '已连接', unreachable: '暂未连接'}[backendState]},
  ];
  return <section className="mb-6 rounded-xl border border-glass-border p-4" aria-labelledby="app-runtime-info-title" data-testid="app-runtime-info">
    <h3 id="app-runtime-info-title" className="text-sm font-semibold text-foreground">运行信息</h3>
    <dl className="mt-3 divide-y divide-glass-border">{rows.map(row => <div key={row.label} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 py-2 text-xs">
      <dt className="text-text-secondary">{row.label}</dt><dd className="break-words text-foreground">{row.value}</dd>
    </div>)}</dl>
    <p className="mt-2 text-xs leading-5 text-text-muted">后端状态来自最近一次连接检查，可用下方系统检测按钮刷新。这里只显示运行信息。</p>
  </section>;
}
