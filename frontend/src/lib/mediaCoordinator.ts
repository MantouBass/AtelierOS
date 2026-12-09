const trackedMedia = new Set<HTMLMediaElement>();

export function coordinateMediaPlay(element: HTMLMediaElement | null) {
  if (!element) return;

  for (const other of trackedMedia) {
    if (!other.isConnected) trackedMedia.delete(other);
    else if (other !== element && !other.paused) other.pause();
  }

  if (element.isConnected) trackedMedia.add(element);
}

export function unregisterMediaElement(element: HTMLMediaElement | null) {
  if (element) trackedMedia.delete(element);
}
