// @vitest-environment happy-dom
import {beforeEach,expect,it} from 'vitest';
import {useSettingsStore} from '@/store/settingsStore';
import {DEFAULT_THEME,THEME_PRESETS,THEME_FIRST_PAINT_SCRIPT,resolveThemeForVersion} from '@/lib/themePresets';

beforeEach(()=>{localStorage.clear();document.documentElement.className='';});
it.each([0,1,2,3,4,5])('keeps first paint, migration and second hydration identical for every preset at v%i',async version=>{
  for(const theme of [...THEME_PRESETS,'unknown']){
    const historicalDefault = (version<2 && theme==='atelier-dark') || (version<3 && theme==='studio-dark') || (version<5 && theme==='deep-violet');
    const expected = version<1 || theme==='unknown' || historicalDefault ? 'aurora-pulse' : theme;
    const uiScale={mode:'manual',percent:125,comfort:110};
    const stored={state:{theme,locale:'en',animations:false,uiScale},version};
    localStorage.setItem('lumenx-settings',JSON.stringify(stored));
    new Function(THEME_FIRST_PAINT_SCRIPT)();
    expect(document.documentElement.className).toBe(expected);
    expect(resolveThemeForVersion(theme,version)).toBe(expected);
    expect(JSON.parse(localStorage.getItem('lumenx-settings')!)).toEqual(stored);
    await useSettingsStore.persist.rehydrate();
    expect(useSettingsStore.getState()).toMatchObject({theme:expected,locale:'en',animations:false,uiScale});
    await useSettingsStore.persist.rehydrate();
    expect(useSettingsStore.getState().theme).toBe(expected);
  }
});
it('preserves legal themes reselected after migration and keeps unrelated root preferences',async()=>{
  localStorage.setItem('lumenx-settings',JSON.stringify({state:{theme:'studio-dark'},version:2}));
  await useSettingsStore.persist.rehydrate();
  expect(useSettingsStore.getState().theme).toBe(DEFAULT_THEME);
  for(const theme of ['studio-dark','atelier-dark','deep-violet'] as const){
    useSettingsStore.getState().setTheme(theme);
    document.documentElement.className='no-motion ui-scale studio-dark';
    document.documentElement.style.setProperty('--app-ui-scale','1.25');
    new Function(THEME_FIRST_PAINT_SCRIPT)();
    expect(document.documentElement.classList.contains(theme)).toBe(true);
    expect(document.documentElement.classList.contains('no-motion')).toBe(true);
    expect(document.documentElement.classList.contains('ui-scale')).toBe(true);
    expect(document.documentElement.style.getPropertyValue('--app-ui-scale')).toBe('1.25');
    await useSettingsStore.persist.rehydrate();expect(useSettingsStore.getState().theme).toBe(theme);
  }
});
it.each([null,'{broken','null','{}'])('first paint tolerates missing or corrupt storage without writing it: %s',raw=>{
  if(raw===null)localStorage.removeItem('lumenx-settings');else localStorage.setItem('lumenx-settings',raw);
  new Function(THEME_FIRST_PAINT_SCRIPT)();
  expect(document.documentElement.className).toBe(DEFAULT_THEME);
  expect(localStorage.getItem('lumenx-settings')).toBe(raw);
});