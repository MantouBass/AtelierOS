'use client';

import {useEffect, useState} from 'react';

const CRT_KEY = 'st-pixel-crt';

export function readPixelCrt(): boolean {
  if (typeof window === 'undefined') return true;
  try {
    const raw = window.localStorage.getItem(CRT_KEY);
    return raw === null ? true : raw === '1';
  } catch {
    return true;
  }
}

export function applyPixelCrt(enabled: boolean): void {
  if (typeof document !== 'undefined') {
    document.documentElement.classList.toggle('pixel-crt', enabled);
  }
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(CRT_KEY, enabled ? '1' : '0');
    } catch { /* ignore storage restrictions */ }
    window.dispatchEvent(new CustomEvent('st-pixel-crt-change', {detail: enabled}));
  }
}

export function usePixelCrt(): [boolean, (next: boolean) => void] {
  const [enabled, setEnabled] = useState(true);

  useEffect(() => {
    const initial = readPixelCrt();
    setEnabled(initial);
    document.documentElement.classList.toggle('pixel-crt', initial);

    const onSync = (event: Event) => {
      const custom = event as CustomEvent<boolean>;
      if (typeof custom.detail === 'boolean') setEnabled(custom.detail);
    };
    window.addEventListener('st-pixel-crt-change', onSync);
    return () => window.removeEventListener('st-pixel-crt-change', onSync);
  }, []);

  const update = (next: boolean) => {
    setEnabled(next);
    applyPixelCrt(next);
  };

  return [enabled, update];
}
