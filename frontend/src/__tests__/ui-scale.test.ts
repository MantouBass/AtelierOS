import {describe,expect,it} from 'vitest';
import {computeScale,normalizeScale,transitionScale,SCALE_FIRST_PAINT_SCRIPT} from '@/lib/uiScale';
const native={host:'pywebview',native_zoom_known:true,native_zoom:1} as const;
describe('application display scale',()=>{
 it.each([[960,.875],[1440,1],[1920,1],[2400,1],[4000,1],[500,.875]])('maps %s CSS pixels continuously to %s',(width,expected)=>expect(computeScale(width,{mode:'auto'},native)).toBe(expected));
 it('keeps manual sizing independent of window dimensions',()=>{for(const width of [960,2560])expect(computeScale(width,{mode:'manual',percent:200},native)).toBe(2);});
 it('does not compensate browser zoom or multiply device pixel ratio',()=>{
  expect(computeScale(960,{mode:'auto'},{...native,native_zoom:1.5})).toBe(1);
  expect(computeScale(960,{mode:'auto'},{host:'browser',native_zoom_known:false,native_zoom:1})).toBe(1);
  expect(computeScale(1920,{mode:'host'},native)).toBe(1);
 });
 it('normalizes corrupted preferences and clamps comfort',()=>{
  expect(normalizeScale({mode:'wrong',percent:NaN,comfort:-3})).toEqual({mode:'host',percent:100,comfort:100});
  expect(computeScale(2400,{mode:'auto',comfort:160},native)).toBe(1.6);
 });
 it('uses the same fixed fallback before host information is available',()=>{
  const style={fontSize:'',setProperty:()=>{}};
  new Function('document','localStorage',SCALE_FIRST_PAINT_SCRIPT)({documentElement:{style}},{getItem:()=>JSON.stringify({state:{uiScale:{mode:'manual',percent:150}}})});
  expect(style.fontSize).toBe('24px');
  expect(computeScale(960,{mode:'manual',percent:150},native)).toBe(1.5);
 });
});
it.each([960,1920])('preserves the app factor across native zoom transitions at %s pixels',width=>{
 const pref={mode:'auto',percent:100,comfort:110};
 let state=transitionScale(width,pref,native);const original=state.ratio;
 for(const zoom of [1.1,1.25]){
  state=transitionScale(width/zoom,pref,{...native,native_zoom:zoom},state);
  expect(state.ratio).toBe(original);expect(state.ratio*zoom).toBeGreaterThan(original);
 }
 state=transitionScale(width,pref,native,state);expect(state.automatic).toBe(true);expect(state.ratio).toBe(original);
});
it('keeps cold-start non-100% fallback and applies deliberate preference changes',()=>{
 const host={...native,native_zoom:1.25};
 expect(transitionScale(1920,{mode:'auto'},host).ratio).toBe(1);
 const previous=transitionScale(1920,{mode:'auto'},native);
 expect(transitionScale(1536,{mode:'manual',percent:150},host,previous).ratio).toBe(1.5);
});
