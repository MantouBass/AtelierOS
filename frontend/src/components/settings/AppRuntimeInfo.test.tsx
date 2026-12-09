import {render, screen, within} from '@testing-library/react';
import {describe, expect, it} from 'vitest';
import AppRuntimeInfo from './AppRuntimeInfo';
import {APP_NAME,APP_VERSION} from '@/lib/appInfo';

describe('中文运行信息', () => {
  it('shows useful development information in settings without developer switches or requests', () => {
    render(<AppRuntimeInfo backendState="reachable" buildMode="development"/>);
    const info = screen.getByTestId('app-runtime-info');
    expect(within(info).getByRole('heading', {name: '运行信息'})).toBeInTheDocument();
    for (const label of ['应用版本', '运行模式', '页面方式', '当前页面', '后端最近检查']) expect(within(info).getByText(label)).toBeInTheDocument();
    expect(within(info).getByText(`${APP_NAME} ${APP_VERSION}`)).toBeInTheDocument();
    expect(within(info).getByText('本地开发版')).toBeInTheDocument();
    expect(within(info).getByText('已连接')).toBeInTheDocument();
    expect(within(info).getByText('设置 / 关于')).toBeInTheDocument();
    expect(within(info).queryByRole('button')).not.toBeInTheDocument();
    expect(within(info).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
  it('identifies a static production build without claiming service or model verification', () => {
    render(<AppRuntimeInfo backendState="unreachable" buildMode="production"/>);
    expect(screen.getByText('正式构建版')).toBeInTheDocument();
    expect(screen.getByText('静态页面与浏览器交互')).toBeInTheDocument();
    expect(screen.getByText('暂未连接')).toBeInTheDocument();
    expect(screen.queryByText('本地开发版')).not.toBeInTheDocument();
  });
  it('does not echo page queries, project identifiers or credentials into the card', () => {
    const original = window.location.hash;
    window.location.hash = '#/settings?api_key=synthetic-private-value';
    render(<AppRuntimeInfo buildMode="unknown"/>);
    const info = screen.getByTestId('app-runtime-info');
    expect(info.textContent).not.toContain('synthetic-private-value');
    expect(within(info).getAllByText('未识别')).toHaveLength(2);
    expect(within(info).getByText('正在检查')).toBeInTheDocument();
    window.location.hash = original;
  });
});
