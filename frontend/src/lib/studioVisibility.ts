import {createContext} from 'react';

export const StudioVisibleContext = createContext(true);

export function pauseStudioMedia(root: ParentNode | null) {
  root?.querySelectorAll<HTMLMediaElement>('audio,video').forEach(media => {
    if (!media.paused) media.pause();
  });
}
