'use client';
import {useEffect,useRef} from 'react';
import {useSettingsStore} from '@/store/settingsStore';
import {transitionScale,type ScaleTransition,type DisplayContext} from '@/lib/uiScale';
export default function UiScaleController(){
 const preferences=useSettingsStore(state=>state.uiScale);
 const last=useRef<ScaleTransition|undefined>(undefined);
 useEffect(()=>{
  let active=true,frame=0,sequence=0;
  const update=async()=>{
   const current=++sequence;
   let host:DisplayContext={host:'browser',native_zoom_known:false,native_zoom:1};
   const bridge=(window as unknown as {pywebview?:{api?:{display_context?:()=>Promise<DisplayContext>}}}).pywebview?.api;
   if(preferences?.mode!=='manual'&&bridge?.display_context)try{const value=await bridge.display_context();if(value?.host==='pywebview'&&typeof value.native_zoom==='number'&&Number.isFinite(value.native_zoom))host=value;}catch{/* Keep fixed application size on unknown hosts. */}
   if(!active||current!==sequence)return;
   const next=transitionScale(window.innerWidth,preferences,host,last.current);last.current=next;
   const ratio=next.ratio,root=document.documentElement;
   root.style.fontSize=`${16*ratio}px`;root.style.setProperty('--app-ui-scale',String(ratio));
   root.dataset.uiScale=String(Math.round(ratio*100));root.dataset.uiScaleAutomatic=String(next.automatic);
   window.dispatchEvent(new Event('script-toolbox-ui-scale'));
  };
  const resize=()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>void update());};
  void update();window.addEventListener('resize',resize);window.addEventListener('pywebviewready',resize);
  return()=>{active=false;sequence++;cancelAnimationFrame(frame);window.removeEventListener('resize',resize);window.removeEventListener('pywebviewready',resize);};
 },[preferences]);
 return null;
}
