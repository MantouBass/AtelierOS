import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
const m=vi.hoisted(()=>({getEnvConfig:vi.fn(),fetchPromptDefaults:vi.fn(),healthCheck:vi.fn(),saveEnvConfig:vi.fn()}));
vi.mock('@/lib/api',()=>({API_URL:'http://synthetic.local',api:m}));
vi.mock('next-intl',()=>({useTranslations:()=>(key:string)=>key}));
vi.mock('./ProviderSettings',()=>({default:()=> <p>合成供应商面板</p>}));
vi.mock('./UiScaleSettings',()=>({default:()=>null}));
vi.mock('./FFmpegSettings',()=>({default:()=>null}));
vi.mock('./AppRuntimeInfo',()=>({default:()=>null}));
import SettingsPage from './SettingsPage';
import {settingsCategoryFromHash} from '@/lib/settingsNavigation';
beforeEach(async()=>{
 localStorage.clear();
 if(window.location.hash!=='#/settings'){
  window.history.replaceState(null,'','#/settings');
  await new Promise(resolve=>setTimeout(resolve,0));
 }
 vi.clearAllMocks();m.getEnvConfig.mockResolvedValue({});m.fetchPromptDefaults.mockResolvedValue({});
 m.healthCheck.mockResolvedValue({ok:true,log_dir:'work/uir1109/synthetic/logs',log_file:'work/uir1109/synthetic/logs/app.log'});
});
it('U09 keeps the three streamlined tabs in order and retires the legacy storage tab cleanly',async()=>{
 expect(settingsCategoryFromHash('#/settings/storage')).toBe('general');
 render(<SettingsPage/>);
 const nav=screen.getByRole('tablist'),tabs=within(nav).getAllByRole('tab'),labels=tabs.map(tab=>tab.textContent);
 expect(tabs).toHaveLength(3);expect(labels).toEqual(['tabGeneral','eyebrowApikeys','eyebrowAbout']);
 expect(tabs.every(tab=>tab.classList.contains('border'))).toBe(true);
 expect(tabs[0]).toHaveClass('border-primary/40','text-primary');
 fireEvent.click(tabs[1]);await screen.findByText('合成供应商面板');
 expect(tabs[1]).toHaveAttribute('aria-selected','true');expect(tabs[1]).toHaveClass('border-primary/40');
 expect(tabs[0]).toHaveClass('border-transparent');expect(tabs[0]).toHaveAttribute('tabindex','-1');
 expect(within(nav).getAllByRole('tab').map(tab=>tab.textContent)).toEqual(labels);
 await waitFor(()=>expect(m.healthCheck).toHaveBeenCalledTimes(1));expect(m.saveEnvConfig).not.toHaveBeenCalled();
});
