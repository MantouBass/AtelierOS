import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
const m=vi.hoisted(()=>({list:vi.fn(),options:vi.fn(),models:vi.fn(),test:vi.fn(),save:vi.fn()}));
vi.mock('@/lib/providerApi',async(importOriginal)=>({...await importOriginal<typeof import('@/lib/providerApi')>(),providerApi:m}));
vi.mock('./GlobalNetworkSettings',()=>({default:()=>null,NetworkPolicySummary:()=> <p>全局网络策略</p>}));
vi.mock('@/components/shared/ModelSelect',()=>({default:(props:import('react').ComponentProps<typeof import('@/components/shared/ModelSelect').default>)=><select aria-label={props.ariaLabel} value={props.value} onChange={event=>props.onChange(event.target.value)}>{props.options.map(value=><option key={typeof value==='object'?value.value:value} value={typeof value==='object'?value.value:value}>{typeof value==='object'?value.label:value}</option>)}</select>}));
import ProviderSettings from './ProviderSettings';
beforeEach(()=>{vi.clearAllMocks();m.list.mockResolvedValue([]);m.options.mockResolvedValue({presets:[]});});
it('opens a historical MOSS connection as read-only metadata',async()=>{
 m.list.mockResolvedValue([{id:'old-moss',name:'历史声音',base_url:'https://synthetic.invalid/v1',
   protocol:'moss_audio',kind:'online',model:'historical-model',enabled:true,has_key:true}]);
 render(<ProviderSettings/>);
 fireEvent.click(await screen.findByRole('button',{name:'编辑 历史声音'}));
 const dialog=screen.getByRole('dialog',{name:'已退役MOSS连接资料'});
 expect(within(dialog).getByText('historical-model')).toBeVisible();
 expect(within(dialog).queryByLabelText('API Key')).toBeNull();
 expect(within(dialog).queryByRole('button',{name:'保存设置'})).toBeNull();
 expect(m.save).not.toHaveBeenCalled();
 expect(m.models).not.toHaveBeenCalled();
 expect(m.test).not.toHaveBeenCalled();
});
it('retains the normal text/image controls for other providers',async()=>{
 render(<ProviderSettings/>);fireEvent.click(await screen.findByText('添加在线 API'));await screen.findByLabelText('温度（可选）');
 expect(screen.getByLabelText('最大输出 Tokens（可选）')).toBeInTheDocument();expect(screen.getByLabelText('图像接口')).toBeInTheDocument();
 expect(screen.getByLabelText('请求格式')).toHaveValue('openai_chat');
 expect(within(screen.getByLabelText('请求格式')).queryByRole('option',{name:/MOSS/})).toBeNull();
});
