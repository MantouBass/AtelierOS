import {useEffect, useMemo, useRef, useState} from 'react';
import {Pause, Play} from 'lucide-react';
import {coordinateMediaPlay, unregisterMediaElement} from '@/lib/mediaCoordinator';

const BAR_COUNT = 36;
const PLACEHOLDER_HEIGHTS = [
  22, 38, 52, 30, 68, 85, 48, 74, 92, 62, 40, 78, 96, 82, 55, 44, 88, 95,
  70, 58, 84, 90, 64, 46, 72, 80, 50, 35, 60, 76, 42, 28, 54, 66, 44, 30,
];

function barHeights(samples?: number[]) {
  if (!samples?.length) return PLACEHOLDER_HEIGHTS;
  return Array.from({length: BAR_COUNT}, (_, index) => {
    const start = Math.floor(index * samples.length / BAR_COUNT);
    const end = Math.max(start + 1, Math.floor((index + 1) * samples.length / BAR_COUNT));
    const peak = samples.slice(start, end).reduce((maximum, value) =>
      Number.isFinite(value) ? Math.max(maximum, Math.abs(value)) : maximum, 0);
    return Math.max(18, Math.min(100, peak * 100));
  });
}

function mediaTime(seconds: number) {
  const whole = Math.floor(seconds);
  return Math.floor(whole / 60).toString().padStart(2, '0') + ':' + (whole % 60).toString().padStart(2, '0');
}

export default function WaveformPlayer({url, title, declaredDuration, samples, onPlay}: {
  url: string;
  title: string;
  declaredDuration?: number;
  samples?: number[];
  onPlay: (element: HTMLAudioElement) => void;
}) {
  const audio = useRef<HTMLAudioElement>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState<number>();
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState(false);
  const bars = useMemo(() => barHeights(samples), [samples]);
  const total = duration ?? (Number.isFinite(declaredDuration) ? Math.max(0, declaredDuration ?? 0) : 0);
  const position = Math.min(currentTime, total || currentTime);

  useEffect(() => {
    const media = audio.current;
    return () => {
      if (media) {
        if (!media.paused) media.pause();
        unregisterMediaElement(media);
      }
    };
  }, []);

  const readDuration = (media: HTMLAudioElement) =>
    setDuration(Number.isFinite(media.duration) && media.duration > 0 ? media.duration : undefined);

  const seek = (seconds: number) => {
    if (!audio.current || !total || !Number.isFinite(seconds)) return;
    audio.current.currentTime = Math.min(total, Math.max(0, seconds));
    setCurrentTime(audio.current.currentTime);
  };

  const toggle = async () => {
    const media = audio.current;
    if (!media) return;
    if (!media.paused) {
      media.pause();
      return;
    }
    setError(false);
    try {
      await media.play();
    } catch (cause) {
      if (!(cause instanceof DOMException && cause.name === 'AbortError')) setError(true);
    }
  };

  return <div className="space-y-1.5">
    <audio ref={audio} className="hidden" aria-label={title} src={url} preload="none"
      onLoadedMetadata={event => readDuration(event.currentTarget)}
      onDurationChange={event => readDuration(event.currentTarget)}
      onTimeUpdate={event => setCurrentTime(event.currentTarget.currentTime)}
      onPlay={event => { coordinateMediaPlay(event.currentTarget); onPlay(event.currentTarget); setPlaying(true); setError(false); }}
      onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)}
      onError={() => { setPlaying(false); setError(true); }}/>
    <div className="flex items-center gap-3 rounded-[10px] border border-glass-border bg-surface-inset px-3 py-2.5">
      <button type="button" aria-label={(playing ? '暂停 ' : '播放 ') + title}
        className="grid h-[34px] w-[34px] shrink-0 place-items-center rounded-full bg-primary text-on-accent hover:bg-primary-hover"
        onClick={() => void toggle()}>
        {playing ? <Pause size={14} fill="currentColor" aria-hidden="true"/> : <Play size={14} fill="currentColor" aria-hidden="true"/>}
      </button>
      <div className="relative min-w-0 flex-1 rounded-md focus-within:ring-1 focus-within:ring-primary">
        <div role="group" aria-label="音频波形" className="flex h-[34px] items-stretch gap-[2.5px]">
          {bars.map((height, index) => {
            const played = total > 0 && position / total >= (index + 1) / BAR_COUNT;
            return <button key={index} type="button" aria-label={`跳转到第 ${index + 1} 段`}
              className="flex min-w-0 flex-1 items-center disabled:cursor-default"
              tabIndex={-1} disabled={!total} onClick={() => seek(index === 0 ? 0 : (index === BAR_COUNT - 1 ? Math.max(0, total - 0.25) : total * (index + 1) / BAR_COUNT))}>
              <span className={`w-full rounded-sm ${played ? 'bg-primary' : 'bg-text-muted/35'}`}
                style={{height: height + '%'}}/>
            </button>;
          })}
        </div>
        <input aria-label="音频进度" className="sr-only" type="range" min={0} max={total || 1} step="any"
          value={total ? position : 0} disabled={!total} onChange={event => seek(Number(event.currentTarget.value))}/>
      </div>
      <span className="shrink-0 whitespace-nowrap font-mono text-xs tabular-nums text-text-secondary">
        {mediaTime(position)} / {mediaTime(total)}
      </span>
    </div>
    {error && <p role="alert" className="text-xs text-status-failed-fg">音频暂时无法播放</p>}
  </div>;
}
