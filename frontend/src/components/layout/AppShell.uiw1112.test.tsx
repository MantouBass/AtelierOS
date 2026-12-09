import {useEffect} from 'react';
import {act, fireEvent, render, screen, within} from '@testing-library/react';
import {expect, it, vi} from 'vitest';
import AppShell from './AppShell';
import {GLOBAL_NAV_ITEMS} from './GlobalSidebar';
import {studioApi} from '@/components/modules/studio-plugins/studioPluginApi';

vi.mock('./OfflineBanner', () => ({default: () => null}));
vi.mock('@/components/modules/studio-plugins/studioPluginApi', () => ({
  studioApi: {
    comfyuiStatus: vi.fn().mockResolvedValue({online: false, url: '', comfy_root: '', can_control: false}),
    telemetry: vi.fn().mockResolvedValue(null),
  },
}));

it('retains one five-entry navigation and the mounted workspace draft at all seven breakpoints', async () => {
  const originalWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');
  let mounts = 0;
  function Workspace() {
    useEffect(() => { mounts++; }, []);
    return <input aria-label="合成持久草稿" defaultValue="original"/>;
  }
  const view = render(<AppShell activeTab="plugins" onTabChange={vi.fn()}><Workspace/></AppShell>);
  const field = screen.getByLabelText('合成持久草稿');
  const nav = screen.getByRole('navigation', {name: '全局功能'});
  fireEvent.change(field, {target: {value: 'do not lose'}});
  try {
    for (const width of [390, 768, 820, 821, 1024, 1280, 1440]) {
      await act(async () => {
        Object.defineProperty(window, 'innerWidth', {configurable: true, value: width});
        window.dispatchEvent(new Event('resize'));
      });
      // Include hidden landmarks: a CSS-hidden second navigation would still be a regression.
      expect(screen.getAllByRole('navigation', {hidden: true})).toHaveLength(1);
      expect(screen.getByRole('navigation', {name: '全局功能'})).toBe(nav);
      expect(within(nav).getAllByRole('button')).toHaveLength(5);
      for (const item of GLOBAL_NAV_ITEMS) expect(within(nav).getByRole('button', {name: item.label})).toBeVisible();
      expect(within(nav).getByRole('button', {name: '工坊中心'})).toHaveAttribute('aria-current', 'page');
      expect(screen.getByLabelText('合成持久草稿')).toBe(field);
      expect(field).toHaveValue('do not lose');
    }
    expect(mounts).toBe(1);
    expect(studioApi.comfyuiStatus).toHaveBeenCalledTimes(1);
  } finally {
    view.unmount();
    if (originalWidth) Object.defineProperty(window, 'innerWidth', originalWidth);
    else Reflect.deleteProperty(window, 'innerWidth');
  }
});

it('opens one command palette from the top bar or Ctrl K and navigates via the shared router', async () => {
  const change = vi.fn((id: string) => id === 'plugins' ? '#/plugins/fixture' : undefined);
  render(<AppShell activeTab="plugins" onTabChange={change}><p>草稿</p></AppShell>);
  const trigger = screen.getByRole('button', {name: '命令面板'});
  trigger.focus();
  fireEvent.click(trigger);
  const dialog = await screen.findByRole('dialog', {name: '命令面板'});
  const input = within(dialog).getByRole('combobox', {name: '搜索命令'});
  expect(input).toHaveFocus();
  for (const {label} of GLOBAL_NAV_ITEMS) expect(within(dialog).getByRole('option', {name: new RegExp(label)})).toBeVisible();
  fireEvent.click(within(dialog).getByRole('option', {name: /工坊中心.*当前页/}));
  expect(change).toHaveBeenCalledExactlyOnceWith('plugins');
  expect(window.location.hash).toBe('#/plugins/fixture');
  expect(dialog).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();

  fireEvent.keyDown(window, {key: 'k', ctrlKey: true});
  const search = screen.getByRole('combobox', {name: '搜索命令'});
  fireEvent.change(search, {target: {value: 'workspace'}});
  expect(screen.getAllByRole('option')).toHaveLength(1);
  expect(screen.getByRole('option', {name: /制作台/})).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(search, {key: 'Enter'});
  expect(change).toHaveBeenCalledTimes(2);
  expect(change).toHaveBeenLastCalledWith('workspace');
  expect(window.location.hash).toBe('#/workspace');
  expect(screen.queryByRole('dialog')).toBeNull();
});
