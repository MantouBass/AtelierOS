import {act,render,waitFor} from '@testing-library/react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import UiScaleController from './UiScaleController';
import {useSettingsStore} from '@/store/settingsStore';
import {DEFAULT_SCALE} from '@/lib/uiScale';
beforeEach(()=>{useSettingsStore.setState({uiScale:DEFAULT_SCALE});Object.defineProperty(window,'innerWidth',{configurable:true,writable:true,value:1920});});
afterEach(()=>{delete (window as Window & {pywebview?:{api:{display_context:ReturnType<typeof vi.fn>}}}).pywebview;document.documentElement.style.fontSize='';});
it('uses one root controller for resize and does not persist calculated percentages',async()=>{
 (window as Window & {pywebview?:{api:{display_context:ReturnType<typeof vi.fn>}}}).pywebview={api:{display_context:vi.fn().mockResolvedValue({host:'pywebview',native_zoom_known:true,native_zoom:1})}};
 render(<UiScaleController/>);await waitFor(()=>expect(document.documentElement.style.fontSize).toBe('16px'));
 const previous=localStorage.getItem('lumenx-settings');
 await act(async()=>{window.innerWidth=960;window.dispatchEvent(new Event('resize'));});
 await waitFor(()=>expect(document.documentElement.style.fontSize).toBe('14px'));
 expect(localStorage.getItem('lumenx-settings')).toBe(previous);
 expect(useSettingsStore.getState().uiScale).toEqual(DEFAULT_SCALE);
});
it('keeps native zoom and changes only application display preferences',async()=>{
 (window as Window & {pywebview?:{api:{display_context:ReturnType<typeof vi.fn>}}}).pywebview={api:{display_context:vi.fn().mockResolvedValue({host:'pywebview',native_zoom_known:true,native_zoom:1.5})}};
 render(<UiScaleController/>);await waitFor(()=>expect(document.documentElement.style.fontSize).toBe('16px'));
 act(()=>useSettingsStore.getState().setUiScale({mode:'manual',percent:150,comfort:100}));
 await waitFor(()=>expect(document.documentElement.style.fontSize).toBe('24px'));
 expect(useSettingsStore.getState().theme).toBeTruthy();expect(document.documentElement.style.transform).toBe('');
});

it('keeps the applied root size stable when native zoom leaves 100 percent and resumes auto on return',async()=>{
 let zoom=1;
 Object.defineProperty(window,'innerWidth',{value:960,configurable:true});
 Object.defineProperty(window,'pywebview',{value:{api:{display_context:async()=>({host:'pywebview',native_zoom_known:true,native_zoom:zoom})}},configurable:true});
 render(<UiScaleController/>);
 await waitFor(()=>expect(document.documentElement.style.fontSize).toBe('14px'));
 zoom=1.1;Object.defineProperty(window,'innerWidth',{value:873,configurable:true});act(()=>window.dispatchEvent(new Event('resize')));
 await waitFor(()=>expect(document.documentElement.dataset.uiScaleAutomatic).toBe('false'));expect(document.documentElement.style.fontSize).toBe('14px');
 zoom=1;Object.defineProperty(window,'innerWidth',{value:960,configurable:true});act(()=>window.dispatchEvent(new Event('resize')));
 await waitFor(()=>expect(document.documentElement.dataset.uiScaleAutomatic).toBe('true'));expect(document.documentElement.style.fontSize).toBe('14px');
});
