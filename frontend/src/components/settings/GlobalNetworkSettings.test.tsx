import {act,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
const mocks=vi.hoisted(()=>({read:vi.fn(),save:vi.fn()}));
vi.mock('@/lib/providerApi',()=>({providerApi:{network:mocks.read,saveNetwork:mocks.save}}));
import GlobalNetworkSettings,{NetworkPolicySummary} from './GlobalNetworkSettings';

const direct={direct:true,revision:'default',mode:'direct' as const};
const system={direct:false,revision:'system-revision',mode:'system' as const};
beforeEach(()=>{vi.clearAllMocks();mocks.read.mockResolvedValue(direct);mocks.save.mockResolvedValue(system);});

it('persists the global toggle with its revision and restores the saved mode on reopen',async()=>{
  const page=render(<GlobalNetworkSettings/>);
  const toggle=await screen.findByRole('switch',{name:'API 全局直连'});
  await waitFor(()=>expect(toggle).toBeEnabled());expect(toggle).toHaveAttribute('aria-checked','true');
  fireEvent.click(toggle);
  await waitFor(()=>expect(toggle).toHaveAttribute('aria-checked','false'));
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith({direct:false,revision:'default'});
  page.unmount();mocks.read.mockResolvedValue(system);render(<GlobalNetworkSettings/>);
  await waitFor(()=>expect(screen.getByRole('switch')).toHaveAttribute('aria-checked','false'));
});

it('keeps the accepted mode when saving fails and offers a fresh read',async()=>{
  mocks.save.mockRejectedValue(new Error('synthetic save failure'));
  render(<GlobalNetworkSettings/>);const toggle=screen.getByRole('switch');
  await waitFor(()=>expect(toggle).toBeEnabled());fireEvent.click(toggle);
  await screen.findByRole('alert');expect(toggle).toHaveAttribute('aria-checked','true');expect(toggle).toBeEnabled();
  mocks.read.mockResolvedValue(system);fireEvent.click(screen.getByRole('button',{name:'重新读取网络设置'}));
  await waitFor(()=>expect(toggle).toHaveAttribute('aria-checked','false'));
  expect(mocks.save).toHaveBeenCalledOnce();
});

it('blocks duplicate writes and stays usable after the save notification refresh',async()=>{
  let finish!:(row:typeof system)=>void;
  mocks.save.mockImplementation(()=>new Promise(resolve=>{finish=row=>{
    mocks.read.mockResolvedValue(row);window.dispatchEvent(new Event('script-toolbox-network-updated'));resolve(row);
  };}));
  render(<><GlobalNetworkSettings/><NetworkPolicySummary/></>);
  const toggle=screen.getByRole('switch');await waitFor(()=>expect(toggle).toBeEnabled());
  fireEvent.click(toggle);fireEvent.click(toggle);expect(mocks.save).toHaveBeenCalledOnce();
  await act(async()=>{finish(system);});
  await waitFor(()=>expect(toggle).toBeEnabled());expect(toggle).toHaveAttribute('aria-checked','false');
  expect(screen.getByText('网络环境：跟随系统／环境代理')).toBeInTheDocument();
});

it('does not offer a usable default if reading the server policy failed',async()=>{
  mocks.read.mockRejectedValue(new Error('synthetic read failure'));render(<GlobalNetworkSettings/>);
  await screen.findByRole('alert');expect(screen.getByRole('switch')).toBeDisabled();
  expect(screen.getByRole('switch')).toHaveTextContent('读取失败');expect(mocks.save).not.toHaveBeenCalled();
});

it('does not let an older settings read reverse a newer refresh',async()=>{
  let old!:(row:typeof direct)=>void;
  render(<GlobalNetworkSettings/>);const toggle=screen.getByRole('switch');await waitFor(()=>expect(toggle).toBeEnabled());
  mocks.read.mockImplementationOnce(()=>new Promise(resolve=>{old=resolve;}));
  act(()=>window.dispatchEvent(new Event('script-toolbox-network-updated')));
  expect(toggle).toBeDisabled();
  // A newer refresh may finish before the older one.
  mocks.read.mockResolvedValue(system);act(()=>window.dispatchEvent(new Event('script-toolbox-network-updated')));
  await waitFor(()=>expect(toggle).toHaveAttribute('aria-checked','false'));
  await act(async()=>{old(direct);});expect(toggle).toHaveAttribute('aria-checked','false');
});
