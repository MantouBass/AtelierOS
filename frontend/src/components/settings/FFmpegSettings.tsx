'use client';
import {useEffect,useRef,useState} from 'react';
import axios from 'axios';
import {API_URL} from '@/lib/api';
import {creationError} from '@/lib/creationApi';

export default function FFmpegSettings(){
  const [path,setPath]=useState(''),[found,setFound]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);
  const edited=useRef(false), request=useRef(0);
  useEffect(()=>{
    const requestRef=request;
    const ticket=++requestRef.current;
    axios.get(API_URL+'/system/tools/ffmpeg').then(({data})=>{
      if(ticket!==requestRef.current)return;
      setFound(data.path||'');
      if(!edited.current)setPath(data.path||'');
    }).catch(e=>{if(ticket===requestRef.current)setNotice(creationError(e));});
    return ()=>{++requestRef.current;};
  },[]);
  async function act(install:boolean){
    if(busy)return;
    const ticket=++request.current;
    setBusy(true);setNotice(install?'正在下载项目内合并组件，请稍候…':'');
    try{
      const {data}=install?await axios.post(API_URL+'/system/tools/ffmpeg/install'):await axios.put(API_URL+'/system/tools/ffmpeg',{path});
      if(ticket!==request.current)return;
      edited.current=false;
      setFound(data.path||'');setPath(data.path||'');
      window.dispatchEvent(new CustomEvent('script-toolbox-ffmpeg-updated'));
      setNotice(data.path?'合并组件已就绪，可回到选片与交付再次合并。':'未找到组件，可点击安装或填写路径。');
    }catch(e){if(ticket===request.current)setNotice(creationError(e));}
    finally{if(ticket===request.current)setBusy(false);}
  }
  return <div className="my-4 space-y-3 rounded-xl border border-glass-border p-4 text-sm"><h3>视频合并组件 · FFmpeg</h3><p className="text-xs text-text-muted">合并视频需要此组件。可安装到本项目，或使用已有程序；无需显存、模型或系统 PATH，保存后无需重启。</p><p className="break-all text-xs">{found?'当前文件：'+found:'尚未找到 FFmpeg'}</p><input aria-label="FFmpeg 完整路径" className="glass-input w-full rounded-lg px-3 py-2" value={path} placeholder="例如 D:\\tools\\ffmpeg\\bin\\ffmpeg.exe" onChange={e=>{edited.current=true;setPath(e.target.value);}} disabled={busy}/><div className="ui-settings-actions flex flex-wrap gap-2"><button type="button" className="glass-button rounded-lg px-3 py-2 text-xs" disabled={busy} onClick={()=>void act(false)}>保存路径</button><button type="button" className="glass-button rounded-lg px-3 py-2 text-xs" disabled={busy||!!found} onClick={()=>void act(true)}>{busy?'处理中…':'安装项目内合并组件'}</button></div>{notice&&<p role="status" className="whitespace-pre-wrap text-xs text-primary">{notice}</p>}</div>;
}
