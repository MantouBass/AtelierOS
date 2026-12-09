export type ScalePreferences={mode:'host'|'auto'|'manual';percent:number;comfort:number};
export type DisplayContext={host:'browser'|'pywebview'|'tauri';native_zoom_known:boolean;native_zoom:number};
export const SCALE_PERCENTAGES=[80,90,100,110,125,150,175,200];
export const DEFAULT_SCALE:ScalePreferences={mode:'host',percent:100,comfort:100};
export type ScaleTransition={ratio:number;automatic:boolean;preferences:string;nativeFrozen:boolean};
export function transitionScale(width:number,raw:unknown,host:DisplayContext,previous?:ScaleTransition):ScaleTransition{
 const pref=normalizeScale(raw),preferences=JSON.stringify(pref);
 const trusted=host.host==='pywebview'&&host.native_zoom_known&&Number.isFinite(host.native_zoom);
 const automatic=pref.mode!=='manual'&&trusted&&Math.abs(host.native_zoom-1)<.001;
 const freeze=pref.mode!=='manual'&&trusted&&!automatic&&previous?.preferences===preferences&&(previous.automatic||previous.nativeFrozen);
 return {ratio:freeze?previous!.ratio:computeScale(width,pref,host),automatic,preferences,nativeFrozen:!!freeze};
}
export function normalizeScale(raw:unknown):ScalePreferences{
 const value=(raw&&typeof raw==='object'?raw:{}) as Partial<ScalePreferences>;
 const number=(n:unknown,min:number,max:number,fallback:number)=>typeof n==='number'&&Number.isFinite(n)&&n>=min&&n<=max?n:fallback;
 return {mode:value.mode==='auto'||value.mode==='manual'?value.mode:'host',percent:SCALE_PERCENTAGES.includes(value.percent as number)?value.percent as number:100,comfort:number(value.comfort,80,160,100)};
}
export function computeScale(width:number,raw:unknown,host:DisplayContext):number{
 const pref=normalizeScale(raw);
 // Without trustworthy native zoom information, keep app size fixed so Ctrl+zoom is not cancelled out.
 const automatic=pref.mode!=='manual'&&host.host==='pywebview'&&host.native_zoom_known&&Math.abs(host.native_zoom-1)<.001;
 if(!automatic)return pref.percent/100;
 const ratio=Math.max(.875,Math.min(1,1+((Number.isFinite(width)?width:1440)-1440)/3840));
 return Math.max(.8,Math.min(2,ratio*pref.comfort/100));
}
export const SCALE_FIRST_PAINT_SCRIPT=`(function(){try{var p=JSON.parse(localStorage.getItem('lumenx-settings')||'{}').state;var n=p&&p.uiScale&&p.uiScale.percent;if(${JSON.stringify(SCALE_PERCENTAGES)}.indexOf(n)<0)n=100;document.documentElement.style.fontSize=(16*n/100)+'px';document.documentElement.style.setProperty('--app-ui-scale',String(n/100));}catch(e){document.documentElement.style.fontSize='16px';}})();`;
